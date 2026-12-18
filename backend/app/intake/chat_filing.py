"""What Ask Aegis must know before it may file a request from the chat.

The chat tool used to file on the first message: the model picked a free-text type label
("Contract Review") and left out what Legal needs. The check runs BEFORE the confirmation
card, so a refusal reaches the model as a plain sentence and it asks the user instead.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

from app.intake.agents import BUILTIN_EXTRA_TYPES
from app.intake.agreement_forms import form_def, form_defs, rules_match


# A question to Legal needs no deal facts; every other type is a piece of work for a counterparty.
def _today() -> date:
    """The app's one "today": UTC (tests/test_one_today.py)."""
    return datetime.now(UTC).date()


QUESTION_TYPES = frozenset({"Legal Question — General", "IP Question"})

def _agreement_labels() -> tuple[str, ...]:
    """The labels the request wizard writes, so a chat request reads the same as a form one."""
    kinds = next(q["options"] for q in form_def("new_agreement")["fields"] if q["key"] == "agreement_type")
    kinds = [k if isinstance(k, str) else k.get("value") or k.get("label") for k in kinds]
    others = [f"{d['name']} Request" for d in form_defs() if d["key"] in ("sow", "dpa", "amendment", "renewal", "termination", "novation")]
    return tuple(f"New agreement · {k}" for k in kinds) + tuple(others)


# Agreements first: a vendor agreement is "New agreement · Buying from a vendor", never "Contract Review".
TYPE_LABELS = _agreement_labels() + BUILTIN_EXTRA_TYPES
_UNKNOWN = "Write 'not known' only if the user told you so."


def canonical_label(label: str) -> str | None:
    """The built-in type spelled as stored, or None when the label is not one of them."""
    return next((t for t in TYPE_LABELS if t.lower() == (label or "").strip().lower()), None)


# Form questions chat never asks: the type is the label, department and needed-by are asked for every
# type, and the screening answers (personal data, GxP) are for the wizard. Dates, names, ids and tables
# are left to the lawyer: they shape the contract's details, not whether it can be drafted.
_NOT_ASKED = frozenset({"agreement_type", "department", "needed_by", "personal_data", "gxp"})
_ASKED_KINDS = frozenset({"select", "number", "textarea"})
_NOT_KNOWN = "not known"


def implied_form(type_label: str | None) -> tuple[str | None, str | None]:
    """(form key, agreement type) a chat label stands for. Only "New agreement · X" maps: the other
    forms need a parent contract, which a chat request does not name."""
    label = canonical_label(type_label or "") or (type_label or "").strip()
    if label.startswith("New agreement · "):
        return "new_agreement", label.split(" · ", 1)[1]
    return None, None


def _blank(v) -> bool:
    return v is None or v == [] or (isinstance(v, str) and not v.strip())


def form_questions(type_label: str | None, answers: dict | None = None) -> list[dict]:
    """The wizard's questions that decide the draft for this label, given the answers so far. A question
    that applies only after another answer (one-way NDA → direction) carries ``only_if`` while that answer
    is missing, so the model asks it in the same message instead of in a second round."""
    form, kind = implied_form(type_label)
    if form is None:
        return []
    values = {**(answers or {}), "agreement_type": kind}
    out = []
    for f in form_def(form)["fields"]:
        if not f["required"] or f["kind"] not in _ASKED_KINDS or f["key"] in _NOT_ASKED:
            continue
        rules = f.get("show") or []
        known = [r for r in rules if not _blank(values.get(r["field"]))]
        if not rules_match(known, values):
            continue
        q = {"key": f["key"], "question": f["label"]}
        if f.get("options"):
            q["options"] = list(f["options"])
        pending = [r for r in rules if _blank(values.get(r["field"]))]
        if pending:
            q["only_if"] = "; ".join(f"{r['field']} is {' or '.join(r['in'])}" for r in pending)
        out.append(q)
    return out


def _department_options() -> list[str]:
    return next(q["options"] for q in form_def("new_agreement")["fields"] if q["key"] == "department")


def base_questions(label: str) -> list[dict]:
    """What every chat filing of this type needs, before the form's own questions."""
    qs = [{"key": "subject", "question": "A short subject"},
          {"key": "description", "question": "What exactly is needed and why (the purpose), in the user's words"},
          {"key": "department", "question": "Which department it is for", "options": _department_options()}]
    if label in QUESTION_TYPES:
        return qs
    qs += [{"key": "counterparty", "question": "The vendor or other party"},
           {"key": "needed_by", "question": "The date it is needed by (send it as YYYY-MM-DD)"}]
    if implied_form(label)[0] is None:  # a new agreement asks value only where its form does
        qs.append({"key": "estimated_value", "question": "The estimated value, with currency"})
    return qs


NEW_PARTY_QUESTIONS = [{"key": "counterparty_jurisdiction", "question": "The new counterparty's jurisdiction: where it is based (country or state)"},
                       {"key": "counterparty_email", "question": "A contact email for the new counterparty"}]


def checklist(type_label: str, answers: dict | None = None, *, new_party: bool = False) -> list[dict]:
    """Every question to ask before filing, in one list."""
    label = canonical_label(type_label) or type_label
    return base_questions(label) + form_questions(label, answers) + (NEW_PARTY_QUESTIONS if new_party else [])


def normalise_answers(type_label: str, answers: dict | None) -> tuple[dict, list[str]]:
    """(answers with each choice spelled as the form spells it, the choices that are not options)."""
    form, _ = implied_form(type_label)
    fields = {f["key"]: f for f in (form_def(form)["fields"] if form else [])}
    out, bad = {}, []
    for k, v in (answers or {}).items():
        opts = (fields.get(k) or {}).get("options")
        if opts and isinstance(v, str) and v.strip():
            hit = next((o for o in opts if o.lower() == v.strip().lower()), None)
            if hit is None:
                bad.append(f"{k} must be one of: {', '.join(opts)} (got '{v}')")
                continue
            v = hit
        out[k] = v
    return out, bad


def _answered(key: str, args: dict, answers: dict) -> bool:
    if key == "description":
        return len((args.get("description") or "").strip()) >= 30
    if key in ("value", "currency") and not _blank(args.get("estimated_value")):
        if args["estimated_value"].strip().lower() == _NOT_KNOWN or key == "value":
            return True
        return bool(known_fields(counterparty=None, estimated_value=args["estimated_value"]).get("currency"))
    return not _blank(args.get(key)) or not _blank(answers.get(key))


def date_problem(needed_by: str | None) -> str | None:
    text = (needed_by or "").strip()
    if not text or text.lower() == _NOT_KNOWN:
        return None
    today = _today()
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return (f"needed_by '{text}' is not a date. Work out the calendar date from today ({today.isoformat()}, "
                f"a {today.strftime('%A')}), send it as YYYY-MM-DD and tell the user which date you used")
    if day < today:
        return (f"the needed-by date {text} is in the past (today is {today.isoformat()}): use the year the user "
                "means, working from today's date")
    return None


def problems(args: dict, *, new_party: list[dict] | None = None, party_note: str | None = None) -> str | None:
    """One sentence with EVERYTHING that stops this filing, or None. One message, not one round per check:
    the chat used to ask department, then purpose, then the new party's details, in three rounds."""
    label = canonical_label(args.get("type_label") or "")
    if label is None:
        return (f"'{args.get('type_label')}' is not a request type. Use exactly one of: {', '.join(TYPE_LABELS)} "
                "('Other' when none fits). Do not file yet if you are unsure what the user needs: ask them.")
    answers, bad = normalise_answers(label, args.get("answers"))
    fixes = bad + [p for p in [date_problem(args.get("needed_by"))] if p]
    asks = []
    for q in checklist(label, answers) + (new_party or []):
        if not _answered(q["key"], args, answers):
            asks.append(q["question"] + (f" (only if {q['only_if']})" if q.get("only_if") else "")
                        + (f" [{' / '.join(q['options'])}]" if q.get("options") else ""))
    if not (fixes or asks or party_note):
        return None
    parts = ["Do not file yet."]
    if fixes:
        parts.append("Fix: " + "; ".join(fixes) + ".")
    if party_note:
        parts.append(party_note)
    if asks:
        parts.append("Ask the user for ALL of these in ONE message: " + "; ".join(asks) + ". "
                     f"Never guess these. {_UNKNOWN}")
    parts.append("Put form answers in `answers` keyed as get_request_form lists them, then call "
                 "create_intake_request again.")
    return " ".join(parts)


def refusal(*, type_label: str, subject: str | None, description: str, department: str | None,
            counterparty: str | None, estimated_value: str | None, needed_by: str | None,
            answers: dict | None = None, answers_confirmed: bool = False) -> str | None:
    """A sentence for the model saying what to ask the user first, or None when the request may be filed.
    Confirmation of worked-out answers is filing_problem's (confirm_problem); this checks only what is missing."""
    return problems({"type_label": type_label, "subject": subject, "description": description,
                     "department": department, "counterparty": counterparty,
                     "estimated_value": estimated_value, "needed_by": needed_by, "answers": answers})


def details_block(*, counterparty: str | None, estimated_value: str | None, needed_by: str | None) -> str:
    """The facts the user gave, appended to the description so triage and the lawyer read them."""
    lines = [f"{k}: {v.strip()}" for k, v in (("Counterparty", counterparty), ("Estimated value", estimated_value),
                                              ("Needed by", needed_by)) if (v or "").strip()]
    return "\n\n" + "\n".join(lines) if lines else ""


# draft_contract's free mode writes free AI paper. Our template is what a request's draft step fills in, so the
# person picks first; without a template (a lease) free drafting is the only way and the model must say so.
DRAFT_CHOICE_REFUSAL = (
    "Do not draft yet. Ask the user which they want: (1) the organization's own template, which you draft "
    "directly with draft_contract mode template (no request is raised), or (2) free AI drafting here in the chat. "
    "Templates exist for NDA, MSA, consultancy, SOW, vendor, SaaS and DPA; for any other contract (a lease, "
    "say) tell the user there is no template and that a free draft is not our standard paper. "
    "Call draft_contract mode free again with user_chose_free_drafting=true only after they choose free drafting.")


def known_fields(*, counterparty: str | None, estimated_value: str | None) -> dict:
    """What the request page reads from ``field_values``: the counterparty's name and a numeric ``value`` (so
    "Deal value" is not "Not stated"). A value in words ("3 lakh") has no number to read and stays in the text."""
    out: dict = {}
    if (counterparty or "").strip().lower() not in ("", "not known"):
        out["counterparty"] = counterparty.strip()
    text = (estimated_value or "").strip()
    digits = text.replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", digits)
    if m and not re.search(r"[a-z]{4,}", re.sub(r"inr|usd|eur|gbp|rs", "", digits.lower())):
        out["value"] = m.group()
        cur = re.search(r"\b(INR|USD|EUR|GBP)\b", text.upper())
        if cur:
            out["currency"] = cur.group()
    return out


def register_lookup(db, actor, name: str | None) -> tuple[dict | None, list[str]]:
    """(the register's counterparty called exactly this, the other names that contain it). The wizard picks
    from the register; chat only has a typed name, so it is matched here instead of left as loose text."""
    from app.parties import service as parties

    if (name or "").strip().lower() in ("", "not known"):
        return None, []
    rows = parties.search(db, actor=actor, kind="counterparty", q=name.strip())
    exact = next((r for r in rows if r["name"].lower() == " ".join(name.split()).lower()), None)
    return exact, [r["name"] for r in rows if r is not exact]


def new_party_check(db, actor, *, counterparty) -> tuple[list[dict], str | None]:
    """(questions to add for a counterparty not in the register, a note when close names exist)."""
    exact, similar = register_lookup(db, actor, counterparty)
    if exact or (counterparty or "").strip().lower() in ("", _NOT_KNOWN):
        return [], None
    note = (f"'{counterparty}' is not in the counterparty register, but these are: {', '.join(similar[:5])}. "
            "Ask the user whether one of them is the party; if so use that exact name. If not, it is new and "
            "needs the details below.") if similar else None
    return NEW_PARTY_QUESTIONS, note


def new_party_problem(db, actor, *, counterparty, jurisdiction, email) -> str | None:
    """A sentence for the model when the named counterparty is not in the register and cannot be added yet."""
    questions, note = new_party_check(db, actor, counterparty=counterparty)
    given = {"counterparty_jurisdiction": jurisdiction, "counterparty_email": email}
    missing = [q["question"] for q in questions if _blank(given[q["key"]])]
    if not missing:
        return None
    return " ".join(p for p in [note, f"'{counterparty}' is a new counterparty and will be added to the register "
                                "when the request is filed. Ask the user for: " + "; ".join(missing) + "."] if p)


def filing_problem(db, actor, args: dict) -> str | None:
    """Everything stopping a chat filing, the new counterparty's details included, as one sentence."""
    from app.parties.service import our_entity_named

    ours = our_entity_named(db, actor.org_id, args.get("counterparty"))
    if ours:
        return (f"Do not file yet. '{args['counterparty']}' is our own legal entity ({ours}), not the "
                "counterparty. The counterparty is the OTHER side of the deal (on their paper, usually the "
                "party that wrote the document). Name that party, or ask the user who it is.")
    if args.get("contract_id"):
        from app.contracts.service import ContractService

        ContractService(db).get_contract_for_user(contract_id=args["contract_id"], user=actor)  # 404 if not theirs
    elif str((args.get("answers") or {}).get("paper") or "").strip().lower() == "their paper":
        # As the wizard: their paper needs their draft. Filed without it, the AI review had nothing to read.
        return ("Do not file yet. This request is on their paper: pass the contract_id of their document "
                "uploaded in this chat, or ask the user to upload it here first.")
    questions, note = new_party_check(db, actor, counterparty=args.get("counterparty"))
    given = all(not _blank(args.get(q["key"])) for q in questions)
    problem = problems(args, new_party=questions, party_note=None if given else note)
    confirm = confirm_problem(args)
    if confirm:
        return f"{problem} {confirm}" if problem else f"Do not file yet. {confirm}"
    return problem


def confirm_problem(args: dict) -> str | None:
    """The answers the user has not confirmed, as a sentence, or None. REQ-10408: the chat filled paper, term,
    governing law and the party's jurisdiction from the document, and took the liability cap as the deal value,
    without asking: the user only saw them once filed."""
    if args.get("answers_confirmed"):
        return None
    shown = [f"{k}: {v}" for k, v in (args.get("answers") or {}).items() if not _blank(v)]
    shown += [f"{k}: {args[k]}" for k in ("estimated_value", "counterparty_jurisdiction") if not _blank(args.get(k))]
    if not shown:
        return None
    return ("Show the user these answers in one message and have them confirm or correct each: " + "; ".join(shown)
            + ". Ask outright any the user has not given. A document's terms are only proposals: its own term or "
            "governing law may not be what we want, and a liability cap is not a deal value. Then call "
            "create_intake_request again with answers_confirmed true.")


def request_form(db, actor, *, type_label: str, counterparty: str | None = None, answers: dict | None = None) -> dict:
    """What get_request_form returns: every question for this type, so the chat asks them all at once."""
    label = canonical_label(type_label)
    if label is None:
        return {"error": f"'{type_label}' is not a request type.", "types": list(TYPE_LABELS)}
    answers, _ = normalise_answers(label, answers)
    new_party, note = new_party_check(db, actor, counterparty=counterparty)
    form, kind = implied_form(label)
    return {
        "type_label": label, "form": form, "agreement_type": kind,
        "questions": checklist(label, answers) + new_party,
        **({"counterparty_note": note} if note else {}),
        "today": _today().isoformat(),
        "how_to_ask": ("Ask the user every question they have not already answered, together in ONE message. "
                       "Questions with only_if apply only when that answer is given; ask them alongside it. "
                       "Convert dates to YYYY-MM-DD from today's date and say which date you used. Then call "
                       "create_intake_request with the form questions' answers in `answers` under their keys."),
    }

"""Is this court case ours? (spec 018 A3.4, D2) Rules score; the AI only explains the middle band.

`score` is pure. A person's earlier decisions about the same entity are passed in as
`EntityHistory`; auto confirmations never feed it (a machine must not teach itself).
The two agents here (`explain`, `pick_category`) are advisory and `pick_category` never raises.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from app.ai.gateway import AICallContext, gateway_for
from app.ai.outcomes import failure_from_exception
from app.core.models import AdminSetting
from app.notices.case_status import DECIDED_WORDS
from app.notices.checks import normalize_entity_name
from app.notices.court import policy
from app.notices.court.models import CourtCaseCandidate as Cand
from app.notices.departments import department_options
from app.notices.models import NoticeCategory
from app.parties.models import LegalEntity

THRESHOLDS_KEY = "notices.identification"
_LEADING = (("m", "s"), ("messrs",), ("the",))
_RESPONDENT_WORDS = ("respondent", "defendant", "accused", "opposite")
_LOW_LABEL_NOTE = "Fewer than 20 cases have been labelled by a person, so treat these numbers as a rough guide."


@dataclass(frozen=True)
class Thresholds:
    auto_min: float
    review_min: float


@dataclass(frozen=True)
class EntityHistory:
    confirmed_types: dict[str, int]
    confirmed_total: int
    person_confirmed_parties: frozenset[str]
    person_rejected_parties: dict[str, date]


@dataclass(frozen=True)
class Scored:
    score: float
    identification: str
    matched_party: str | None
    our_role: str | None
    evidence: list[dict]
    uncertainties: list[str]
    missing: list[str]


def core(name: str | None) -> str:
    words = normalize_entity_name(name or "").split()
    for lead in _LEADING:
        if tuple(words[: len(lead)]) == lead:
            words = words[len(lead):]
            break
    return " ".join(words)


def _short(c: str) -> bool:
    return len(c.split()) <= 1 or len(c) < 6


def _contains_words(haystack: list[str], needle: list[str]) -> bool:
    return any(haystack[i : i + len(needle)] == needle for i in range(len(haystack) - len(needle) + 1))


# ---- thresholds -----------------------------------------------------------------------------------------

def _row(db, org_id: str) -> AdminSetting | None:
    return db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == THRESHOLDS_KEY))


def get_thresholds(db, org_id: str) -> Thresholds:
    row = _row(db, org_id)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    d = policy.DEFAULT_THRESHOLDS
    try:
        t = Thresholds(float(v.get("auto_min", d["auto_min"])), float(v.get("review_min", d["review_min"])))
    except (TypeError, ValueError):
        t = Thresholds(d["auto_min"], d["review_min"])
    return t if 0 <= t.review_min <= t.auto_min <= 1 else Thresholds(d["auto_min"], d["review_min"])


def save_thresholds(db, org_id: str, t: Thresholds) -> None:
    if not 0 <= t.review_min <= t.auto_min <= 1:
        raise ValueError("review_min must not exceed auto_min, and both must be between 0 and 1")
    value = {"auto_min": t.auto_min, "review_min": t.review_min}
    row = _row(db, org_id)
    if row is None:
        db.add(AdminSetting(org_id=org_id, key=THRESHOLDS_KEY, value=value, is_secret=False))
    else:
        row.value = value


def band(score: float, t: Thresholds) -> str:
    return "identified" if score >= t.auto_min else "needs_review" if score >= t.review_min else "unlikely"


# ---- history --------------------------------------------------------------------------------------------

def entity_history(db, org_id: str, legal_entity_id: str) -> EntityHistory:
    rows = db.scalars(select(Cand).where(
        Cand.org_id == org_id, Cand.purpose == "discovery", Cand.legal_entity_id == legal_entity_id,
        Cand.status.in_(("confirmed", "rejected")))).all()
    types: dict[str, int] = {}
    total = 0
    confirmed: set[str] = set()
    rejected: dict[str, date] = {}
    for r in rows:
        party = core(r.matched_party)
        if r.status == "confirmed":
            total += 1
            if r.case_type:
                types[r.case_type.lower()] = types.get(r.case_type.lower(), 0) + 1
            if r.decided_by == "person" and party:
                confirmed.add(party)
        elif r.decided_by == "person" and party:
            rejected[party] = (r.decided_at or r.updated_at).date()
    return EntityHistory(types, total, frozenset(confirmed), rejected)


# ---- scoring --------------------------------------------------------------------------------------------

def _best_party(legal: str, names: list[str], parties: list[dict]) -> tuple[str, float, dict | None, str]:
    """(signal, weight, party, confirmed name it matched) for the highest-weight party."""
    best = ("no_party_match", 0.10, None, "")
    legal_core = core(legal)
    cores = [c for c in dict.fromkeys(core(n) for n in names) if c]
    for p in parties:
        pc = core(p.get("name"))
        if not pc:
            continue
        pw = pc.split()
        if pc == legal_core:
            hit = ("legal_name", 0.90, p, legal_core)
        elif pc in cores:
            hit = ("exact_name", 0.85, p, pc)
        else:
            long_in = next((c for c in cores if not _short(c) and c != pc and _contains_words(pw, c.split())), None)
            first_in = next((c for c in cores if c.split()[0] in pw), None)
            if long_in:
                hit = ("name_with_extra_words", 0.65, p, long_in)
            elif first_in:
                hit = ("similar_name_only", 0.30, p, first_in)
            else:
                continue
        if hit[1] > best[1]:
            best = hit
    return best


def score(*, legal_name: str, aliases: list[str], matched_aliases: list[str], parties: list[dict],
          case_type: str | None, case_number: str | None, filing_date: date | None,
          next_hearing_date: date | None, decided: bool, history: EntityHistory,
          thresholds: Thresholds) -> Scored:
    signal, total, party, matched_name = _best_party(legal_name, [legal_name, *aliases], parties)
    pname = party["name"] if party else None
    role = (party.get("role") or "").strip().lower() or None if party else None
    who = (role or "party").capitalize()
    evidence: list[dict] = []
    unsure: list[str] = []

    def ev(sig: str, detail: str, weight: float) -> None:
        evidence.append({"signal": sig, "detail": detail, "weight": weight})

    if signal == "legal_name":
        ev(signal, f"{who} is named “{pname}”, our registered name.", 0.90)
    elif signal == "exact_name":
        ev(signal, f"{who} is named “{pname}”, one of the confirmed names.", 0.85)
    elif signal == "name_with_extra_words":
        ev(signal, f"{who} “{pname}” contains the confirmed name “{matched_name}”.", 0.65)
        extra = " ".join(w for w in core(pname).split() if w not in matched_name.split())
        unsure.append(f"The name adds “{extra}”, so it could be a different party with a similar name.")
    elif signal == "similar_name_only":
        unsure.append(f"“{pname}” is not one of the confirmed names.")
    else:
        unsure.append("No party carries a confirmed name; the court search matched other text.")

    if signal == "exact_name" and _short(matched_name):
        total -= 0.15
        unsure.append(f"Matched only on the short name “{matched_name}”, which other parties also use.")
    k = len({core(a) for a in matched_aliases if core(a)})
    if k >= 2:
        total += 0.05
        ev("several_names", f"Found by {k} of the confirmed names.", 0.05)
    pcore = core(pname)
    if pcore and pcore in history.person_confirmed_parties:
        total += 0.10
        ev("confirmed_before", f"A person confirmed another case naming “{pname}” as ours.", 0.10)
    if pcore and pcore in history.person_rejected_parties:
        total -= 0.35
        when = history.person_rejected_parties[pcore]
        unsure.append(f"A person said a case naming “{pname}” was not ours on {when.isoformat()}.")
    if case_type and history.confirmed_total >= 5:
        n = history.confirmed_types.get(case_type.lower(), 0)
        if n / history.confirmed_total >= 0.30:
            total += 0.05
            ev("usual_case_type",
               f"A {case_type} case, the kind this entity usually faces ({n} of its {history.confirmed_total} cases).",
               0.05)

    missing = []
    if filing_date is None:
        missing.append("The court record has no filing date.")
    if next_hearing_date is None and not decided:
        missing.append("No next hearing date is listed yet.")
    if not case_number:
        missing.append("No case number yet (the case may not be registered).")
    if party is not None and role is None:
        missing.append("The record does not say which side we are on.")

    final = round(min(1.0, max(0.0, total)), 2)
    return Scored(final, band(final, thresholds), pname, role, evidence, unsure, missing)


# ---- small helpers --------------------------------------------------------------------------------------

def case_title(parties: list[dict]) -> str:
    def side(rows: list[dict]) -> str:
        return (rows[0]["name"] + (" and others" if len(rows) > 1 else "")) if rows else ""

    named = [p for p in parties if p.get("name")]
    resp = [p for p in named if any(w in (p.get("role") or "").lower() for w in _RESPONDENT_WORDS)]
    pet = [p for p in named if p not in resp]
    a, b = side(pet), side(resp)
    return f"{a} v. {b}" if a and b else a or b or "Untitled case"


def is_decided(case_status: str | None, decision_date: date | None) -> bool:
    return decision_date is not None or (case_status or "").strip().upper() in DECIDED_WORDS


def validation(db, org_id: str, t: Thresholds) -> dict:
    rows = db.scalars(select(Cand).where(
        Cand.org_id == org_id, Cand.purpose == "discovery", Cand.decided_by == "person",
        Cand.status.in_(("confirmed", "rejected")), Cand.score.is_not(None))).all()
    bands = {b: {"band": b, "ours": 0, "not_ours": 0} for b in ("identified", "needs_review", "unlikely")}
    wrong_auto = missed = 0
    for r in rows:
        sc, ours = float(r.score), r.status == "confirmed"
        bands[band(sc, t)]["ours" if ours else "not_ours"] += 1
        wrong_auto += (not ours) and sc >= t.auto_min
        missed += ours and sc < t.review_min
    return {"labelled": len(rows), "bands": list(bands.values()), "wrong_auto": wrong_auto, "missed": missed,
            "note": _LOW_LABEL_NOTE if len(rows) < 20 else None}


# ---- the two agents -------------------------------------------------------------------------------------

def _names(parties: list[dict]) -> str:
    return "; ".join(f"{p.get('name')} ({p.get('role') or 'role unknown'})" for p in parties) or "none listed"


async def explain(db, cand: Cand, *, job_id: str) -> None:
    ent = db.get(LegalEntity, cand.legal_entity_id) if cand.legal_entity_id else None
    prompt = "\n".join([
        f"Monitored company: {ent.name if ent else 'unknown'}",
        f"Confirmed names: {', '.join([ent.name, *(ent.aliases or [])]) if ent else 'unknown'}",
        f"Parties: {_names(cand.parties or [])}",
        (f"Court: {cand.court_name or 'unknown'}; case type: {cand.case_type or 'unknown'}; "
         f"status: {cand.case_status or 'unknown'}; filed: {cand.filing_date or 'unknown'}"),
        "Rule evidence: " + ("; ".join(e["detail"] for e in cand.evidence or []) or "none"),
        "Uncertainties: " + ("; ".join(cand.uncertainties or []) or "none"),
        "Missing: " + ("; ".join(cand.missing or []) or "none"),
        f"Score: {cand.score} ({cand.identification})",
    ])
    result = await gateway_for().structured(
        db, "case_identification_agent",
        ctx=AICallContext(org_id=cand.org_id, user_id=None, resource=("court_case_candidate", cand.id),
                          job_id=job_id),
        user_prompt=prompt, log_input={"candidate_id": cand.id},
    )
    cand.ai_leaning = result.data.leaning
    cand.ai_explanation = result.data.explanation
    cand.ai_call_id = result.call_id


def _category_prompt(db, cand: Cand, acts: list[str] | None) -> tuple[str, dict[str, str]]:
    cats = db.scalars(select(NoticeCategory).where(
        NoticeCategory.org_id == cand.org_id, NoticeCategory.active.is_(True))
        .order_by(NoticeCategory.sort_order)).all()
    ours = core(cand.matched_party)
    other = [p for p in cand.parties or [] if core(p.get("name")) != ours]
    lines = ["Categories:", *(f"- {c.key}: {c.name}" + (f" — {c.description}" if c.description else "")
                              for c in cats),
             f"Case type: {cand.case_type or 'unknown'}",
             f"Court: {cand.court_name or 'unknown'} ({cand.court_level or 'level unknown'})",
             f"Our role: {cand.our_role or 'unknown'}", f"The other side: {_names(other)}",
             f"Status: {cand.case_status or 'unknown'}"]
    if acts:
        lines.append("Acts and sections: " + "; ".join(acts))
    lines.append("Departments: " + "; ".join(department_options()))
    return "\n".join(lines), {c.key: c.id for c in cats}


def _category_result(data, ids: dict[str, str], call_id: str | None
                     ) -> tuple[str | None, str | None, str | None, str | None]:
    dept = getattr(data, "department", None)
    return (ids.get(data.category_key or ""), (data.reason or None), call_id,
            dept if dept in department_options() else None)


async def pick_category(db, cand: Cand, *, job_id: str, acts: list[str] | None = None,
                        ) -> tuple[str | None, str | None, str | None, str | None]:
    """(category_id, reason, call_id, department). Never raises: a key outside the active list or any AI failure gives None.
    `acts` = the case's acts and sections when the record has them (the candidate row does not store them)."""
    try:
        prompt, ids = _category_prompt(db, cand, acts)
        result = await gateway_for().structured(
            db, "case_category_agent",
            ctx=AICallContext(org_id=cand.org_id, user_id=None, resource=("court_case_candidate", cand.id),
                              job_id=job_id),
            user_prompt=prompt, log_input={"candidate_id": cand.id},
        )
        return _category_result(result.data, ids, result.call_id)
    except Exception as exc:
        if not db.is_active:
            db.rollback()
        return None, failure_from_exception(exc)["reason"], None, None


def pick_category_sync(db, cand: Cand, *, user_id: str | None, acts: list[str] | None = None,
                       ) -> tuple[str | None, str | None, str | None, str | None]:
    try:
        prompt, ids = _category_prompt(db, cand, acts)
        result = gateway_for(None).structured_sync(
            db, "case_category_agent",
            ctx=AICallContext(org_id=cand.org_id, user_id=user_id, resource=("court_case_candidate", cand.id)),
            user_prompt=prompt, log_input={"candidate_id": cand.id},
        )
        return _category_result(result.data, ids, result.call_id)
    except Exception as exc:
        if not db.is_active:
            db.rollback()
        return None, failure_from_exception(exc)["reason"], None, None

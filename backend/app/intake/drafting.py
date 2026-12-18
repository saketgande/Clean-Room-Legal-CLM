"""Turn an intake request into a real draft contract.

This is the bridge from intake into the contract lifecycle. It picks a template
for the request's document type (one per playbook: NDA, MSA, Consultancy, SoW,
Vendor, SaaS, DPA — see app/drafting_templates), renders it
with the request's counterparty, pushes it through the normal contract-intake
pipeline (storage → text snapshot → AI analysis → lifecycle) by reusing
``create_contract_from_upload``, and links the resulting contract back to the
request. After this, the intake ticket has a real contract to open — with its
own lifecycle, risk score and playbook redlines.

Only request types that map to a draftable document get a template; litigation
and general questions keep the text-recommendation path (they are not contracts).
"""

from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from fastapi import HTTPException, status
from starlette.datastructures import Headers, UploadFile

from app.contract_files.service import ContractFilesService
from app.core.audit import write_audit_log, write_timeline_event
from app.core.config import settings
from app.core.database import utcnow
from app.drafting_templates.service import TEMPLATES as _DOC_TYPES
from app.drafting_templates.service import current_wording, default_body, field_uses, get_type
from app.intake import consultancy, dpa, paper, sow
from app.intake.agreement_forms import form_fields, shown
from app.intake.models import IntakeRequest
from app.intake.paper import FEE_CAP_HELD, SCOPE_HELD, SOW_PRICING_HELD, DraftContext
from app.organizations.models import Organization

# The templates themselves live in app/drafting_templates: a shipped default
# per key (defaults/<key>.txt), each written to pass the playbook that reviews
# its contract type, plus any version an org has saved on the Templates page.
# _DOC_TYPES is that table — contract_type is the string stored on the
# Contract, which picks the reviewing playbook.


# Which template each form (or kind of new agreement) drafts, read off the catalog so the binding the
# Templates page shows and the one drafting uses are the same table. Selling to a customer and
# "something else" have no template: Legal drafts them.
_FORM_DOC = {t["form_key"]: key for key, t in _DOC_TYPES.items() if t["agreement_kind"] is None}
_KIND_DOC = {t["agreement_kind"]: key for key, t in _DOC_TYPES.items() if t["agreement_kind"] is not None}


def resolve_doc_type(request: IntakeRequest) -> str | None:
    """Which draftable document (if any) this request maps to. Keyword-first so
    it works regardless of the classifier; falls back to the classified category.
    Returns None for request types that are not contracts (litigation, general).

    Without a form, the structured `agreement_type`/`agreement_category` fields
    are read alongside the type label and description — a generic type_label
    carries no keyword on its own, so a type captured only as a structured
    field was otherwise missed."""
    from app.intake.agents import classify

    # A form says it outright: the New agreement form's kind of agreement, or the
    # SoW / DPA form itself. Change and records forms never draft a new paper.
    fv = request.field_values or {}
    form = fv.get("request_form")
    if form in _FORM_DOC:
        return _FORM_DOC[form]
    if form == "new_agreement":
        return _KIND_DOC.get(str(fv.get("agreement_type") or ""))
    if form:
        return None
    from app.intake.agents import NON_DRAFTABLE_TYPES

    if (request.type_label or "").strip() in NON_DRAFTABLE_TYPES:
        return None  # a question that mentions a vendor or an MSA is still a question
    field_hint = f"{fv.get('agreement_type') or ''} {fv.get('agreement_category') or ''}"
    text = f"{request.type_label} {request.description or ''} {field_hint}".lower()
    category = (classify(request.type_label, request.description or "").get("category") or "").lower()

    # A privacy incident or breach names DPAs, vendors and GDPR, but it's a response
    # to run, not a document to draft ("breach notification" terms in a DPA are fine).
    if re.search(r"\bincident\b|\bbreach\b(?!\s+notif)", text):
        return None
    if re.search(r"\b(nda|non-disclosure|non disclosure|confidentiality agreement)\b", text) or category == "nda":
        return "nda"
    # A DPA is the document itself; "data protection", GDPR or the privacy category
    # describe a privacy matter, which isn't something to draft.
    if re.search(r"\b(dpa|data processing (agreement|addendum))\b", text):
        return "dpa"
    if re.search(r"\b(msa|master service|master services|services agreement|statement of work|sow)\b", text):
        return "msa"
    if re.search(r"\b(vendor|supplier|procurement)\b", text) or category == "vendor":
        return "vendor"
    return None


def _primary_counterparty(r: IntakeRequest) -> str:
    from app.intake.screening import gather_parties

    parties = gather_parties(r)
    primary = next((p for p in parties if p.get("role") == "counterparty"), None) or (
        parties[0] if parties else None
    )
    name = (primary or {}).get("name") if primary else None
    return (name or "").strip() or UNNAMED_COUNTERPARTY


# What the draft's own sentences call the other side when the request names no one ("the Counterparty shall...").
# It is wording for the text of a draft only. It must never become the contract's title, file name or recorded
# counterparty: it did, and the contract list filled up with "Mutual NDA — the Counterparty".
UNNAMED_COUNTERPARTY = "the Counterparty"

# The stage history's reason when a draft the system wrote moves to Review by itself. A drafted contract goes
# through the same intake path as an attached file, and its history used to say "Uploaded document" (round 3).
DRAFTED_MOVE_REASON = "Drafted from the template — moved to review automatically"


def _named(counterparty: str | None) -> str | None:
    """The counterparty's real name, or None when all we have is the stand-in wording."""
    name = (counterparty or "").strip()
    return None if not name or name == UNNAMED_COUNTERPARTY else name


def _with_counterparty(label: str, counterparty: str | None, *, sep: str = " — ") -> str:
    """`label — Name`, or just `label` when the other side is not named."""
    name = _named(counterparty)
    return f"{label}{sep}{name}" if name else label


def _long_date(value) -> str:
    """A date as a contract writes it ("1 November 2026"), from a date or its ISO text. Anything that is not a
    date is returned as written. The form's date arrives as "2026-11-01", and that read oddly in legal text."""
    day = _as_date(value)
    return f"{day.day} {day:%B %Y}" if day else str(value or "")


_NDA_TERM_CLAUSE = {"2 years": "continues for two (2) years", "3 years": "continues for three (3) years",
                    "5 years": "continues for five (5) years"}


def template_values(doc_type: str, *, company: str, counterparty: str, effective: str,
                    fields: dict | None = None, example: bool = False,
                    context: DraftContext | None = None) -> dict:
    """Every placeholder a template may use (drafting_templates.PLACEHOLDERS),
    filled from the request's answers. A blank answer falls back to the
    playbook's preferred position, so a bare request still drafts paper the
    playbook accepts: NDA term 3 years with 5 years' survival, payment in 45
    days.

    ``example`` fills the Statement of Work, Consultancy and DPA fields (nine, four and six) with the
    example reading instead of the request's answers. Only the Templates page check passes it (FR-24):
    a draft for a request never contains example content, whatever the request left unanswered.

    ``context`` is the register rows the request names (our entity's address and signatory, their
    jurisdiction and address, the parent contract); ``paper.paper_values`` turns them and the answers into
    the signature blocks, dispute clause, minimums and the other fields of spec 014."""
    f = fields or {}
    one_way = f.get("nda_kind") == "One-way"
    # The form asks "What is this agreement for?" in free text, and the template completes "The Parties wish to …"
    # with it, so a typed sentence ("Managed hosting for the data platform.") used to read "wish to Managed hosting
    # …." Typed text is therefore introduced rather than spliced into the sentence, on one line and without its
    # closing full stop (the template's own sentence ends with one).
    purpose = " ".join(str(f.get("purpose") or "").split()).rstrip(" .;:,")
    nda_term = str(f.get("nda_term") or "").strip()
    survival = str(f.get("survival_years") or "").strip()
    if one_way:
        disc, recv = (counterparty, company) if f.get("nda_direction") == "They share" else (company, counterparty)
        direction_recital = (
            f"This is a one-way disclosure in which {disc} is the Disclosing Party "
            f"and {recv} is the Receiving Party."
        )
    else:
        direction_recital = "Each Party may act as both Disclosing Party and Receiving Party."

    facts = request_facts(f)
    end = facts.get("expiration_date")
    value = facts.get("value_amount")
    term = f"continues until {_long_date(end)}" if end else "continues until terminated"
    if end and f.get("term") == "Renews automatically":
        # SaaS 6.1 and 6.2 must state one notice period (never under 60 days), so both read it from paper.
        notice = (f"{paper.number_words(paper.renewal_notice_days(f))} days" if doc_type == "saas"
                  else f.get("notice_days") or "60 days")
        term += (f", and then renews automatically for successive periods of {f.get('renewal_term') or '1 year'}"
                 f" unless either Party gives {notice}' written notice of non-renewal")
    return {
        "company": company, "counterparty": counterparty, "effective_date": _long_date(effective),
        "governing_law": paper.governing_law(doc_type, f),
        "agreement_term": term,
        "payment_days": str(f.get("payment_terms") or "45 days").split()[0],
        "value_sentence": (f" The total value of this Agreement shall not exceed {facts['currency']} {value:,.2f}. "
                            "That figure is a commercial limit on spending only; it does not limit or reduce "
                            "either Party's liability, which is governed solely by the limitation of liability clause."
                           if value else ""),
        "nda_kind_title": "ONE-WAY " if one_way else "MUTUAL ",
        "nda_kind_word": "One-Way" if one_way else "Mutual",
        "purpose_phrase": (f"exchange confidential information for the following purpose: {purpose}"
                           if purpose else "explore a potential business relationship"),
        "direction_recital": direction_recital,
        "term_clause": _NDA_TERM_CLAUSE.get(nda_term, "continues for three (3) years"),
        "survival_clause": f"continue for {survival} year(s)" if survival else "continue for five (5) years",
        # Every template is given these; str.format ignores the ones its wording does not use, so only
        # the SOW, Consultancy and DPA wording changes (FR-36, spec 008 FR-47).
        **sow.sow_values(f, example=example),
        **consultancy.consultancy_values(f, example=example),
        **dpa.dpa_values(f, example=example),
        **paper.paper_values(doc_type, f, company=company, counterparty=counterparty, context=context,
                             example=example),
    }


def render_document(doc_type: str, *, company: str, counterparty: str, effective: str,
                    fields: dict | None = None, body: str | None = None, example: bool = False,
                    context: DraftContext | None = None) -> str:
    """Fill a template. ``body`` is the org's saved wording (Templates page);
    without it, the shipped default for ``doc_type``."""
    text = body if body is not None else default_body(doc_type)
    return text.format(**template_values(doc_type, company=company, counterparty=counterparty,
                                         effective=effective, fields=fields, example=example,
                                         context=context))


# A draft step held for answers (not the SOW's rows) says so after its reason, and a person is told why it
# cannot be marked done by hand (spec 008 FR-44).
ANSWERS_STEP_SUFFIX = " This step carries on by itself once the answers are saved on the request."
ANSWERS_STEP_NOT_MANUAL = (
    "This step makes the draft from the request's answers, so it can't be marked done by hand. "
    "Its note says what the draft is waiting for."
)


class DraftHeld(HTTPException):
    """A draft that is not made yet: the request lacks answers the wording in effect is built from (the SOW's
    deliverable rows, FR-33; the Consultancy schedule's and the DPA annexes' answers, spec 008 FR-43). 409
    and not 422: the request is valid, but its state does not allow drafting until they are entered.
    ``DraftHeld()`` still means the SOW."""

    def __init__(self, detail: str = sow.DRAFT_HELD) -> None:
        super().__init__(status.HTTP_409_CONFLICT, detail)


class TemplateSkip(NamedTuple):
    """Why a request is given no draft from our template: a short ``reason`` for the step's result, the
    ``title`` of its history entry and the ``note`` the person (or the step) is shown."""

    reason: str
    title: str
    note: str


THEIR_PAPER_NOTE = ("This request is on the other side's paper, so it is not drafted from our template. "
                    "Attach their document to the request: it becomes the contract.")


def template_skip(request: IntakeRequest) -> TemplateSkip | None:
    """The reason this request gets no draft from our template, or None (spec 008 FR-53). A DPA request that
    says we are the Processor is one: our DPA template is written for the Controller, so drafting it would
    put the wrong party's paper in front of the other side. Recognised by "Our role" only (A-18), and never
    once a contract exists (that contract is what the draft call returns).

    The one place a "no draft from our template" rule goes: a person's draft call refuses with the note,
    and a workflow's draft step is skipped with it, before the bespoke-draft fallback. 006 Phase 2's "no
    active template" rule is added here."""
    if (request.field_values or {}).get("paper") == "Their paper" and not request.contract_id:
        # REQ-10408: an NDA on Helix's paper was drafted from OUR template because nothing linked their document.
        return TemplateSkip("their_paper", "No draft: their paper", THEIR_PAPER_NOTE)
    if (resolve_doc_type(request) != "dpa" or (request.field_values or {}).get("our_role") != dpa.PROCESSOR_ROLE
            or request.contract_id):
        return None
    return TemplateSkip("processor_role", dpa.PROCESSOR_TITLE, dpa.PROCESSOR_NOTE)


def _lacks(field, fv: dict) -> bool:
    """Whether a question has no answer the draft can use: nothing, blank, an empty list, no row, or a
    multi-tick question holding an older single choice that is not one of its options (such as "Several").
    The request page mirrors this (lib/form-checks.ts ``lacksAnswer``)."""
    value = fv.get(field.key)
    if field.kind == "rows":
        return not consultancy.rows_of(fv, field.key)
    if field.kind == "multiselect" and isinstance(value, str):
        return value not in [o["value"] for o in field.options or []]
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def draft_hold(db, *, org_id: str, request: IntakeRequest) -> str | None:
    """The reason a draft must wait, or None. A pure read: it never pins a template, so a held draft leaves
    nothing behind.

    * A Statement of Work request with no deliverable rows whose wording in effect uses a field built from
      them (007, unchanged).
    * A Consultancy or DPA request on our paper that lacks answers the wording in effect is built from. An
      organisation's own wording that uses none of the new fields is never held, so it keeps drafting as
      before. A Processor DPA request is skipped, not held (``template_skip``), and their paper is neither.
    * An emailed or chat DPA request has none of the form's answers: filing it on the form comes first."""
    doc = resolve_doc_type(request)
    fv = request.field_values or {}
    if doc == "sow":
        used = {f["name"] for f in field_uses(current_wording(db, org_id, get_type(db, org_id, "sow")).body)}
        if not sow.rows_of(fv) and used & set(sow.ROW_FIELDS):
            return sow.DRAFT_HELD
        # The wording prints only the pricing chosen, so it needs the model and the total (spec 014 FR-35).
        if used & {"pricing_terms", "sow_payment"} and (
                not str(fv.get("pricing") or "").strip() or sow.total_value(fv) is None):
            return SOW_PRICING_HELD
        if "services" in used and paper.placeholder_scope(fv.get("scope")):
            return SCOPE_HELD
        return None
    if doc not in ("consultancy", "dpa") or fv.get("paper") == "Their paper" or template_skip(request):
        return None
    used = {f["name"] for f in field_uses(current_wording(db, org_id, get_type(db, org_id, doc)).body)}
    if doc == "consultancy" and "services" in used and paper.placeholder_scope(fv.get("scope")):
        return SCOPE_HELD
    # The Fees cap (and the 20% advance cap that reads it) prints the contract value; without one it would
    # print a blank where the number belongs. The form requires the value, so only an older request lacks it.
    if doc == "consultancy" and "fee_amount" in used and sow.total_value(fv) is None:
        return FEE_CAP_HELD
    form = fv.get("request_form")
    if not form:  # email or chat: only a DPA gets here, and it has none of the form's answers
        return dpa.FREE_TEXT_HELD if used & set(dpa.FIELDS) else None
    # Own paper is "Our template", or no such answer (an older request): every new question is gated on
    # paper == "Our template", so without this a request with no paper answer would be asked for nothing.
    # Only the hold reads it this way; the form's show rules and the filing validator are untouched.
    rules_fv = fv if str(fv.get("paper") or "").strip() else {**fv, "paper": "Our template"}
    missing = [f.label for f in form_fields(form)
               if f.fills and f.required and shown(f, rules_fv) and _lacks(f, fv) and used & set(f.fills)]
    if not missing:
        return None
    return (consultancy if doc == "consultancy" else dpa).held_message(missing)


def held_step(message: str) -> tuple[str, dict]:
    """The note and result a draft step shows while its draft is held (``message`` is what ``draft_hold``
    gave). The SOW's stay exactly as frozen in 007; an emailed request needs the form, not answers."""
    if message == sow.DRAFT_HELD:
        return sow.HELD_STEP_NOTE, {"held": "deliverable_rows"}
    if message == dpa.FREE_TEXT_HELD:
        return message, {"held": "form"}
    return message + ANSWERS_STEP_SUFFIX, {"held": "answers"}


# What a draft was filled from, beside what 006 FR-46 records: the SOW's (FR-37) and the Consultancy and DPA
# counts (spec 008 FR-49). Another template's record has none of these keys.
_FILL_FACT_KEYS = ("deliverable_rows", "pricing", "fee_basis", "key_individuals",
                   "countries_outside_india", "subprocessors", "special_category_data")


def _fill_facts(record: dict) -> dict:
    """The keys of a record that say what the draft was filled from; none for a template that has them not."""
    return {k: record[k] for k in _FILL_FACT_KEYS if k in record}


# Form answers that are contract facts. The forms ask these outright, so they are
# the stated deal — the AI metadata extractor only fills what is still blank.
_START_KEYS = ("start_date", "services_start")
_END_KEYS = ("end_date", "services_end")


def _as_date(raw) -> date | None:
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def request_facts(fv: dict) -> dict:
    """The contract facts a request's form answers state, typed for the Contract row."""
    facts: dict = {}
    try:
        value = Decimal(str(fv.get("value") or "").replace(",", "").strip())
        if value > 0:
            facts["value_amount"] = value
            facts["currency"] = fv.get("currency") or settings.default_currency
    except InvalidOperation:
        pass
    for column, keys in (("effective_date", _START_KEYS), ("expiration_date", _END_KEYS)):
        found = next((d for d in (_as_date(fv.get(k)) for k in keys if fv.get(k)) if d), None)
        if found:
            facts[column] = found
    return facts


def apply_request_facts(contract, request: IntakeRequest) -> None:
    """Write the form's facts, parties and the auto-review flag onto a new
    contract. Runs inside create_contract_from_upload before the AI jobs are
    dispatched, so they read the facts instead of racing them. Precedence is
    person > form > AI: a value a person typed is never replaced here."""
    fv = request.field_values or {}
    contract.counterparty_id = request.counterparty_id
    contract.legal_entity_id = request.legal_entity_id
    meta = dict(contract.metadata_json or {})
    sources = dict(meta.get("field_sources") or {})
    for column, value in request_facts(fv).items():
        if sources.get(column) != "user":
            setattr(contract, column, value)
            sources[column] = "form"
    # The contract type names the kind of agreement precisely, so its playbook is
    # the one picked for the automatic review (pick_playbook_for_contract).
    from app.playbooks.library import CONTRACT_TYPE_OF_FORM, CONTRACT_TYPE_OF_KIND

    kind_type = (CONTRACT_TYPE_OF_KIND.get(fv.get("agreement_type")) if fv.get("request_form") == "new_agreement"
                 else CONTRACT_TYPE_OF_FORM.get(fv.get("request_form")))
    if kind_type and sources.get("contract_type") != "user":
        contract.contract_type = kind_type
        sources["contract_type"] = "form"
    meta["field_sources"] = sources
    if fv.get("term"):
        meta["renewal"] = {"term": fv["term"], "renews_for": fv.get("renewal_term"), "notice": fv.get("notice_days")}
    meta["intake_request_id"] = request.id
    # Once clause extraction finishes, the job runner runs risk + the matching
    # playbook so REVIEW is ready without a click.
    meta["auto_review_pending"] = True
    # A parent the requester picked (amendment, renewal, SoW, DPA…) makes lineage
    # a STATED fact the graph can assert, not a same-counterparty guess.
    parent_id = str(fv.get("parent_contract_id") or "").strip()
    if parent_id:
        meta["parent_contract_id"] = parent_id
        if fv.get("parent_contract_title"):
            meta["parent_contract_title"] = fv["parent_contract_title"]
    contract.metadata_json = meta
    # Their signer is a party on the contract, so signature allows their email.
    if fv.get("cp_signer_email") and getattr(contract, "counterparty_name", None):
        from sqlalchemy.orm import object_session

        from app.contracts.models import ContractParty

        session = object_session(contract)
        session.flush()  # the contract's id
        session.add(ContractParty(
            org_id=contract.org_id, contract_id=contract.id, name=contract.counterparty_name,
            party_type="counterparty", contact_email=str(fv["cp_signer_email"]).strip(),
            metadata_json={"signer_name": fv.get("cp_signer_name"), "source": "request_form"},
        ))


def template_notice_of(contract) -> str | None:
    """The not-passing notice recorded when this contract was drafted (None for a draft whose template
    passed, and for any contract that was not drafted from a template)."""
    return ((contract.metadata_json or {}).get("drafted_from_template") or {}).get("notice")


def _custom_shell(*, company: str, counterparty: str, fields: dict, label: str) -> str:
    """A starting canvas for a bespoke ('custom') draft — the captured intake
    details plus a clear attorney-fill body. NOT the standard template; the
    attorney writes the real terms in the CLM editor. Its whole point is to give
    the run a real, VISIBLE contract to work on from step one."""
    fv = fields or {}
    lines = [
        f"{label.upper()} — CUSTOM DRAFT",
        "",
        f"Between {company} and {counterparty or '[Counterparty]'}.",
        "",
        "— CAPTURED REQUIREMENTS (from the intake request) —",
    ]
    for k, v in fv.items():
        if str(k).startswith("_") or v in (None, "", []):
            continue
        lines.append(f"  • {k.replace('_', ' ')}: {v}")
    lines += [
        "",
        "— DRAFT —",
        "[This is a bespoke draft. Write the custom terms below to fit the",
        " requirements above. Do NOT use the standard template.]",
        "",
    ]
    return "\n".join(lines)


def _change_facts(fv: dict) -> tuple[dict, dict]:
    """What a finished change request writes onto its contract: (column values,
    metadata notes). Only answers the form asked for this change are used."""
    form, cols, notes = fv.get("request_form"), {}, {}
    money_key = {"amendment": "new_value", "renewal": "renew_value"}.get(form)
    if money_key and fv.get(money_key) not in (None, ""):
        try:
            cols["value_amount"] = Decimal(str(fv[money_key]).replace(",", ""))
            cols["currency"] = fv.get("currency") or settings.default_currency
        except InvalidOperation:
            pass
    end = {"amendment": "new_end_date", "renewal": "renew_end", "termination": "termination_date"}.get(form)
    if end and _as_date(fv.get(end)):
        cols["expiration_date"] = _as_date(fv[end])
    if form == "termination":
        notes["terminated"] = {"on": fv.get("termination_date"), "grounds": fv.get("grounds")}
    if form == "novation" and fv.get("incoming_party"):
        cols["counterparty_name"] = str(fv["incoming_party"])[:255]
        notes["novated"] = {"on": fv.get("effective_date"), "transferring": fv.get("transferring")}
    return cols, notes


class DraftingService:
    """Turns an intake request into a real, analysed draft contract, and writes a
    finished change request back onto its contract.

    Part of the DI migration (see backend/DI_MIGRATION.md). Constructed with
    a ``db`` session; ``files`` defaults to a ``ContractFilesService`` built
    from the same session (composition — drafting reuses the normal
    contract-intake pipeline). Templates, the doc-type resolver, request facts
    and the other pure rendering helpers stay module-level above.
    """

    def __init__(self, db, *, files: ContractFilesService | None = None):
        self.db = db
        self.files = files or ContractFilesService(db)

    def _party_details(self, request: IntakeRequest, org_name: str) -> tuple[str, str, list[str]]:
        """(our entity's name, the counterparty's name, extra lines for an AI draft).

        The register records picked on the request win: they carry the legal name,
        jurisdiction, address and signatory a contract needs. Requests filed before
        the register existed fall back to the typed names, then the organisation."""
        from app.parties import service as parties

        db = self.db
        fv = request.field_values or {}
        entity = parties.get(db, org_id=request.org_id, kind="legal_entity", record_id=request.legal_entity_id)
        cp = parties.get(db, org_id=request.org_id, kind="counterparty", record_id=request.counterparty_id)
        company = entity.name if entity else (str(fv.get("entity") or "").strip() or org_name)
        counterparty = cp.name if cp else (str(fv.get("counterparty") or "").strip() or _primary_counterparty(request))
        lines: list[str] = []
        if entity:
            bits = [f"incorporated in {entity.jurisdiction}" if entity.jurisdiction else "",
                    f"registered office: {entity.registered_address}" if entity.registered_address else "",
                    f"authorised signatory: {entity.authorised_signatory}" if entity.authorised_signatory else ""]
            lines.append(f"Our contracting entity: {entity.name}" + "".join(f"; {b}" for b in bits if b) + ".")
        if cp:
            bits = [f"incorporated in {cp.jurisdiction}" if cp.jurisdiction else "",
                    f"address: {cp.address}" if cp.address else "",
                    f"notices / signature email: {cp.contact_email}" if cp.contact_email else ""]
            lines.append(f"Counterparty: {cp.name}" + "".join(f"; {b}" for b in bits if b) + ".")
        return company, counterparty, lines

    def _draft_context(self, request: IntakeRequest) -> DraftContext:
        """The register rows the draft is filled from (spec 014): our entity's address and signatory, the
        other side's jurisdiction and address, and the parent contract a SOW or DPA sits under. The parent
        is used only when it belongs to the request's organisation (the guard ``apply_change_request`` uses)."""
        from app.contracts.models import Contract
        from app.parties import service as parties

        db, fv = self.db, request.field_values or {}
        entity = parties.get(db, org_id=request.org_id, kind="legal_entity", record_id=request.legal_entity_id)
        cp = parties.get(db, org_id=request.org_id, kind="counterparty", record_id=request.counterparty_id)
        parent_id = str(fv.get("parent_contract_id") or "").strip()
        parent = db.get(Contract, parent_id) if parent_id else None
        if parent is not None and parent.org_id != request.org_id:
            parent = None
        eff = getattr(parent, "effective_date", None)
        return DraftContext(
            entity_address=getattr(entity, "registered_address", None),
            entity_signatory=getattr(entity, "authorised_signatory", None),
            counterparty_jurisdiction=getattr(cp, "jurisdiction", None),
            counterparty_address=getattr(cp, "address", None),
            parent_title=parent.title if parent is not None else None,
            parent_effective=eff.isoformat() if eff else None,
        )

    def _template_at_this_moment(self, *, actor, key: str) -> tuple[str, dict]:
        """(the wording to render, the FR-46 record of the template it comes from), read now.

        Pins an unpinned shipped type at its first draft (D-11). That commits on its own, so the audit
        lock it takes is released before the text is rendered and read back, not held across it
        (CLAUDE.md, audit-lock freeze). The record is the template's status AT THIS MOMENT: a later
        edit, check or publish never rewrites it (FR-45). Drafting is never blocked by it (FR-47)."""
        from app.drafting_templates import checks
        from app.drafting_templates.service import (
            current_wording,
            ensure_pinned,
            get_type,
            reviewing_playbook,
        )

        db, org_id = self.db, actor.org_id
        ensure_pinned(db, org_id=org_id, ttype=get_type(db, org_id, key), actor_user_id=actor.id, commit=True)
        ttype = get_type(db, org_id, key)  # re-read: it carries the pin ensure_pinned may just have written
        wording = current_wording(db, org_id, ttype)
        status = checks.template_status(db, org_id=org_id, ttype=ttype)
        pinned = reviewing_playbook(db, org_id, ttype).playbook  # None for a foreign or missing pin: no name leaks
        return wording.body, {
            "key": ttype.key, "name": ttype.name, "version": wording.version,
            "source": "default" if wording.row is None or wording.row.body is None else "text",
            "status": status["state"], "reason": status["reason"], "notice": checks.status_notice(status),
            # Recorded even when the pin is currently unavailable (deleted, unpublished): its reviews
            # resume if it is published again, and no other playbook takes over. NULL only when the
            # template has no playbook at all, which leaves today's name match.
            "review_playbook_id": ttype.playbook_id,
            "review_playbook_name": pinned.name if pinned is not None else None,
        }

    def _record_drafted_from_template(self, *, actor, contract, record: dict, http_request_id: str | None) -> None:
        """The draft's own history (FR-46): which template, which version, and its status at that moment.
        The notice is in it for every draft, so one a workflow made with no person present (A-15) is
        still on record, where a person-started one also sees it on the page (FR-47)."""
        from app.drafting_templates.checks import LABELS

        wording = f"version {record['version']}" if record["version"] else "the shipped wording"
        write_timeline_event(
            self.db, org_id=actor.org_id, resource_type="contract", resource_id=contract.id,
            event_type="contract.drafted_from_template",
            title=f"Drafted from the {record['name']} template, {wording} — {LABELS[record['status']]}",
            actor_user_id=actor.id, request_id=http_request_id,
            details={
                "template_key": record["key"], "template_version": record["version"],
                "template_source": record["source"], "status": record["status"], "reason": record["reason"],
                "notice": record["notice"], "review_playbook_id": record["review_playbook_id"],
                "review_playbook_name": record["review_playbook_name"], **_fill_facts(record),
            },
        )

    async def _ai_draft_text(self, *, actor, request: IntakeRequest, company: str, counterparty: str, label: str,
                             fields: dict, party_lines: list[str] | tuple = ()) -> tuple[str | None, list[str]]:
        """Generate a REAL bespoke draft with the drafting skill (the same
        contract_docx_generation the assistant uses), grounded on the intake
        request's type, counterparty and captured requirements. Returns the rendered
        body text and the model's assumptions (kept out of the text: they are a note
        for the drafter, not terms), or (None, []) so the caller can fall back to the
        skeleton if the model is unavailable — intake must never hard-fail on a
        drafting miss."""
        import logging

        db = self.db
        reqs = [
            f"- {str(k).replace('_', ' ')}: {v}"
            for k, v in (fields or {}).items()
            if not str(k).startswith("_") and v not in (None, "", [])
        ]
        purpose = (request.description or "").strip()
        instructions = "\n".join(
            line
            for line in [
                f"Draft a {label} between {company} (our organization) and {counterparty or '[Counterparty]'}.",
                *party_lines,
                f"Matter type: {request.type_label}.",
                f"Purpose / context: {purpose}" if purpose else "",
                "Captured requirements from the intake request:" if reqs else "",
                *reqs,
                (
                    "Produce complete, professional contract sections with real operative "
                    "language a lawyer can review and refine. Where a term wasn't specified, "
                    "do not invent one: write [TO BE CONFIRMED: <what is needed>] in the "
                    "text and list it in assumptions."
                ),
            ]
            if line
        )
        try:
            from app.ai.controller import ai_controller
            from app.ai.tool_runtime import _drafting_assumptions, _render_structured_contract_docx

            drafted = await ai_controller.run_structured_skill(
                db,
                skill_name="contract_docx_generation",
                org_id=actor.org_id,
                created_by_user_id=actor.id,
                input_payload={"title": _with_counterparty(label, counterparty), "instructions": instructions},
                commit=False,
            )
            if drafted is None or not getattr(drafted, "sections", None):
                return None, []
            body_text, _content = _render_structured_contract_docx(
                title=getattr(drafted, "title", None) or _with_counterparty(label, counterparty),
                sections=[(s.heading, s.body) for s in drafted.sections],
            )
            return body_text, _drafting_assumptions(drafted)
        except Exception:
            logging.getLogger(__name__).warning(
                "intake AI drafting failed for request %s; falling back to skeleton", request.id, exc_info=True
            )
            return None, []

    async def draft_contract_for_request(
        self, *, actor, request: IntakeRequest, http_request_id: str | None = None, custom: bool = False
    ):
        """Render the right template for the request and create a real, analysed
        contract linked back to it. Idempotent: returns the existing contract if
        already drafted. Raises HTTPException(422) if the request has no template."""
        from app.contracts.models import Contract

        db = self.db
        if request.contract_id:
            existing = db.get(Contract, request.contract_id)
            if existing is not None:
                return existing

        doc_type = resolve_doc_type(request)
        if doc_type is None and not custom:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "This request type has no draft template — handle it manually.",
            )
        # Before the template is pinned, rendered, stored or recorded: a refused or held draft changes nothing
        # (FR-33, spec 008 FR-43 and FR-53). The skip comes first: a request that gets no draft from our
        # template is not asked for answers the draft would never use. A bespoke draft has neither.
        if not custom:
            skip = template_skip(request)
            if skip is not None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, skip.note)
            held = draft_hold(db, org_id=actor.org_id, request=request)
            if held:
                raise DraftHeld(held)
        # A custom draft doesn't need a template doc_type — it gets a generic shell.
        spec = _DOC_TYPES[doc_type] if doc_type else {"label": (request.type_label or "Agreement"), "contract_type": "other"}

        org = db.get(Organization, actor.org_id)
        fv = request.field_values or {}
        # Our side and theirs come from the register records picked on the request.
        company, counterparty, party_lines = self._party_details(
            request, org.name if org and org.name else "Company")
        effective = str(fv.get("start_date") or fv.get("services_start") or "").strip() or utcnow().date().isoformat()
        assumptions: list[str] = []
        record: dict | None = None  # the FR-46 record of the template; a custom draft has none
        if custom:
            # Real AI generation for bespoke drafts (was a placeholder skeleton).
            # Skeleton only survives as the safety net if the model is unavailable.
            text, assumptions = await self._ai_draft_text(
                actor=actor, request=request, company=company,
                counterparty=counterparty, label=spec["label"], fields=fv, party_lines=party_lines,
            )
            if not text:
                text = _custom_shell(company=company, counterparty=counterparty, fields=fv, label=spec["label"])
        else:
            # The org's own wording from the Templates page, else the shipped default.
            body, record = self._template_at_this_moment(actor=actor, key=doc_type)
            if doc_type == "sow":
                # FR-37: what the draft was filled from, beside what 006 FR-46 records.
                record["deliverable_rows"] = len(sow.rows_of(fv))
                record["pricing"] = fv.get("pricing")
            elif doc_type == "consultancy":
                record.update(consultancy.record_facts(fv))  # FR-49
            elif doc_type == "dpa":
                record.update(dpa.record_facts(fv))
            text = render_document(doc_type, company=company, counterparty=counterparty, effective=effective,
                                   fields=fv, body=body, context=self._draft_context(request))
        # One-way NDAs get a clearer label than the generic template label.
        label = spec["label"]
        if doc_type == "nda" and fv.get("nda_kind") == "One-way":
            label = "One-Way NDA"
        if custom:
            label = f"{label} (Custom draft)"
        title = _with_counterparty(label, counterparty)

        data = text.encode("utf-8")
        upload = UploadFile(
            file=io.BytesIO(data),
            size=len(data),
            filename=f"{_with_counterparty(spec['label'], counterparty, sep=' - ')}.txt",
            headers=Headers({"content-type": "text/plain"}),
        )

        def on_created(c) -> None:
            apply_request_facts(c, request)
            if record is not None:
                # Before the AI jobs are dispatched, in the contract's own transaction: the automatic review
                # and the risk band read the pin from the first moment, and the record cannot go missing.
                c.review_playbook_id = record["review_playbook_id"]
                c.metadata_json = {**(c.metadata_json or {}), "drafted_from_template": record}

        result = await self.files.create_contract_from_upload(
            upload=upload,
            user=actor,
            title=title,
            counterparty_name=_named(counterparty),
            contract_type=spec["contract_type"],
            request_id=http_request_id,
            on_created=on_created,
            advance_reason=DRAFTED_MOVE_REASON,
        )
        contract = result["contract"]

        # Link both directions and record it on the request's timeline.
        request.contract_id = contract.id
        request.updated_by_user_id = actor.id
        template_audit: dict = {}
        template_details: dict = {}
        if record is not None:
            template_audit = {
                "template_key": record["key"], "template_version": record["version"],
                "template_source": record["source"], "template_status": record["status"],
                "template_status_reason": record["reason"], "review_playbook_id": record["review_playbook_id"],
                **_fill_facts(record),
            }
            template_details = {"template_version": record["version"], "template_status": record["status"]}
            self._record_drafted_from_template(actor=actor, contract=contract, record=record,
                                               http_request_id=http_request_id)
        write_audit_log(
            db, action="intake.contract_drafted", resource_type="intake_request",
            resource_id=request.id, org_id=actor.org_id, actor_user_id=actor.id,
            request_id=http_request_id,
            after={"contract_id": contract.id, "doc_type": doc_type, **template_audit},
        )
        write_timeline_event(
            db, org_id=actor.org_id, resource_type="intake_request", resource_id=request.id,
            event_type="intake.contract_drafted", title=f"Drafted the {spec['label']}",
            actor_user_id=actor.id, request_id=http_request_id,
            details={"contract_id": contract.id, "title": contract.title, "contract_type": spec["contract_type"],
                     **template_details, **({"assumptions": assumptions} if assumptions else {})},
        )
        if assumptions:
            # The drafter works from the workflow's thread on the request page (the
            # only place a note is shown today); actor=None posts it as "system" so
            # the AI's guesses are never read as a person's words.
            from app.workflows.service import add_run_comment, get_run_for_request

            run = get_run_for_request(db, request_id=request.id, org_id=request.org_id)
            if run is not None:
                add_run_comment(
                    db, run=run, actor=None,
                    text="Aegis drafting assumptions (not in the contract; confirm or replace):\n"
                    + "\n".join(f"- {a}" for a in assumptions),
                )
        db.commit()
        db.refresh(request)
        return contract

    async def ingest_attachment_as_contract(
        self, *, actor, request: IntakeRequest, http_request_id: str | None = None
    ):
        """Create a contract FROM the request's most recent attachment (its extracted
        text) instead of a template — the 'review an existing contract' path.
        Idempotent; flags the contract for auto AI review."""
        from fastapi import HTTPException, status
        from sqlalchemy import select

        from app.contracts.models import Contract
        from app.intake.models import IntakeDocument

        db = self.db
        if request.contract_id:
            existing = db.get(Contract, request.contract_id)
            if existing is not None:
                return existing

        doc = db.scalars(
            select(IntakeDocument)
            .where(IntakeDocument.request_id == request.id, IntakeDocument.extracted_text.isnot(None))
            .order_by(IntakeDocument.created_at.desc())
        ).first()
        if doc is None or not (doc.extracted_text or "").strip():
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "No attached document with extractable text to use as the contract.",
            )

        from app.parties import service as parties

        cp = parties.get(db, org_id=request.org_id, kind="counterparty", record_id=request.counterparty_id)
        counterparty = cp.name if cp else _primary_counterparty(request)
        doc_type = resolve_doc_type(request)
        contract_type = _DOC_TYPES[doc_type]["contract_type"] if doc_type else None
        base = doc.filename.rsplit(".", 1)[0] if "." in doc.filename else doc.filename
        title = base.strip() or _with_counterparty("Contract", counterparty)

        data = (doc.extracted_text or "").encode("utf-8")
        upload = UploadFile(
            file=io.BytesIO(data), size=len(data),
            filename=f"{base or 'contract'}.txt", headers=Headers({"content-type": "text/plain"}),
        )
        result = await self.files.create_contract_from_upload(
            upload=upload, user=actor, title=title,
            counterparty_name=_named(counterparty), contract_type=contract_type, request_id=http_request_id,
            on_created=lambda c: apply_request_facts(c, request),
        )
        contract = result["contract"]
        request.contract_id = contract.id
        request.updated_by_user_id = actor.id
        write_audit_log(
            db, action="intake.contract_from_attachment", resource_type="intake_request",
            resource_id=request.id, org_id=actor.org_id, actor_user_id=actor.id,
            request_id=http_request_id, after={"contract_id": contract.id, "document_id": doc.id},
        )
        write_timeline_event(
            db, org_id=actor.org_id, resource_type="intake_request", resource_id=request.id,
            event_type="intake.contract_from_attachment", title="Created the contract from the attachment",
            actor_user_id=actor.id, request_id=http_request_id,
            details={"contract_id": contract.id, "title": title, "document": doc.filename},
        )
        db.commit()
        db.refresh(request)
        return contract

    def apply_change_request(self, *, request: IntakeRequest, actor_id: str | None) -> dict | None:
        """When an amendment, renewal, termination or novation workflow finishes,
        write what it changed onto the agreement it names, so the register shows the
        new value / end date / party instead of the request only recording it."""
        from app.contracts.models import Contract

        db = self.db
        fv = request.field_values or {}
        parent = db.get(Contract, fv.get("parent_contract_id")) if fv.get("parent_contract_id") else None
        if parent is None or parent.org_id != request.org_id:
            return None
        cols, notes = _change_facts(fv)
        if not cols and not notes:
            return None
        before = {k: str(getattr(parent, k)) if getattr(parent, k) is not None else None for k in cols}
        meta = dict(parent.metadata_json or {})
        sources = dict(meta.get("field_sources") or {})
        for k, v in cols.items():
            setattr(parent, k, v)
            sources[k] = "form"
        if "expiration_date" in cols:
            # A finished change is a decided end date: renewal counting takes it
            # as given, and code never replaces it with its own arithmetic.
            sources["expiration_date"] = "change_request"
        meta["field_sources"] = sources
        meta.update(notes)
        parent.metadata_json = meta
        if "expiration_date" in cols:
            from app.core.deadlines import recompute_contract_deadlines

            # Notice deadlines, the renewal window and obligations counted from
            # the old end date would otherwise keep alerting on it.
            recompute_contract_deadlines(db, parent)
        after = {k: str(v) for k, v in cols.items()}
        write_audit_log(db, action="contract.changed_by_request", resource_type="contract", resource_id=parent.id,
                        org_id=parent.org_id, actor_user_id=actor_id, before=before,
                        after={**after, "request": request.ref, **notes})
        write_timeline_event(db, org_id=parent.org_id, resource_type="contract", resource_id=parent.id,
                             event_type="contract.changed_by_request",
                             title=f"Updated by {request.ref} ({request.type_label})", actor_user_id=actor_id,
                             details={**after, **notes})
        return after


# --- DI-MIGRATION: temporary wrappers ---------------------------------------
# draft_contract_for_request, ingest_attachment_as_contract and
# apply_change_request are imported directly (deferred) by
# app.workflows.service and app.intake.routes. Tracked in backend/DI_MIGRATION.md.

def _party_details(db, request: IntakeRequest, org_name: str) -> tuple[str, str, list[str]]:
    return DraftingService(db)._party_details(request, org_name)


async def draft_contract_for_request(
    db, *, actor, request: IntakeRequest, http_request_id: str | None = None, custom: bool = False
):
    return await DraftingService(db).draft_contract_for_request(
        actor=actor, request=request, http_request_id=http_request_id, custom=custom
    )


async def ingest_attachment_as_contract(
    db, *, actor, request: IntakeRequest, http_request_id: str | None = None
):
    return await DraftingService(db).ingest_attachment_as_contract(
        actor=actor, request=request, http_request_id=http_request_id
    )


def apply_change_request(db, *, request: IntakeRequest, actor_id: str | None) -> dict | None:
    return DraftingService(db).apply_change_request(request=request, actor_id=actor_id)

if __name__ == "__main__":  # pragma: no cover - template self-check
    for dt in _DOC_TYPES:
        out = render_document(dt, company="Acme Legal", counterparty="Globex Corporation", effective="2026-07-12")
        assert "Globex Corporation" in out and "Acme Legal" in out, dt
        assert "{" not in out and "}" not in out, f"unfilled placeholder in {dt}"
        assert "GOVERN" in out.upper() or "GOVERNED" in out.upper() or dt == "dpa", dt

    class _R:
        def __init__(self, tl, desc, field_values=None):
            self.type_label, self.description = tl, desc
            self.field_values = field_values or {}

    assert resolve_doc_type(_R("NDA Request", "mutual nda with Globex")) == "nda"
    assert resolve_doc_type(_R("Vendor Due Diligence", "onboard a new supplier")) == "vendor"
    assert resolve_doc_type(_R("Privacy Question", "need a DPA for GDPR")) == "dpa"
    assert resolve_doc_type(_R("Contract Review", "draft an MSA / master services agreement")) == "msa"
    assert resolve_doc_type(
        _R("New agreement Request", "NA", {"agreement_type": "Master Services Agreement"})
    ) == "msa"
    assert resolve_doc_type(_R("Litigation hold", "preserve documents")) is None
    print("drafting templates + resolver self-check passed")

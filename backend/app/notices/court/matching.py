"""Matching a notice to a court case (spec 018, FR-048..FR-058).

Code decides, never the model, and never on a guess: a notice is auto-linked only when
exactly one case is found AND one of our entity's names or aliases is a party. Anything
less goes to Confirm match with the cases found as candidates (FR-058).

`run_match` handles one notice and returns its new `court_match_state`. A provider error
leaves the state alone so the next tick retries; the wait is bounded by
REFRESH_WAIT_MINUTES from `court_match_queued_at`. Callers commit (`process_pending_matches`
commits per notice so one bad notice cannot undo the others).
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.database import utcnow
from app.integrations.ecourts import (
    AuthFailed,
    CaseNotFound,
    CourtProviderError,
    ProviderCase,
    ProviderCaseSummary,
    SearchQuery,
)
from app.notices import history
from app.notices.case_files import attach_paper, case_file_for
from app.notices.checks import normalize_entity_name, settle_review
from app.notices.court import policy
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtCaseOrder
from app.notices.court.provider_calls import CourtCalls, CourtSyncOff, ProviderBlocked
from app.notices.models import Notice
from app.parties.models import LegalEntity

log = logging.getLogger(__name__)

PROVIDER = "ecourtsindia"
_PENDING = ("queued", "waiting_refresh")


# ---- small helpers ------------------------------------------------------------------


def _our_names(db, notice: Notice) -> list[str]:
    entity = db.get(LegalEntity, notice.legal_entity_id) if notice.legal_entity_id else None
    if entity is None or entity.org_id != notice.org_id:
        return []
    return [n for n in [entity.name, *(entity.aliases or [])] if isinstance(n, str) and n.strip()]


def _matched_party(ours: list[str], parties) -> str | None:
    keys = {normalize_entity_name(n) for n in ours}
    for p in parties:
        name = p.name if hasattr(p, "name") else (p or {}).get("name")
        if name and normalize_entity_name(name) in keys:
            return name
    return None


def _set(db, notice: Notice, state: str, *, method: str | None = None, reason: str | None = None,
         case: CourtCase | None = None) -> str:
    """Write a settled (or waiting) state, record it, and settle the review when it ended."""
    notice.court_match_state, notice.court_match_method = state, method
    notice.court_match_reason = reason
    if case is not None:
        notice.court_case_id, notice.court_linked_at, notice.court_linked_by_user_id = (
            case.id, utcnow(), None)
    if state in _PENDING:
        return state
    kind = {"linked": "case_linked", "unavailable": "case_unavailable"}.get(state, "case_needs_confirmation")
    history.record(
        db, notice, action=f"notice.court.{state}", kind=kind, actor_user_id=None,
        body=reason or ("Linked to the court case (" + (method or "") + ")"),
        after={"court_case_id": notice.court_case_id, "method": method},
    )
    settle_review(db, notice, actor_user_id=None)
    return state


def _confirm(db, notice: Notice, reason: str, hits: list[ProviderCaseSummary] | None = None,
             ours: list[str] | None = None) -> str:
    for h in hits or []:
        _add_candidate(db, notice, h, ours or [])
    return _set(db, notice, "needs_confirmation", reason=reason)


def _add_candidate(db, notice: Notice, hit: ProviderCaseSummary, ours: list[str]) -> None:
    exists = db.scalar(select(CourtCaseCandidate.id).where(
        CourtCaseCandidate.notice_id == notice.id, CourtCaseCandidate.provider_case_id == hit.cnr,
        CourtCaseCandidate.purpose == "match"))
    if exists:
        return
    mine = _matched_party(ours, hit.parties)
    db.add(CourtCaseCandidate(
        org_id=notice.org_id, purpose="match", notice_id=notice.id, legal_entity_id=notice.legal_entity_id,
        provider_case_id=hit.cnr, court_level=hit.court_level, court_name=hit.court_name,
        case_number=hit.case_number, case_type=hit.case_type, filing_year=hit.filing_year,
        filing_date=hit.filing_date, parties=[p.model_dump() for p in hit.parties],
        matched_name=mine, matched_party=mine, similar_name=mine is None, status="pending"))


def _order_kind(kind: str | None) -> str:
    return "judgment" if kind == "judgment" else "interim"


def _case_row(db, org_id: str, pc: ProviderCase) -> CourtCase:
    """The case's first copy (baseline): no change rows, no alerts, orders already there
    are marked baseline so they are never fetched or alerted (FR-066). An existing row
    (another notice linked it first) is reused as is."""
    case = db.scalar(select(CourtCase).where(
        CourtCase.org_id == org_id, CourtCase.provider == PROVIDER, CourtCase.provider_case_id == pc.cnr))
    if case is not None:
        return case
    now = utcnow()
    case = CourtCase(
        org_id=org_id, provider=PROVIDER, provider_case_id=pc.cnr, is_official_cnr=pc.is_official_cnr,
        court_level=pc.court_level, court_name=pc.court_name, court_code=pc.court_code,
        case_number=pc.case_number, case_type=pc.case_type, filing_year=pc.filing_year,
        filing_date=pc.filing_date, title=pc.title, status=pc.status, stage=pc.stage,
        disposal_type=pc.disposal_type, next_hearing_date=pc.next_hearing_date,
        last_hearing_date=pc.last_hearing_date, decision_date=pc.decision_date,
        judges=pc.judges, parties=[p.model_dump() for p in pc.parties], advocates=pc.advocates,
        court_number=pc.court_number, record=pc.model_dump(mode="json"),
        provider_updated_at=pc.provider_updated_at, last_checked_at=now, last_success_at=now,
        sync_state="ok", check_frequency="daily",
        disposed_on=pc.decision_date if pc.disposal_type else None,
    )
    db.add(case)
    db.flush()
    for o in pc.orders:
        db.add(CourtCaseOrder(
            org_id=org_id, court_case_id=case.id, provider_order_ref=o.ref, kind=_order_kind(o.kind),
            order_date=o.order_date, description=o.description, baseline=True, text_state="skipped",
            deadline_state="skipped"))
    db.flush()
    return case


def _link(db, notice: Notice, pc: ProviderCase, method: str) -> str:
    case = _case_row(db, notice.org_id, pc)
    for c in db.scalars(select(CourtCaseCandidate).where(
            CourtCaseCandidate.notice_id == notice.id, CourtCaseCandidate.status == "pending")):
        c.status = "linked" if c.provider_case_id == pc.cnr else "superseded"
    existing = case_file_for(db, notice.org_id, case.id)
    if existing is not None and existing.id != notice.id:  # one case file per case: fold the paper in
        notice.court_match_state, notice.court_match_method = "linked", method
        notice.court_case_id, notice.court_linked_at = case.id, utcnow()
        attach_paper(db, notice, existing, actor_user_id=None)
        return "linked"
    return _set(db, notice, "linked", method=method, case=case)


# ---- the three paths ----------------------------------------------------------------


def _by_cnr(db, calls: CourtCalls, notice: Notice, ours: list[str]) -> str:
    cnr = notice.printed_cnr.strip()
    waiting = notice.court_match_state == "waiting_refresh"
    if waiting:
        status = calls.bulk_refresh_status([cnr]).get(cnr)
        if status == "pending":
            return _timeout_or_wait(db, notice, "The court data provider is still fetching this case.")
        if status == "failed":
            return _confirm(db, notice, "The court data provider does not hold this case.")
    try:
        pc = calls.get_case(cnr)
    except CaseNotFound:
        if waiting:  # asked once already and it is still missing
            return _confirm(db, notice, "The court data provider does not hold this case.")
        try:
            calls.refresh(cnr)  # onboards the CNR (FR-051); fetched on a later tick
        except CaseNotFound:
            return _confirm(db, notice, "The court data provider does not hold this case.")
        return _set(db, notice, "waiting_refresh")
    if _matched_party(ours, pc.parties):
        return _link(db, notice, pc, "cnr_verified")
    # The case exists but none of our names is a party: show it to a person.
    return _confirm(db, notice, "None of our entity's names is a party in this case.", [pc], ours)


def _by_case_number(db, calls: CourtCalls, notice: Notice, ours: list[str]) -> str:
    if not notice.court_name:
        return _confirm(db, notice, "The notice does not say which court the case is in.")
    q = SearchQuery(case_numbers=[notice.case_number.strip()],
                    court_levels=[notice.court_level] if notice.court_level else [])
    want = normalize_entity_name(notice.court_name)
    hits = [h for h in calls.search(q) if normalize_entity_name(h.court_name or "") == want]
    if not hits:  # FR-054: a court the provider does not recognise is no match, not an error
        return _confirm(db, notice, "The court was not recognised, or no case with this number was found.")
    ours_hits = [h for h in hits if _matched_party(ours, h.parties)]
    if len(hits) == 1 and len(ours_hits) == 1:
        return _link(db, notice, calls.get_case(hits[0].cnr), "case_number_match")
    return _confirm(db, notice, "More than one case, or none naming our entity, has this case number.",
                    hits, ours)


def _by_names(db, calls: CourtCalls, notice: Notice, ours: list[str]) -> str:
    if not ours:
        return _confirm(db, notice, "The notice is not matched to one of our entities, so no name search was run.")
    q = SearchQuery(court_levels=[notice.court_level] if notice.court_level else [])
    if notice.case_year:
        q.filed_from, q.filed_to = date(notice.case_year - 1, 1, 1), date(notice.case_year + 1, 12, 31)
    union: dict[str, ProviderCaseSummary] = {}
    for name in ours:
        q.litigants = [name, *([notice.counterparty_name] if notice.counterparty_name else [])]
        for h in calls.search(q):
            if notice.case_year and h.filing_year and abs(h.filing_year - notice.case_year) > 1:
                continue
            union.setdefault(h.cnr, h)
    hits = list(union.values())
    # Exactly one result AND our name is really one of its parties; a near-miss never links.
    if len(hits) == 1 and _matched_party(ours, hits[0].parties):
        return _link(db, notice, calls.get_case(hits[0].cnr), "single_name_match")
    return _confirm(
        db, notice,
        "No case matched." if not hits else "More than one case could match, or the match is not exact.",
        hits, ours)


def _timeout_or_wait(db, notice: Notice, reason: str) -> str:
    queued = notice.court_match_queued_at
    if queued and utcnow() - queued >= timedelta(minutes=policy.REFRESH_WAIT_MINUTES):
        return _confirm(db, notice, f"{reason} Waited {policy.REFRESH_WAIT_MINUTES} minutes; please confirm the case.")
    return notice.court_match_state


# ---- entry points -------------------------------------------------------------------


def run_match(db, calls: CourtCalls, notice: Notice) -> str:
    """Match one queued / waiting notice; returns its new court_match_state."""
    if notice.court_match_state not in _PENDING:
        return notice.court_match_state
    if notice.court_level == "SC" and not settings.ecourts_supreme_court_matching:  # FR-050
        return _set(db, notice, "unavailable",
                    reason="Supreme Court cases cannot be looked up yet; a person can link one.")
    ours = _our_names(db, notice)
    notice.court_match_attempts = (notice.court_match_attempts or 0) + 1
    try:
        if notice.printed_cnr:
            return _by_cnr(db, calls, notice, ours)
        if notice.case_number:
            return _by_case_number(db, calls, notice, ours)
        return _by_names(db, calls, notice, ours)
    except CourtSyncOff:
        return _set(db, notice, "unavailable", reason="Court record lookup is switched off.")
    except (ProviderBlocked, AuthFailed):
        return _confirm(db, notice, "The court data provider is not reachable with the current key.")
    except CourtProviderError as exc:  # transient: keep the state for the next tick
        log.warning("court match deferred for notice %s: %s", notice.id, exc.code)
        return _timeout_or_wait(db, notice, "The court data provider could not be reached.")


def process_pending_matches(db, org_id: str, *, until: float) -> int:
    """Run matching for every queued / waiting notice of the org, oldest first, stopping when
    `time.monotonic()` passes `until`. Commits per notice. Returns how many settled."""
    ids = db.scalars(select(Notice.id).where(
        Notice.org_id == org_id, Notice.court_match_state.in_(_PENDING), Notice.deleted_at.is_(None),
    ).order_by(Notice.court_match_queued_at.asc().nulls_first())).all()
    settled = 0
    for nid in ids:
        if time.monotonic() >= until:
            break
        notice = db.get(Notice, nid)
        if notice is None or notice.court_match_state not in _PENDING:
            continue
        try:
            state = run_match(db, CourtCalls(db, org_id, purpose="match", notice_id=nid), notice)
            db.commit()
        except Exception:
            log.exception("court match failed for notice %s", nid)
            db.rollback()
            continue
        settled += state not in _PENDING
    return settled

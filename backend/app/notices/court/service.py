"""Court panel, Refresh now, search / link / unlink / leave-unlinked and typed-in facts
(spec 018, rows 38-46; FR-050..FR-065, FR-073, FR-076).

The panel never mixes sources silently: every field carries a label (FR-060) saying whether
it came from the court record, from a person, or is not verified. Provider calls go through
CourtCalls; each ledger row is committed on its own session, so a notice row must not be
held FOR UPDATE across a provider call (the ledger's FK check would wait on our own lock).
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.models import User
from app.contract_files.models import StorageObject
from app.core.audit import write_audit_log
from app.core.config import settings
from app.core.database import utcnow
from app.integrations.ecourts import (
    AuthFailed,
    CaseNotFound,
    CourtProviderError,
    OutOfCredits,
    ProviderCase,
    ProviderDown,
    RateLimited,
    SearchQuery,
)
from app.integrations.storage import storage_service
from app.notices import access, history
from app.notices.case_files import attach_paper, case_file_for
from app.notices.case_status import COURT_STALE_STATES
from app.notices.checks import settle_review
from app.notices.court import discovery, identification, identify, matching, orders, policy, spend
from app.notices.court import schemas as cs
from app.notices.court.models import (
    CourtCase,
    CourtCaseCandidate,
    CourtCaseChange,
    CourtCaseOrder,
    CourtProviderCall,
    CourtSyncRun,
)
from app.notices.court.provider_calls import (
    PROVIDER_STATE_KEY,
    CourtCalls,
    CourtSyncOff,
    ProviderBlocked,
    court_mode,
    is_blocked,
)
from app.notices.deadlines import active_deadlines, person_label, upsert_hearing_deadline
from app.notices.models import Notice, NoticeCourtFact
from app.notices.schemas import NamedRef
from app.parties.models import LegalEntity

log = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))
CLOSED_MSG = "This notice is already closed."
NOT_LINKED = "No court case is linked to this notice."
SWITCHED_OFF = "Court data is switched off."
DECIDED_MSG = "This case has already been decided."
DEFAULT_PORTAL = "https://ecourts.gov.in/ecourts_home/"
_ROLES = {"petitioner", "respondent", "complainant", "accused", "applicant", "appellant"}


# ------------------------------------------------------------------ small helpers


def _names(db: Session, ids: set[str | None]) -> dict[str, NamedRef]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: NamedRef(id=u.id, name=u.full_name)
            for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _case(db: Session, notice: Notice) -> CourtCase | None:
    if not notice.court_case_id:
        return None
    return db.scalar(select(CourtCase).where(
        CourtCase.id == notice.court_case_id, CourtCase.org_id == notice.org_id))


def _need_case(db: Session, notice: Notice) -> CourtCase:
    case = _case(db, notice)
    if case is None:
        raise HTTPException(409, NOT_LINKED)
    return case


def _open_only(notice: Notice) -> None:
    if notice.status == "closed":
        raise HTTPException(409, CLOSED_MSG)


def _party(p) -> dict:
    p = p if isinstance(p, dict) else {"name": str(p)}
    return {"name": p.get("name") or "", "role": p.get("role") if p.get("role") in _ROLES else "other"}


def _active_facts(db: Session, notice: Notice) -> list[NoticeCourtFact]:
    return list(db.scalars(select(NoticeCourtFact).where(
        NoticeCourtFact.notice_id == notice.id, NoticeCourtFact.org_id == notice.org_id,
        NoticeCourtFact.replaced_at.is_(None)).order_by(NoticeCourtFact.entered_at.desc())))


def _manual_runs(db: Session, user: User, since: datetime) -> list[datetime]:
    return list(db.scalars(select(CourtSyncRun.queued_at).where(
        CourtSyncRun.org_id == user.org_id, CourtSyncRun.requested_by_user_id == user.id,
        CourtSyncRun.trigger == "manual", CourtSyncRun.queued_at >= since
    ).order_by(CourtSyncRun.queued_at)))


def _refresh_state(db: Session, user: User, case: CourtCase | None) -> cs.CourtRefreshState:
    used = _manual_runs(db, user, utcnow() - timedelta(minutes=60))
    left = max(policy.REFRESH_NOW_PER_HOUR - len(used), 0)
    nxt = used[0] + timedelta(minutes=60) if left == 0 and used else None
    return cs.CourtRefreshState(allowed=case is not None and left > 0, remaining_this_hour=left,
                                next_allowed_at=nxt)


# ------------------------------------------------------------------ panel


def _value(field: str, case: CourtCase | None, facts: dict[str, NoticeCourtFact], who: dict) -> dict:
    """One labelled value (FR-060)."""
    fact = facts.get(field)
    ok_at = case.last_success_at if case else None
    raw = getattr(case, field, None) if case else None
    if field == "parties":
        raw = [_party(p) for p in raw or []]
    has = ok_at is not None and raw not in (None, "", [])
    # FR-060: a person's value shows while the court has none, or while it is newer than the last good check.
    if fact is not None and (not has or fact.entered_at > ok_at):
        by = who.get(fact.entered_by_user_id)
        return {"value": fact.value, "label": "entered_by",
                "label_text": f"Entered by {by.name if by else 'a person'}", "available": True,
                "provider_updated_at": None, "checked_at": None, "entered_by": by,
                "entered_at": fact.entered_at}
    base = {"provider_updated_at": None, "checked_at": None, "entered_by": None, "entered_at": None}
    if case is None or ok_at is None:
        return {**base, "value": None, "label": "not_verified", "label_text": "Not verified",
                "available": False}
    return {**base, "value": raw if has else None, "label": "court_record",
            "label_text": "Court record (via eCourtsIndia)" if has else "Not available from source",
            "available": has, "provider_updated_at": case.provider_updated_at, "checked_at": ok_at}


def build_panel(db: Session, user: User, notice: Notice) -> cs.CourtPanel:
    case = _case(db, notice)
    facts = _active_facts(db, notice)
    latest = {f.field: f for f in facts if f.field != "order"}
    cand_rows = list(db.scalars(select(CourtCaseCandidate).where(
        CourtCaseCandidate.notice_id == notice.id, CourtCaseCandidate.status == "pending"
    ).order_by(CourtCaseCandidate.created_at)))
    runs = changes = orders = []
    if case is not None:
        runs = list(db.scalars(select(CourtSyncRun).where(CourtSyncRun.court_case_id == case.id)
                               .order_by(CourtSyncRun.queued_at.desc()).limit(1)))
        changes = list(db.scalars(select(CourtCaseChange).where(CourtCaseChange.court_case_id == case.id)
                                  .order_by(CourtCaseChange.created_at.desc()).limit(10)))
        orders = list(db.scalars(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == case.id)
                                 .order_by(CourtCaseOrder.order_date.desc().nulls_last()).limit(50)))
    who = _names(db, {notice.court_linked_by_user_id, *(f.entered_by_user_id for f in facts),
                      *(c.changed_by_user_id for c in changes), *(r.requested_by_user_id for r in runs)})
    fields = ["status", "stage", "next_hearing_date", "last_hearing_date", "decision_date",
              "disposal_type", "judges", "court_number", "parties", "advocates"]
    values = {f: _value(f, case, latest, who) for f in fields}
    sd = (case.record or {}).get("service_details") if case else None
    values["service_details"] = (
        {"value": sd, "label": "court_record", "label_text": "Court record (via eCourtsIndia)",
         "available": True,
         "provider_updated_at": case.provider_updated_at, "checked_at": case.last_success_at,
         "entered_by": None, "entered_at": None} if sd else None)
    hearings = [{"date": h["hearing_date"], "purpose": h.get("purpose"), "judge": h.get("judge")}
                for h in ((case.record or {}).get("hearings") or []) if h.get("hearing_date")] if case else []
    mode = court_mode()
    level = (case.court_level if case else None) or notice.court_level
    return cs.CourtPanel(
        notice_id=notice.id, gate=cs.CourtGate(enabled=mode != "off", mode=mode),
        match=cs.CourtMatch(state=notice.court_match_state, method=notice.court_match_method,
                            linked_by=who.get(notice.court_linked_by_user_id),
                            linked_at=notice.court_linked_at, reason=notice.court_match_reason),
        case=cs.CourtCase.model_validate(case) if case else None,
        values=cs.CourtPanelValues(**values), hearings=hearings,
        orders=[cs.CourtOrder.model_validate(o) for o in orders],
        recent_changes=[_change(c, who) for c in changes],
        manual_facts=[_fact(f, who) for f in facts],
        last_run=_run(runs[0], who) if runs else None,
        official_portal_url=policy.OFFICIAL_PORTALS.get(level or "", DEFAULT_PORTAL),
        refresh=_refresh_state(db, user, case),
        candidates=[_candidate(db, c) for c in cand_rows],
        our_party=matching._matched_party(matching._our_names(db, notice), case.parties or [])
        if case else None)


def _change(c: CourtCaseChange, who: dict) -> cs.CourtChange:
    return cs.CourtChange(
        id=c.id, field=c.field, old_value=c.old_value, new_value=c.new_value, source=c.source,
        changed_by=who.get(c.changed_by_user_id), provider_updated_at=c.provider_updated_at,
        fetched_at=c.fetched_at, alerted=c.alerted_at is not None, sync_run_id=c.sync_run_id,
        created_at=c.created_at)


def _fact(f: NoticeCourtFact, who: dict) -> cs.NoticeCourtFact:
    return cs.NoticeCourtFact(
        id=f.id, field=f.field, value=f.value,
        entered_by=who.get(f.entered_by_user_id) or NamedRef(id=f.entered_by_user_id, name="A person"),
        entered_at=f.entered_at, replaced_at=f.replaced_at)


def _run(r: CourtSyncRun, who: dict) -> cs.CourtRun:
    return cs.CourtRun(
        id=r.id, trigger=r.trigger, status=r.status, result=r.result, error_code=r.error_code,
        error_message=r.error_message, requested_by=who.get(r.requested_by_user_id),
        queued_at=r.queued_at, started_at=r.started_at, finished_at=r.finished_at,
        cost_inr=float(r.cost_inr or 0), fields_changed=list(r.fields_changed or []))


def _candidate(db: Session, c: CourtCaseCandidate) -> cs.CourtCandidate:
    from app.parties.models import LegalEntity

    ent = db.get(LegalEntity, c.legal_entity_id) if c.legal_entity_id else None
    by = _names(db, {c.decided_by_user_id}).get(c.decided_by_user_id)
    return cs.CourtCandidate(
        id=c.id, purpose=c.purpose, notice_id=c.notice_id,
        legal_entity=NamedRef(id=ent.id, name=ent.name) if ent else None,
        provider_case_id=c.provider_case_id, court_level=c.court_level, court_name=c.court_name,
        case_number=c.case_number, case_type=c.case_type, filing_year=c.filing_year,
        filing_date=c.filing_date, parties=[_party(p) for p in c.parties or []],
        matched_name=c.matched_name, matched_party=c.matched_party, similar_name=c.similar_name,
        status=c.status, decided_by=by, decided_at=c.decided_at,
        created_notice_id=c.created_notice_id, created_at=c.created_at)


# ------------------------------------------------------------------ reads


def panel(db: Session, user: User, notice_id: str) -> cs.CourtPanel:
    return build_panel(db, user, access.get_visible_notice(db, user, notice_id))


def history_page(db: Session, user: User, notice_id: str, page: int, page_size: int) -> cs.CourtHistory:
    notice = access.get_visible_notice(db, user, notice_id)
    case = _need_case(db, notice)
    off = (page - 1) * page_size
    runs = list(db.scalars(select(CourtSyncRun).where(CourtSyncRun.court_case_id == case.id)
                           .order_by(CourtSyncRun.queued_at.desc()).offset(off).limit(page_size)))
    changes = list(db.scalars(select(CourtCaseChange).where(CourtCaseChange.court_case_id == case.id)
                              .order_by(CourtCaseChange.created_at.desc()).offset(off).limit(page_size)))
    who = _names(db, {*(r.requested_by_user_id for r in runs), *(c.changed_by_user_id for c in changes)})
    count = lambda m: db.scalar(select(func.count()).select_from(m).where(m.court_case_id == case.id))
    return cs.CourtHistory(runs=[_run(r, who) for r in runs], changes=[_change(c, who) for c in changes],
                           total_runs=count(CourtSyncRun), total_changes=count(CourtCaseChange),
                           page=page, page_size=page_size)


def get_run(db: Session, user: User, notice_id: str, run_id: str) -> cs.CourtRun:
    notice = access.get_visible_notice(db, user, notice_id)
    run = db.scalar(select(CourtSyncRun).where(
        CourtSyncRun.id == run_id, CourtSyncRun.org_id == notice.org_id,
        CourtSyncRun.court_case_id == notice.court_case_id)) if notice.court_case_id else None
    if run is None:
        raise HTTPException(404, "Court check not found")
    return _run(run, _names(db, {run.requested_by_user_id}))


# ------------------------------------------------------------------ Refresh now


def refresh(db: Session, user: User, notice_id: str) -> cs.CourtRefreshResponse:
    notice = access.get_visible_notice(db, user, notice_id)
    case = _need_case(db, notice)
    if db.get_bind().dialect.name == "postgresql":  # serialise one person's presses (FR-064)
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"court-refresh:{user.id}"))))
    state = _refresh_state(db, user, case)

    def done(outcome: str, message: str, run: CourtSyncRun | None = None) -> cs.CourtRefreshResponse:
        history.record(db, notice, action="notice.court.refresh_requested", kind="court_refresh_requested",
                       actor_user_id=user.id, body=message, data={"outcome": outcome})
        db.commit()
        if outcome == "queued":
            from app.notices.reading import _dispatch_court_tick

            _dispatch_court_tick()
        st = _refresh_state(db, user, case)
        return cs.CourtRefreshResponse(
            outcome=outcome, message=message, run=_run(run, {user.id: NamedRef(id=user.id, name=user.full_name)})
            if run else None, remaining_this_hour=st.remaining_this_hour, next_allowed_at=st.next_allowed_at)

    if court_mode() == "off":
        return done("gate_closed", "Court data is switched off, so nothing was checked.")
    active = db.scalar(select(CourtSyncRun.id).where(
        CourtSyncRun.court_case_id == case.id, CourtSyncRun.status.in_(("queued", "refreshing", "reading"))))
    if active:
        return done("already_running", "A check of this case is already running.")
    if state.remaining_this_hour == 0:
        wait = max(int((state.next_allowed_at - utcnow()).total_seconds()), 1)
        raise HTTPException(
            429, f"You have used Refresh now {policy.REFRESH_NOW_PER_HOUR} times in the last hour. "
                 f"You can refresh again at {state.next_allowed_at.astimezone(IST):%H:%M}.",
            headers={"Retry-After": str(wait)})
    run = CourtSyncRun(org_id=notice.org_id, court_case_id=case.id, trigger="manual", status="queued",
                       requested_by_user_id=user.id, queued_at=utcnow(), fields_changed=[], cost_inr=0)
    try:
        with db.begin_nested():  # another request may have started a run for the case a moment ago
            db.add(run)
    except IntegrityError:
        return done("already_running", "A check of this case is already running.")
    return done("queued", "Checking the court record now.", run)


# ------------------------------------------------------------------ order PDF


def _order_of(db: Session, notice: Notice, order_id: str) -> tuple[CourtCase, CourtCaseOrder]:
    case = _need_case(db, notice)
    order = db.scalar(select(CourtCaseOrder).where(
        CourtCaseOrder.id == order_id, CourtCaseOrder.court_case_id == case.id,
        CourtCaseOrder.org_id == notice.org_id))
    if order is None:
        raise HTTPException(404, "Order not found")
    return case, order


def fetch_order_document(db: Session, user: User, notice_id: str, order_id: str) -> cs.CourtOrder:
    """Fetch (once, paid) the order's PDF and text on a person's request. Opening an order the
    nightly sync skipped (baseline) is that person's choice to pay, so its text is read too."""
    notice = access.get_visible_notice(db, user, notice_id)
    case, order = _order_of(db, notice, order_id)
    if order.storage_object_id:
        return cs.CourtOrder.model_validate(order)
    if court_mode() == "off":
        raise HTTPException(409, SWITCHED_OFF)
    oid, cnr, ref = order.id, case.provider_case_id, order.provider_order_ref
    db.commit()  # the ledger row (own session) must point at committed rows
    try:
        pdf, raw_text = CourtCalls(db, notice.org_id, purpose="order_document", court_case_id=case.id,
                                   notice_id=notice.id).order_document(cnr, ref)
    except CourtSyncOff:
        raise HTTPException(409, SWITCHED_OFF) from None
    except ProviderBlocked:
        raise HTTPException(409, "Court data is paused because the provider refused our key. "
                                 "An admin can check it under Admin, Court data.") from None
    except OutOfCredits:
        raise HTTPException(409, "The court data account is out of credit, so the order could not be fetched.") from None
    except RateLimited as exc:
        raise HTTPException(429, "The court data provider is busy. Try again in a moment.",
                            headers={"Retry-After": str(exc.retry_after or 30)}) from None
    except CourtProviderError as exc:
        raise _provider_failure(exc) from None
    text = orders.clean_text(raw_text)
    if not pdf and not text:
        raise HTTPException(404, "The court has no file for this order.")
    order, key = db.get(CourtCaseOrder, oid), None
    try:
        key = orders.attach_pdf(db, order, pdf, user.id)
        read_it = bool(text) and not order.text
        if read_it:
            order.text, order.text_state, order.text_fetched_at = text, "fetched", utcnow()
            order.deadline_state = "pending"
        elif order.text_state == "pending":
            order.text_state, order.deadline_state = "unavailable", "no_text"
        write_audit_log(db, action="court_case.order_document_fetched", resource_type="court_case",
                        resource_id=case.id, org_id=notice.org_id, actor_user_id=user.id,
                        metadata={"order_id": order.id, "notice_id": notice.id, "file": bool(pdf),
                                  "text": bool(text)})
        db.commit()
    except Exception:
        db.rollback()
        orders.drop_bytes(key)
        raise
    if read_it:
        try:
            orders.queue_order_reading(db, order)
        except Exception:
            db.rollback()
            log.warning("could not dispatch order reading for %s", oid, exc_info=True)
    return cs.CourtOrder.model_validate(db.get(CourtCaseOrder, oid))


def order_document_content(db: Session, user: User, notice_id: str, order_id: str) -> bytes:
    notice = access.get_visible_notice(db, user, notice_id)
    _case_row, order = _order_of(db, notice, order_id)
    obj = db.get(StorageObject, order.storage_object_id) if order.storage_object_id else None
    if obj is None:
        raise HTTPException(404, "This order's file has not been fetched yet.")
    return storage_service.read_bytes(obj.storage_key)


# ------------------------------------------------------------------ search / link


def _provider_failure(exc: Exception) -> HTTPException:
    if isinstance(exc, CourtSyncOff):
        return HTTPException(409, SWITCHED_OFF)
    if isinstance(exc, ProviderBlocked):
        return HTTPException(502, "The court data provider is not reachable with the current key.")
    return HTTPException(502, "The court data provider could not answer just now. Try again later.")


def search(db: Session, user: User, notice_id: str, req: cs.CourtSearchRequest) -> list[cs.CourtCandidate]:
    notice = access.get_visible_notice(db, user, notice_id)
    access.require_act(db, user, notice)
    if not (req.cnr or req.case_number or req.party_name):
        raise HTTPException(422, "Give a CNR, a case number or a party name to search for.")
    if court_mode() == "off":
        raise HTTPException(409, SWITCHED_OFF)
    calls = CourtCalls(db, notice.org_id, purpose="link", notice_id=notice.id)
    try:
        if req.cnr:
            try:
                hits = [calls.get_case(req.cnr)]
            except CaseNotFound:
                hits = []
            if hits and hits[0].court_level == "TRIBUNAL":
                raise HTTPException(422, "Tribunal case IDs must be picked from search results.")
        else:
            q = SearchQuery(litigants=[req.party_name] if req.party_name else [],
                            case_numbers=[req.case_number.strip()] if req.case_number else [],
                            court_levels=[req.court_level] if req.court_level else [])
            if req.filing_year:
                q.filed_from, q.filed_to = date(req.filing_year, 1, 1), date(req.filing_year, 12, 31)
            hits = calls.search(q)
    except (CourtProviderError, CourtSyncOff, ProviderBlocked) as exc:
        raise _provider_failure(exc) from exc
    ours = matching._our_names(db, notice)
    for h in hits:
        matching._add_candidate(db, notice, h, ours)
    db.flush()
    rows = list(db.scalars(select(CourtCaseCandidate).where(
        CourtCaseCandidate.notice_id == notice.id, CourtCaseCandidate.purpose == "match",
        CourtCaseCandidate.provider_case_id.in_([h.cnr for h in hits] or [""]))))
    for c in rows:
        if c.status in ("superseded", "rejected"):  # asked for again: offer it again
            c.status, c.decided_by_user_id, c.decided_at = "pending", None, None
    history.record(db, notice, action="notice.court.searched", kind="case_searched", actor_user_id=user.id,
                   body=f"Searched court records: {len(rows)} possible case(s)")
    db.commit()
    return [_candidate(db, c) for c in rows]


def link(db: Session, user: User, notice_id: str, candidate_id: str) -> cs.CourtPanel:
    notice = access.get_visible_notice(db, user, notice_id)
    access.require_act(db, user, notice)
    _open_only(notice)
    cand = db.scalar(select(CourtCaseCandidate).where(
        CourtCaseCandidate.id == candidate_id, CourtCaseCandidate.notice_id == notice.id,
        CourtCaseCandidate.org_id == notice.org_id))
    if cand is None:
        raise HTTPException(404, "Candidate not found")
    cnr = cand.provider_case_id
    try:
        pc: ProviderCase = CourtCalls(db, notice.org_id, purpose="link", notice_id=notice.id).get_case(cnr)
    except (CourtProviderError, CourtSyncOff, ProviderBlocked) as exc:
        raise _provider_failure(exc) from exc
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    case = matching._case_row(db, notice.org_id, pc)
    existing = case_file_for(db, notice.org_id, case.id)  # before the notice row changes (autoflush)
    for c in db.scalars(select(CourtCaseCandidate).where(
            CourtCaseCandidate.notice_id == notice.id, CourtCaseCandidate.status == "pending")):
        c.status = "linked" if c.provider_case_id == cnr else "superseded"
    cand.status, cand.decided_by_user_id, cand.decided_at = "linked", user.id, utcnow()
    notice.court_case_id, notice.court_linked_at, notice.court_linked_by_user_id = case.id, utcnow(), user.id
    notice.court_match_state, notice.court_match_method = "linked", "confirmed_by_person"
    notice.court_match_reason = None
    if case.check_frequency == "stopped":  # someone needs it again
        case.check_frequency, case.stopped_reason = "daily", None
    if existing is not None and existing.id != notice.id:  # one case file per case: fold the paper in
        attach_paper(db, notice, existing, actor_user_id=user.id)  # soft-deletes the paper in the same flush
        db.commit()
        return build_panel(db, user, existing)
    history.record(db, notice, action="notice.court.linked", kind="case_linked", actor_user_id=user.id,
                   body=f"Linked to court case {cnr} (confirmed by a person)",
                   after={"court_case_id": case.id, "method": "confirmed_by_person"})
    settle_review(db, notice, actor_user_id=user.id)
    db.commit()
    return build_panel(db, user, notice)


def unlink(db: Session, user: User, notice_id: str, note: str | None) -> cs.CourtPanel:
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    access.require_act(db, user, notice)
    case = _need_case(db, notice)
    for d in active_deadlines(notice):  # a hearing date that came from this record goes with it
        if d.kind == "hearing" and d.source_kind == "court_record":
            upsert_hearing_deadline(db, notice, due=None, source_kind="court_record", source_label="",
                                    entered_by_user_id=user.id)
            break
    notice.court_case_id, notice.court_linked_at, notice.court_linked_by_user_id = None, None, None
    notice.court_match_state, notice.court_match_method = "left_unlinked", None
    notice.court_match_reason = None
    db.flush()
    if not db.scalar(select(func.count()).select_from(Notice).where(
            Notice.court_case_id == case.id, Notice.status != "closed", Notice.deleted_at.is_(None))):
        case.check_frequency, case.stopped_reason = "stopped", "no_open_notices"
    history.record(db, notice, action="notice.court.unlinked", kind="case_unlinked", actor_user_id=user.id,
                   body="Unlinked from the court case" + (f": {note.strip()}" if note and note.strip() else ""),
                   before={"court_case_id": case.id})
    settle_review(db, notice, actor_user_id=user.id)
    db.commit()
    return build_panel(db, user, notice)


def leave_unlinked(db: Session, user: User, notice_id: str, note: str | None) -> cs.CourtPanel:
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    access.require_act(db, user, notice)
    if notice.court_match_state != "needs_confirmation":
        raise HTTPException(409, "There is no court match waiting to be confirmed.")
    notice.court_match_state = "left_unlinked"
    history.record(db, notice, action="notice.court.left_unlinked", kind="case_left_unlinked",
                   actor_user_id=user.id,
                   body="Left unlinked by a person" + (f": {note.strip()}" if note and note.strip() else ""))
    settle_review(db, notice, actor_user_id=user.id)
    db.commit()
    return build_panel(db, user, notice)


# ------------------------------------------------------------------ typed-in facts


def add_facts(db: Session, user: User, notice_id: str, req: cs.CourtFactsRequest) -> cs.CourtPanel:
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    access.require_act(db, user, notice)
    _open_only(notice)
    given = {k: v for k, v in (("next_hearing_date", req.next_hearing_date), ("status", req.status),
                               ("stage", req.stage), ("order", req.order)) if v is not None}
    if not given:
        raise HTTPException(422, "Enter at least one court fact.")
    now, case = utcnow(), _case(db, notice)
    for field, v in given.items():
        value = (v.model_dump(mode="json") if field == "order"
                 else v.isoformat() if isinstance(v, date) else v)
        if field != "order":
            for old in _active_facts(db, notice):
                if old.field == field:
                    old.replaced_at = now
            db.flush()
        db.add(NoticeCourtFact(org_id=notice.org_id, notice_id=notice.id, field=field, value=value,
                               entered_by_user_id=user.id, entered_at=now))
        if case is not None:
            db.add(CourtCaseChange(
                org_id=notice.org_id, court_case_id=case.id, field=field,
                old_value=_json(getattr(case, field, None)), new_value=value, source="person",
                changed_by_user_id=user.id, fetched_at=now))
        history.record(db, notice, action="notice.court.fact_entered", kind="court_fact_entered",
                       actor_user_id=user.id, body=f"Court fact entered by a person: {field}",
                       data={"field": field, "value": value})
    if req.next_hearing_date:
        upsert_hearing_deadline(db, notice, due=req.next_hearing_date, source_kind="person",
                                source_label=person_label(db, user.id), entered_by_user_id=user.id)
    db.commit()
    return build_panel(db, user, notice)


def _json(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v



# ------------------------------------------------------------------ admin (rows 50-52)

_PROBE_CNR = "PROBE00000000000"  # unknown on purpose: the free status call only has to get past authentication


def _provider_status(db: Session, org_id: str) -> cs.CourtProviderStatus:
    from app.core.models import AdminSetting

    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id,
                                               AdminSetting.key == PROVIDER_STATE_KEY))
    st = row.value if row is not None and isinstance(row.value, dict) else {}
    ok_at = db.scalar(select(func.max(CourtProviderCall.called_at)).where(
        CourtProviderCall.org_id == org_id, CourtProviderCall.error_code.is_(None)))
    credits_out = db.scalar(select(func.min(CourtProviderCall.called_at)).where(
        CourtProviderCall.org_id == org_id, CourtProviderCall.error_code == "OUT_OF_CREDITS",
        CourtProviderCall.called_at > (ok_at or datetime.min.replace(tzinfo=UTC))))
    last_err = db.scalar(select(CourtProviderCall.error_code).where(CourtProviderCall.org_id == org_id)
                         .order_by(CourtProviderCall.called_at.desc()).limit(1))
    checked = st.get("last_checked_at")
    return cs.CourtProviderStatus(
        configured=court_mode() != "off", blocked="auth" if st.get("blocked") else None,
        key_valid=False if st.get("blocked") else st.get("key_valid"),
        last_checked_at=datetime.fromisoformat(checked) if checked else None,
        last_error_code=st.get("last_error_code") or last_err, out_of_credits_since=credits_out)


def admin_overview(db: Session, user: User) -> cs.CourtAdminOverview:
    org = user.org_id
    mode = court_mode()
    now = utcnow()
    month = spend.month_of(now)
    cfg = spend.get_settings(db, org)
    ms = spend.month_spend(db, org, month)
    budget = cfg["monthly_budget_inr"]
    counts = dict(db.execute(select(CourtCase.sync_state, func.count()).where(CourtCase.org_id == org)
                             .group_by(CourtCase.sync_state)).all())
    stopped = db.scalar(select(func.count()).where(CourtCase.org_id == org,
                                                   CourtCase.check_frequency == "stopped")) or 0
    ents = db.scalars(select(LegalEntity).where(LegalEntity.org_id == org)
                      .order_by(LegalEntity.name)).all()
    refreshable = _refreshable_case_ids(db, org)
    price = policy.PRICES[settings.ecourts_plan]
    return cs.CourtAdminOverview(
        gate=cs.CourtAdminGate(
            enabled=mode != "off", mode=mode, environment=settings.environment,
            warning=None if mode != "off" else (
                f"Court sync is off in this {settings.environment} deployment: no court data is fetched, "
                "and court values read Not verified. Switching it on is a deployment setting.")),
        provider=_provider_status(db, org),
        spend=cs.CourtAdminSpend(
            month=month, total_inr=ms["total_inr"], budget_inr=budget,
            pct_of_budget=round(ms["total_inr"] * 100 / budget, 1) if budget else None,
            by_purpose=ms["by_purpose"], thresholds_pct=cfg["alert_thresholds_pct"],
            alerts_sent_pct=spend.alerts_sent(db, org, month)),
        health=cs.CourtAdminHealth(ok=counts.get("ok", 0), stale=counts.get("stale", 0),
                                   not_verified=counts.get("not_verified", 0), failing=counts.get("failing", 0),
                                   stopped=stopped, total=sum(counts.values()), refreshable=len(refreshable),
                                   refresh_estimate_inr=round(len(refreshable) * (price["refresh"] + price["case"]), 2)),
        aliases=[cs.CourtAdminAlias(legal_entity_id=e.id, name=e.name, aliases=list(e.aliases or []),
                                    active=bool(getattr(e, "active", True))) for e in ents if e.aliases],
        settings=cs.CourtAdminSettings(**cfg),
        schedule=cs.CourtSchedule(
            sync_time_ist="06:30", discovery_time_ist="07:00", poll_every_minutes=2,
            daily_when=[f"A hearing within {cfg['daily_window_days']} days, or no next hearing date",
                        f"An order deadline within {cfg['daily_window_days']} days", "The last check failed"],
            weekly_when="Every other open case", final_checks_days=list(policy.FINAL_CHECK_DAYS),
            stale_days=cs.CourtStaleDays(**policy.stale_days(cfg["check_every_days"])),
            failures_before_not_verified=policy.FAILURES_BEFORE_NOT_VERIFIED,
            refresh_wait_minutes=policy.REFRESH_WAIT_MINUTES))


def update_settings(db: Session, user: User, patch: cs.CourtSettingsPatch) -> cs.CourtAdminOverview:
    given = patch.model_dump(exclude_unset=True)
    if not given:
        raise HTTPException(422, "Send a budget, alert thresholds or schedule settings to change.")
    before = spend.get_settings(db, user.org_id)
    after = {**before, **given}
    spend.save_settings(db, user.org_id, after)
    write_audit_log(db, action="court_settings.updated", resource_type="court_sync", org_id=user.org_id,
                    actor_user_id=user.id, before=before, after=after)
    db.commit()
    return admin_overview(db, user)


def _refreshable_case_ids(db: Session, org_id: str) -> list[str]:
    """Cases whose court data can't be trusted (stale, failing, not verified) that an open notice still
    depends on and that have no check running; the same states the stale banner counts."""
    running = select(CourtSyncRun.court_case_id).where(CourtSyncRun.status.in_(("queued", "refreshing", "reading")))
    return list(db.scalars(
        select(CourtCase.id).where(
            CourtCase.org_id == org_id, CourtCase.sync_state.in_(COURT_STALE_STATES),
            CourtCase.id.in_(select(Notice.court_case_id).where(Notice.org_id == org_id, Notice.status != "closed",
                                                               Notice.court_case_id.is_not(None))),
            CourtCase.id.not_in(running)).order_by(CourtCase.created_at)).all())


def refresh_stale(db: Session, user: User) -> cs.CourtRefreshStaleResult:
    """Queue a check for every case the stale banner counts. Paid, so admins only and audited; the court tick
    does the calls (and stops at once if the provider says the account is out of credits)."""
    from app.notices.court import sync
    from app.notices.reading import _dispatch_court_tick

    org = user.org_id
    if court_mode() == "off":
        raise HTTPException(409, "Court data is switched off, so nothing was checked.")
    if is_blocked(db, org):
        raise HTTPException(409, "The court-data key was refused. Run Check provider first.")
    ids = _refreshable_case_ids(db, org)
    queued = sum(1 for cid in ids if sync._enqueue(db, db.get(CourtCase, cid), "manual"))
    write_audit_log(db, action="court_sync.refresh_stale", resource_type="court_sync", org_id=org,
                    actor_user_id=user.id, before=None, after={"cases": len(ids), "queued": queued})
    db.commit()
    if queued:
        _dispatch_court_tick()
    return cs.CourtRefreshStaleResult(queued=queued, already_running=len(ids) - queued)


def provider_check(db: Session, user: User) -> cs.CourtProviderStatus:
    """One free status call. Getting past authentication clears an auth block (audited)."""
    from app.core.models import AdminSetting

    org = user.org_id
    if court_mode() == "off":
        return _provider_status(db, org)
    was_blocked = is_blocked(db, org)
    state = {"last_checked_at": utcnow().isoformat(), "key_valid": True, "last_error_code": None}
    try:
        CourtCalls(db, org, purpose="provider_check", ignore_block=True).bulk_refresh_status([_PROBE_CNR])
    except AuthFailed:
        state.update(key_valid=False, last_error_code="AUTH_FAILED", blocked="auth")
    except (ProviderDown, RateLimited) as exc:
        state.update(key_valid=None, last_error_code=exc.code)
    except CourtProviderError as exc:  # answered, so the key works (an unknown case is the expected answer)
        state["last_error_code"] = None if isinstance(exc, CaseNotFound) else exc.code
    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org, AdminSetting.key == PROVIDER_STATE_KEY))
    if row is None:
        db.add(AdminSetting(org_id=org, key=PROVIDER_STATE_KEY, value=state, is_secret=False))
    else:
        row.value = state
    write_audit_log(db, action="court_sync.provider_checked", resource_type="court_sync", org_id=org,
                    actor_user_id=user.id, before={"blocked": was_blocked},
                    after={"key_valid": state["key_valid"], "blocked": "blocked" in state or None,
                           "error": state["last_error_code"]})
    db.commit()
    return _provider_status(db, org)


# ------------------------------------------------------------------ discovery: found cases and their identification


def _discovery_row(db: Session, user: User, candidate_id: str) -> CourtCaseCandidate:
    cand = db.scalar(select(CourtCaseCandidate).where(
        CourtCaseCandidate.id == candidate_id, CourtCaseCandidate.org_id == user.org_id,
        CourtCaseCandidate.purpose == "discovery"))
    if cand is None:
        raise HTTPException(404, "Case not found")
    return cand


def _identified(db: Session, c: CourtCaseCandidate) -> cs.IdentifiedCase:
    ent = db.get(LegalEntity, c.legal_entity_id) if c.legal_entity_id else None
    by = _names(db, {c.decided_by_user_id}).get(c.decided_by_user_id)
    notice = db.get(Notice, c.created_notice_id) if c.created_notice_id else None
    parties = [_party(p) for p in c.parties or []]
    return cs.IdentifiedCase(
        id=c.id, legal_entity=NamedRef(id=ent.id, name=ent.name) if ent else None,
        provider_case_id=c.provider_case_id, title=identify.case_title(parties), case_number=c.case_number,
        case_type=c.case_type, court_name=c.court_name, court_level=c.court_level, parties=parties,
        matched_party=c.matched_party, matched_aliases=list(c.matched_aliases or []), our_role=c.our_role,
        case_status=c.case_status, decided_in_court=identify.is_decided(c.case_status, c.decision_date),
        filing_date=c.filing_date, registration_date=c.registration_date,
        next_hearing_date=c.next_hearing_date, decision_date=c.decision_date, retrieved_at=c.retrieved_at,
        score=float(c.score) if c.score is not None else 0.0, identification=c.identification or "unlikely",
        evidence=c.evidence or [], uncertainties=list(c.uncertainties or []), missing=list(c.missing or []),
        ai_leaning=c.ai_leaning, ai_explanation=c.ai_explanation, status=c.status,
        decided_by=c.decided_by, decided_by_user=by, decided_at=c.decided_at, decision_reason=c.decision_reason,
        notice_id=c.created_notice_id,
        workflow_started=bool(notice and notice.status != "closed" and notice.workflow_id),
        created_at=c.created_at)


def discovery_list(db: Session, user: User, params: cs.DiscoveryParams) -> cs.DiscoveryResponse:
    C = CourtCaseCandidate
    base = [C.org_id == user.org_id, C.purpose == "discovery"]
    if params.legal_entity_id:
        base.append(C.legal_entity_id == params.legal_entity_id)
    if params.decision == "pending":
        base.append(C.status == "pending")
    elif params.decision == "decided":
        base.append(C.status.in_(("confirmed", "rejected")))
    klass = func.coalesce(C.identification, "unlikely")
    per = dict(db.execute(select(klass, func.count()).where(*base).group_by(klass)).all())
    where = [*base, klass == params.identification] if params.identification else base
    total = db.scalar(select(func.count()).select_from(C).where(*where)) or 0
    rows = db.scalars(select(C).where(*where).order_by(C.filing_date.desc().nulls_last(), C.created_at.desc())
                      .offset((params.page - 1) * params.page_size).limit(params.page_size)).all()
    run = None
    if params.legal_entity_id:
        job = discovery.latest_run(db, user.org_id, params.legal_entity_id)
        run = discovery.run_view(job) if job is not None else None
    t = identify.get_thresholds(db, user.org_id)
    return cs.DiscoveryResponse(
        run=run, counts=cs.IdentificationCounts(
            total=sum(per.values()), identified=per.get("identified", 0),
            needs_review=per.get("needs_review", 0), unlikely=per.get("unlikely", 0)),
        thresholds=cs.ThresholdPair(auto_min=t.auto_min, review_min=t.review_min),
        items=[_identified(db, c) for c in rows], total=total, page=params.page, page_size=params.page_size)


def discovery_case(db: Session, user: User, candidate_id: str) -> cs.IdentifiedCase:
    return _identified(db, _discovery_row(db, user, candidate_id))


def confirm_case(db: Session, user: User, candidate_id: str, reason: str | None) -> cs.ConfirmResult:
    cand = _discovery_row(db, user, candidate_id)
    if cand.status != "pending":
        raise HTTPException(409, DECIDED_MSG)
    if court_mode() == "off":
        raise HTTPException(409, SWITCHED_OFF)
    try:
        notice = identification.confirm(
            db, candidate_id, user=user, reason=reason,
            category=lambda acts: identify.pick_category_sync(db, cand, user_id=user.id, acts=acts))
    except (CourtProviderError, CourtSyncOff, ProviderBlocked) as exc:
        raise _provider_failure(exc) from exc
    if notice is None:  # a second person decided it first
        raise HTTPException(409, DECIDED_MSG)
    out = _identified(db, _discovery_row(db, user, candidate_id))
    return cs.ConfirmResult(candidate=out, notice_id=notice.id, workflow_started=out.workflow_started)


def reject_case(db: Session, user: User, candidate_id: str, reason: str | None) -> cs.IdentifiedCase:
    cand = _discovery_row(db, user, candidate_id)
    if cand.status != "pending" or identification.reject(db, candidate_id, user=user, reason=reason) is None:
        raise HTTPException(409, DECIDED_MSG)
    return _identified(db, _discovery_row(db, user, candidate_id))


# ------------------------------------------------------------------ identification thresholds


def identification_settings(db: Session, user: User, auto_min: float | None = None,
                            review_min: float | None = None) -> cs.IdentificationSettings:
    """Saved values, or a preview when either is given (the validation table re-counts under them)."""
    saved = identify.get_thresholds(db, user.org_id)
    t = identify.Thresholds(saved.auto_min if auto_min is None else auto_min,
                            saved.review_min if review_min is None else review_min)
    if not 0 <= t.review_min < t.auto_min <= 1:
        raise HTTPException(422, "The review floor must be below the automatic level.")
    return cs.IdentificationSettings(
        auto_min=t.auto_min, review_min=t.review_min,
        validation=cs.ThresholdValidation(**identify.validation(db, user.org_id, t)))


def save_identification_settings(db: Session, user: User, patch: cs.IdentificationSettingsPatch,
                                 ) -> cs.IdentificationSettings:
    before = identify.get_thresholds(db, user.org_id)
    after = identify.Thresholds(patch.auto_min, patch.review_min)
    identify.save_thresholds(db, user.org_id, after)
    write_audit_log(db, action="court_identification.thresholds_updated", resource_type="court_sync",
                    org_id=user.org_id, actor_user_id=user.id,
                    before={"auto_min": before.auto_min, "review_min": before.review_min},
                    after={"auto_min": after.auto_min, "review_min": after.review_min})
    db.commit()
    return identification_settings(db, user)

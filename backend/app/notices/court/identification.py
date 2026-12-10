"""Confirming a found court case: one case file per case, opened automatically (spec 018 A3.7).

`confirm` is the only road from a discovery candidate to a case file, for the rules (auto) and for a
person. It fetches the case detail ONCE (none for a decided case, D5), makes the case file, sets the AI
category, routes and pins the notice workflow. Paper-only columns stay NULL: the court record is source
B and never stands in for the paper's dates (`received_on` is never today). Provider errors propagate
unchanged for the caller to map; `confirm` and `reject` commit.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.ai.outcomes import failure_from_exception
from app.auth.models import User
from app.core.audit import write_audit_log
from app.core.database import utcnow
from app.core.enums import JobStatus
from app.integrations.ecourts import ProviderCase, ProviderParty
from app.jobs.models import JobRun
from app.notices import hearings, history, raised_by
from app.notices.case_files import case_file_for
from app.notices.checks import settle_review
from app.notices.court import identify, matching
from app.notices.court.models import CourtCase
from app.notices.court.models import CourtCaseCandidate as Cand
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeCategory

Category = tuple[str | None, str | None, str | None, str | None]  # id, reason, call id, department


def _pending(db, cand_id: str, *, lock: bool = False) -> Cand | None:
    q = select(Cand).where(Cand.id == cand_id, Cand.purpose == "discovery")
    cand = db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)
    return cand if cand is not None and cand.status == "pending" else None


def _decided(cand: Cand) -> bool:
    return identify.is_decided(cand.case_status, cand.decision_date)


def _from_search_row(cand: Cand) -> ProviderCase:
    """A decided case is history: built from the search row, no case-detail call."""
    cnr = cand.provider_case_id
    return ProviderCase(
        cnr=cnr, is_official_cnr=len(cnr) == 16 and cnr.isalnum(), court_level=cand.court_level,
        court_name=cand.court_name, case_number=cand.case_number, case_type=cand.case_type,
        filing_year=cand.filing_year, filing_date=cand.filing_date, case_status=cand.case_status,
        registration_date=cand.registration_date, next_hearing_date=cand.next_hearing_date,
        decision_date=cand.decision_date, status=cand.case_status,
        title=identify.case_title(cand.parties or []),
        parties=[ProviderParty(**p) for p in cand.parties or []])


def _other_side(cand: Cand) -> str | None:
    ours = identify.core(cand.matched_party)
    return next((p["name"] for p in cand.parties or []
                 if p.get("name") and identify.core(p["name"]) != ours), None)


def _open_case_file(db, cand: Cand, case: CourtCase, user: User | None) -> Notice | None:
    """A new case file in a savepoint; None when the unique index says one already exists."""
    notice = Notice(
        org_id=cand.org_id, direction="received", source="discovery", review_state="needs_review",
        legal_entity_id=cand.legal_entity_id, subject=identify.case_title(cand.parties or [])[:300],
        counterparty_name=_other_side(cand), court_case_id=case.id, court_match_state="linked",
        court_match_method="confirmed_by_person" if user else "auto_identified",
        court_linked_at=utcnow(), court_linked_by_user_id=user.id if user else None,
        created_by_user_id=user.id if user else None, updated_by_user_id=user.id if user else None)
    try:
        with db.begin_nested():
            db.add(notice)
            db.flush()
    except IntegrityError:
        return None
    db.refresh(notice)  # the ref comes from a sequence default
    history.record(db, notice, action="notice.registered", kind="registered",
                   actor_user_id=user.id if user else None,
                   body=f"Case file opened from the court record ({cand.provider_case_id})")
    return notice


def _as_history(db, notice: Notice, case: CourtCase, user: User | None) -> None:
    """D5: a decided case is closed history: no category, routing or workflow pin."""
    now = utcnow()
    notice.status, notice.closure_reason, notice.closed_at = "closed", "decided", now
    day = case.decision_date.isoformat() if case.decision_date else "an unknown date"
    notice.closure_note = f"Decided in court on {day}; recorded as history."
    notice.raised_by, notice.raised_by_reason = raised_by.decide(
        direction="received", our_names=matching._our_names(db, notice), parties=case.parties or [])
    notice.review_state = "not_applicable"
    history.record(db, notice, action="notice.recorded_as_history", kind="recorded_as_history",
                   actor_user_id=user.id if user else None, body=notice.closure_note)


def _set_category(db, notice: Notice, category: Category, user: User | None) -> None:
    cat_id, reason, call_id, *rest = category  # a 3-tuple (no department) is still accepted
    dept = rest[0] if rest else None
    uid = user.id if user else None
    if dept and (notice.department is None or notice.department_source == "ai"):
        notice.department, notice.department_source = dept, "ai"
        history.record(db, notice, action="notice.department_suggested", kind="department_suggested",
                       actor_user_id=uid, body=f"Department: {dept} (suggested by Aegis): {reason or 'no reason given'}",
                       data={"department": dept, "call_id": call_id})
    cat = db.get(NoticeCategory, cat_id) if cat_id else None
    if cat is not None:
        notice.category_id = cat.id
        history.record(db, notice, action="notice.category_set", kind="category_set", actor_user_id=uid,
                       body=f"Category: {cat.name} (Aegis, from the court record): {reason or 'no reason given'}",
                       data={"call_id": call_id})
    else:
        history.record(db, notice, action="notice.category_not_set", kind="category_not_set",
                       actor_user_id=uid, body=f"Aegis could not pick a category: {reason or 'no reason given'}")


def confirm(db, cand_id: str, *, user: User | None, reason: str | None,
            category: Category | Callable[[list[str] | None], Category]) -> Notice | None:
    """user None = auto. The case file, or None when the candidate is no longer pending. Commits.
    No row lock is held across the provider call."""
    cand = _pending(db, cand_id)
    if cand is None or (user is not None and user.org_id != cand.org_id):
        return None
    org, cnr, decided = cand.org_id, cand.provider_case_id, _decided(cand)
    case = db.scalar(select(CourtCase).where(
        CourtCase.org_id == org, CourtCase.provider == matching.PROVIDER, CourtCase.provider_case_id == cnr))
    notice = case_file_for(db, org, case.id) if case is not None else None
    pc = None
    if notice is None and case is None:
        pc = _from_search_row(cand) if decided else CourtCalls(
            db, org, purpose="link", legal_entity_id=cand.legal_entity_id).get_case(cnr)
    if callable(category):  # the category call needs the fetched case's acts; a case already on file has none here
        category = (None, None, None, None) if notice is not None or decided else category(pc.acts if pc else None)
    cand = _pending(db, cand_id, lock=True)
    if cand is None:
        return None
    created = False
    if notice is None:
        if case is None:
            case = matching._case_row(db, org, pc)
            if decided:
                case.sync_state, case.last_success_at = "ok", cand.retrieved_at
                case.check_frequency, case.stopped_reason = "stopped", "disposed"
                case.disposed_on = cand.decision_date
        elif case.check_frequency == "stopped" and not decided:
            case.check_frequency, case.stopped_reason = "daily", None
        notice = _open_case_file(db, cand, case, user)
        if notice is None:  # a second confirmation won the unique index: attach to its case file
            notice = case_file_for(db, org, case.id)
        else:
            created = True
    if created:
        if decided:
            _as_history(db, notice, case, user)
        else:
            _set_category(db, notice, category, user)
            settle_review(db, notice, actor_user_id=user.id if user else None)
            db.flush()
            hearings.sync_from_case(db, case)  # the first record is written here, not by apply_case_record

    thresholds = identify.get_thresholds(db, org)
    now, score = utcnow(), float(cand.score) if cand.score is not None else None
    cand.status, cand.decided_by, cand.decided_at = "confirmed", "person" if user else "auto", now
    cand.decided_by_user_id, cand.decision_reason, cand.created_notice_id = (
        user.id if user else None, reason, notice.id)
    by = f"Confirmed as ours by {user.full_name}" if user else f"Identified automatically (score {score:.2f})"
    history.record(db, notice, action="notice.case_identified", kind="case_identified",
                   actor_user_id=user.id if user else None, body=by,
                   data={"candidate_id": cand.id, "score": score, "matched_aliases": cand.matched_aliases,
                         "decided_by": cand.decided_by, "reason": reason})
    write_audit_log(
        db, action="court_identification.confirmed", resource_type="court_case_candidate",
        resource_id=cand.id, org_id=org, actor_user_id=user.id if user else None,
        before={"status": "pending"}, after={"status": "confirmed", "notice_id": notice.id},
        metadata={"decided_by": cand.decided_by, "score": score, "identification": cand.identification,
                  "thresholds": {"auto_min": thresholds.auto_min, "review_min": thresholds.review_min},
                  "reason": reason})
    db.commit()
    return notice


def reject(db, cand_id: str, *, user: User, reason: str | None) -> Cand | None:
    """Not ours. Rejected never resurfaces (the unique index keeps the row). Commits."""
    cand = _pending(db, cand_id, lock=True)
    if cand is None or cand.org_id != user.org_id:
        return None
    cand.status, cand.decided_by, cand.decided_by_user_id = "rejected", "person", user.id
    cand.decided_at, cand.decision_reason = utcnow(), reason
    write_audit_log(
        db, action="court_identification.rejected", resource_type="court_case_candidate",
        resource_id=cand.id, org_id=cand.org_id, actor_user_id=user.id,
        before={"status": "pending"}, after={"status": "rejected"},
        metadata={"reason": reason, "score": float(cand.score) if cand.score is not None else None})
    db.commit()
    return cand


def _end(db, job: JobRun, failure: dict | None = None) -> None:
    job.finished_at = utcnow()
    if failure is None:
        job.status, job.progress, job.error_message = JobStatus.SUCCEEDED, 100, None
        job.metadata_json = {k: v for k, v in (job.metadata_json or {}).items() if k != "failure"}
    else:
        job.status, job.error_message = JobStatus.FAILED, failure["reason"]
        job.metadata_json = {**(job.metadata_json or {}), "failure": failure}
    db.commit()


async def run_identification_job(db, job: JobRun) -> None:
    """identified -> confirm automatically; needs_review -> the AI writes why. A failure leaves the
    candidate pending (Case discovery still offers Confirm); a machine does not re-run it."""
    cand = db.get(Cand, job.resource_id)
    if cand is None or cand.org_id != job.org_id or cand.status != "pending":
        return _end(db, job)
    try:
        if cand.identification == "identified":
            # ponytail: sync gateway call inside the async job (blocks the loop for one call); the
            # acts exist only after confirm's fetch, so the category is picked there.
            confirm(db, cand.id, user=None, reason=None,
                    category=lambda acts: identify.pick_category_sync(db, cand, user_id=None, acts=acts))
        elif cand.identification == "needs_review" and not cand.ai_explanation:
            await identify.explain(db, cand, job_id=job.id)
            db.commit()
    except Exception as exc:
        db.rollback()
        return _end(db, job, failure_from_exception(exc))
    _end(db, job)

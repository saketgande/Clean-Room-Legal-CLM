"""Hearings and their outcomes (spec 018 A5.5): one `notice_hearing` row per (notice, date), tracked
from the day the case file is opened. Hearings in the court's own record are history, never rows.

No function here commits; the caller does."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.database import utcnow
from app.notices import access, history, triggers
from app.notices import schemas as s
from app.notices.case_status import local_today
from app.notices.court.models import CourtCase
from app.notices.models import Notice, NoticeHearing

_NO_RESULT = ("adjourned", "part_heard", "reserved", "not_reached", "other")


def _record_entry(case: CourtCase | None, day: date) -> dict:
    for h in ((case.record or {}).get("hearings") or []) if case else []:
        if isinstance(h, dict) and h.get("hearing_date") == day.isoformat():
            return h
    return {}


def _row(db: Session, notice_id: str, day: date) -> NoticeHearing | None:
    return db.scalar(select(NoticeHearing).where(
        NoticeHearing.notice_id == notice_id, NoticeHearing.hearing_date == day))


def _ensure(db: Session, notice: Notice, day: date, *, source: str, purpose: str | None,
            case_id: str | None, user_id: str | None = None) -> tuple[NoticeHearing, bool]:
    """The row for (notice, day); a second source for the same date is the same row."""
    row = _row(db, notice.id, day)
    if row is not None:
        if row.purpose is None and purpose:
            row.purpose = purpose
        if row.court_case_id is None and case_id:
            row.court_case_id = case_id
        return row, False
    row = NoticeHearing(org_id=notice.org_id, notice_id=notice.id, court_case_id=case_id, hearing_date=day,
                        source=source, purpose=purpose, created_by_user_id=user_id, updated_by_user_id=user_id)
    db.add(row)
    db.flush()
    return row, True


_UNSET = object()


def sync_from_case(db: Session, case: CourtCase, old_next: date | None | object = _UNSET) -> None:
    """Keep each open notice's rows in step with `case.next_hearing_date` (already the new value).

    `old_next` is the date the case held before this write; leave it out on a link (nothing before):
    then a future date just gets its row. Idempotent, so a link and the first sync can both call it."""
    new = case.next_hearing_date
    if new is None:
        return
    today = local_today()
    from app.notices.court.sync import _open_notices

    purpose = (_record_entry(case, new).get("purpose") or case.stage or None)
    purpose = purpose[:300] if purpose else None
    moved = old_next is not _UNSET and old_next is not None and old_next != new
    for n in _open_notices(db, case.id):
        if moved and old_next > today:  # the court moved a date that had not happened yet
            old = _row(db, n.id, old_next)
            if old is not None and old.outcome is None:
                old.outcome, old.next_date, old.recorded_by_user_id = "moved", new, None
                old.recorded_at = utcnow()
                triggers.cancel_open(db, n, "The court moved the hearing.", trigger="hearing_upcoming",
                                     ref=old.id)
        if new >= today:  # a date already past adds no row: the court status says waiting / stale
            _ensure(db, n, new, source="court", purpose=purpose, case_id=case.id)


# ------------------------------------------------------------------ reading


def _names(db: Session, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _out(h: NoticeHearing, today: date, names: dict[str, str], open_case: bool) -> s.Hearing:
    by = h.recorded_by_user_id
    return s.Hearing(
        id=h.id, hearing_date=h.hearing_date, source=h.source, purpose=h.purpose, outcome=h.outcome,
        result=h.result, next_date=h.next_date, note=h.note,
        recorded_by=s.NamedRef(id=by, name=names.get(by) or "Unknown") if by else None,
        recorded_at=h.recorded_at, outcome_due=open_case and h.outcome is None and h.hearing_date < today)


def list_for(db: Session, user: User, notice: Notice) -> s.HearingList:
    today, perms = local_today(), access.viewer_permissions(db, user)
    rows = list(db.scalars(select(NoticeHearing).where(NoticeHearing.notice_id == notice.id)
                           .order_by(NoticeHearing.hearing_date)))
    names = _names(db, {r.recorded_by_user_id for r in rows})
    open_case = notice.status != "closed"
    case = db.get(CourtCase, notice.court_case_id) if notice.court_case_id else None
    history_ = [h for h in ((case.record or {}).get("hearings") or []) if isinstance(h, dict)] if case else []
    history_.sort(key=lambda h: h.get("hearing_date") or "", reverse=True)
    can = open_case and access.can_act(perms, user, notice)
    return s.HearingList(
        upcoming=[_out(r, today, names, open_case) for r in rows if r.hearing_date >= today],
        past=[_out(r, today, names, open_case) for r in reversed(rows) if r.hearing_date < today],
        record_history=history_, can_record=can, can_add=can)


# ------------------------------------------------------------------ writing


def _open_acting(db: Session, user: User, notice: Notice) -> None:
    access.require_act(db, user, notice)
    if notice.status == "closed":
        raise HTTPException(409, "This case is closed.")


def add(db: Session, user: User, notice: Notice, payload: s.HearingCreate) -> s.HearingList:
    """A person adds a hearing (a paper notice, or a date the court data lacks). A date already there is
    not an error: the existing row stands."""
    _open_acting(db, user, notice)
    row, created = _ensure(db, notice, payload.hearing_date, source="person", purpose=payload.purpose,
                           case_id=notice.court_case_id, user_id=user.id)
    if created:
        history.record(db, notice, action="notice.hearing_added", kind="hearing_added", actor_user_id=user.id,
                       body=f"Hearing added for {payload.hearing_date.isoformat()}",
                       data={"hearing_id": row.id, "hearing_date": payload.hearing_date.isoformat()})
    return list_for(db, user, notice)


def record_outcome(db: Session, user: User, notice: Notice, hearing_id: str,
                   payload: s.OutcomeRequest) -> s.HearingList:
    _open_acting(db, user, notice)
    h = db.scalar(select(NoticeHearing).where(
        NoticeHearing.id == hearing_id, NoticeHearing.notice_id == notice.id).with_for_update())
    if h is None:
        raise HTTPException(404, "Hearing not found")
    if h.hearing_date > local_today():
        raise HTTPException(422, "A hearing's outcome can be recorded once its day has come.")
    if h.outcome == "moved":
        raise HTTPException(409, "The court moved this hearing; its new date has its own row.")
    needs = payload.outcome in ("order_passed", "decided")
    if needs and payload.result is None:
        raise HTTPException(422, "Say how it went: in favour, against, partly or neutral.")
    if not needs and payload.result is not None:
        raise HTTPException(422, "A result is only recorded for an order passed or a decided case.")
    if payload.next_date is not None and (payload.next_date <= h.hearing_date or payload.outcome == "decided"):
        raise HTTPException(422, "The next date must come after this hearing, and a decided case has none.")
    correction = h.outcome is not None
    perms = access.viewer_permissions(db, user)
    if correction and h.recorded_by_user_id != user.id and access.UPDATE not in perms:
        raise HTTPException(403, "Only the person who recorded this, or the legal team, can correct it.")
    before = {"outcome": h.outcome, "result": h.result, "next_date": h.next_date.isoformat() if h.next_date else None}
    now: datetime = utcnow()
    h.outcome, h.result, h.next_date, h.note = payload.outcome, payload.result, payload.next_date, payload.note
    h.recorded_by_user_id, h.recorded_at, h.updated_by_user_id = user.id, now, user.id
    if payload.next_date is not None:
        case = db.get(CourtCase, notice.court_case_id) if notice.court_case_id else None
        _ensure(db, notice, payload.next_date, source="person", purpose=_record_entry(case, payload.next_date)
                .get("purpose"), case_id=notice.court_case_id, user_id=user.id)
    after = {"outcome": h.outcome, "result": h.result, "next_date": payload.next_date.isoformat() if payload.next_date else None}
    day = h.hearing_date.isoformat()
    history.record(
        db, notice, action="notice.hearing_outcome_corrected" if correction else "notice.hearing_outcome_recorded",
        kind="hearing_outcome", actor_user_id=user.id, before=before if correction else None, after=after,
        body=f"Hearing of {day}: {'outcome corrected to' if correction else 'outcome'} {payload.outcome}",
        data={"hearing_id": h.id, "hearing_date": day, **after})
    db.flush()
    if payload.result in ("against", "partly"):  # A5.13: a ruling that went against us starts its workflow
        triggers.fire(db, notice, "ruling_against", ref=h.id, anchor=h.hearing_date, actor_user_id=user.id)
    return list_for(db, user, notice)

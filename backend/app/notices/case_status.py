"""Where a case stands in court, worked out from the court record and never stored (spec 018 A5.3).

One SQL expression serves the row value, the filters and the counts, so they cannot disagree.
Expressions read `Notice` and an OUTER-joined `CourtCase` (the caller joins). This module imports
models only, never the service or the schemas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Date, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.notices.court.models import CourtCase, CourtCaseOrder
from app.notices.deadlines import NOT_REMINDED
from app.notices.models import Notice, NoticeDeadline, NoticeHearing

STALE_DAYS = 365
AWAITING_DAYS = 30
DECIDED_WORDS = {"DISPOSED", "DECIDED", "DISMISSED", "DISMISSED_IN_DEFAULT", "WITHDRAWN"}
COURT_STALE_STATES = ("stale", "failing", "not_verified")  # summary tile and list filter share this
CourtStatusLit = Literal["hearing_scheduled", "awaiting_update", "no_date", "stale", "decided_to_close",
                         "pre_court", "closed"]
PeriodLit = Literal["30d", "90d", "1y", "all"]
_PERIOD_DAYS = {"30d": 30, "90d": 90, "1y": 365}


def local_today(now: datetime | None = None) -> date:
    """Today in the business timezone (default UTC): a 9 am hearing must not read as yesterday."""
    try:
        tz = ZoneInfo(settings.intake_business_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return (now or datetime.now(UTC)).astimezone(tz).date()


def period_start(p: PeriodLit, today: date) -> date | None:
    return today - timedelta(days=_PERIOD_DAYS[p]) if p in _PERIOD_DAYS else None


def _latest_outcome(where_extra: list) -> object:
    return (select(NoticeHearing.outcome)
            .where(NoticeHearing.notice_id == Notice.id, NoticeHearing.outcome.is_not(None), *where_extra)
            .order_by(NoticeHearing.hearing_date.desc(), NoticeHearing.recorded_at.desc().nulls_last())
            .limit(1).scalar_subquery())


def last_outcome_expr():
    """The latest outcome a person recorded; the court's own 'moved' mark is not one."""
    return _latest_outcome([NoticeHearing.outcome != "moved"])


def last_move_expr():
    newest_order = (select(func.max(CourtCaseOrder.order_date))
                    .where(CourtCaseOrder.court_case_id == CourtCase.id).scalar_subquery())
    newest_heard = (select(func.max(NoticeHearing.hearing_date))
                    .where(NoticeHearing.notice_id == Notice.id, NoticeHearing.outcome.is_not(None))
                    .scalar_subquery())
    return func.greatest(CourtCase.last_hearing_date, newest_order, CourtCase.filing_date, newest_heard)


def decided_on_expr():
    """Court date first: coalesce(decision_date, disposed_on, closed_at::date)."""
    return func.coalesce(CourtCase.decision_date, CourtCase.disposed_on, cast(Notice.closed_at, Date))


def filed_on_expr(*, known_only: bool = False):
    """coalesce(filing_date, received_on, notice_date, created_at::date). `known_only` drops the
    Aegis date, for an age that must say "unknown" rather than "opened today"."""
    parts = [CourtCase.filing_date, Notice.received_on, Notice.notice_date]
    return func.coalesce(*parts) if known_only else func.coalesce(*parts, cast(Notice.created_at, Date))


def court_data_stale_expr():
    return func.coalesce(CourtCase.sync_state.in_(COURT_STALE_STATES), False)


def outcome_due_expr(today: date):
    """A hearing that has passed with no outcome on an open case (A5.5)."""
    return and_(Notice.status != "closed", exists().where(
        NoticeHearing.notice_id == Notice.id, NoticeHearing.hearing_date < today,
        NoticeHearing.outcome.is_(None)))


def status_expr(today: date):
    """The only implementation of the A5.3 table; first match wins."""
    nxt = CourtCase.next_hearing_date
    word = func.upper(func.trim(func.coalesce(CourtCase.status, "")))
    decided = or_(CourtCase.disposed_on.is_not(None), CourtCase.decision_date.is_not(None),
                  word.in_(DECIDED_WORDS), last_outcome_expr() == "decided")
    return case(
        (Notice.status == "closed", "closed"),
        (Notice.court_case_id.is_(None), "pre_court"),
        (decided, "decided_to_close"),
        (nxt >= today, "hearing_scheduled"),
        (and_(nxt >= today - timedelta(days=AWAITING_DAYS), nxt < today), "awaiting_update"),
        (last_move_expr() >= today - timedelta(days=STALE_DAYS), "no_date"),
        else_="stale")


@dataclass(frozen=True)
class HearingHit:
    on: date
    notice_id: str
    ref: str
    court_name: str | None
    hearing_id: str | None
    purpose: str | None
    label: str | None  # a hearing deadline's title


def upcoming_hearings(db: Session, vis, start: date, end: date | None = None) -> list[HearingHit]:
    """One hearing source for the diary and the summary: tracked rows, the court's next date when no
    row holds that date, and hearing deadlines on cases with no court record (A5.9)."""
    def window(col) -> list:
        return [col >= start, *([col <= end] if end else [])]

    court_name = func.coalesce(CourtCase.court_name, Notice.court_name)
    hits = [HearingHit(h.hearing_date, n.id, n.ref, name, h.id, h.purpose, None)
            for h, n, name in db.execute(
                select(NoticeHearing, Notice, court_name).join(Notice, Notice.id == NoticeHearing.notice_id)
                .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
                .where(vis, Notice.status != "closed", *window(NoticeHearing.hearing_date),
                       or_(NoticeHearing.outcome.is_(None), NoticeHearing.outcome != "moved")))]
    hits += [HearingHit(c.next_hearing_date, n.id, n.ref, name, None, c.stage, None)
             for c, n, name in db.execute(
                 select(CourtCase, Notice, court_name).join(Notice, Notice.court_case_id == CourtCase.id)
                 .where(vis, Notice.status != "closed", *window(CourtCase.next_hearing_date),
                        ~exists().where(NoticeHearing.notice_id == Notice.id,
                                        NoticeHearing.hearing_date == CourtCase.next_hearing_date)))]
    hits += [HearingHit(d.due_date, n.id, n.ref, n.court_name, None, None, d.title or d.source_label)
             for d, n in db.execute(
                 select(NoticeDeadline, Notice).join(Notice, Notice.id == NoticeDeadline.notice_id)
                 .where(vis, Notice.status.not_in(NOT_REMINDED), Notice.court_case_id.is_(None),
                        NoticeDeadline.kind == "hearing", NoticeDeadline.superseded_at.is_(None),
                        NoticeDeadline.cancelled_at.is_(None), *window(NoticeDeadline.due_date)))]
    return hits

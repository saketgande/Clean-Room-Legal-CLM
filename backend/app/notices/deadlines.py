"""Notice deadlines: the AI copies the wording, code counts the date and shows the
sum, a person confirms (spec 018).

Every due date lives in `notice_deadline` with its source label. A calculated date
is unconfirmed until a person confirms it; a changed anchor supersedes the row
(never edits it), so the history shows what was believed when.
"""

from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import object_session

from app.auth.models import User
from app.core.database import utcnow
from app.core.deadlines import Period, explain, shift
from app.core.deadlines import _fmt as fmt_day
from app.notices import history
from app.notices.models import REMINDER_STAGE_RANK, Notice, NoticeDeadline

# Inside this many days of a deadline a notice is "at risk"; a plain constant
# because statutory windows are short and per-org tuning was never asked for.
AT_RISK_DAYS = 3
UNCONFIRMED = "(calculated, not yet confirmed)"
NOT_REMINDED = ("responded", "closed")

# What a period runs from, as the fixed word the formula prints (never the model's text).
_ANCHOR_LABELS = {
    "notice_date": "notice dated", "receipt": "received", "service": "served",
    "order_date": "order dated",
}
_ANCHOR_MISSING = {
    "notice_date": "date on the notice", "receipt": "received date",
    "service": "date of service", "order_date": "date of the order",
}


def _states_number(count: int, quote: str) -> bool:
    from app.obligations.service import _states_number as states

    return states(count, quote)


def count_deadline(facts: dict | None, anchors: dict[str, date | None]) -> dict:
    """The date code counts from a notice's (or order's) own wording.

    Returns {due, formula, reason, needs_person, anchor_kind, anchor_date}. A period
    is counted from the named anchor (app.core.deadlines rules); with both a period and
    an explicit date the period wins, because the date is the one the model could have
    worked out. An explicit date alone is taken as written. Anything else (no deadline
    stated, a period whose number is not in the quote, an anchor code does not track, a
    missing anchor date) gets no date and needs a person: a wrong legal deadline is
    worse than none.
    """
    out = {"due": None, "formula": None, "reason": None, "needs_person": False,
           "anchor_kind": None, "anchor_date": None}
    if not facts:
        return out

    def needs(reason: str) -> dict:
        return {**out, "reason": reason, "needs_person": True}

    if not facts.get("stated"):
        return needs("The notice states no deadline; a statutory period may apply. A person must set the date.")
    count, unit, runs_from = facts.get("period_count"), facts.get("period_unit"), facts.get("runs_from")
    explicit = facts.get("explicit_date")
    if explicit and (count is None or not unit):
        due = explicit if isinstance(explicit, date) else date.fromisoformat(explicit)
        return {**out, "due": due, "formula": f"due {fmt_day(due)} = stated in notice",
                "anchor_kind": "explicit", "anchor_date": due}
    if count is None or not unit:
        return needs("The notice states a deadline but no date or period could be read. A person must set the date.")
    if not _states_number(count, facts.get("quote") or ""):
        return needs(f"The period ({count}) is not in the quoted sentence; it may come from a statute. "
                     "A person must set the date.")
    if runs_from not in _ANCHOR_LABELS:
        wording = facts.get("runs_from_text") or "an event code does not track"
        return needs(f"The period runs from {wording!r}. A person must set the date.")
    anchor = anchors.get(runs_from)
    if anchor is None:
        return needs(f"The {_ANCHOR_MISSING[runs_from]} is not set, so the period can't be counted. "
                     "Enter it or set the date.")
    period, clear = Period(count, unit), bool(facts.get("clear_days"))
    due = shift(anchor, period, clear_days=clear)
    formula = explain(due, anchor_label=_ANCHOR_LABELS[runs_from], anchor=anchor, period=period,
                      direction="after", clear_days=clear)
    return {**out, "due": due, "formula": formula, "anchor_kind": runs_from, "anchor_date": anchor}


def notice_anchors(notice: Notice) -> dict[str, date | None]:
    return {"notice_date": notice.notice_date, "receipt": notice.received_on,
            "service": notice.served_on, "order_date": None}


# --- labels ----------------------------------------------------------------

def wording_label(quote: str | None, formula: str | None) -> str:
    return f'Counted from the notice: "{quote or ""}" — {formula}'


def order_label(order_date: date | None, quote: str | None, formula: str | None) -> str:
    when = fmt_day(order_date) if order_date else "unknown date"
    return f'Counted from the order of {when}: "{quote or ""}" — {formula}'


def court_record_label(provider_updated_at: datetime | None, fetched_at: datetime | None) -> str:
    def t(v):
        return v.strftime("%d %b %Y %H:%M UTC") if v else "unknown"
    return f"Court record (via eCourtsIndia), provider updated {t(provider_updated_at)}, checked {t(fetched_at)}"


def person_label(db, user_id: str | None, on: date | None = None) -> str:
    user = db.get(User, user_id) if user_id else None
    return f"Entered by {user.full_name if user else 'a person'} on {fmt_day(on or utcnow().date())}"


# --- row helpers -----------------------------------------------------------

def _active_stmt(notice_id: str):
    return select(NoticeDeadline).where(
        NoticeDeadline.notice_id == notice_id,
        NoticeDeadline.superseded_at.is_(None), NoticeDeadline.cancelled_at.is_(None),
    )


def active_deadlines(notice: Notice) -> list[NoticeDeadline]:
    db = object_session(notice)
    return list(db.scalars(_active_stmt(notice.id).order_by(NoticeDeadline.due_date)))


def next_deadline(notice: Notice) -> NoticeDeadline | None:
    rows = active_deadlines(notice)
    return rows[0] if rows else None


def _new(db, notice: Notice, **kw) -> NoticeDeadline:
    row = NoticeDeadline(org_id=notice.org_id, notice_id=notice.id, **kw)
    db.add(row)
    db.flush()
    return row


def _supersede(db, notice: Notice, old: NoticeDeadline, new: NoticeDeadline, actor: str | None) -> None:
    old.superseded_by_id, old.superseded_at = new.id, utcnow()
    history.record(db, notice, action="notice.deadline.superseded", kind="deadline_superseded",
                   actor_user_id=actor, body=f"Deadline {fmt_day(old.due_date)} replaced by {fmt_day(new.due_date)}",
                   before={"due_date": old.due_date.isoformat()}, after={"due_date": new.due_date.isoformat()},
                   data={"deadline_id": old.id, "new_deadline_id": new.id})


def _created(db, notice: Notice, row: NoticeDeadline, actor: str | None) -> None:
    history.record(db, notice, action="notice.deadline.created", kind="deadline_created",
                   actor_user_id=actor, body=f"Deadline {fmt_day(row.due_date)}: {row.source_label}",
                   after={"due_date": row.due_date.isoformat(), "kind": row.kind},
                   data={"deadline_id": row.id, "source_kind": row.source_kind,
                         "needs_confirmation": row.needs_confirmation})


def _get(db, notice: Notice, deadline_id: str) -> NoticeDeadline:
    row = db.scalars(select(NoticeDeadline).where(
        NoticeDeadline.id == deadline_id, NoticeDeadline.notice_id == notice.id,
        NoticeDeadline.org_id == notice.org_id)).first()
    if row is None:
        raise HTTPException(404, "Deadline not found")
    if row.superseded_at or row.cancelled_at:
        raise HTTPException(409, "This deadline is no longer active.")
    return row


def _active_of(db, notice: Notice, **where) -> list[NoticeDeadline]:
    stmt = _active_stmt(notice.id)
    for col, val in where.items():
        stmt = stmt.where(getattr(NoticeDeadline, col) == val)
    return list(db.scalars(stmt))


# --- the notice's own deadline ----------------------------------------------

def _write_counted(db, notice: Notice, facts: dict, result: dict, actor: str | None) -> NoticeDeadline:
    olds = _active_of(db, notice, kind="notice", source_kind="notice_wording")
    row = _new(
        db, notice, kind="notice", due_date=result["due"], source_kind="notice_wording",
        source_label=wording_label(facts.get("quote"), result["formula"]), source_quote=facts.get("quote"),
        formula=result["formula"], facts=facts, anchor_kind=result["anchor_kind"],
        anchor_date=result["anchor_date"], needs_confirmation=True, court_case_id=notice.court_case_id,
    )
    for old in olds:
        _supersede(db, notice, old, row, actor)
    _created(db, notice, row, actor)
    return row


def apply_notice_deadline(db, notice: Notice, facts: dict | None, *, actor_user_id: str | None) -> NoticeDeadline | None:
    """Count the notice's own deadline from its wording; None when code cannot count one."""
    notice.deadline_facts = facts
    result = count_deadline(facts, notice_anchors(notice))
    if result["due"] is None:
        return None
    return _write_counted(db, notice, facts, result, actor_user_id)


def recount_after_anchor_change(db, notice: Notice, *, actor_user_id: str | None) -> None:
    """A notice/received/served date changed: recount, supersede, ask for confirmation again."""
    facts = notice.deadline_facts
    olds = _active_of(db, notice, kind="notice", source_kind="notice_wording")
    if not facts or not olds:
        return
    result = count_deadline(facts, notice_anchors(notice))
    if result["due"] is None:
        for old in olds:  # cannot recount: keep the date but never let it read as confirmed
            old.needs_confirmation = True
        return
    if all(o.due_date == result["due"] and o.anchor_date == result["anchor_date"] for o in olds):
        return
    _write_counted(db, notice, facts, result, actor_user_id)


def create_order_deadline(db, notice: Notice, *, order, facts: dict) -> NoticeDeadline | None:
    """A deadline an order states, counted from the order's date (or its other anchors)."""
    if _active_of(db, notice, court_order_id=order.id):
        return None
    result = count_deadline(facts, {**notice_anchors(notice), "order_date": order.order_date})
    if result["due"] is None:
        return None
    row = _new(
        db, notice, kind="order", due_date=result["due"], source_kind="order_wording",
        source_label=order_label(order.order_date, facts.get("quote"), result["formula"]),
        source_quote=facts.get("quote"), formula=result["formula"], facts=facts,
        anchor_kind=result["anchor_kind"], anchor_date=result["anchor_date"],
        court_case_id=order.court_case_id, court_order_id=order.id, needs_confirmation=True,
    )
    _created(db, notice, row, None)
    from app.notices import (
        triggers,  # lazy: triggers -> workflow -> schemas -> case_status -> this module
    )

    triggers.fire(db, notice, "order_direction", ref=row.id, anchor=row.due_date)  # A5.13
    return row


def upsert_hearing_deadline(
    db, notice: Notice, *, due: date | None, source_kind: str, source_label: str,
    court_case_id: str | None = None, provider_updated_at=None, fetched_at=None,
    entered_by_user_id: str | None = None,
) -> NoticeDeadline | None:
    """The next-hearing deadline: one active row; a changed date supersedes, a vanished one cancels."""
    olds = _active_of(db, notice, kind="hearing")
    if due is None:
        for old in olds:
            old.cancelled_at, old.cancel_reason = utcnow(), "The court no longer lists a next hearing."
            history.record(db, notice, action="notice.deadline.cancelled", kind="deadline_cancelled",
                           actor_user_id=entered_by_user_id, body="Hearing deadline removed: no next hearing listed",
                           data={"deadline_id": old.id})
        return None
    same = next((o for o in olds if o.due_date == due and o.source_kind == source_kind), None)
    if same:  # same date: refresh the stamps so the label says when it was last checked
        same.source_label, same.provider_updated_at, same.fetched_at = source_label, provider_updated_at, fetched_at
        return same
    row = _new(
        db, notice, kind="hearing", due_date=due, source_kind=source_kind, source_label=source_label,
        court_case_id=court_case_id or notice.court_case_id, provider_updated_at=provider_updated_at,
        fetched_at=fetched_at, entered_by_user_id=entered_by_user_id,
    )
    for old in olds:
        _supersede(db, notice, old, row, entered_by_user_id)
    _created(db, notice, row, entered_by_user_id)
    return row


# --- a person's deadlines ----------------------------------------------------

def add_person_deadline(db, notice: Notice, *, due_date: date, title: str, actor_user_id: str | None) -> NoticeDeadline:
    row = _new(db, notice, kind="person", title=title, due_date=due_date, source_kind="person",
               source_label=person_label(db, actor_user_id), entered_by_user_id=actor_user_id,
               court_case_id=notice.court_case_id)
    _created(db, notice, row, actor_user_id)
    return row


def confirm_deadline(db, notice: Notice, deadline_id: str, *, actor_user_id: str) -> NoticeDeadline:
    row = _get(db, notice, deadline_id)
    if not row.needs_confirmation:
        raise HTTPException(409, "This deadline is already confirmed.")
    row.needs_confirmation, row.confirmed_by_user_id, row.confirmed_at = False, actor_user_id, utcnow()
    history.record(db, notice, action="notice.deadline.confirmed", kind="deadline_confirmed",
                   actor_user_id=actor_user_id, body=f"Deadline {fmt_day(row.due_date)} confirmed",
                   data={"deadline_id": row.id})
    return row


def replace_deadline(db, notice: Notice, deadline_id: str, *, due_date: date, note: str,
                     actor_user_id: str | None) -> NoticeDeadline:
    old = _get(db, notice, deadline_id)
    row = _new(db, notice, kind=old.kind, title=old.title, due_date=due_date, source_kind="person",
               source_label=person_label(db, actor_user_id), source_quote=note, facts={"replaces": old.id},
               entered_by_user_id=actor_user_id, court_case_id=old.court_case_id, court_order_id=old.court_order_id)
    _supersede(db, notice, old, row, actor_user_id)
    _created(db, notice, row, actor_user_id)
    return row


def cancel_deadline(db, notice: Notice, deadline_id: str, *, reason: str, actor_user_id: str | None) -> NoticeDeadline:
    row = _get(db, notice, deadline_id)
    row.cancelled_at, row.cancelled_by_user_id, row.cancel_reason = utcnow(), actor_user_id, reason
    history.record(db, notice, action="notice.deadline.cancelled", kind="deadline_cancelled",
                   actor_user_id=actor_user_id, body=f"Deadline {fmt_day(row.due_date)} cancelled: {reason}",
                   data={"deadline_id": row.id})
    return row


# --- reminders ---------------------------------------------------------------

def reminder_stage_for(days_to_due: int | None) -> str | None:
    """The milestone a deadline sits at, or None if too far out to chase."""
    if days_to_due is None:
        return None
    if days_to_due < 0:
        return "overdue"
    if days_to_due == 0:
        return "due"
    if days_to_due <= AT_RISK_DAYS:
        return "t3"
    if days_to_due <= 7:
        return "t7"
    return None


_COPY = {
    "t7": "Notice deadline in a week", "t3": "Notice deadline soon",
    "due": "Notice deadline today", "overdue": "Notice deadline missed",
}


def run_deadline_reminders(db, *, today: date | None = None) -> dict:
    """Remind the owner once per stage per deadline. Idempotent: a stage is sent only
    when more urgent than the one stamped on that deadline. Responded or closed notices
    and notices without an owner are skipped, so chasing stops when the work is done."""
    from app.notices.alerts import alert

    today = today or utcnow().date()
    rows = db.execute(
        select(NoticeDeadline, Notice).join(Notice, Notice.id == NoticeDeadline.notice_id).where(
            NoticeDeadline.superseded_at.is_(None), NoticeDeadline.cancelled_at.is_(None),
            Notice.status.not_in(NOT_REMINDED), Notice.deleted_at.is_(None), Notice.owner_user_id.is_not(None),
        )
    ).all()
    sent = unchanged = 0
    for dl, notice in rows:
        stage = reminder_stage_for((dl.due_date - today).days)
        if stage is None:
            continue
        if REMINDER_STAGE_RANK[stage] <= REMINDER_STAGE_RANK.get(dl.last_reminder_stage, 0):
            unchanged += 1
            continue
        dl.last_reminder_stage, dl.last_reminder_at = stage, utcnow()
        subject = f"{_COPY[stage]}: {notice.ref}"
        if dl.needs_confirmation:
            subject += f" {UNCONFIRMED}"
        alert(db, org_id=notice.org_id, user_id=notice.owner_user_id, notice=notice,
              event_type=f"notice.reminder.{stage}", subject=subject, due=dl.due_date,
              key={"deadline_id": dl.id, "stage": stage})
        history.record(db, notice, action="notice.reminder_sent", kind="reminder_sent", actor_user_id=None,
                       body=f"{_COPY[stage]} ({fmt_day(dl.due_date)})", data={"deadline_id": dl.id, "stage": stage})
        sent += 1
    db.commit()
    return {"sent": sent, "already_reminded": unchanged}

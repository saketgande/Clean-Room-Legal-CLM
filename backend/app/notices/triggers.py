"""Notice workflows that start on an event in the case (spec 018, A5.12-A5.13).

The "case opened" run is the notice's own pin (`notice.workflow_*`, see `workflow.py`). Every other event makes a
`notice_run`: the workflow's steps copied at that moment, an anchor date for the steps' due dates, and the same
step logic as the pin (`workflow.view(..., run=run)`). (notice, trigger, trigger_ref) is unique, so an event
fires once; with no matching workflow nothing is created. A run ends done (every step done or skipped) or
cancelled (the case closed, or its hearing moved); it keeps its history. Nothing here calls an AI.
No function here commits except `tick` (the beat task)."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import utcnow
from app.notices import history
from app.notices import workflow as tracker
from app.notices.case_status import local_today
from app.notices.models import Notice, NoticeDeadline, NoticeHearing, NoticeRun

log = logging.getLogger(__name__)

_LOCK_SPACE = 90911  # advisory-lock key space of this tick (the extraction sweep uses 90901 / 90902)
HEARING_WINDOW_MAX = 30  # trigger_days is at most 30
LAST_FINISHED = 20  # a case file shows this many finished runs after the open ones


def _day(d: date) -> str:
    return f"{d.day} {d:%b}"


def get_run(db, notice: Notice, run_id: str) -> NoticeRun:
    run = db.scalar(select(NoticeRun).where(
        NoticeRun.id == run_id, NoticeRun.notice_id == notice.id, NoticeRun.org_id == notice.org_id))
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def pick(db, notice: Notice, trigger: str):
    """The enabled notice workflow this event on this notice runs, or None (then nothing is pretended)."""
    return tracker._pick(db, notice, trigger)


def label(db, run: NoticeRun) -> str:
    d = run.anchor_date
    if run.trigger == "hearing_upcoming":
        return f"Hearing on {_day(d)}" if d else "Hearing"
    if run.trigger == "ruling_against":
        return f"Ruling on {_day(d)}" if d else "Ruling"
    if run.trigger == "settlement_offer":
        return f"Settlement offer of {_day(d)}" if d else "Settlement offer"
    dl = db.get(NoticeDeadline, run.trigger_ref) if run.trigger_ref else None
    if dl is None:
        return "Order gives a direction"
    from app.notices.court.models import CourtCaseOrder

    order = db.get(CourtCaseOrder, dl.court_order_id) if dl.court_order_id else None
    what = ((dl.facts or {}).get("quote") or dl.title or "deadline")[:80]
    on = order.order_date if order and order.order_date else d
    return f"Order of {_day(on)}: {what}" if on else f"Order: {what}"


def fire(db, notice: Notice, trigger: str, *, ref: str, anchor: date | None, actor_user_id: str | None = None,
         flow=None) -> NoticeRun | None:
    """Start the run for this event unless the case is closed, the event already fired, or no workflow matches."""
    if notice.status == "closed":
        return None
    if db.scalar(select(NoticeRun.id).where(
            NoticeRun.notice_id == notice.id, NoticeRun.trigger == trigger, NoticeRun.trigger_ref == ref)):
        return None
    flow = flow or pick(db, notice, trigger)
    if flow is None:
        return None
    run = NoticeRun(org_id=notice.org_id, notice_id=notice.id, workflow_id=flow.id, workflow_name=flow.name,
                    trigger=trigger, trigger_ref=ref, anchor_date=anchor, status="open",
                    steps=[dict(st) for st in flow.steps or []], created_by_user_id=actor_user_id)
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:  # another writer fired the same event a moment ago
        return None
    history.record(db, notice, action="notice.run_started", kind="run_started", actor_user_id=actor_user_id,
                   body=f"{flow.name}: {label(db, run)}", data={"run_id": run.id, "trigger": trigger})
    if not settle(db, notice, run):
        tracker._tell_approvers(db, None, notice, set(), run)
    return run


def settle(db, notice: Notice, run: NoticeRun) -> bool:
    """Close the run as done when nothing is left for anyone (every step done or skipped). True when done."""
    if run.status != "open":
        return run.status == "done"
    if tracker.view(db, None, notice, perms=set(), allowed=set(), run=run)["now"] is not None:
        return False
    run.status, run.closed_at = "done", utcnow()
    history.record(db, notice, action="notice.run_done", kind="run_done", actor_user_id=None,
                   body=f"{run.workflow_name or 'Workflow'} finished", data={"run_id": run.id})
    return True


def cancel_open(db, notice: Notice, reason: str, *, trigger: str | None = None, ref: str | None = None) -> int:
    """Cancel the notice's open runs (all, or one trigger / event). A cancelled run keeps its history."""
    q = select(NoticeRun).where(NoticeRun.notice_id == notice.id, NoticeRun.status == "open")
    if trigger:
        q = q.where(NoticeRun.trigger == trigger)
    if ref:
        q = q.where(NoticeRun.trigger_ref == ref)
    runs = list(db.scalars(q))
    for run in runs:
        run.status, run.closed_at = "cancelled", utcnow()
        history.record(db, notice, action="notice.run_cancelled", kind="run_cancelled", actor_user_id=None,
                       body=f"{run.workflow_name or 'Workflow'} cancelled: {reason}", data={"run_id": run.id})
    return len(runs)


# ------------------------------------------------------------------ reading


def view_run(db, user, notice: Notice, run: NoticeRun, perms: set[str]) -> dict:
    v = tracker.view(db, user, notice, perms=perms, allowed=set(), run=run)
    if run.status != "open":  # nothing is current in a finished run
        v["now"] = None
        for r in v["steps"]:
            if r["state"] == "now":
                r["state"] = "next"
    return {"id": run.id, "trigger": run.trigger, "workflow_name": run.workflow_name,
            "anchor_date": run.anchor_date, "label": label(db, run), "status": run.status,
            "steps": v["steps"], "now": v["now"]}


def runs_for(db, user, notice: Notice, perms: set[str]) -> list[dict]:
    """Open runs first, then the last 20 done / cancelled."""
    runs = list(db.scalars(select(NoticeRun).where(NoticeRun.notice_id == notice.id).order_by(
        NoticeRun.created_at, NoticeRun.id)))
    opened = [r for r in runs if r.status == "open"]
    done = sorted((r for r in runs if r.status != "open"), key=lambda r: r.closed_at or r.created_at,
                  reverse=True)[:LAST_FINISHED]
    return [view_run(db, user, notice, r, perms) for r in [*opened, *done]]


def open_runs(db, notice_ids: list[str]) -> dict[str, list[NoticeRun]]:
    out: dict[str, list[NoticeRun]] = {}
    for r in db.scalars(select(NoticeRun).where(NoticeRun.notice_id.in_(notice_ids or [""]),
                                                NoticeRun.status == "open").order_by(NoticeRun.created_at)):
        out.setdefault(r.notice_id, []).append(r)
    return out


# ------------------------------------------------------------------ the daily tick


def _try_lock(db, key: str) -> bool:
    return bool(db.scalar(text("SELECT pg_try_advisory_xact_lock(:space, hashtext(:key))"),
                          {"space": _LOCK_SPACE, "key": key}))


def tick(db) -> dict:
    """Daily (beat `notice-workflow-tick`): start "hearing coming up" for open cases with a tracked hearing
    inside the workflow's window and no run for it yet, and close runs with nothing left to do. A missed day
    is caught up on the next one (the window is a range, and a hearing fires once). Commits once at the end."""
    if not _try_lock(db, "notice-workflow-tick"):
        return {"skipped": "another tick is running"}
    today = local_today()
    started = 0
    rows = db.execute(
        select(NoticeHearing, Notice).join(Notice, Notice.id == NoticeHearing.notice_id)
        .where(Notice.status != "closed", Notice.deleted_at.is_(None), NoticeHearing.outcome.is_(None),
               NoticeHearing.hearing_date >= today,
               NoticeHearing.hearing_date <= today + timedelta(days=HEARING_WINDOW_MAX))
        .order_by(NoticeHearing.hearing_date, NoticeHearing.id)).all()
    for h, n in rows:
        flow = pick(db, n, "hearing_upcoming")
        if flow is None:
            continue
        days = int((flow.criteria or {}).get("trigger_days") or 7)
        if h.hearing_date > today + timedelta(days=days):
            continue
        if fire(db, n, "hearing_upcoming", ref=h.id, anchor=h.hearing_date, flow=flow) is not None:
            started += 1
    settled = 0
    for r in list(db.scalars(select(NoticeRun).where(NoticeRun.status == "open"))):
        n = db.get(Notice, r.notice_id)
        if n is not None and settle(db, n, r):
            settled += 1
    db.commit()
    return {"started": started, "settled": settled}

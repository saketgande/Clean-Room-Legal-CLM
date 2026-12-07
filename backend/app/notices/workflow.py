"""The case tracker (spec 018, Addendum A2.3, option C).

A notice pins a copy of its workflow's steps (`notice.workflow_steps`); each step's state is worked out
on read from facts the notice already records, never stored. Only task and approval steps are completed
by a person, through `complete` (an event, not a run: the Workflows engine is not involved).
No function here commits.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select

from app.auth.models import User
from app.core.database import utcnow
from app.intake.models import IntakeTeamMember
from app.notices import access, history
from app.notices import schemas as s
from app.notices.models import Notice, NoticeCategory, NoticeDeadline, NoticeDocument, NoticeEvent
from app.notifications.once import notify_once

NOTICE_STEP_KEYS = ("received", "ai_read", "check_details", "assign", "acknowledge", "paper_notice",
                    "notice_sent", "response_recorded", "hearings", "close")

_SOURCE = {"upload": "Upload", "email": "Mailbox", "discovery": "Court search", "outgoing": "Recorded by us"}
# What the step's button does, and the allowed_action that says whether this viewer may do it.
_ACTION = {"check_details": "review", "assign": "reassign", "acknowledge": "acknowledge",
           "notice_sent": "mark_sent", "response_recorded": "record_response", "hearings": "open_court",
           "close": "close"}
_VIA = {"courier": "Courier", "process_server": "Process server", "post": "Post", "email": "Email",
        "hand": "By hand", "other": "Other"}
# What a person has to do at a system step (A3.11); tasks and approvals carry their own instructions.
_NEEDED = {
    "check_details": "Check what Aegis read and confirm the category.",
    "assign": "An owner for this case.",
    "acknowledge": "The owner confirms they have it.",
    "notice_sent": "Send the notice and mark it sent.",
    "response_recorded": "Record the reply that was filed or sent.",
    "hearings": "Follow the hearings until the court decides.",
    "close": "Close the case when nothing is left to do.",
}
_CHECK_WORDS = {"reading": "the notice could not be read", "entity": "which of our entities it is for",
                "category": "no category set", "deadline": "no deadline counted",
                "court_case": "the court case is not confirmed"}
_NO_PAPER = "No paper notice to answer"
_NOT_CURRENT = "That step is not the current one."


def _aware(d: date | datetime | None) -> datetime | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


# ------------------------------------------------------------------ choosing / pinning


def _pick(db, notice: Notice, trigger: str = "opened"):
    from app.workflows.service import select_notice_flow

    cat = db.get(NoticeCategory, notice.category_id) if notice.category_id else None
    return select_notice_flow(db, org_id=notice.org_id, raised_by=notice.raised_by,
                              category_key=cat.key if cat else None, trigger=trigger,
                              department=notice.department, risk=notice.risk)


def _count(db, notice: Notice, kind: str, run_id: str | None = None) -> int:
    """Events of this kind in one run (None = the opened run, whose events carry no run_id)."""
    return sum(1 for e in db.scalars(select(NoticeEvent).where(
        NoticeEvent.notice_id == notice.id, NoticeEvent.kind == kind))
        if (e.data or {}).get("run_id") == run_id)


def attach(db, notice: Notice, *, actor_user_id: str | None = None) -> None:
    """Pin the workflow the notice's facts choose. Once a step has been completed the pin never moves."""
    if notice.status == "closed":
        return
    flow = _pick(db, notice)
    if flow is None or flow.id == notice.workflow_id or _count(db, notice, "step_completed"):
        return
    notice.workflow_id, notice.workflow_name = flow.id, flow.name
    notice.workflow_steps = [dict(st) for st in flow.steps or []]
    history.record(db, notice, action="notice.workflow_set", kind="workflow_set", actor_user_id=actor_user_id,
                   body=f"Workflow: {flow.name}", data={"workflow_id": flow.id})


# ------------------------------------------------------------------ who


def _members(db, team_id: str | None, *, lead_only: bool) -> list[str]:
    if not team_id:
        return []
    q = select(IntakeTeamMember.user_id).where(
        IntakeTeamMember.team_id == team_id, IntakeTeamMember.active.is_(True))
    if lead_only:
        q = q.where(IntakeTeamMember.is_lead.is_(True))
    return list(db.scalars(q.order_by(IntakeTeamMember.created_at, IntakeTeamMember.id)))


def resolved(db, notice: Notice, step: dict) -> list[str]:
    """Who a task / approval step is for (user ids); empty = nobody resolves."""
    cfg = step.get("config") or {}
    assign = str(cfg.get("assign_by") or "").lower()
    team = cfg.get("team_id") or notice.team_id
    head = "head" in assign
    if step.get("type") == "approval":
        if assign == "specific person" and cfg.get("assignee_user_id"):
            return [cfg["assignee_user_id"]]
        if assign == "the business contact":
            return [notice.business_contact_user_id] if notice.business_contact_user_id else []
        return _members(db, team, lead_only=head)
    if assign == "the business contact":  # A5.12; nobody resolves until the case file names one
        return [notice.business_contact_user_id] if notice.business_contact_user_id else []
    if assign == "specific person" and cfg.get("assignee_user_id"):
        return [cfg["assignee_user_id"]]
    if head:
        return _members(db, team, lead_only=True)
    return [notice.owner_user_id] if notice.owner_user_id else []


# ------------------------------------------------------------------ the view


def _steps_for(db, notice: Notice, completed: bool) -> tuple[str | None, str | None, list]:
    """Pinned steps; before any step is completed, whatever the notice's facts choose now (a category the
    reading just set), so a stale pin never shows."""
    if not completed:
        flow = _pick(db, notice)
        if flow is not None:
            return flow.id, flow.name, list(flow.steps or [])
    return notice.workflow_id, notice.workflow_name, list(notice.workflow_steps or [])


def _confirmed_candidate(db, notice: Notice):
    from app.notices.court.models import CourtCaseCandidate as Cand

    return db.scalars(select(Cand).where(
        Cand.org_id == notice.org_id, Cand.created_notice_id == notice.id, Cand.status == "confirmed",
        Cand.purpose == "discovery").order_by(Cand.decided_at.desc())).first()


def _when(d: datetime | None) -> str:
    return d.strftime("%d %b %Y %H:%M") if d else "an unknown time"


def _eod(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=UTC)


def view(db, user: User | None, notice: Notice, *, perms: set[str], allowed: set[str], run=None) -> dict:
    """The tracker of the opened run (the notice's pin), or of `run` (a `NoticeRun`, A5.13): the same step
    logic, over that run's own pinned steps and the events that carry its id."""
    if run is None and notice.closure_reason == "decided":  # history: nothing to follow
        return {"workflow_id": notice.workflow_id, "workflow_name": notice.workflow_name, "steps": [],
                "now": None}
    rid = run.id if run is not None else None
    events = [e for e in db.scalars(select(NoticeEvent).where(NoticeEvent.notice_id == notice.id).order_by(
        NoticeEvent.created_at, NoticeEvent.id)) if (e.data or {}).get("run_id") == rid]
    completed = any(e.kind == "step_completed" for e in events)
    if run is not None:
        wid, wname, steps = run.workflow_id, run.workflow_name, list(run.steps or [])
        anchor = run.anchor_date
    else:
        wid, wname, steps = _steps_for(db, notice, completed)
        anchor = notice.created_at.date() if notice.created_at else None
    if not steps:
        return {"workflow_id": wid, "workflow_name": wname, "steps": [], "now": None}
    ids = [st["id"] for st in steps]
    done_ev: dict[str, NoticeEvent] = {}
    returned: list[tuple[int, NoticeEvent]] = []  # (index of the step sent back to, event)
    for e in events:
        sid = (e.data or {}).get("step_id")
        if e.kind == "step_completed":
            done_ev[sid] = e
        elif e.kind == "step_returned" and sid in ids:
            returned.append((ids.index(sid), e))
    case = None
    if notice.court_case_id:
        from app.notices.court.models import CourtCase

        case = db.get(CourtCase, notice.court_case_id)
    has_docs = bool(db.scalar(select(func.count()).select_from(NoticeDocument).where(
        NoticeDocument.notice_id == notice.id)))
    paper = db.scalars(select(NoticeDocument).where(
        NoticeDocument.notice_id == notice.id, NoticeDocument.role == "original")
        .order_by(NoticeDocument.created_at, NoticeDocument.id)).first()
    found = _confirmed_candidate(db, notice) if notice.source == "discovery" else None
    live = list(db.scalars(select(NoticeDeadline.due_date).where(
        NoticeDeadline.notice_id == notice.id, NoticeDeadline.superseded_at.is_(None),
        NoticeDeadline.cancelled_at.is_(None), NoticeDeadline.due_date >= utcnow().date())
        .order_by(NoticeDeadline.due_date)))
    # A5.7: a notice with no paper has no reply to decide, approve or file (a court-found case).
    has_paper = (paper is not None or notice.direction == "sent" or bool(db.scalar(
        select(NoticeDeadline.id).where(
            NoticeDeadline.notice_id == notice.id, NoticeDeadline.kind == "notice",
            NoticeDeadline.superseded_at.is_(None), NoticeDeadline.cancelled_at.is_(None)).limit(1))))
    people = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(
        {i for i in (notice.owner_user_id, notice.reviewed_by_user_id, notice.responded_by_user_id,
                     notice.closed_by_user_id) if i} | {e.actor_user_id for e in events if e.actor_user_id}
        | ({found.decided_by_user_id} if found and found.decided_by_user_id else set()))))}

    def last_ev(kind: str):
        return next((e for e in reversed(events) if e.kind == kind), None)

    def system(key: str):
        """(state 'done'|'skipped'|None, who, done_at, due_at, note)"""
        n = notice
        if key == "received":
            reg = last_ev("registered")
            who = _SOURCE.get(n.source, n.source)
            if found is not None:
                who = (f"Aegis · score {float(found.score or 0):.2f}" if found.decided_by == "auto"
                       else people.get(found.decided_by_user_id) or who)
            if n.source == "outgoing" and reg and reg.actor_user_id in people:
                who = f"Recorded by {people[reg.actor_user_id]}"
            return "done", who, n.created_at, None, None
        if key == "ai_read":
            if not has_docs:
                return "skipped", None, None, None, "No document to read"
            read_at = (n.reading or {}).get("read_at")
            at = _aware(datetime.fromisoformat(read_at)) if read_at else None
            return ("done" if n.review_state != "reading" else None), "Aegis", at, None, None
        if key == "check_details":
            ok = n.review_state in ("passed", "reviewed", "not_applicable")
            ev = last_ev("reviewed")
            return ("done" if ok else None), people.get(n.reviewed_by_user_id) or "Aegis", \
                n.reviewed_at or (ev.created_at if ev else n.updated_at), None, None
        if key == "assign":
            who = people.get(n.owner_user_id)
            if who and n.routed_via == "rotation":
                who += " · rotation"
            return ("done" if n.owner_user_id else None), who, n.routed_at, None, None
        if key == "acknowledge":
            return ("done" if n.acknowledged_at else None), people.get(n.owner_user_id), n.acknowledged_at, \
                n.ack_due_at, None
        if key == "paper_notice":
            # Never blocks: a court-found case may never get paper.
            if paper is None:
                return "skipped", None, None, None, "Not received yet"
            return "done", _VIA.get(n.received_via, "Uploaded"), _aware(n.received_on) or paper.created_at, \
                None, None
        if key == "notice_sent":
            if n.direction != "sent":
                return "skipped", None, None, None, "Not an outgoing notice"
            ev = last_ev("marked_sent")
            return ("done" if n.status != "draft" else None), None, ev.created_at if ev else None, None, None
        if key == "response_recorded":
            if not has_paper:
                return "skipped", None, None, None, _NO_PAPER
            return ("done" if n.responded_at else None), people.get(n.responded_by_user_id), n.responded_at, \
                live[0] if live else None, None
        if key == "hearings":
            if case is None:
                return "skipped", None, None, None, "No court case linked"
            return ("done" if case.disposed_on else None), "Court record", case.disposed_on, \
                case.next_hearing_date, None
        return ("done" if n.status == "closed" else None), people.get(n.closed_by_user_id), n.closed_at, None, None

    out, now_idx = [], None
    for i, st in enumerate(steps):
        t, cfg = st.get("type"), st.get("config") or {}
        kind = {"ai_task": "system", "approval": "approval"}.get(t, "task")
        key = cfg.get("notice_step") if kind == "system" else None
        who = note = due = done_at = choice = None
        state = None
        if kind == "system":
            state, who, done_at, due, note = system(key)
        elif cfg.get("paper_only") and not has_paper:
            state, note = "skipped", _NO_PAPER
        else:
            who_ids = resolved(db, notice, st)
            who = ", ".join(filter(None, (people.get(u) or _name(db, people, u) for u in who_ids))) or None
            ev = done_ev.get(st["id"])
            floor = max((r.created_at for idx, r in returned if idx <= i), default=None)
            if ev is not None and (floor is None or ev.created_at > floor):
                state, done_at = "done", ev.created_at
                choice = (ev.data or {}).get("choice")
            elif kind == "approval" and cfg.get("when_risk") and notice.risk and notice.risk not in cfg["when_risk"]:
                # an unrated case (risk None) is never waved through: it falls to the approval
                state, note = "skipped", f"Not needed for a {notice.risk}-risk case"
            elif (back := next((r for idx, r in reversed(returned) if idx == i), None)) is not None:
                note = f"Sent back: {(back.data or {}).get('note') or ''}".strip()
        if state is None:
            state = "now" if now_idx is None else "next"
            if state == "now":
                now_idx = i
        elif now_idx is not None:
            state = "next"  # after the current step nothing counts as done yet
        if kind != "system" and cfg.get("due_days") is not None and anchor is not None:
            due = _eod(anchor + timedelta(days=int(cfg["due_days"])))  # A5.12: counted from the event's date
        elif state == "now" and kind != "system" and cfg.get("sla_hours") and i and out[i - 1]["done_at"]:
            due = _aware(out[i - 1]["done_at"]) + timedelta(hours=float(cfg["sla_hours"]))
        out.append({"id": st["id"], "name": st.get("name") or "Step", "kind": kind, "notice_step": key,
                    "state": state, "who": who, "done_at": _aware(done_at) if state in ("done",) else None,
                    "due_at": _aware(due), "note": note,
                    "options": cfg.get("options") if t == "human_task" else None, "choice": choice})
    now = None
    if now_idx is not None:
        st, row = steps[now_idx], out[now_idx]
        who_ids: list[str] = []
        if row["kind"] == "system":
            action = _ACTION.get(row["notice_step"])
            can = action == "open_court" or action in allowed
        else:
            action = "complete_step" if row["kind"] == "task" else "approve_step"
            who_ids = resolved(db, notice, st)
            uid = user.id if user else None
            if row["kind"] == "task":
                can = bool(uid) and (uid in who_ids or notice.owner_user_id == uid) or "notice:update" in perms
            else:
                can = uid in who_ids if who_ids else "notice:update" in perms
        nxt = out[now_idx + 1] if now_idx + 1 < len(out) else None
        pending = None
        if nxt is not None and nxt["kind"] == "approval":
            pending = f"Then approval by {nxt['who'] or 'the team'}"
        now = {"step_id": row["id"], "action": action, "can_act": bool(can),
               "needed": _NEEDED.get(row["notice_step"]) if row["kind"] == "system"
               else (st.get("config") or {}).get("instructions"),
               "pending": pending,
               "who_ids": who_ids,  # internal: boards.workflows reads it; the response model drops it
               "blocked": _blocked(notice, row, st, who_ids, case, out[now_idx - 1] if now_idx else None)}
    return {"workflow_id": wid, "workflow_name": wname, "steps": out, "now": now,
            "in_court": now is None}  # steps exist and none is current (A5.7)


def _blocked(notice: Notice, row: dict, step: dict, who_ids: list[str], case, previous: dict | None) -> str | None:
    """Why the current step cannot move, or None. First rule that holds wins (A3.11)."""
    key = row["notice_step"]
    if key == "check_details" and notice.failed_checks:
        return "Details need checking: " + ", ".join(
            _CHECK_WORDS.get(k, k) for k in notice.failed_checks)
    if key == "assign" and notice.routed_via == "none":
        return ("No routing rule or team could take it. An admin must add a routing rule or a default "
                "team.")
    if key == "acknowledge" and notice.ack_due_at and notice.ack_due_at < utcnow():
        return f"Not acknowledged in time (due {_when(notice.ack_due_at)})."
    if row["kind"] in ("task", "approval"):
        if not who_ids:
            return "Nobody is set to do this step: the team has no lead or members."
        since = _aware(previous["done_at"]) if previous else None
        sla = float((step.get("config") or {}).get("sla_hours") or 48)
        if since is not None and utcnow() - since > timedelta(hours=sla):
            days = max((utcnow() - since).days, 1)
            return f"Waiting for {row['who'] or 'the assignee'} for {days} day{'s' if days != 1 else ''}."
    if key == "hearings" and case is not None and case.sync_state in ("stale", "failing", "not_verified"):
        last = case.last_checked_at.strftime("%d %b %Y") if case.last_checked_at else "never"
        return f"Court data is out of date (last checked {last})."
    return None


def _name(db, cache: dict, user_id: str) -> str | None:
    u = db.get(User, user_id)
    cache[user_id] = u.full_name if u else None
    return cache[user_id]


# ------------------------------------------------------------------ completing a step


def complete(db, user: User, notice: Notice, step_id: str, payload: s.StepCompleteRequest) -> None:
    """A person finishes (or sends back) the current task / approval of the opened run, or of the run
    `payload.run_id` names. Caller commits."""
    from app.notices import triggers

    perms = access.viewer_permissions(db, user)
    run = None
    if payload.run_id:
        run = triggers.get_run(db, notice, payload.run_id)
        if run.status != "open":
            raise HTTPException(409, "That run is no longer open.")
    else:
        attach(db, notice, actor_user_id=user.id)  # the first completed step freezes the pin
    db.flush()
    v = view(db, user, notice, perms=perms, allowed=set(), run=run)
    steps = v["steps"]
    idx = next((i for i, r in enumerate(steps) if r["id"] == step_id), None)
    if idx is None:
        raise HTTPException(404, "Step not found")
    now = v["now"]
    if now is None or now["step_id"] != step_id:
        raise HTTPException(409, _NOT_CURRENT)
    row = steps[idx]
    if row["kind"] == "system":
        raise HTTPException(422, "Aegis completes this step itself when it happens.")
    if not now["can_act"]:
        raise HTTPException(403, "Only the person this step is assigned to can do this.")
    note = (payload.note or "").strip() or None
    if row["kind"] == "task" and payload.decision != "done":
        raise HTTPException(422, "A task is completed with decision 'done'.")
    if row["kind"] == "approval" and payload.decision not in ("approve", "reject"):
        raise HTTPException(422, "An approval needs a decision: approve or reject.")
    choice = payload.choice if row["options"] else None
    if row["options"] and payload.decision == "done" and choice not in row["options"]:
        raise HTTPException(422, "Pick one of: " + ", ".join(row["options"]) + ".")
    extra = {"run_id": run.id} if run is not None else {}
    data = {"step_id": step_id, "step_name": row["name"], "decision": payload.decision, "note": note, **extra}
    if choice:
        data["choice"] = choice
    if payload.decision == "reject":
        if not note or len(note) < 3:
            raise HTTPException(422, "Say why you are sending it back (3 or more characters).")
        # send-back stays inside this run: the previous task of the same step list
        target = next((r for r in reversed(steps[:idx]) if r["kind"] == "task"), None)
        if target is None:
            raise HTTPException(422, "There is no earlier task to send this back to.")
        history.record(db, notice, action="notice.step_returned", kind="step_returned", actor_user_id=user.id,
                       body=f"{row['name']}: sent back to {target['name']}",
                       data={"step_id": target["id"], "from_step_id": step_id, "note": note, **extra})
    else:
        history.record(db, notice, action="notice.step_completed", kind="step_completed", actor_user_id=user.id,
                       body=f"{row['name']}: {'approved' if payload.decision == 'approve' else choice or 'done'}",
                       data=data)
        if choice:
            history.record(db, notice, action="notice.decision_recorded", kind="decision_recorded",
                           actor_user_id=user.id, body=f"Decision on {row['name']}: {choice}", data=data)
    db.flush()
    if run is not None:
        triggers.settle(db, notice, run)
    _tell_approvers(db, user, notice, perms, run)


def _tell_approvers(db, user: User, notice: Notice, perms: set[str], run=None) -> None:
    """Each resolved approver hears once that an approval is waiting (again after a send-back)."""
    v = view(db, user, notice, perms=perms, allowed=set(), run=run)
    now = v["now"]
    if now is None or now["action"] != "approve_step":
        return
    step = next(st for st in (run.steps if run is not None else notice.workflow_steps) or []
                if st["id"] == now["step_id"])
    rid = run.id if run is not None else None
    rounds = str(_count(db, notice, "step_returned", rid))
    for uid in resolved(db, notice, step):
        notify_once(db, org_id=notice.org_id, user_id=uid, event_type="notice.approval_requested",
                    subject=f"Approval needed: {notice.ref}",
                    body=f"{notice.ref}: {notice.subject or 'a notice'} needs your approval ({step.get('name')}).",
                    key={"notice_id": notice.id, "step_id": step["id"], "round": rounds,
                         "link": f"/notices/{notice.id}", **({"run_id": rid} if rid else {})})

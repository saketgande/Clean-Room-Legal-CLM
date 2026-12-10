"""The notice case tracker (spec 018 A2.3, option C). Guards: the builder refuses what a notice cannot
track, the tracker is worked out from the notice's own facts, only the right person moves a task or
approval, and a pin never changes once a step has been completed."""

import asyncio
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.core.database import utcnow
from app.notices import schemas as s
from app.notices import workflow as tracker
from app.notices.models import NoticeEvent
from app.workflows import service as wf
from app.workflows.builtin import seed_builtin_flows
from tests import test_notice_actions as _base

env = _base.env


def _flow(env, name, *, who="them", conds=None, steps=None, **kw):
    steps = steps if steps is not None else [{"type": "ai_task", "name": "Received", "config": {"notice_step": "received"}}]
    criteria = {"used_for": [{"form": "notice", "agreement_type": who}], "conditions": conds or []}
    return wf.create_flow(env.db, actor=env.admin, payload={"name": name, "criteria": criteria, "steps": steps, **kw})


def _raises(code, fn, *a, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*a, **kw)
    assert e.value.status_code == code, e.value.detail
    return e.value.detail


def _view(env, n, user=None):
    return tracker.view(env.db, user or env.admin, n, perms=set(_base.ALL), allowed={"acknowledge", "close"})


def _states(v):
    return [(r["name"], r["state"]) for r in v["steps"]]


def _complete(env, n, step_id, user=None, **kw):
    kw.setdefault("choice", "Reply")  # the starter's Decide response is a decision (A5.12); ignored elsewhere
    tracker.complete(env.db, user or env.admin, n, step_id, s.StepCompleteRequest(**kw))
    env.db.flush()


def _starter(env):
    seed_builtin_flows(env.db, org_id=env.org, actor_id=env.admin.id)
    return next(f for f in wf.list_flows(env.db, org_id=env.org) if f.name == "Notice — filed against us")


def _paper(env, n):
    """A live notice-kind deadline = a paper notice to answer; without one the reply steps are skipped (A5.7)."""
    from app.notices.models import NoticeDeadline

    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="notice", due_date=date.today() + timedelta(days=9),
                              source_kind="person", source_label="x"))
    env.db.flush()
    return n


def _at_reply(env, **kw):
    t = env.team([env.admin, env.person()])
    n = env.notice(owner_user_id=env.admin.id, team_id=t.id, acknowledged_at=utcnow(), **kw)
    return _paper(env, n), t


# --- builder rules ---------------------------------------------------------------

def test_builder_accepts_a_notice_workflow_and_refuses_what_a_notice_cannot_track(env):
    ok = _flow(env, "Mine", who="us")
    assert ok.criteria["used_for"] == [{"form": "notice", "agreement_type": "us"}]
    bad_steps = {
        "a clause step": [{"type": "clm_draft", "name": "Draft"}],
        "no notice_step": [{"type": "ai_task", "name": "Sys"}],
        "unknown key": [{"type": "ai_task", "name": "Sys", "config": {"notice_step": "nope"}}],
        "an agent": [{"type": "ai_task", "name": "Sys", "config": {"notice_step": "close", "agent": "x"}}],
        "parallel": [{"type": "human_task", "name": "A"}, {"type": "human_task", "name": "B", "parallel": True}],
        "only when": [{"type": "human_task", "name": "A", "cond": {"field": "x", "op": "eq", "value": 1}}],
        "empty": [],
    }
    for label, steps in bad_steps.items():
        _raises(422, _flow, env, f"Bad {label}", who="them", steps=steps)
    cat = env.entity_and_category()[1]
    _raises(422, _flow, env, "Cond", conds=[{"field": "value", "op": "under", "value": 1}])
    _raises(422, _flow, env, "Cat", conds=[{"field": "category", "op": "is", "value": "missing"}])
    _raises(422, _flow, env, "Who", who="everyone")
    assert _flow(env, "Good cat", who="them", conds=[{"field": "category", "op": "is", "value": cat.key}])
    _raises(409, _flow, env, "Clash", who="us")


def test_start_flow_refuses_a_notice_workflow_and_the_catalog_skips_it(env):
    from app.intake.flow_agent import flow_catalog

    f = _flow(env, "Notice only")
    assert f.id not in {c["id"] for c in flow_catalog(env.db, env.org)}
    _raises(422, lambda: asyncio.run(wf.start_flow(env.db, actor=env.admin, request=None, flow=f)))


def test_seed_adds_both_starters_once(env):
    first = seed_builtin_flows(env.db, org_id=env.org, actor_id=env.admin.id)
    names = {f.name for f in wf.list_flows(env.db, org_id=env.org)}
    assert {"Notice — filed against us", "Notice — filed by us"} <= names and first >= 0
    assert seed_builtin_flows(env.db, org_id=env.org, actor_id=env.admin.id) == 0


# --- selection and pinning -------------------------------------------------------

def test_selection_prefers_who_then_category_and_pin_freezes_after_a_completed_step(env):
    _ent, cat = env.entity_and_category()
    either = _flow(env, "Either", who="")
    them = _flow(env, "Them", who="them")
    narrow = _flow(env, "Them cat", who="them", conds=[{"field": "category", "op": "is", "value": cat.key}])
    pick = lambda who, key: wf.select_notice_flow(env.db, org_id=env.org, raised_by=who, category_key=key)
    assert pick("us", None).id == either.id and pick("them", None).id == them.id
    assert pick("them", cat.key).id == narrow.id
    n = env.notice(owner_user_id=env.admin.id, raised_by="them")
    tracker.attach(env.db, n)
    env.db.flush()
    assert n.workflow_id == them.id and "workflow_set" in _base._kinds(env, n)
    n.category_id = cat.id
    tracker.attach(env.db, n)
    assert n.workflow_id == narrow.id
    env.db.add(NoticeEvent(org_id=env.org, notice_id=n.id, kind="step_completed", body="x", data={"step_id": "z"}))
    env.db.flush()
    n.category_id = None
    tracker.attach(env.db, n)
    assert n.workflow_id == narrow.id


def test_no_notice_workflow_gives_the_empty_view(env):
    v = _view(env, env.notice(owner_user_id=env.admin.id))
    assert v["steps"] == [] and v["now"] is None and v["workflow_id"] is None


# --- every system step's rule ----------------------------------------------------

def test_system_steps_done_and_skipped_from_the_notice_facts(env):
    _starter(env)
    n = env.notice(owner_user_id=env.admin.id, review_state="needs_review")
    v = _view(env, n)
    st = dict(_states(v))
    assert st["Received"] == "done" and st["AI reads"] == "skipped" and st["Check details"] == "now"
    assert v["now"]["action"] == "review" and v["now"]["can_act"] is False  # not in allowed_actions here
    assert next(r for r in v["steps"] if r["name"] == "AI reads")["note"] == "No document to read"
    n.review_state = "reviewed"
    assert _view(env, n)["now"]["action"] == "acknowledge"
    n.acknowledged_at = utcnow()
    _paper(env, n)
    v = _view(env, n)
    assert v["now"]["action"] == "complete_step" and v["now"]["can_act"] is True
    assert dict(_states(v))["File / send reply"] == "next"


def test_outgoing_flow_skips_for_received_and_hearings_without_a_case(env):
    from app.workflows.builtin import seed_builtin_flows as seed

    seed(env.db, org_id=env.org, actor_id=env.admin.id)
    n = env.notice(owner_user_id=env.admin.id, raised_by="us", direction="sent", status="draft",
                   acknowledged_at=utcnow())
    v = _view(env, n)
    assert v["workflow_name"] == "Notice — filed by us"
    assert v["now"]["action"] == "complete_step"
    n.direction = "received"
    _paper(env, n)
    assert next(r for r in _view(env, n)["steps"] if r["name"] == "Send notice")["state"] == "next"


# --- tasks and approvals ---------------------------------------------------------

def test_task_then_approval_then_the_notice_moves_on(env):
    _starter(env)
    n, _t = _at_reply(env)
    v = _view(env, n)
    task, approval = v["steps"][6], v["steps"][7]
    _raises(409, _complete, env, n, approval["id"], decision="approve")
    _raises(404, _complete, env, n, "nope")
    _raises(422, _complete, env, n, task["id"], decision="approve")
    _complete(env, n, task["id"], decision="done")
    v = _view(env, n)
    assert v["now"]["step_id"] == approval["id"] and v["now"]["action"] == "approve_step"
    assert v["now"]["can_act"] is True
    assert v["steps"][6]["state"] == "done" and v["steps"][6]["done_at"] is not None
    assert v["steps"][7]["due_at"] is not None  # previous done time + 24h
    _raises(422, _complete, env, n, approval["id"], decision="done")
    _complete(env, n, approval["id"], decision="approve")
    assert _view(env, n)["now"]["step_id"] == v["steps"][8]["id"]  # "File / send reply": the notice's own
    _raises(422, _complete, env, n, v["steps"][8]["id"], decision="done")
    kinds = _base._kinds(env, n)
    assert kinds.count("step_completed") == 2 and _base._audited(env, n, "notice.step_completed") == 2


def test_reject_sends_back_to_the_earlier_task_and_needs_a_reason(env):
    _starter(env)
    n, _t = _at_reply(env)
    v = _view(env, n)
    task, approval = v["steps"][6]["id"], v["steps"][7]["id"]
    _complete(env, n, task)
    _raises(422, _complete, env, n, approval, decision="reject", note="no")
    _complete(env, n, approval, decision="reject", note="Cite the clause")
    v = _view(env, n)
    assert v["now"]["step_id"] == task and v["steps"][6]["note"] == "Sent back: Cite the clause"
    assert "step_returned" in _base._kinds(env, n)
    _complete(env, n, task)
    assert _view(env, n)["now"]["step_id"] == approval  # approval asked again after the rework


def test_reject_with_no_earlier_task_is_refused(env):
    steps = [{"type": "ai_task", "name": "Recorded", "config": {"notice_step": "received"}},
             {"type": "approval", "name": "Sign off", "config": {"assign_by": "Auto — team head"}}]
    _flow(env, "Approval only", steps=steps)
    t = env.team([env.admin])
    n = env.notice(owner_user_id=env.admin.id, team_id=t.id)
    step = _view(env, n)["now"]["step_id"]
    _raises(422, _complete, env, n, step, decision="reject", note="not ok at all")


def test_who_may_act_lead_member_and_fallback(env):
    _starter(env)
    lead, member, outsider = env.person(), env.person(), env.person()
    from app.intake.models import IntakeTeamMember

    t = env.team([lead, member])
    env.db.query(IntakeTeamMember).filter_by(team_id=t.id, user_id=lead.id).one().is_lead = True
    env.db.flush()
    n = _paper(env, env.notice(owner_user_id=env.admin.id, team_id=t.id, acknowledged_at=utcnow()))
    v = _view(env, n)
    task, approval = v["steps"][6]["id"], v["steps"][7]["id"]
    _complete(env, n, task)
    # the seeded approval is for the team head: the lead may, a plain member may not
    assert _view(env, n, lead)["now"]["can_act"] is True
    assert _view(env, n, member)["now"]["can_act"] is False
    perms = {"notice:assigned"}
    assert tracker.view(env.db, outsider, n, perms=perms, allowed=set())["now"]["can_act"] is False
    _raises(403, _complete, env, n, approval, member, decision="approve")
    # nobody resolves (a team with no members): holders of notice:update may decide
    empty = env.team([])
    n.team_id = empty.id
    assert _view(env, n)["now"]["can_act"] is True
    assert tracker.view(env.db, outsider, n, perms=perms, allowed=set())["now"]["can_act"] is False


def test_task_can_act_is_the_owner_or_update_holder_only(env):
    _starter(env)
    n, _t = _at_reply(env)
    other = env.person()
    v = tracker.view(env.db, other, n, perms={"notice:assigned"}, allowed=set())
    assert v["now"]["action"] == "complete_step" and v["now"]["can_act"] is False
    task = v["now"]["step_id"]
    env.perms["value"] = {"notice:assigned"}
    _raises(403, _complete, env, n, task, other)


def test_approver_is_notified_once_per_round(env):
    from app.notifications.models import Notification

    _starter(env)
    lead = env.person()
    from app.intake.models import IntakeTeamMember

    t = env.team([lead])
    env.db.query(IntakeTeamMember).filter_by(team_id=t.id).one().is_lead = True
    env.db.flush()
    n = _paper(env, env.notice(owner_user_id=env.admin.id, team_id=t.id, acknowledged_at=utcnow()))
    v = _view(env, n)
    task, approval = v["steps"][6]["id"], v["steps"][7]["id"]
    count = lambda: env.db.query(Notification).filter_by(
        user_id=lead.id, event_type="notice.approval_requested").count()
    _complete(env, n, task)
    tracker._tell_approvers(env.db, env.admin, n, set(_base.ALL))  # a repeat is a no-op
    assert count() == 1
    _complete(env, n, approval, lead, decision="reject", note="Rework this")
    _complete(env, n, task)
    assert count() == 2


# --- A3: paper notice, decided cases, needed / pending / blocked ---------------------

def _row(v, name):
    return next(r for r in v["steps"] if r["name"] == name)


def test_paper_notice_step_is_done_with_a_file_and_skipped_without_never_blocking(env):
    """A court-found case may never get paper: the step is skipped with a note, and the current step moves on."""
    _starter(env)
    bare = env.notice(owner_user_id=env.admin.id, acknowledged_at=utcnow())
    row = _row(_view(env, bare), "Paper notice")
    assert (row["state"], row["note"]) == ("skipped", "Not received yet")
    filed = env.with_file(received_via="courier", received_on=utcnow().date(), owner_user_id=env.admin.id,
                          acknowledged_at=utcnow())
    row = _row(_view(env, filed), "Paper notice")
    assert (row["state"], row["who"]) == ("done", "Courier") and row["done_at"] is not None
    assert tracker.NOTICE_STEP_KEYS.index("paper_notice") == tracker.NOTICE_STEP_KEYS.index("acknowledge") + 1


def test_a_decided_case_has_no_tracker_and_attach_does_nothing(env):
    _starter(env)
    n = env.notice(status="closed", closure_reason="decided")
    assert _view(env, n) == {"workflow_id": None, "workflow_name": None, "steps": [], "now": None}
    tracker.attach(env.db, n)
    assert n.workflow_id is None
    live = env.notice()
    tracker.attach(env.db, live)
    assert live.workflow_id is not None


def test_now_says_what_is_needed_what_follows_and_why_it_is_blocked(env):
    _starter(env)
    n = env.notice(review_state="needs_review", failed_checks=["category", "deadline"])
    now = _view(env, n)["now"]
    assert now["needed"] == "Check what Aegis read and confirm the category."
    assert now["blocked"] == "Details need checking: no category set, no deadline counted"
    n.review_state, n.failed_checks = "passed", []
    assert _view(env, n)["now"]["needed"] == "An owner for this case."
    n.routed_via = "none"
    assert _view(env, n)["now"]["blocked"].startswith("No routing rule or team could take it.")
    t = env.team([env.admin])
    n.owner_user_id, n.team_id, n.routed_via = env.admin.id, t.id, "rotation"
    n.ack_due_at = utcnow() - timedelta(hours=1)
    assert _view(env, n)["now"]["blocked"].startswith("Not acknowledged in time (due ")
    n.acknowledged_at = utcnow()
    _paper(env, n)
    now = _view(env, n)["now"]  # Decide response: a task, then an approval after it
    assert now["needed"].startswith("Decide how to respond") and now["pending"].startswith("Then approval by ")
    assert now["blocked"] is None


def test_a_task_nobody_can_do_and_a_slow_one_are_blocked_with_a_reason(env):
    steps = [{"type": "ai_task", "name": "Received", "config": {"notice_step": "received"}},
             {"type": "human_task", "name": "Prepare", "config": {"assign_by": "The notice owner", "sla_hours": 24}},
             {"type": "approval", "name": "Sign off", "config": {"assign_by": "Auto — team head"}}]
    _flow(env, "Slow and empty", steps=steps)
    empty = env.team([])
    n = env.notice(team_id=empty.id)  # no owner: the task resolves to nobody
    assert "Nobody is set to do this step" in _view(env, n)["now"]["blocked"]
    n.owner_user_id = env.admin.id
    assert _view(env, n)["now"]["blocked"] is None  # the first step finished just now: inside the SLA
    n.created_at = utcnow() - timedelta(days=3)  # "Received" is done at creation: the task waited 3 days
    blocked = _view(env, n)["now"]["blocked"]
    assert blocked.startswith("Waiting for ") and "3 days" in blocked


def test_hearings_step_blocked_when_court_data_is_stale(env):
    from app.notices.court.models import CourtCase

    steps = [{"type": "ai_task", "name": "Hearings", "config": {"notice_step": "hearings"}}]
    _flow(env, "Hearings only", steps=steps)
    case = CourtCase(org_id=env.org, provider_case_id="H" * 16, is_official_cnr=False, sync_state="stale",
                     last_checked_at=utcnow())
    env.db.add(case)
    env.db.flush()
    n = env.notice(court_case_id=case.id)
    assert _view(env, n)["now"]["blocked"].startswith("Court data is out of date (last checked ")
    case.sync_state = "ok"
    assert _view(env, n)["now"]["blocked"] is None

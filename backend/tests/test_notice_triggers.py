"""Notice workflows that start on events and their runs (spec 018 A5.12-A5.13).

Failure modes guarded: an event firing twice, a run invented where no workflow matches, a decision saved with
no (or a made-up) choice, an unrated case waved past an approval meant for risky ones, due dates counted from
the wrong day, a send-back that jumps into another run, a hearing moved or a case closed leaving live runs,
and a builder that saves steps a run cannot follow. Service level, one rolled-back transaction."""

from datetime import timedelta

import pytest

from app.core.database import new_uuid, utcnow
from app.notices import departments, triggers
from app.notices import schemas as s
from app.notices import workflow as tracker
from app.notices.models import NoticeEvent, NoticeRun
from app.workflows import service as wf
from tests import test_notice_actions as _base
from tests.test_notice_workflow import _raises

env = _base.env
DEPT = departments.department_options()[0]


def _task(name, **cfg):
    return {"type": "human_task", "name": name, "config": cfg}


def _appr(name, **cfg):
    return {"type": "approval", "name": name, "config": cfg}


def _wf(env, trigger, steps, *, who="", conds=None, **crit):
    criteria = {"used_for": [{"form": "notice", "agreement_type": who}], "conditions": conds or [],
                "trigger": trigger, **crit}
    return wf.create_flow(env.db, actor=env.admin, payload={
        "name": f"{trigger} {new_uuid()[:6]}", "criteria": criteria, "steps": steps})


def _notice(env, **kw):
    return env.notice(owner_user_id=env.admin.id, **kw)


def _run(env, n, trigger="ruling_against", ref=None, anchor=None):
    ref = ref or new_uuid()
    return triggers.fire(env.db, n, trigger, ref=ref, anchor=anchor or utcnow().date())


def _view(env, n, run, user=None):
    return tracker.view(env.db, user or env.admin, n, perms=set(_base.ALL), allowed=set(), run=run)


def _done(env, n, run, step_id, user=None, **kw):
    tracker.complete(env.db, user or env.admin, n, step_id, s.StepCompleteRequest(run_id=run.id, **kw))
    env.db.flush()


def _states(v):
    return [(r["name"], r["state"]) for r in v["steps"]]


# --- builder ---------------------------------------------------------------------

@pytest.mark.parametrize("trigger,steps,crit", [
    ("ruling_against", [{"type": "ai_task", "name": "Sys", "config": {"notice_step": "close"}}], {}),
    ("ruling_against", [_task("A", options=["Only one"])], {}),
    ("ruling_against", [_task("A", options=list("abcdefg"))], {}),
    ("ruling_against", [_task("A", options=["Yes", "yes"])], {}),
    ("ruling_against", [_appr("A", options=["Yes", "No"])], {}),
    ("ruling_against", [_task("A", due_days=366)], {}),
    ("ruling_against", [_task("A", due_days=-61)], {}),
    ("ruling_against", [_task("A", due_days="3")], {}),
    ("ruling_against", [_appr("A", when_risk=["severe"])], {}),
    ("ruling_against", [_task("A", when_risk=["high"])], {}),
    ("ruling_against", [_task("A", paper_only=True)], {}),
    ("hearing_upcoming", [_task("A")], {"trigger_days": 31}),
    ("hearing_upcoming", [_task("A")], {"trigger_days": 0}),
    ("nonsense", [_task("A")], {}),
])
def test_builder_refuses_steps_a_run_cannot_follow(env, trigger, steps, crit):
    """ai_task outside opened, options outside 2-6 / duplicated / on an approval, due_days out of -60..365,
    when_risk values or on a task, paper_only outside opened, trigger_days outside 1-30: all 422."""
    _raises(422, _wf, env, trigger, steps, **crit)


def test_builder_accepts_the_rules_and_stores_trigger_and_days(env):
    ok = _wf(env, "hearing_upcoming", [_task("Brief", due_days=-3, options=["A", "B"]),
                                       _appr("OK", when_risk=[], due_days=365)], trigger_days=5,
             conds=[{"field": "department", "op": "is", "value": DEPT}, {"field": "risk", "op": "is_not",
                                                                         "value": "low"}])
    assert ok.criteria["trigger"] == "hearing_upcoming" and ok.criteria["trigger_days"] == 5
    only = _wf(env, "settlement_offer", [_task("A")])
    assert "trigger_days" not in only.criteria
    _raises(422, _wf, env, "ruling_against", [_task("A")], conds=[{"field": "department", "op": "is", "value": "No"}])
    _raises(422, _wf, env, "ruling_against", [_task("A")], conds=[{"field": "risk", "op": "is", "value": "x"}])


def test_two_workflows_for_different_events_do_not_clash(env):
    """The 409 'same type and conditions' rule must not stop one case having a hearing and a ruling workflow."""
    _wf(env, "ruling_against", [_task("A")])
    _wf(env, "settlement_offer", [_task("A")])
    _raises(409, _wf, env, "ruling_against", [_task("B")])


def test_selection_is_per_trigger_with_department_and_risk_conditions(env):
    """A ruling workflow is never chosen at case-opened, and a department / risk condition narrows it."""
    plain = _wf(env, "ruling_against", [_task("A")])
    narrow = _wf(env, "ruling_against", [_task("B")], conds=[{"field": "risk", "op": "is", "value": "high"},
                                                           {"field": "department", "op": "is", "value": DEPT}])
    pick = lambda **kw: wf.select_notice_flow(env.db, org_id=env.org, raised_by="them", category_key=None, **kw)
    assert pick(trigger="ruling_against").id == plain.id
    assert pick(trigger="ruling_against", risk="high", department=DEPT).id == narrow.id
    assert pick(trigger="ruling_against", risk="high", department="Other").id == plain.id
    assert pick(trigger="settlement_offer") is None
    assert pick().id != plain.id if pick() else True


# --- firing ----------------------------------------------------------------------

def test_an_event_fires_once_and_no_workflow_means_no_run(env):
    """The unique (notice, trigger, ref) makes a repeated event a no-op; with no matching workflow nothing is
    created and nothing is said on the timeline."""
    n = _notice(env)
    assert _run(env, n, "order_direction") is None
    assert "run_started" not in _base._kinds(env, n)
    _wf(env, "order_direction", [_task("Act")])
    first = _run(env, n, "order_direction", ref="d1")
    assert first is not None and first.status == "open" and first.workflow_name
    assert _run(env, n, "order_direction", ref="d1") is None
    assert _run(env, n, "order_direction", ref="d2") is not None
    assert env.db.query(NoticeRun).filter_by(notice_id=n.id).count() == 2
    env.db.flush()
    assert env.db.query(NoticeEvent).filter_by(notice_id=n.id, kind="run_started").count() == 2


def test_a_closed_case_starts_nothing(env):
    """A closed case has no live work: firing on it is a no-op."""
    _wf(env, "order_direction", [_task("Act")])
    assert _run(env, _notice(env, status="closed", closure_reason="closed", closed_at=utcnow()),
                "order_direction") is None


def test_labels_name_the_event(env):
    """The run's label is what the case file shows: the date of the hearing / ruling / offer."""
    _wf(env, "ruling_against", [_task("A")])
    n = _notice(env)
    run = _run(env, n, anchor=utcnow().date().replace(month=12, day=4))
    assert triggers.label(env.db, run) == "Ruling on 4 Dec"


# --- steps -----------------------------------------------------------------------

def test_a_decision_needs_one_of_its_choices(env):
    """A decision step with no choice, or one it never offered, must not be saved as done."""
    _wf(env, "ruling_against", [_task("Decide", options=["Appeal", "Accept"]), _task("After")])
    n = _notice(env)
    run = _run(env, n)
    step = _view(env, n, run)["steps"][0]
    assert step["options"] == ["Appeal", "Accept"]
    _raises(422, _done, env, n, run, step["id"])
    _raises(422, _done, env, n, run, step["id"], choice="Maybe")
    _done(env, n, run, step["id"], choice="Appeal")
    v = _view(env, n, run)
    assert v["steps"][0]["choice"] == "Appeal" and v["now"]["step_id"] != step["id"]
    kinds = _base._kinds(env, n)
    assert "decision_recorded" in kinds and "step_completed" in kinds


def test_when_risk_skips_but_never_for_an_unrated_case(env):
    """An approval meant for high risk is skipped for a low one; an unrated case falls to the approval."""
    _wf(env, "ruling_against", [_task("Look"), _appr("Approve", when_risk=["high"])])
    low, none, high = _notice(env, risk="low"), _notice(env), _notice(env, risk="high")
    for n, expect in ((low, "skipped"), (none, "next"), (high, "next")):
        run = _run(env, n)
        _done(env, n, run, _view(env, n, run)["steps"][0]["id"])
        v = _view(env, n, run)
        assert dict(_states(v))["Approve"] == (expect if expect == "skipped" else "now"), n.risk
    assert env.db.query(NoticeRun).filter_by(notice_id=low.id).one().status == "done"  # nothing left: run done
    assert env.db.query(NoticeRun).filter_by(notice_id=none.id).one().status == "open"


def test_due_days_count_from_the_anchor(env):
    """Due dates are the event's date plus due_days (negative = before), at the end of that day."""
    _wf(env, "hearing_upcoming", [_task("Brief", due_days=-3), _task("Later", due_days=10), _task("Sla")])
    n = _notice(env)
    anchor = utcnow().date() + timedelta(days=20)
    run = _run(env, n, "hearing_upcoming", anchor=anchor)
    v = _view(env, n, run)
    assert v["steps"][0]["due_at"].date() == anchor - timedelta(days=3)
    assert v["steps"][1]["due_at"].date() == anchor + timedelta(days=10)
    assert v["steps"][2]["due_at"] is None


def test_the_business_contact_is_the_assignee(env):
    """'The business contact' resolves to the case file's contact; with none set nobody resolves and the step
    says so rather than falling to the owner."""
    _wf(env, "settlement_offer", [_task("Ask", assign_by="The business contact")])
    contact = env.person()
    n = _notice(env, business_contact_user_id=contact.id)
    run = _run(env, n, "settlement_offer")
    assert _view(env, n, run, contact)["now"]["who_ids"] == [contact.id]
    bare = _notice(env)
    run2 = _run(env, bare, "settlement_offer")
    now = _view(env, bare, run2)["now"]
    assert now["who_ids"] == [] and "Nobody is set" in now["blocked"]


def test_send_back_stays_inside_the_run(env):
    """Rejecting an approval sends it to the previous task of the same run, and the opened pin never sees it."""
    _wf(env, "ruling_against", [_task("Draft"), _appr("Check", assign_by="specific person",
                                                       assignee_user_id=None)])
    n = _notice(env)
    # a second run on the same case with the same step ids must not interfere
    run_a, run_b = _run(env, n), _run(env, n)
    ids = [r["id"] for r in _view(env, n, run_a)["steps"]]
    _done(env, n, run_a, ids[0])
    _done(env, n, run_a, ids[1], decision="reject", note="Cite the clause")
    va, vb = _view(env, n, run_a), _view(env, n, run_b)
    assert dict(_states(va))["Draft"] == "now" and "Sent back" in va["steps"][0]["note"]
    assert dict(_states(vb))["Draft"] == "now" and vb["steps"][0]["note"] is None
    assert all((e.data or {}).get("run_id") for e in env.db.query(NoticeEvent).filter(
        NoticeEvent.notice_id == n.id, NoticeEvent.kind.in_(["step_completed", "step_returned"])))
    assert tracker.view(env.db, env.admin, n, perms=set(_base.ALL), allowed=set())["steps"] == []


def test_a_finished_run_cannot_be_completed_again(env):
    """Completing on a done run is a 409, not a silent second completion."""
    _wf(env, "ruling_against", [_task("Only")])
    n = _notice(env)
    run = _run(env, n)
    step = _view(env, n, run)["steps"][0]["id"]
    _done(env, n, run, step)
    assert run.status == "done"
    _raises(409, _done, env, n, run, step)
    _raises(404, tracker.complete, env.db, env.admin, n, step, s.StepCompleteRequest(run_id=new_uuid()))


# --- ending ----------------------------------------------------------------------

def test_closing_the_case_cancels_open_runs_and_keeps_their_history(env):
    """A run left open on a closed case would keep showing tasks nobody can do."""
    _wf(env, "ruling_against", [_task("A"), _task("B")])
    n = _notice(env)
    run = _run(env, n)
    _done(env, n, run, _view(env, n, run)["steps"][0]["id"])
    env.svc.close(env.admin, n.id, s.NoteRequest())
    env.db.refresh(run)
    assert run.status == "cancelled" and run.closed_at is not None
    detail = env.svc.get_detail(env.admin, n.id)
    out = detail.runs[0]
    assert out.status == "cancelled" and out.now is None and out.steps[0].state == "done"


def test_cancel_open_can_target_one_event(env):
    """A moved hearing cancels only its own run."""
    _wf(env, "hearing_upcoming", [_task("A")])
    n = _notice(env)
    a, b = _run(env, n, "hearing_upcoming", ref="h1"), _run(env, n, "hearing_upcoming", ref="h2")
    assert triggers.cancel_open(env.db, n, "moved", trigger="hearing_upcoming", ref="h1") == 1
    assert (a.status, b.status) == ("cancelled", "open")


def test_runs_list_open_first_then_the_last_twenty_finished(env):
    """The case file lists open runs, then at most 20 done / cancelled ones."""
    _wf(env, "settlement_offer", [_task("A")])
    n = _notice(env)
    for i in range(23):
        r = _run(env, n, "settlement_offer", ref=f"e{i}")
        r.status, r.closed_at = "cancelled", utcnow() + timedelta(seconds=i)
    live = _run(env, n, "settlement_offer", ref="live")
    out = triggers.runs_for(env.db, env.admin, n, set(_base.ALL))
    assert len(out) == 21 and out[0]["id"] == live.id and out[0]["status"] == "open"


def test_approvers_are_told_once_per_step_with_the_run_in_the_key(env):
    """The approval notice is per run: a second run's approval is a new notice, a repeat is not."""
    from app.notifications.models import Notification

    lead = env.person()
    team = env.team([lead])
    from app.intake.models import IntakeTeamMember

    env.db.query(IntakeTeamMember).filter_by(team_id=team.id).update({"is_lead": True})
    _wf(env, "ruling_against", [_appr("Approve", assign_by="Team head")])
    n = _notice(env, team_id=team.id)
    run_a, run_b = _run(env, n), _run(env, n)
    tracker._tell_approvers(env.db, None, n, set(), run_a)
    count = lambda: env.db.query(Notification).filter_by(user_id=lead.id, event_type="notice.approval_requested").count()
    assert count() == 2  # one per run (each fire told the approver once; the repeat above added none)
    tracker._tell_approvers(env.db, None, n, set(), run_b)
    assert count() == 2

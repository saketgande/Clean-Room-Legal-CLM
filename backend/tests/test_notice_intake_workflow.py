"""The shortened "case opened" workflow (spec 018 A5.7).

Failure modes guarded: a court-found case with no paper stuck for ever on "Decide response", the tracker
never saying the intake is over (`in_court`), a skipped step becoming "now", a paper notice losing its
reply steps, the starters still carrying hearings / close steps, and `paper_only` accepted on a system step."""


from app.core.database import utcnow
from app.workflows.builtin import BUILTIN_FLOWS
from tests import test_notice_actions as _base
from tests.test_notice_workflow import _at_reply, _flow, _raises, _starter, _states, _view

env = _base.env


def _court_found(env, **kw):
    _starter(env)
    t = env.team([env.admin, env.person()])
    return env.notice(owner_user_id=env.admin.id, team_id=t.id, acknowledged_at=utcnow(), source="discovery", **kw)


def test_a_court_found_case_by_us_reaches_in_court_after_acknowledge(env):
    """No paper means no notice to prepare, approve or send: the tracker must end, not wait for ever."""
    v = _view(env, _court_found(env, raised_by="us"))
    assert v["in_court"] is True and v["now"] is None


def test_a_court_found_case_against_us_still_engages_counsel(env):
    """D7: a new case against us gets Engage counsel (then Approve strategy) even with no paper; the reply
    steps are skipped, and an unrated case does not skip the strategy approval."""
    v = _view(env, _court_found(env))
    st = dict(_states(v))
    assert v["in_court"] is False and v["now"]["step_id"] == next(
        r["id"] for r in v["steps"] if r["name"] == "Engage counsel")
    assert st["Approve strategy"] == "next"
    for name in ("Paper notice", "Decide response", "Approve response", "File / send reply"):
        assert st[name] == "skipped"
    assert next(r for r in v["steps"] if r["name"] == "Decide response")["note"] == "No paper notice to answer"


def test_a_paper_notice_still_waits_on_decide_approve_and_file(env):
    """The shortening is only for cases with no paper: a real notice keeps its reply steps."""
    _starter(env)
    n, _t = _at_reply(env)
    v = _view(env, n)
    assert v["in_court"] is False and v["now"]["action"] == "complete_step"
    assert dict(_states(v))["Decide response"] == "now"
    assert [r["name"] for r in v["steps"]][-5:-2] == ["Decide response", "Approve response", "File / send reply"]


def test_before_acknowledge_the_intake_is_not_in_court(env):
    """`in_court` means the intake is finished, not merely that no paper exists."""
    _starter(env)
    n = env.notice(owner_user_id=env.admin.id, source="discovery")
    v = _view(env, n)
    assert v["now"] is not None and v["in_court"] is False


def test_the_starters_have_no_hearings_or_close_steps_and_mark_paper_only(env):
    """Hearings are tracked by the case file now, and closing is its own action."""
    flows = {f["name"]: f for f in BUILTIN_FLOWS if f["name"].startswith("Notice —")}
    assert len(flows) == 2
    for f in flows.values():
        keys = [(st.get("config") or {}).get("notice_step") for st in f["steps"]]
        assert "hearings" not in keys and "close" not in keys
        # the reply steps are paper-bound; the D7 steps for a new case against us are not
        assert all(st["config"].get("paper_only") for st in f["steps"]
                   if st["type"] in ("human_task", "approval") and st["name"] not in ("Engage counsel", "Approve strategy"))
    assert [st["name"] for st in flows["Notice — filed by us"]["steps"]][-4:] == [
        "Prepare notice", "Approve notice", "Send notice", "Their reply"]


def test_paper_only_is_a_yes_no_on_tasks_and_approvals_never_a_system_step(env):
    """A system step has no person to skip; a non-boolean is a typo the tracker would read as true."""
    sys_step = {"type": "ai_task", "name": "Received", "config": {"notice_step": "received", "paper_only": True}}
    _raises(422, _flow, env, "Bad paper-only", steps=[sys_step])
    task = {"type": "human_task", "name": "Decide", "config": {"paper_only": "yes"}}
    _raises(422, _flow, env, "Bad value", steps=[sys_step | {"config": {"notice_step": "received"}}, task])
    ok = {"type": "human_task", "name": "Decide", "config": {"paper_only": True}}
    flow = _flow(env, "Good paper-only", steps=[
        {"type": "ai_task", "name": "Received", "config": {"notice_step": "received"}}, ok])
    assert flow.steps[1]["config"]["paper_only"] is True

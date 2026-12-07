"""Where notice workflows start, and the screens that read them (spec 018 A5.13, A5.15).

Failure modes guarded: an order, a ruling against us or a settlement offer that starts no workflow (or starts it
twice), a ruling in our favour that does, a daily tick that misses a hearing it should catch up on, fires one
twice, fires outside the window or makes an AI call, a hearing moved while its run stays live, a settlement
offer open to a bystander, a decision saved over HTTP with no choice, and My week missing the step that is
waiting for the person looking at it. Service level plus the real router for the permission gates."""

from datetime import timedelta

from app.core.audit import AuditLog
from app.notices import boards, deadlines, hearings, triggers
from app.notices import schemas as s
from app.notices.case_status import local_today
from app.notices.court.models import CourtCase, CourtCaseOrder
from app.notices.models import NoticeEvent, NoticeHearing, NoticeRun
from tests import test_notice_actions as _base
from tests import test_notice_visibility as _vis
from tests.test_notice_deadlines import _facts
from tests.test_notice_hearings import _day, _linked
from tests.test_notice_triggers import DEPT, _appr, _notice, _states, _task, _view, _wf
from tests.test_notice_visibility import HR, _team

env = _base.env
web = _vis.env  # the HTTP fixture: the real router with the caller swapped in
TODAY = local_today()


def _runs(env, n, trigger=None):
    env.db.flush()
    q = env.db.query(NoticeRun).filter_by(notice_id=n.id)
    return q.filter_by(trigger=trigger).all() if trigger else q.all()


def _hearing(env, n, day, **kw):
    h = NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=day, source="person", **kw)
    env.db.add(h)
    env.db.flush()
    return h


# --- order ----------------------------------------------------------------------

def test_an_order_with_a_deadline_starts_its_workflow_once(env):
    """The order hook fires after the deadline is written, labels the run with the order, and the court
    sending the same order again (no new deadline) starts nothing."""
    _wf(env, "order_direction", [_task("Act on it", due_days=0)])
    n = _notice(env, received_on=TODAY)
    case = CourtCase(org_id=env.org, provider_case_id="HOOKCNR000000001", is_official_cnr=True)
    env.db.add(case)
    env.db.flush()
    order = CourtCaseOrder(org_id=env.org, court_case_id=case.id, provider_order_ref="o-1", kind="interim",
                           order_date=TODAY - timedelta(days=3))
    env.db.add(order)
    env.db.flush()
    row = deadlines.create_order_deadline(env.db, n, order=order, facts=_facts(runs_from="order_date"))
    assert deadlines.create_order_deadline(env.db, n, order=order, facts=_facts(runs_from="order_date")) is None
    [run] = _runs(env, n, "order_direction")
    assert run.trigger_ref == row.id and run.anchor_date == row.due_date
    assert triggers.label(env.db, run).startswith(f"Order of {(TODAY - timedelta(days=3)).day} ")


def test_an_order_with_no_deadline_starts_nothing(env):
    """No countable deadline in the order, no run: the workflow is about the deadline."""
    _wf(env, "order_direction", [_task("Act")])
    n = _notice(env)
    case = CourtCase(org_id=env.org, provider_case_id="HOOKCNR000000002", is_official_cnr=True)
    env.db.add(case)
    env.db.flush()
    order = CourtCaseOrder(org_id=env.org, court_case_id=case.id, provider_order_ref="o-2", kind="interim",
                           order_date=TODAY)
    env.db.add(order)
    env.db.flush()
    assert deadlines.create_order_deadline(
        env.db, n, order=order, facts={"runs_from": "unknown", "period": None}) is None
    assert _runs(env, n) == []


# --- ruling ---------------------------------------------------------------------

def test_a_ruling_against_or_partly_starts_its_workflow_but_not_one_in_our_favour(env):
    """Only `against` / `partly` fire; correcting a result later never starts a second run."""
    _wf(env, "ruling_against", [_task("Decide", options=["Appeal", "Accept"])])
    for result, expected in (("in_favour", 0), ("neutral", 0), ("against", 1), ("partly", 1)):
        n = _notice(env)
        h = _hearing(env, n, TODAY - timedelta(days=2))
        hearings.record_outcome(env.db, env.admin, n, h.id,
                                s.OutcomeRequest(outcome="order_passed", result=result))
        assert len(_runs(env, n)) == expected, result
    hearings.record_outcome(env.db, env.admin, n, h.id, s.OutcomeRequest(outcome="order_passed", result="against"))
    assert len(_runs(env, n)) == 1
    assert _runs(env, n)[0].anchor_date == h.hearing_date


# --- the daily tick -------------------------------------------------------------

def test_the_tick_starts_hearing_runs_inside_the_window_once_and_catches_up(env):
    """A hearing inside the window starts its run on whichever day the tick first sees it (a missed day is
    caught up), never twice, never for a hearing outside the window, past, moved or on a closed case."""
    _wf(env, "hearing_upcoming", [_task("Brief")], trigger_days=7)
    inside, edge, outside, past, moved = (_notice(env) for _ in range(5))
    closed = _notice(env)
    h_in, h_edge = _hearing(env, inside, TODAY + timedelta(days=2)), _hearing(env, edge, TODAY + timedelta(days=7))
    _hearing(env, outside, TODAY + timedelta(days=8))
    _hearing(env, past, TODAY - timedelta(days=1))
    _hearing(env, moved, TODAY + timedelta(days=1), outcome="moved")
    _hearing(env, closed, TODAY + timedelta(days=1))
    closed.status, closed.closure_reason, closed.closed_at = "closed", "closed", utcnow_()
    env.db.flush()
    out = triggers.tick(env.db)
    assert out["started"] >= 2
    assert [r.trigger_ref for r in _runs(env, inside)] == [h_in.id]
    assert [r.anchor_date for r in _runs(env, edge)] == [h_edge.hearing_date]
    for n in (outside, past, moved, closed):
        assert _runs(env, n) == []
    triggers.tick(env.db)
    assert len(_runs(env, inside)) == 1 and len(_runs(env, edge)) == 1


def test_the_tick_uses_the_workflows_own_days_and_no_workflow_means_no_run(env):
    """trigger_days is read from the workflow that matches this case; none matching, none started."""
    flow = _wf(env, "hearing_upcoming", [_task("Brief")], trigger_days=2,
               conds=[{"field": "department", "op": "is", "value": DEPT}])
    n = _notice(env, department=DEPT)
    other = _notice(env, department=None)
    _hearing(env, n, TODAY + timedelta(days=3))
    _hearing(env, other, TODAY + timedelta(days=1))
    triggers.tick(env.db)
    assert _runs(env, n) == [] and _runs(env, other) == []  # 3 days is outside this workflow's 2; other has no match
    flow.criteria = {**flow.criteria, "trigger_days": 3}
    triggers.tick(env.db)
    assert len(_runs(env, n)) == 1 and _runs(env, other) == []


def test_the_tick_takes_its_lock_and_calls_no_ai(env, monkeypatch):
    """The tick is single-flight (a held lock makes it do nothing) and never reaches the AI client or the job
    queue; it is a beat entry at 07:40 UTC."""
    from celery.schedules import crontab

    from app.integrations.claude import ClaudeClient
    from app.jobs import service as jobs_service
    from app.jobs import tasks
    from app.jobs.celery_app import celery_app

    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("the tick must not call AI or queue jobs"))
    monkeypatch.setattr(ClaudeClient, "_post_messages", boom)
    monkeypatch.setattr(jobs_service, "dispatch_job", boom)
    _wf(env, "hearing_upcoming", [_task("Brief")])
    n = _notice(env)
    _hearing(env, n, TODAY + timedelta(days=1))
    seen = []
    monkeypatch.setattr(triggers, "_try_lock", lambda db, key: (seen.append(key), False)[1])
    assert "skipped" in triggers.tick(env.db) and _runs(env, n) == []
    monkeypatch.setattr(triggers, "_try_lock", lambda db, key: (seen.append(key), True)[1])
    assert triggers.tick(env.db)["started"] >= 1 and len(_runs(env, n)) == 1
    assert seen == ["notice-workflow-tick"] * 2
    entry = celery_app.conf.beat_schedule["notice-workflow-tick"]
    assert entry["task"] == "app.jobs.tasks.notice_workflow_tick" and callable(tasks.notice_workflow_tick)
    assert entry["schedule"] == crontab(hour=7, minute=40)


def utcnow_():
    from app.core.database import utcnow

    return utcnow()


# --- a moved hearing -------------------------------------------------------------

def test_a_moved_hearing_cancels_its_run_only(env):
    """The court moving a date makes the old hearing's 'coming up' run meaningless; another hearing's stays."""
    _wf(env, "hearing_upcoming", [_task("Brief")])
    c, n = _linked(env, _day(10))
    hearings.sync_from_case(env.db, c)
    rows = {r.hearing_date: r for r in env.db.query(NoticeHearing).filter_by(notice_id=n.id)}
    run = triggers.fire(env.db, n, "hearing_upcoming", ref=rows[_day(10)].id, anchor=_day(10))
    other = triggers.fire(env.db, n, "hearing_upcoming", ref="elsewhere", anchor=_day(30))
    old, c.next_hearing_date = c.next_hearing_date, _day(12)
    hearings.sync_from_case(env.db, c, old)
    assert (run.status, other.status) == ("cancelled", "open")


# --- settlement offer (HTTP) -----------------------------------------------------

def _offer(web, n, **body):
    return web.client.post(f"/api/v1/notices/{n.id}/settlement-offer", json={"received_on": TODAY.isoformat(), **body})


def test_settlement_offer_records_the_event_starts_the_run_and_is_audited(web):
    """The owner records an offer: 200, a run labelled with the date, the decision step waiting, the timeline
    and the audit row written, and the action offered on the detail."""
    _wf(web, "settlement_offer", [_task("Assess", options=["Accept", "Reject", "Counter"], due_days=7),
                                  _appr("Approve")])
    n = _notice(web)
    r = _offer(web, n, note="  They offered a third  ")
    assert r.status_code == 200, r.text
    body = r.json()
    [run] = body["runs"]
    assert run["trigger"] == "settlement_offer" and run["status"] == "open"
    assert run["label"] == f"Settlement offer of {TODAY.day} {TODAY:%b}"
    assert run["now"]["action"] == "complete_step" and run["steps"][0]["options"] == ["Accept", "Reject", "Counter"]
    assert "record_settlement_offer" in body["allowed_actions"]
    ev = web.db.query(NoticeEvent).filter_by(notice_id=n.id, kind="settlement_offer_recorded").one()
    assert ev.data["note"] == "They offered a third"
    assert web.db.query(AuditLog).filter_by(resource_id=n.id, action="notice.settlement_offer_recorded").count() == 1
    # the decision over HTTP: no choice 422, a choice 200 and the approval is next
    step = run["steps"][0]["id"]
    url = f"/api/v1/notices/{n.id}/steps/{step}/complete"
    assert web.client.post(url, json={"run_id": run["id"]}).status_code == 422
    assert web.client.post(url, json={"run_id": run["id"], "choice": "x" * 41}).status_code == 422
    ok = web.client.post(url, json={"run_id": run["id"], "choice": "Counter"})
    assert ok.status_code == 200 and ok.json()["runs"][0]["steps"][0]["choice"] == "Counter"
    assert web.client.post(url, json={"run_id": run["id"], "choice": "Counter"}).status_code == 409


def test_settlement_offer_without_a_matching_workflow_still_records_it(web):
    """No notice workflow for offers: the offer is on the timeline, no run is pretended."""
    n = _notice(web)
    r = _offer(web, n)
    assert r.status_code == 200 and r.json()["runs"] == []
    assert web.db.query(NoticeEvent).filter_by(notice_id=n.id, kind="settlement_offer_recorded").count() == 1


def test_settlement_offer_permissions(web):
    """Owner or legal team only (403 for a team member who is neither), a hidden case is a 404, a closed case a
    409, and a missing date a 422."""
    _wf(web, "settlement_offer", [_task("Assess")])
    hr = web.person()
    team = _team(web, [hr])
    n = web.notice(team_id=team.id, owner_user_id=web.admin.id)
    web.as_user(hr, HR)
    assert _offer(web, n).status_code == 403
    web.as_user(web.person(), HR)
    assert _offer(web, n).status_code == 404
    web.as_user(web.admin, {"notice:assigned", "notice:read", "notice:update"})
    assert web.client.post(f"/api/v1/notices/{n.id}/settlement-offer", json={}).status_code == 422
    assert _offer(web, n).status_code == 200
    from app.core.database import utcnow

    closed = web.notice(owner_user_id=web.admin.id, status="closed", closure_reason="closed", closed_at=utcnow())
    assert _offer(web, closed).status_code == 409
    assert web.db.query(NoticeRun).filter_by(notice_id=closed.id).count() == 0


# --- My week and the case file ---------------------------------------------------

def test_week_actions_include_the_opened_runs_step_and_other_runs_by_due_date(env):
    """The opened run's current step counts as an action (run_id None), an event run's too, soonest first;
    someone else's case does not appear under 'mine'."""
    _wf(env, "opened", [_task("Engage counsel", options=["Yes", "No"], due_days=3)], conds=[
        {"field": "department", "op": "is", "value": DEPT}])
    _wf(env, "ruling_against", [_task("Decide", due_days=1), _appr("Approve")])
    n = _notice(env, department=DEPT, subject="Mine")
    run = triggers.fire(env.db, n, "ruling_against", ref="h", anchor=TODAY - timedelta(days=5))
    theirs = env.notice(owner_user_id=env.person().id, department=DEPT)
    w = boards.week(env.db, env.admin, s.WeekParams(scope="mine"))
    mine = [a for a in w.actions if a.notice_id == n.id]
    assert [(a.trigger, a.run_id, a.kind, a.step_name) for a in mine] == [
        ("ruling_against", run.id, "task", "Decide"), ("opened", None, "decision", "Engage counsel")]
    assert mine[0].overdue and mine[0].can_act and mine[0].title == "Mine"
    assert mine[1].due_at is not None  # opened run: counted from the day the case file was opened
    assert not [a for a in w.actions if a.notice_id == theirs.id]
    assert w.actions_total >= 2
    allw = boards.week(env.db, env.admin, s.WeekParams(scope="all"))
    assert any(a.notice_id == theirs.id for a in allw.actions)
    assert _states(_view(env, n, run))[0] == ("Decide", "now")


def test_the_case_file_lists_runs_open_first(env):
    """NoticeDetail.runs carries open runs with their steps and a finished one after them."""
    _wf(env, "ruling_against", [_task("Only")])
    _wf(env, "settlement_offer", [_task("Look")])
    n = _notice(env)
    done = triggers.fire(env.db, n, "ruling_against", ref="a", anchor=TODAY)
    triggers.cancel_open(env.db, n, "test", trigger="ruling_against")
    live = triggers.fire(env.db, n, "settlement_offer", ref="b", anchor=TODAY)
    d = env.svc.get_detail(env.admin, n.id)
    assert [r.id for r in d.runs] == [live.id, done.id]
    assert d.runs[0].now is not None and d.runs[1].now is None and d.runs[1].status == "cancelled"


def test_the_weekly_digest_is_on_the_beat_and_the_task_commits_what_it_sends(monkeypatch):
    """The digest only flushes, so a task that forgot to commit would send mail and lose its de-dup rows."""
    from celery.schedules import crontab

    from app.jobs import tasks
    from app.jobs.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["notice-weekly-digest"]
    assert entry["task"] == "app.jobs.tasks.notice_weekly_digest"
    assert entry["schedule"] == crontab(day_of_week=1, hour=2, minute=0)
    calls = []

    class FakeDb:
        def commit(self):
            calls.append("commit")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(tasks, "SessionLocal", FakeDb)
    monkeypatch.setattr("app.notices.digest.run_weekly_digest", lambda db: (calls.append("run"), {"sent": 0})[1])
    assert tasks.notice_weekly_digest() == {"sent": 0}
    assert calls == ["run", "commit", "close"]

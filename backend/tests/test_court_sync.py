"""Court sync scheduling and change detection (spec 018, FR-066..FR-074).

Failure modes guarded: a case checked at the wrong cadence (a hearing next week left on the
weekly tier), checking that never stops after disposal or when every notice is closed, a second
run queued while one is in flight, a change that is not stored with both values and both times,
an alert for a change that must stay quiet (a judge's name), a missing alert for hearing / order /
status / stage, the same change alerting twice, and a hearing deadline left on the old date.
Mock provider; nothing commits (flush) and the whole test rolls back.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

import app.models  # noqa: F401  (registers every table, notice.team_id needs intake_team)
from app.auth.models import User
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.integrations import _ecourts_mock as m
from app.notices import deadlines
from app.notices.court import matching, policy, sync
from app.notices.court.models import CourtCaseOrder, CourtSyncRun
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeDeadline
from app.notifications.models import Notification

TODAY = date.today()  # a fixed date goes stale as the real clock moves on


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    org = admin.org_id

    class E:
        pass

    e = E()

    def linked(cnr=m.HIGH_COURT_CNR, notice=True, **kw):
        pc = CourtCalls(db, org, purpose="link").get_case(cnr)
        c = matching._case_row(db, org, pc)
        for k, v in kw.items():
            setattr(c, k, v)
        n = None
        if notice:
            n = Notice(org_id=org, direction="received", source="upload", review_state="passed",
                       status="open", owner_user_id=admin.id, court_case_id=c.id, court_match_state="linked")
            db.add(n)
        db.flush()
        return c, n, pc

    def run(c, baseline=False):
        r = CourtSyncRun(org_id=org, court_case_id=c.id, trigger="link" if baseline else "schedule",
                         status="done", queued_at=utcnow(), fields_changed=[], cost_inr=0)
        db.add(r)
        db.flush()
        return r

    def apply(c, pc, baseline=False, **change):
        rows = sync.apply_case_record(db, c, pc.model_copy(update=change), run(c, baseline), baseline=baseline)
        db.flush()
        return rows

    def notes(n, kind=None):
        q = select(Notification).where(Notification.user_id == admin.id, Notification.channel == "in_app",
                                       Notification.event_type.like(f"notice.court_{kind or '%'}"))
        return [x for x in db.scalars(q) if (x.metadata_json or {}).get("notice_id") == n.id]

    e.__dict__.update(db=db, org=org, linked=linked, run=run, apply=apply, notes=notes)
    yield e
    db.rollback()
    db.close()


def test_a_hearing_change_is_stored_alerted_once_and_moves_the_deadline(env):
    c, n, pc = env.linked()
    old = c.next_hearing_date
    new = date(2027, 2, 3)
    deadlines.upsert_hearing_deadline(env.db, n, due=old, source_kind="court_record", source_label="x")
    rows = env.apply(c, pc, next_hearing_date=new)
    (ch,) = [r for r in rows if r.field == "next_hearing_date"]
    assert ch.old_value == old.isoformat() and ch.new_value == new.isoformat()
    assert ch.provider_updated_at is not None and ch.fetched_at is not None
    assert ch.alert_kind == "hearing" and ch.alerted_at is not None
    assert len(env.notes(n, "hearing")) == 1
    active = [d for d in deadlines.active_deadlines(n) if d.kind == "hearing"]
    assert [d.due_date for d in active] == [new] and active[0].source_kind == "court_record"
    # AC-059: the same record again is no change and no second alert
    again = env.apply(c, pc, next_hearing_date=new)
    assert again == [] and len(env.notes(n, "hearing")) == 1


def test_a_judge_change_is_history_only_no_alert(env):
    c, n, pc = env.linked()
    rows = env.apply(c, pc, judges=["Hon. New Judge"], court_number="Court 9")
    assert {r.field for r in rows} == {"judges", "court_number"}
    assert all(r.alert_kind is None and r.alerted_at is None for r in rows)
    assert env.notes(n) == []


def test_a_new_order_alerts_but_a_baseline_look_never_does(env):
    c, n, pc = env.linked(m.NEW_ORDER_CNR)
    extra = pc.orders + [m.ProviderOrder(ref="ord-9", kind="judgment", order_date=date(2026, 11, 20))]
    rows = env.apply(c, pc, orders=extra)
    assert [(r.field, r.alert_kind) for r in rows] == [("orders", "order")]
    o = env.db.scalar(select(CourtCaseOrder).where(CourtCaseOrder.provider_order_ref == "ord-9",
                                                   CourtCaseOrder.court_case_id == c.id))
    assert o.kind == "judgment" and o.text_state == "pending" and not o.baseline
    assert len(env.notes(n, "order")) == 1
    # a link run: orders found are the baseline, nothing recorded, nothing alerted
    c2, n2, pc2 = env.linked(m.DISTRICT_CNR)
    base = env.apply(c2, pc2, baseline=True, status="listed", stage="Judgment",
                     orders=[m.ProviderOrder(ref="b1", kind="order")])
    assert base == [] and env.notes(n2) == []


def test_status_stage_disposal_and_transfer_alert_nothing_else_does(env):
    c, _, pc = env.linked()
    rows = env.apply(c, pc, status="disposed", stage="Final", disposal_type="Allowed",
                     decision_date=date(2026, 11, 25), transfers=["to HC Bombay"], title="renamed")
    kinds = {r.field: r.alert_kind for r in rows}
    assert kinds["status"] == "status" and kinds["stage"] == "stage"
    assert kinds["disposal_type"] == "status" and kinds["transfers"] == "status"
    assert kinds["title"] is None and kinds["decision_date"] is None
    assert c.disposed_on == date(2026, 11, 25)


def test_check_events_land_on_the_notice_timeline(env):
    c, n, _ = env.linked()
    r = env.run(c)
    r.result = "unchanged"
    sync._finish_run(env.db, r)
    env.db.flush()
    from app.notices.models import NoticeEvent
    assert env.db.scalar(select(NoticeEvent).where(NoticeEvent.notice_id == n.id, NoticeEvent.kind == "court_checked"))


def _schedule(env, *cases):
    out = sync.schedule_due_checks(env.db, env.org, today=TODAY)
    q = select(CourtSyncRun).where(CourtSyncRun.court_case_id.in_([c.id for c in cases]))
    return out, {r.court_case_id: r for r in env.db.scalars(q)}


def test_tiers_daily_for_urgent_cases_weekly_otherwise(env):
    """AC-054: hearing in 3 days, no next date, last check failed -> daily; hearing in 40 days -> weekly."""
    ago = utcnow() - timedelta(days=2)
    soon, _, _ = env.linked(m.DISTRICT_CNR, next_hearing_date=TODAY + timedelta(days=3), last_checked_at=ago)
    nodate, _, _ = env.linked(m.HIGH_COURT_CNR, next_hearing_date=None, last_checked_at=ago)
    failed, _, _ = env.linked(m.TRIBUNAL_CNR, next_hearing_date=TODAY + timedelta(days=40),
                              last_checked_at=ago, last_error_code="PROVIDER_DOWN")
    far, _, _ = env.linked(m.NEW_ORDER_CNR, next_hearing_date=TODAY + timedelta(days=40), last_checked_at=ago)
    _, runs = _schedule(env, soon, nodate, failed, far)
    assert [c.check_frequency for c in (soon, nodate, failed, far)] == ["daily", "daily", "daily", "weekly"]
    assert set(runs) == {soon.id, nodate.id, failed.id}  # far was looked at 2 days ago: not due
    assert all(r.trigger == "schedule" and r.status == "queued" for r in runs.values())
    far.last_checked_at = utcnow() - timedelta(days=8)
    _, runs = _schedule(env, far)
    assert far.id in runs


def test_an_order_deadline_within_a_week_makes_it_daily(env):
    c, n, _ = env.linked(next_hearing_date=TODAY + timedelta(days=40), last_checked_at=utcnow() - timedelta(days=2))
    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="order", due_date=TODAY + timedelta(days=5),
                              source_kind="order_wording", source_label="x", needs_confirmation=True))
    env.db.flush()
    _, runs = _schedule(env, c)
    assert c.check_frequency == "daily" and c.id in runs


def test_a_case_already_being_checked_is_not_queued_twice(env):
    c, _, _ = env.linked(next_hearing_date=None)
    first = env.run(c)
    first.status = "refreshing"
    _, runs = _schedule(env, c)
    assert list(runs.values()) == [first]


def test_disposed_cases_get_two_final_checks_then_stop(env):
    """AC-055: 7 and 30 days after disposal, then stopped; nothing in between."""
    c, _, _ = env.linked(disposed_on=TODAY - timedelta(days=3), last_checked_at=utcnow() - timedelta(days=9))
    _, runs = _schedule(env, c)
    assert runs == {} and c.final_checks_done == 0
    c.disposed_on = TODAY - timedelta(days=7)
    _, runs = _schedule(env, c)
    assert runs[c.id].trigger == "final_check" and c.final_checks_done == 1 and c.check_frequency != "stopped"
    runs[c.id].status = "done"
    env.db.flush()
    c.disposed_on = TODAY - timedelta(days=30)
    _schedule(env, c)
    second = list(env.db.scalars(select(CourtSyncRun).where(
        CourtSyncRun.court_case_id == c.id, CourtSyncRun.status == "queued")))
    assert len(second) == 1 and c.final_checks_done == 2
    assert (c.check_frequency, c.stopped_reason) == ("stopped", "disposed")
    second[0].status = "done"
    env.db.flush()
    _, runs = _schedule(env, c)
    q = select(CourtSyncRun).where(CourtSyncRun.court_case_id == c.id, CourtSyncRun.trigger == "final_check")
    assert len(env.db.scalars(q).all()) == 2  # stopped: no third


def test_a_case_with_every_notice_closed_stops_and_resumes_when_one_is_linked_again(env):
    c, n, _ = env.linked()
    n.status, n.closure_reason, n.closed_at = "closed", "closed", utcnow()
    env.db.flush()
    _, runs = _schedule(env, c)
    assert (c.check_frequency, c.stopped_reason) == ("stopped", "no_open_notices") and runs == {}
    n.status, n.closure_reason, n.closed_at = "open", None, None
    env.db.flush()
    _, runs = _schedule(env, c)
    assert c.check_frequency in ("daily", "weekly") and c.stopped_reason is None


def test_stale_data_flags_the_case_and_alerts_the_owner_once(env):
    c, n, _ = env.linked(next_hearing_date=None, last_success_at=utcnow() - timedelta(days=5))
    _schedule(env, c)
    assert c.sync_state == "stale" and len(env.notes(n, "stale")) == 1
    c.sync_state = "ok"  # same last good check: the alert key is the same
    _schedule(env, c)
    assert len(env.notes(n, "stale")) == 1
    assert policy.STALE_DAYS["daily"] == 3

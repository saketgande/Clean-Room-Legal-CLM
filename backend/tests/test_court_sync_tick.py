"""The court tick (spec 018, FR-048, FR-055, FR-063, FR-066, FR-075).

Failure modes guarded: two ticks running at once (double provider spend), provider calls made
while the gate is closed, a run skipping a state (the ledger needs the run committed before the
call), bulk groups over the provider's 50 limit, a first look (link) raising change alerts or
queueing order fetches for orders that were already there, and a refresh that never finishes
holding a case forever. Mock provider; commit -> flush and the ledger stubbed, rolled back at
the end (the ledger's own session is pinned in test_court_provider_calls.py).
"""

from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.auth.models import User
from app.core.config import settings
from app.core.database import SessionLocal, engine, utcnow
from app.integrations import _ecourts_mock as m
from app.notices.court import matching, policy, sync
from app.notices.court.models import CourtCase, CourtCaseOrder, CourtSyncRun
from app.notices.court.provider_calls import CourtCalls


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    ledger: list[str] = []
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: ledger.append(endpoint))
    org = admin.org_id

    class E:
        pass

    e = E()

    def case(cnr: str, **kw) -> CourtCase:
        pc = CourtCalls(db, org, purpose="link").get_case(cnr)
        ledger.clear()
        c = matching._case_row(db, org, pc)
        for k, v in kw.items():
            setattr(c, k, v)
        db.flush()
        return c

    def run(c: CourtCase, trigger="manual", **kw) -> CourtSyncRun:
        r = CourtSyncRun(org_id=org, court_case_id=c.id, trigger=trigger, status="queued",
                         queued_at=utcnow(), fields_changed=[], cost_inr=0, **kw)
        db.add(r)
        db.flush()
        return r

    e.__dict__.update(db=db, org=org, ledger=ledger, case=case, run=run, mp=monkeypatch)
    yield e
    db.rollback()
    db.close()


def test_a_second_tick_while_one_runs_does_nothing(env):
    with engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:s, 0)"), {"s": sync.TICK_LOCK_SPACE})
        try:
            c = env.case(m.HIGH_COURT_CNR)
            r = env.run(c)
            out = sync.run_tick(env.db)
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:s, 0)"), {"s": sync.TICK_LOCK_SPACE})
    assert out["skipped"] == "locked" and r.status == "queued" and env.ledger == []
    # and the lock is free again afterwards: a tick runs
    assert "skipped" not in sync.run_tick(env.db)


def test_gate_off_makes_no_provider_call_and_leaves_runs_queued(env):
    c = env.case(m.HIGH_COURT_CNR)
    r = env.run(c)
    env.mp.setattr(settings, "court_sync_enabled", False)
    sync.run_tick(env.db)
    assert r.status == "queued" and env.ledger == []


def test_a_manual_run_walks_every_state_and_updates_the_case(env):
    c = env.case(m.NEW_ORDER_CNR, status="old status", stage="old stage")
    for o in env.db.scalars(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == c.id)).all():
        env.db.delete(o)  # an order the court has that we have not seen
    env.db.flush()
    r = env.run(c)
    until = 10**12
    assert sync._request_refreshes(env.db, env.org, until) == 1
    assert r.status == "refreshing" and r.refresh_requested_at is not None and env.ledger == ["refresh"]
    assert sync._poll_refreshes(env.db, env.org) == 0
    assert r.status == "reading"
    assert sync._read_runs(env.db, env.org, until) == 1
    assert r.status == "done" and r.result == "updated" and r.finished_at is not None
    assert "status" in r.fields_changed and "orders" in r.fields_changed
    assert c.status == "pending" and c.sync_state == "ok" and c.record["cnr"] == m.NEW_ORDER_CNR
    new = env.db.scalar(select(CourtCaseOrder).where(
        CourtCaseOrder.court_case_id == c.id, CourtCaseOrder.provider_order_ref == "ord-1"))
    assert new is not None and not new.baseline and new.text_state == "pending"


def test_one_tick_takes_a_queued_run_all_the_way(env):
    c = env.case(m.HIGH_COURT_CNR, status="old")
    r = env.run(c)
    out = sync.run_tick(env.db)
    assert out["pending"] == 0 and r.status == "done" and c.status == "pending"


def test_a_link_run_is_a_baseline_nothing_to_fetch(env):
    c = env.case(m.NEW_ORDER_CNR)
    for o in env.db.scalars(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == c.id)).all():
        env.db.delete(o)
    env.db.flush()
    r = env.run(c, trigger="link")
    sync.run_tick(env.db)
    orders = env.db.scalars(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == c.id)).all()
    assert r.status == "done" and r.result == "unchanged"
    assert orders and all(o.baseline and o.text_state == "skipped" for o in orders)


def test_bulk_groups_never_exceed_the_limit_and_one_case_is_a_plain_refresh(env):
    env.mp.setattr(policy, "BULK_MAX", 2)
    cases = [env.case(c) for c in (m.DISTRICT_CNR, m.HIGH_COURT_CNR, m.TRIBUNAL_CNR, m.NEW_ORDER_CNR)]
    runs = [env.run(c) for c in cases]
    sync._request_refreshes(env.db, env.org, 10**12)
    assert env.ledger == ["bulk_refresh", "bulk_refresh"]
    assert {r.status for r in runs} == {"refreshing"}


def test_a_refresh_still_pending_after_30_minutes_times_out(env):
    c = env.case(m.HIGH_COURT_CNR)
    r = env.run(c)
    r.status, r.refresh_requested_at = "refreshing", utcnow() - timedelta(minutes=31)
    env.db.flush()
    env.mp.setattr(CourtCalls, "bulk_refresh_status", lambda self, cnrs: {x: "pending" for x in cnrs})
    assert sync._poll_refreshes(env.db, env.org) == 0
    assert r.status == "failed" and r.error_code == "REFRESH_TIMEOUT"


def test_a_refresh_pending_for_a_short_while_is_left_for_the_next_tick(env):
    c = env.case(m.HIGH_COURT_CNR)
    r = env.run(c)
    r.status, r.refresh_requested_at = "refreshing", utcnow() - timedelta(minutes=5)
    env.db.flush()
    env.mp.setattr(CourtCalls, "bulk_refresh_status", lambda self, cnrs: {x: "pending" for x in cnrs})
    assert sync._poll_refreshes(env.db, env.org) == 1
    assert r.status == "refreshing"


def test_the_gate_change_is_recorded_once(env):
    from app.core.models import AdminSetting

    sync.record_gate_state(env.db, env.org)
    row = env.db.scalar(select(AdminSetting).where(
        AdminSetting.org_id == env.org, AdminSetting.key == sync.GATE_KEY))
    assert row.value["mode"] == "mock"
    env.mp.setattr(settings, "court_sync_enabled", False)
    sync.record_gate_state(env.db, env.org)
    assert row.value["mode"] == "off" and row.value["enabled"] is False


def test_the_task_and_beat_entry_exist():
    from app.jobs import tasks
    from app.jobs.celery_app import celery_app

    assert celery_app.conf.beat_schedule["court-sync-tick"]["task"] == "app.jobs.tasks.court_sync_tick"
    assert tasks.court_sync_tick.name == "app.jobs.tasks.court_sync_tick"

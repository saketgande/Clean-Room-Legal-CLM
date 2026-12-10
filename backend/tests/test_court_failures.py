"""Court sync failure handling and typed-in facts (spec 018, FR-075..079, FR-084, FR-085).

Failure modes guarded: a failed check overwriting the last good record, a case never flagged
after repeated failures (or flagged on the first), a vanished case left "verified", credits or
key problems spamming owners / retrying forever, a provider 429 hammered instead of waited out,
a changed answer format half-saved, and a typed-in court fact that outlives the court's own
value (or is lost instead of kept in history). Mock provider; commit -> flush, ledger stubbed.
"""

import time
from datetime import date, timedelta

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.models import AdminSetting
from app.integrations import _ecourts_mock as m
from app.integrations import ecourts as ec
from app.notices.court import matching, policy, sync
from app.notices.court.models import CourtSyncRun
from app.notices.court.provider_calls import PROVIDER_STATE_KEY, CourtCalls, is_blocked
from app.notices.models import Notice, NoticeCourtFact
from app.notifications.models import Notification


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    monkeypatch.setattr(db, "rollback", lambda: None)  # the code rolls back a failed case; the test's rows must stay
    admin = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    org = admin.org_id

    class E:
        pass

    e = E()

    def case(cnr=m.HIGH_COURT_CNR, **kw):
        pc = CourtCalls(db, org, purpose="link").get_case(cnr)
        c = matching._case_row(db, org, pc)
        c.last_success_at = utcnow()
        for k, v in kw.items():
            setattr(c, k, v)
        n = Notice(org_id=org, direction="received", source="upload", review_state="passed", status="open",
                   owner_user_id=admin.id, court_case_id=c.id, court_match_state="linked")
        db.add(n)
        db.flush()
        return c, n

    def run(c, status="reading", **kw):
        r = CourtSyncRun(org_id=org, court_case_id=c.id, trigger="schedule", status=status,
                         queued_at=utcnow(), fields_changed=[], cost_inr=0, **kw)
        db.add(r)
        db.flush()
        return r

    def fail_with(exc):
        def boom(self, *a, **k):
            raise exc
        monkeypatch.setattr(CourtCalls, "get_case", boom)

    def notes(event):
        return list(db.scalars(select(Notification).where(
            Notification.org_id == org, Notification.channel == "in_app",
            Notification.event_type == f"notice.{event}")))

    e.__dict__.update(db=db, org=org, admin=admin, case=case, run=run, fail_with=fail_with, notes=notes, mp=monkeypatch)
    yield e
    type(db).rollback(db)
    db.close()


def read(env):
    return sync._read_runs(env.db, env.org, time.monotonic() + 100)


def test_down_three_times_marks_not_verified_and_alerts_once_values_untouched(env):
    """AC-061: strikes 1-2 are 'failing' with no alert; the 3rd flips and tells the owner."""
    c, _ = env.case(status="Pending")
    env.fail_with(ec.ProviderDown("down"))
    for i in (1, 2, 3):
        r = env.run(c)
        read(env)
        assert r.status == "failed" and r.error_code == "PROVIDER_DOWN"
        assert c.consecutive_failures == i
        assert c.sync_state == ("failing" if i < 3 else "not_verified")
    assert len(env.notes("court_not_verified")) == 1
    assert c.status == "Pending" and c.record is not None  # FR-075: the last good data stays
    assert c.sync_state == "not_verified" and policy.FAILURES_BEFORE_NOT_VERIFIED == 3


def test_a_good_check_after_failures_resets_the_count(env):
    c, _ = env.case(consecutive_failures=2, sync_state="failing", last_error_code="PROVIDER_DOWN")
    r = env.run(c)
    read(env)
    assert r.status == "done" and (c.consecutive_failures, c.sync_state, c.last_error_code) == (0, "ok", None)


def test_not_found_refetches_once_then_not_verified_and_alerts(env):
    """AC-062: the first miss re-queues the run for a refresh and counts no failure."""
    c, _ = env.case()
    env.fail_with(ec.CaseNotFound("gone"))
    r = env.run(c)
    read(env)
    assert r.status == "queued" and r.refetch_requested and c.consecutive_failures == 0 and c.sync_state == "ok"
    r.status = "reading"  # the refresh was done; the second read still finds nothing
    env.db.flush()
    read(env)
    assert r.status == "failed" and r.error_code == "CASE_NOT_FOUND"
    assert c.sync_state == "not_verified" and len(env.notes("court_not_verified")) == 1


def test_out_of_credits_alerts_admins_once_a_day_marks_stale_and_stops(env):
    c, _ = env.case()
    c2, _ = env.case(m.DISTRICT_CNR)
    env.fail_with(ec.OutOfCredits("no credits"))
    r1, r2 = env.run(c), env.run(c2)
    assert read(env) == 0
    assert r1.status == "failed" and c.sync_state == "stale" and c.consecutive_failures == 0
    assert r2.status == "reading"  # the tick stopped; nothing else was tried
    r2.status = "done"
    env.db.flush()  # the next tick: another refusal the same day does not alert again
    r3 = env.run(c)
    read(env)
    assert r3.status == "failed"
    assert len(env.notes("court_provider_credits")) == len({x.user_id for x in env.notes("court_provider_credits")})


def test_an_auth_failure_blocks_the_provider_alerts_admins_and_stops(env):
    c, _ = env.case()
    env.fail_with(ec.AuthFailed("401"))
    r = env.run(c)
    read(env)
    assert r.status == "failed" and r.error_code == "AUTH_FAILED"
    assert c.consecutive_failures == 0
    assert is_blocked(env.db, env.org)
    state = env.db.scalar(select(AdminSetting).where(AdminSetting.org_id == env.org, AdminSetting.key == PROVIDER_STATE_KEY))
    assert state.value["blocked"] == "auth" and len(state.value["key_fingerprint"]) == 8
    assert env.notes("court_provider_auth")
    # blocked: the tick makes no call at all
    assert sync._tick_org(env.db, env.org, time.monotonic() + 100)["skipped"] == "blocked"


def test_a_provider_429_waits_for_the_next_minute_and_carries_on(env):
    c, _ = env.case()
    waits = []
    env.mp.setattr(time, "sleep", waits.append)
    real = CourtCalls.get_case
    seen = {"n": 0}

    def flaky(self, cnr):
        seen["n"] += 1
        if seen["n"] <= 2:
            raise ec.RateLimited("slow down")
        return real(self, cnr)

    env.mp.setattr(CourtCalls, "get_case", flaky)
    r = env.run(c)
    assert read(env) == 1 and r.status == "done" and len(waits) == 2 and all(0 < w <= 60 for w in waits)


def test_three_429s_in_one_tick_stop_the_tick_without_failing_the_case(env):
    c, _ = env.case()
    env.fail_with(ec.RateLimited("slow down"))
    r = env.run(c)
    assert read(env) == 0
    assert r.status == "reading" and c.consecutive_failures == 0  # left for the next tick


def test_a_changed_format_saves_nothing_and_alerts_admins_once(env):
    """AC-065: the record stays as it was; the case is not blamed."""
    c, _ = env.case(status="Pending")
    before = dict(c.record)
    env.fail_with(ec.FormatChanged("missing field"))
    r1, r2 = env.run(c), None
    read(env)
    r2 = env.run(c)
    read(env)
    assert r1.status == r2.status == "failed" and r1.error_code == "FORMAT_CHANGED"
    assert c.record == before and c.status == "Pending" and c.consecutive_failures == 0
    got = env.notes("court_provider_format")
    assert got and len({x.user_id for x in got}) == len(got)  # once per admin per day


def test_a_typed_in_fact_gives_way_to_the_court_value_and_is_kept_in_history(env):
    """AC-064/FR-084: retired with replaced_at / run id, label flips to the court record."""
    from app.notices.court import service

    c, n = env.case(next_hearing_date=None, status=None, last_success_at=None)
    env.db.add_all([
        NoticeCourtFact(org_id=env.org, notice_id=n.id, field="status", value="Listed",
                        entered_by_user_id=env.admin.id, entered_at=utcnow()),
        NoticeCourtFact(org_id=env.org, notice_id=n.id, field="stage", value="Arguments",
                        entered_by_user_id=env.admin.id, entered_at=utcnow()),
    ])
    env.db.flush()
    pc = CourtCalls(env.db, env.org, purpose="link").get_case(m.HIGH_COURT_CNR)
    r = env.run(c, status="done")
    sync.apply_case_record(env.db, c, pc.model_copy(update={"status": "pending", "stage": None}), r, baseline=False)
    env.db.flush()
    facts = {f.field: f for f in env.db.scalars(select(NoticeCourtFact).where(NoticeCourtFact.notice_id == n.id))}
    assert facts["status"].replaced_at is not None and facts["status"].replaced_by_run_id == r.id
    assert facts["status"].value == "Listed"  # history keeps what was typed
    assert facts["stage"].replaced_at is None  # the court gave no stage: the typed one stays
    panel = service.build_panel(env.db, env.admin, n)
    assert panel.values.status.label == "court_record"


def test_a_typed_hearing_date_is_replaced_on_the_deadline_too(env):
    from app.notices import deadlines

    c, n = env.case(last_success_at=None)
    pc = CourtCalls(env.db, env.org, purpose="link").get_case(m.HIGH_COURT_CNR)
    c.next_hearing_date = pc.next_hearing_date  # the stored case already has the court's date: no diff
    deadlines.upsert_hearing_deadline(env.db, n, due=date(2030, 1, 1), source_kind="person", source_label="x",
                                      entered_by_user_id=env.admin.id)
    env.db.add(NoticeCourtFact(org_id=env.org, notice_id=n.id, field="next_hearing_date", value="2030-01-01",
                               entered_by_user_id=env.admin.id, entered_at=utcnow()))
    env.db.flush()
    sync.apply_case_record(env.db, c, pc, env.run(c, status="done"), baseline=False)
    env.db.flush()
    (d,) = [d for d in deadlines.active_deadlines(n) if d.kind == "hearing"]
    assert d.due_date == pc.next_hearing_date and d.source_kind == "court_record"


def test_a_typed_fact_shows_while_the_court_has_no_value_then_the_court_wins(env):
    """FR-060: a successful check that lacks the field must not hide what a person typed."""
    from app.notices.court import service

    c, n = env.case(next_hearing_date=None)
    env.db.add(NoticeCourtFact(org_id=env.org, notice_id=n.id, field="next_hearing_date", value="2030-01-01",
                               entered_by_user_id=env.admin.id, entered_at=utcnow() - timedelta(days=1)))
    env.db.flush()  # entered BEFORE the last good check, and the court has no date
    v = service.build_panel(env.db, env.admin, n).values.next_hearing_date
    assert v.label == "entered_by" and v.available
    pc = CourtCalls(env.db, env.org, purpose="link").get_case(m.HIGH_COURT_CNR)
    sync.apply_case_record(env.db, c, pc, env.run(c, status="done"), baseline=False)
    env.db.flush()
    v = service.build_panel(env.db, env.admin, n).values.next_hearing_date
    assert v.label == "court_record" and v.value == pc.next_hearing_date

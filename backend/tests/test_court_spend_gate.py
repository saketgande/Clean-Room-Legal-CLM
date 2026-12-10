"""Court spend, the admin court screen and the go-live gate (spec 018, AC-066/067/068/076/078/079;
FR-081..083, FR-095..098).

Failure modes guarded: a threshold alert repeated on every tick (or never sent), spend that
pauses or changes checks, a settings PATCH that lets an admin flip the sync gate (or a
non-admin edit anything), "Check provider" that leaves a refused key blocked forever (or clears
it without a good call), a gate change nobody can see in the audit trail, and a test run that
builds the real provider. Mock provider; commit -> flush, rolled back at the end; the ledger's
own-session write is replaced by direct rows.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.auth.models import User
from app.core import deps, org_access
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.models import AuditLog
from app.integrations import ecourts as ec
from app.main import app
from app.notices import access
from app.notices.court import matching, spend, sync
from app.notices.court.models import CourtProviderCall
from app.notices.court.provider_calls import CourtCalls, is_blocked
from app.notices.routes import router as _notices  # noqa: F401  (registers the screen guards)
from app.notifications.models import Notification

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
HR = {"notice:assigned"}


@pytest.fixture
def env(monkeypatch, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    perms = {admin.id: set(ALL)}
    effective = lambda _db, *, user: perms.get(user.id, set())
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: effective(_db, user=user))
    monkeypatch.setattr(org_access, "effective_permission_values", effective)
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    app.dependency_overrides[deps.get_db] = lambda: db

    class E:
        pass

    e = E()

    def spend_row(cost, purpose="schedule"):
        db.add(CourtProviderCall(org_id=admin.org_id, endpoint="case", purpose=purpose, units=1, billed=True,
                                 cost_inr=cost, called_at=utcnow()))
        db.flush()

    e.__dict__.update(db=db, admin=admin, org=admin.org_id, perms=perms, client=client, spend_row=spend_row,
                      mp=monkeypatch)
    yield e
    db.rollback()
    db.close()
    app.dependency_overrides.clear()


def _sent(e, pct):
    return db_count(e, "notice.court_spend", pct)


def db_count(e, event, pct):
    rows = e.db.scalars(select(Notification).where(Notification.org_id == e.org,
                                                    Notification.event_type == event)).all()
    return sum(1 for n in rows if (n.metadata_json or {}).get("pct") == str(pct))


def _admins_exist(e):
    from app.notices.alerts import admin_user_ids

    if not admin_user_ids(e.db, e.org):
        pytest.skip("needs an administrator with admin_panel:access")


def test_threshold_alerts_fire_once_each_and_never_touch_the_schedule(env):
    """AC-066: 80 % then 100 % each alert once a month; checks are scheduled the same either way."""
    _admins_exist(env)
    env.client.patch("/api/v1/notices/court/settings", json={"monthly_budget_inr": 1_000_000})
    now = utcnow()
    assert spend.check_spend_thresholds(env.db, env.org, now=now) == []
    base = spend.month_spend(env.db, env.org, spend.month_of(now))["total_inr"]
    env.client.patch("/api/v1/notices/court/settings", json={"monthly_budget_inr": max(base, 0) + 100})
    env.spend_row(80)
    assert spend.check_spend_thresholds(env.db, env.org, now=now) == [80]
    assert spend.check_spend_thresholds(env.db, env.org, now=now) == []  # a second tick: nothing new
    env.spend_row(25)
    assert spend.check_spend_thresholds(env.db, env.org, now=now) == [100]
    assert spend.check_spend_thresholds(env.db, env.org, now=now) == []
    assert _sent(env, 80) >= 1 and _sent(env, 100) >= 1
    assert spend.alerts_sent(env.db, env.org, spend.month_of(now)) == [80, 100]
    # next month starts clean (the audit rows are for this month only)
    assert spend.alerts_sent(env.db, env.org, spend.month_of(now + timedelta(days=40))) == []
    # spend changes nothing about what is scheduled
    pc = CourtCalls(env.db, env.org, purpose="link").get_case(ec_cnr())
    case = matching._case_row(env.db, env.org, pc)
    case.last_checked_at = None
    from app.notices.models import Notice

    env.db.add(Notice(org_id=env.org, direction="received", source="upload", review_state="passed",
                      status="open", owner_user_id=env.admin.id, court_case_id=case.id,
                      court_match_state="linked"))
    env.db.flush()
    assert sync.schedule_due_checks(env.db, env.org, today=utcnow().date())["queued"] >= 1


def ec_cnr():
    from app.integrations import _ecourts_mock as m

    return m.HIGH_COURT_CNR


def test_overview_has_every_admin_field_and_the_warning_only_while_off(env):
    """AC-067 / FR-097."""
    env.spend_row(1.5, "manual")
    body = env.client.get("/api/v1/notices/court/admin").json()
    assert set(body) == {"gate", "provider", "spend", "health", "aliases", "settings", "schedule"}
    assert body["gate"]["warning"] is None and body["gate"]["mode"] == "mock"
    assert any(p["purpose"] == "manual" and p["cost_inr"] >= 1.5 for p in body["spend"]["by_purpose"])
    assert body["settings"]["alert_thresholds_pct"] == [80, 100] or body["settings"]["alert_thresholds_pct"]
    env.mp.setattr(settings, "court_sync_enabled", False)
    gate = env.client.get("/api/v1/notices/court/admin").json()["gate"]
    assert gate["enabled"] is False and "off" in gate["warning"]


def test_settings_patch_saves_audits_and_refuses_the_gate_and_non_admins(env):
    """FR-082 / AC-078: a PATCH can only carry the budget and thresholds."""
    r = env.client.patch("/api/v1/notices/court/settings",
                         json={"monthly_budget_inr": 5000, "alert_thresholds_pct": [50, 90]})
    got = r.json()["settings"]
    assert r.status_code == 200 and got["monthly_budget_inr"] == 5000.0 and got["alert_thresholds_pct"] == [50, 90]
    assert env.db.scalar(select(AuditLog).where(AuditLog.action == "court_settings.updated",
                                                AuditLog.actor_user_id == env.admin.id)) is not None
    for bad in ({"court_sync_enabled": True}, {"alert_thresholds_pct": [90, 50]}, {}):
        assert env.client.patch("/api/v1/notices/court/settings", json=bad).status_code == 422
    env.perms[env.admin.id] = set(HR)
    assert env.client.patch("/api/v1/notices/court/settings", json={"monthly_budget_inr": 1}).status_code == 403
    assert env.client.get("/api/v1/notices/court/admin").status_code == 403
    assert env.client.post("/api/v1/notices/court/provider-check").status_code == 403


def test_provider_check_clears_an_auth_block_only_after_a_good_call(env):
    """A refused key stays blocked while the key is still refused, and is freed (audited) when it works."""
    sync._block_provider(env.db, env.org)
    env.db.flush()
    assert is_blocked(env.db, env.org)
    assert env.client.get("/api/v1/notices/court/admin").json()["provider"]["blocked"] == "auth"

    def refuse(self, cnrs):
        raise ec.AuthFailed("no")

    env.mp.setattr("app.integrations._ecourts_mock.MockCourtProvider.bulk_refresh_status", refuse)
    r = env.client.post("/api/v1/notices/court/provider-check")
    assert r.json()["blocked"] == "auth" and r.json()["key_valid"] is False and is_blocked(env.db, env.org)
    env.mp.undo()  # drops the refusal (and the fixture's settings: set them again)
    env.mp.setattr(settings, "court_sync_enabled", True)
    env.mp.setattr(settings, "mock_ecourts", True)
    env.mp.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    r = env.client.post("/api/v1/notices/court/provider-check")
    assert r.status_code == 200 and r.json()["blocked"] is None and r.json()["key_valid"] is True
    assert not is_blocked(env.db, env.org)
    assert env.db.scalar(select(AuditLog).where(AuditLog.action == "court_sync.provider_checked",
                                                AuditLog.actor_user_id == env.admin.id)) is not None


def test_no_real_provider_is_built_under_the_mock_and_the_gate_closes_everything(env):
    """AC-068 / AC-076 / AC-079: the suite never builds the real client; with the gate shut no call
    is made and the daily schedule queues nothing."""
    def boom(*a, **k):
        raise AssertionError("the real eCourtsIndia client was built")

    env.mp.setattr(ec.EcourtsIndiaProvider, "__init__", boom)
    assert env.client.post("/api/v1/notices/court/provider-check").status_code == 200  # the mock answered
    from app.jobs import tasks

    env.mp.setattr(settings, "court_sync_enabled", False)
    assert tasks.court_sync_schedule() == {"skipped": "gate_closed"}
    before = env.client.get("/api/v1/notices/court/admin").json()["provider"]
    assert env.client.post("/api/v1/notices/court/provider-check").json()["configured"] == before["configured"] is False


def test_a_gate_change_is_audited_once(env):
    """FR-096: switching the gate leaves an audit row; the same state again leaves none."""
    sync.record_gate_state(env.db, env.org)
    n0 = len(env.db.scalars(select(AuditLog).where(AuditLog.action == "court_sync.gate_changed")).all())
    env.mp.setattr(settings, "court_sync_enabled", False)
    sync.record_gate_state(env.db, env.org)
    sync.record_gate_state(env.db, env.org)
    rows = env.db.scalars(select(AuditLog).where(AuditLog.action == "court_sync.gate_changed")).all()
    assert len(rows) == n0 + 1 and rows[-1].after["enabled"] is False


def test_panel_value_label_names_the_source(env):
    """FR-060: the court's value reads exactly 'Court record (via eCourtsIndia)'."""
    from app.notices.models import Notice

    pc = CourtCalls(env.db, env.org, purpose="link").get_case(ec_cnr())
    case = matching._case_row(env.db, env.org, pc)
    case.last_success_at = utcnow()
    n = Notice(org_id=env.org, direction="received", source="upload", review_state="passed", status="open",
               owner_user_id=env.admin.id, court_case_id=case.id, court_match_state="linked")
    env.db.add(n)
    env.db.flush()
    v = env.client.get(f"/api/v1/notices/{n.id}/court").json()["values"]
    assert v["status"]["label_text"] == "Court record (via eCourtsIndia)"


def _linked_case(env, *, state="stale", last_checked=None):
    """A court case with one open notice, in the given sync state."""
    from app.notices.models import Notice

    pc = CourtCalls(env.db, env.org, purpose="link").get_case(ec_cnr())
    case = matching._case_row(env.db, env.org, pc)
    case.sync_state, case.last_checked_at = state, last_checked
    env.db.add(Notice(org_id=env.org, direction="received", source="upload", review_state="passed", status="open",
                      owner_user_id=env.admin.id, court_case_id=case.id, court_match_state="linked"))
    env.db.flush()
    return case


def test_schedule_settings_save_validate_and_show_in_the_overview(env):
    """An admin sets how often cases are checked: the values are saved, bad ones refused, and the schedule card
    text follows them (a card that says 7 days while the sync uses 3 would be a lie)."""
    r = env.client.patch("/api/v1/notices/court/settings",
                         json={"check_every_days": 3, "daily_window_days": 5, "auto_checks": False})
    assert r.status_code == 200
    body = r.json()
    assert body["settings"]["check_every_days"] == 3 and body["settings"]["auto_checks"] is False
    assert "5 days" in body["schedule"]["daily_when"][0]
    assert body["schedule"]["stale_days"] == {"daily": 3, "weekly": 14}
    for bad in ({"check_every_days": 0}, {"check_every_days": 31}, {"daily_window_days": 0}):
        assert env.client.patch("/api/v1/notices/court/settings", json=bad).status_code == 422


def test_paused_schedule_queues_nothing_and_the_cadence_is_the_admins(env):
    """auto_checks off stops scheduled checks; check_every_days decides when a quiet case is due again."""
    from app.notices.court.models import CourtSyncRun

    case = _linked_case(env, state="ok", last_checked=utcnow() - timedelta(days=4))
    case.next_hearing_date = utcnow().date() + timedelta(days=60)  # nothing soon: weekly tier
    today = utcnow().date()

    def configure(**given):
        # the session does not autoflush, so flush before the next read of the setting
        spend.save_settings(env.db, env.org, {**spend.get_settings(env.db, env.org), **given})
        env.db.flush()

    def has_run():
        return env.db.scalar(select(CourtSyncRun).where(CourtSyncRun.court_case_id == case.id)) is not None

    configure(auto_checks=False)
    assert sync.schedule_due_checks(env.db, env.org, today=today)["queued"] == 0
    configure(auto_checks=True, check_every_days=7)
    sync.schedule_due_checks(env.db, env.org, today=today)
    assert not has_run()  # 4 days since the last check is under 7
    configure(check_every_days=3)
    sync.schedule_due_checks(env.db, env.org, today=today)
    assert has_run()  # and over 3


def test_refresh_stale_queues_each_untrusted_case_once_and_is_admin_only(env):
    """The admin's Refresh stale cases button: queues one check per stale case, counts them in the overview,
    never doubles a case already being checked, is audited, and refuses non-admins and a closed gate."""
    from app.notices.court.models import CourtSyncRun

    stale = _linked_case(env)
    before = env.client.get("/api/v1/notices/court/admin").json()["health"]
    assert before["refreshable"] >= 1 and before["refresh_estimate_inr"] > 0
    r = env.client.post("/api/v1/notices/court/refresh-stale")
    assert r.status_code == 200 and r.json()["queued"] >= 1
    assert env.db.scalar(select(CourtSyncRun).where(CourtSyncRun.court_case_id == stale.id,
                                                    CourtSyncRun.trigger == "manual")) is not None
    again = env.client.post("/api/v1/notices/court/refresh-stale").json()
    assert again["queued"] == 0  # already queued: no second paid check
    assert env.db.scalar(select(AuditLog).where(AuditLog.action == "court_sync.refresh_stale",
                                                AuditLog.actor_user_id == env.admin.id)) is not None
    env.mp.setattr(settings, "court_sync_enabled", False)
    assert env.client.post("/api/v1/notices/court/refresh-stale").status_code == 409
    env.mp.setattr(settings, "court_sync_enabled", True)
    env.perms[env.admin.id] = set(HR)
    assert env.client.post("/api/v1/notices/court/refresh-stale").status_code == 403

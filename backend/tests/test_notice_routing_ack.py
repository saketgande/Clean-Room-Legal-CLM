"""Notice routing and acknowledgement (spec 018, AC-017..022, AC-034).

Every test runs on the test database inside one transaction that is rolled back
(commit swapped for flush), so nothing is left behind.
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.core.database import new_uuid, utcnow
from app.notices import alerts, routing
from app.notices.models import Notice, NoticeRoutingRule
from app.notifications.models import Notification


def _rule(**kw):
    base = dict(active=True, sort_order=100, created_at=utcnow(), cond_category_id=None,
                cond_legal_entity_id=None, cond_court_level=None, cond_priority=None, id=new_uuid())
    return SimpleNamespace(**{**base, **kw})


def _notice(**kw):
    base = dict(category_id=None, legal_entity_id=None, court_level=None, priority=None, reading=None)
    return SimpleNamespace(**{**base, **kw})


# --- select_rule (pure) -------------------------------------------------------

def test_the_rule_with_more_matching_conditions_wins_over_an_earlier_one():
    """AC-017: a specific rule must beat a catch-all even when the catch-all sorts first."""
    broad = _rule(sort_order=1)
    narrow = _rule(sort_order=50, cond_category_id="c1", cond_court_level="HC")
    n = _notice(category_id="c1", court_level="HC")
    assert routing.select_rule([broad, narrow], n) is narrow


def test_equal_specificity_falls_back_to_sort_order_then_age():
    a, b = _rule(sort_order=5, cond_category_id="c1"), _rule(sort_order=9, cond_category_id="c1")
    assert routing.select_rule([b, a], _notice(category_id="c1")) is a
    old = _rule(sort_order=5, cond_category_id="c1", created_at=utcnow() - timedelta(days=1))
    assert routing.select_rule([a, old], _notice(category_id="c1")) is old


def test_a_rule_with_an_unmet_or_inactive_condition_is_skipped():
    assert routing.select_rule([_rule(cond_category_id="c2")], _notice(category_id="c1")) is None
    assert routing.select_rule([_rule(active=False)], _notice()) is None


def test_priority_condition_uses_the_person_set_priority_else_the_ai_urgency():
    """A person's priority must beat what the AI guessed when matching."""
    r = _rule(cond_priority="Critical")
    ai = {"urgency": {"value": "Critical", "confidence": "high"}}
    assert routing.select_rule([r], _notice(reading=ai)) is r
    assert routing.select_rule([r], _notice(reading=ai, priority="Low")) is None


# --- rows ---------------------------------------------------------------------

@pytest.fixture
def env(db_session, monkeypatch):
    import app.models  # noqa: F401
    from app.auth.models import User
    from app.intake.models import IntakeTeam, IntakeTeamMember

    admin = db_session.query(User).filter(User.org_id.is_not(None)).first()
    if admin is None:
        pytest.skip("no user in the test database")
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    org = admin.org_id

    def user(status="active"):
        u = User(org_id=org, email=f"{new_uuid()}@t.example", full_name="Test Person",
                 hashed_password="x", status=status)
        db_session.add(u)
        db_session.flush()
        return u

    def team(members, *, default=False):
        t = IntakeTeam(org_id=org, key=f"t-{new_uuid()[:8]}", name=f"T {new_uuid()[:6]}",
                       strategy="least_loaded", is_default_intake=default)
        db_session.add(t)
        db_session.flush()
        for u, kw in members:
            db_session.add(IntakeTeamMember(org_id=org, team_id=t.id, user_id=u.id, **kw))
        db_session.flush()
        db_session.refresh(t)
        return t

    def notice(**kw):
        n = Notice(**{"org_id": org, "direction": "received", "source": "upload",
                      "review_state": "passed", **kw})
        db_session.add(n)
        db_session.flush()
        return n

    def rule(team_row, **kw):
        r = NoticeRoutingRule(org_id=org, name="r", team_id=team_row.id, ack_limit_minutes=120,
                              priority="High", **kw)
        db_session.add(r)
        db_session.flush()
        return r

    # Only the team under test may be the default: park the real one for this transaction.
    for t in db_session.query(IntakeTeam).filter(IntakeTeam.org_id == org, IntakeTeam.is_default_intake.is_(True)):
        t.is_default_intake = False
    db_session.flush()
    return SimpleNamespace(db=db_session, org=org, user=user, team=team, notice=notice, rule=rule, admin=admin)


def test_rotation_skips_inactive_users_and_members_at_capacity_and_rotates(env):
    """AC-018: three members, one of them an inactive user and one at capacity, so every
    notice goes to the one eligible person; with two eligible they alternate."""
    gone, busy, ok = env.user("deactivated"), env.user(), env.user()
    t = env.team([(gone, {}), (busy, {"capacity": 1}), (ok, {})])
    env.rule(t)
    env.notice(owner_user_id=busy.id, status="open")  # busy is at capacity (1)
    n = env.notice()
    routing.route_notice(env.db, n, actor_user_id=None)
    assert n.owner_user_id == ok.id and n.routed_via == "rotation" and n.team_id == t.id
    assert n.priority == "High" and n.priority_set_by == "rule" and n.ack_limit_minutes == 120
    assert n.ack_due_at is not None

    other = env.user()
    t2 = env.team([(ok, {}), (other, {})])
    env.db.query(NoticeRoutingRule).filter_by(team_id=t.id).delete()
    env.rule(t2)
    picks = []
    for _ in range(2):
        m = env.notice()
        routing.route_notice(env.db, m, actor_user_id=None)
        picks.append(m.owner_user_id)
    assert set(picks) == {ok.id, other.id}


def test_no_eligible_member_goes_to_the_lead_then_the_default_team(env):
    """AC-019: nobody free in the rule's team -> its lead; no lead -> default team."""
    lead, away = env.user(), env.user("deactivated")
    t = env.team([(lead, {"is_lead": True, "capacity": 1}), (away, {})])
    env.rule(t)
    env.notice(owner_user_id=lead.id, status="open")  # lead at capacity: rotation has nobody
    n = env.notice()
    routing.route_notice(env.db, n, actor_user_id=None)
    assert n.owner_user_id == lead.id and n.routed_via == "team_lead"

    fallback_person = env.user()
    env.team([(fallback_person, {})], default=True)
    t_empty = env.team([(away, {})])
    env.db.query(NoticeRoutingRule).delete()
    env.rule(t_empty)
    m = env.notice()
    routing.route_notice(env.db, m, actor_user_id=None)
    assert m.owner_user_id == fallback_person.id and m.routed_via == "default_team"


def test_nobody_anywhere_leaves_no_owner_and_tells_admins_once(env):
    """AC-020: an unroutable notice is visible to admins, not silently ownerless; once only."""
    n = env.notice()
    routing.route_notice(env.db, n, actor_user_id=None)
    routing.route_notice(env.db, n, actor_user_id=None)
    assert n.owner_user_id is None and n.routed_via == "none"
    rows = env.db.query(Notification).filter_by(event_type="notice.unrouted", channel="in_app").all()
    mine = [r for r in rows if r.metadata_json.get("notice_id") == n.id]
    assert len(mine) == len(alerts.admin_user_ids(env.db, env.org))


def test_an_outgoing_notice_is_never_owned_by_the_person_who_filed_it(env):
    """FR-042: the filer cannot be handed their own outgoing notice."""
    filer, other = env.user(), env.user()
    t = env.team([(filer, {}), (other, {})], default=True)
    for _ in range(3):
        n = env.notice(direction="sent", created_by_user_id=filer.id)
        routing.route_notice(env.db, n, actor_user_id=filer.id)
        assert n.owner_user_id == other.id and n.team_id == t.id


def test_a_person_set_priority_is_kept_when_a_rule_routes(env):
    p = env.user()
    t = env.team([(p, {})])
    env.rule(t)
    n = env.notice(priority="Low", priority_set_by="person")
    routing.route_notice(env.db, n, actor_user_id=None)
    assert n.priority == "Low" and n.priority_set_by == "person"


def test_alert_body_carries_only_ref_title_due_and_link_and_is_sent_once(env):
    """AC-021: nothing from the notice's text goes into a mailbox; a repeat is not re-sent."""
    from datetime import date

    u = env.user()
    n = env.notice(subject="Demand for payment", summary="SECRET SUMMARY", counterparty_name="SECRET CO")
    args = dict(org_id=env.org, user_id=u.id, notice=n, event_type="notice.reminder.t3",
                subject="Soon", due=date(2026, 12, 1), key={"stage": "t3"})
    assert alerts.alert(env.db, **args) is True
    assert alerts.alert(env.db, **args) is False
    email = env.db.query(Notification).filter_by(user_id=u.id, channel="email").one()
    assert email.status == "queued"
    assert n.ref in email.body and "Demand for payment" in email.body and f"/notices/{n.id}" in email.body
    assert "01 Dec 2026" in email.body and "SECRET" not in email.body


def test_delivery_marks_the_email_mocked_and_does_not_acknowledge(env):
    """AC-022: a delivered alert is not an acknowledgement."""
    u = env.user()
    n = env.notice(owner_user_id=u.id)
    alerts.alert(env.db, org_id=env.org, user_id=u.id, notice=n, event_type="notice.x",
                 subject="s", due=None, key={"k": "1"})
    out = asyncio.run(alerts.deliver_queued_emails(env.db))
    assert out["mocked"] >= 1
    email = env.db.query(Notification).filter_by(user_id=u.id, channel="email").one()
    assert email.status == "mocked" and n.acknowledged_at is None


def test_switched_off_notice_emails_are_skipped_not_sent_and_not_left_queued(env, monkeypatch):
    """With NOTICE_EMAILS_ENABLED off, no email reaches the provider and the queued row is
    closed as skipped, so turning emails back on can never send a backlog."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "notice_emails_enabled", False)
    u = env.user()
    n = env.notice(owner_user_id=u.id)
    alerts.alert(env.db, org_id=env.org, user_id=u.id, notice=n, event_type="notice.x",
                 subject="s", due=None, key={"k": "off"})

    class _Boom:
        async def send_email(self, **_):
            raise AssertionError("must not send")

    out = asyncio.run(alerts.deliver_queued_emails(env.db, resend=_Boom()))
    assert out["skipped"] >= 1 and out["sent"] == out["mocked"] == 0
    email = env.db.query(Notification).filter_by(user_id=u.id, channel="email").one()
    assert email.status == "skipped"
    assert env.db.query(Notification).filter_by(user_id=u.id, channel="in_app").count() == 1


def test_ack_watch_reminds_at_the_limit_and_tells_the_lead_at_twice_the_limit(env):
    """AC-034: a 2 h rule -> owner reminded at 2 h, lead told at 4 h, each once, still open."""
    owner, lead = env.user(), env.user()
    t = env.team([(owner, {}), (lead, {"is_lead": True})])
    n = env.notice(owner_user_id=owner.id, team_id=t.id, ack_limit_minutes=120, status="open")
    t0 = utcnow()
    n.ack_due_at = t0 + timedelta(hours=2)
    env.db.flush()  # the session does not autoflush: the watch's query must see the date
    assert alerts.run_ack_watch(env.db, now=t0 + timedelta(hours=1)) == {"reminded": 0, "escalated": 0}
    assert alerts.run_ack_watch(env.db, now=t0 + timedelta(hours=2)) == {"reminded": 1, "escalated": 0}
    assert alerts.run_ack_watch(env.db, now=t0 + timedelta(hours=3)) == {"reminded": 0, "escalated": 0}
    assert alerts.run_ack_watch(env.db, now=t0 + timedelta(hours=4)) == {"reminded": 0, "escalated": 1}
    assert alerts.run_ack_watch(env.db, now=t0 + timedelta(hours=9)) == {"reminded": 0, "escalated": 0}
    kinds = {x.event_type: x.user_id for x in env.db.query(Notification).filter_by(channel="in_app")
             if x.metadata_json.get("notice_id") == n.id}
    assert kinds["notice.ack_reminder"] == owner.id and kinds["notice.ack_escalated"] == lead.id
    assert n.status == "open"


def test_ack_watch_ignores_acknowledged_and_closed_notices(env):
    owner = env.user()
    old = utcnow() - timedelta(days=5)
    a = env.notice(owner_user_id=owner.id, ack_limit_minutes=15, ack_due_at=old, acknowledged_at=utcnow())
    c = env.notice(owner_user_id=owner.id, ack_limit_minutes=15, ack_due_at=old, status="responded")
    assert alerts.run_ack_watch(env.db) == {"reminded": 0, "escalated": 0}
    assert a.ack_reminded_at is None and c.ack_reminded_at is None


def test_reassigning_alerts_the_new_owner_resets_the_clock_and_records_from_to(env):
    from app.notices.models import NoticeEvent

    a, b = env.user(), env.user()
    n = env.notice(owner_user_id=a.id, ack_limit_minutes=60, ack_reminded_at=utcnow())
    routing.assign_owner(env.db, n, owner_user_id=b.id, team_id=None, via="manual", actor_user_id=env.admin.id)
    assert n.owner_user_id == b.id and n.ack_reminded_at is None and n.ack_due_at is not None
    ev = env.db.query(NoticeEvent).filter_by(notice_id=n.id, kind="reassigned").one()
    assert ev.data["from"] == a.id and ev.data["to"] == b.id
    assert env.db.query(Notification).filter_by(user_id=b.id, event_type="notice.assigned").count() == 2


# --- teams.py -------------------------------------------------------------------

def test_a_team_used_by_a_routing_rule_cannot_be_deleted(env):
    from fastapi import HTTPException

    from app.intake.teams import TeamService

    t = env.team([(env.user(), {})])
    env.rule(t)
    with pytest.raises(HTTPException) as err:
        TeamService(env.db).delete_team(actor=env.admin, team_id=t.id)
    assert err.value.status_code == 409 and "Notice routing" in err.value.detail


def test_setting_a_new_lead_clears_the_old_one_and_two_leads_are_refused(env):
    from fastapi import HTTPException

    from app.intake.schemas import TeamMemberSpec, TeamUpdate
    from app.intake.teams import TeamService

    a, b = env.user(), env.user()
    t = env.team([(a, {"is_lead": True}), (b, {})])
    svc = TeamService(env.db)
    svc.update_team(actor=env.admin, team_id=t.id, payload=TeamUpdate(members=[
        TeamMemberSpec(user_id=a.id), TeamMemberSpec(user_id=b.id, is_lead=True)]))
    assert svc.team_lead_user_id(team_id=t.id) == b.id
    with pytest.raises(HTTPException) as err:
        svc.update_team(actor=env.admin, team_id=t.id, payload=TeamUpdate(members=[
            TeamMemberSpec(user_id=a.id, is_lead=True), TeamMemberSpec(user_id=b.id, is_lead=True)]))
    assert err.value.status_code == 422
    # a payload that says nothing about leads (an older client) keeps the lead
    svc.update_team(actor=env.admin, team_id=t.id, payload=TeamUpdate(members=[
        TeamMemberSpec(user_id=a.id), TeamMemberSpec(user_id=b.id)]))
    assert svc.team_lead_user_id(team_id=t.id) == b.id

"""Weekly digest (spec 018 A5.18). Failure modes guarded: a digest sent twice in a week, email rows while
emails are off, and a title the person cannot see appearing in their digest."""

from datetime import UTC, datetime

from app.core.config import settings
from app.notices import case_status, digest
from app.notifications.models import Notification
from tests import test_notice_actions as _base

env = _base.env

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def _rows(env, user, channel):
    return env.db.query(Notification).filter_by(user_id=user.id, event_type=digest.EVENT, channel=channel).all()


def _setup(env):
    me = env.person()
    env.perms["value"] = {"notice:assigned"}
    env.notice(owner_user_id=me.id, subject="My visible case", risk="high")
    env.notice(subject="Somebody else's secret case")
    n = env.notice(owner_user_id=me.id, subject="Second")
    from app.notices.models import NoticeHearing

    env.db.add(NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=case_status.local_today(),
                             source="person"))
    env.db.flush()
    return me


def test_once_per_week_per_person_and_no_email_while_off(env, monkeypatch):
    monkeypatch.setattr(settings, "notice_emails_enabled", False)
    me = _setup(env)
    digest.run_weekly_digest(env.db, NOW)
    digest.run_weekly_digest(env.db, NOW)
    assert len(_rows(env, me, "in_app")) == 1 and not _rows(env, me, "email")
    digest.run_weekly_digest(env.db, datetime(2026, 12, 14, 2, 0, tzinfo=UTC))
    assert len(_rows(env, me, "in_app")) == 2


def test_email_row_when_on_and_never_a_hidden_title(env, monkeypatch):
    monkeypatch.setattr(settings, "notice_emails_enabled", True)
    me = _setup(env)
    digest.run_weekly_digest(env.db, NOW)
    mail = _rows(env, me, "email")
    body = _rows(env, me, "in_app")[0].body
    assert len(mail) == 1 and mail[0].status == "queued"
    assert "Second" in body and "secret" not in body and len(body) <= digest.BODY_MAX


def test_body_is_capped_with_and_n_more():
    body = digest._body([("Outcomes to record", [f"Case number {i} " + "x" * 80 for i in range(60)])], "http://x")
    assert len(body) <= digest.BODY_MAX and "more" in body and body.endswith("http://x")

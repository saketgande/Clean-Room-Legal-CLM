"""Bulk actions over many case files (spec 018 A5.8, A5.9).

Failure modes guarded: one refused notice undoing the others, a hidden notice leaking that it exists, a bulk
edit that skips the per-notice permission or audit row, more than 100 ids, and an action with its field
missing silently doing nothing. Service level, one rolled-back transaction (rollback is a no-op here because
the test's single transaction holds every row; the real route commits per notice)."""

import pytest
from pydantic import ValidationError

from app.core.database import new_uuid, utcnow
from app.notices import departments
from app.notices import schemas as s
from app.notices.court.models import CourtCase, CourtCaseChange
from tests import test_notice_actions as _base
from tests.test_notice_actions import _audited
from tests.test_notice_workflow import _raises

env = _base.env


@pytest.fixture(autouse=True)
def _keep_rows(env, monkeypatch):
    monkeypatch.setattr(env.db, "rollback", lambda: None)


def test_one_hidden_id_fails_alone_and_the_rest_succeed(env):
    """A person without notice:read cannot see another owner's case, and that must not stop their own."""
    env.perms["value"] = {"notice:assigned"}
    mine = [env.notice(owner_user_id=env.admin.id) for _ in range(2)]
    theirs = env.notice(owner_user_id=env.person().id)
    dept = departments.department_options()[0]
    r = env.svc.bulk(env.admin, s.BulkRequest(
        notice_ids=[mine[0].id, theirs.id, "missing", mine[1].id], action="set_department", department=dept))
    assert r.done == [mine[0].id, mine[1].id]
    assert {(f.notice_id, f.reason) for f in r.failed} == {(theirs.id, "not found"), ("missing", "not found")}
    assert theirs.department is None and all(n.department == dept for n in mine)
    assert all(_audited(env, n, "notice.department_set") == 1 for n in mine)  # one audit row per changed notice


def test_a_notice_you_can_see_but_not_act_on_is_refused_with_its_reason(env):
    """Visible is not the same as allowed: the per-notice permission must run for every id."""
    env.perms["value"] = {"notice:assigned", "notice:read"}
    n = env.notice(owner_user_id=env.person().id)
    r = env.svc.bulk(env.admin, s.BulkRequest(notice_ids=[n.id], action="set_risk", risk="high"))
    assert r.done == [] and r.failed[0].notice_id == n.id and r.failed[0].reason and n.risk is None


def test_set_risk_and_reassign_and_review(env):
    """The three other actions reach the same service methods as the single-notice routes."""
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False)
    env.db.add(c)
    env.db.flush()
    env.db.add(CourtCaseChange(org_id=env.org, court_case_id=c.id, field="status", old_value="a", new_value="b",
                               source="court_record", fetched_at=utcnow(), alert_kind="status"))
    n = env.notice(owner_user_id=env.admin.id, court_case_id=c.id)
    new_owner = env.person()
    assert env.svc.bulk(env.admin, s.BulkRequest(notice_ids=[n.id], action="set_risk", risk="low")).done == [n.id]
    assert n.risk == "low"
    assert env.svc.bulk(env.admin, s.BulkRequest(
        notice_ids=[n.id], action="reassign", owner_user_id=new_owner.id)).done == [n.id]
    assert n.owner_user_id == new_owner.id
    r = env.svc.bulk(env.admin, s.BulkRequest(notice_ids=[n.id], action="review_updates", note="ok"))
    assert r.done == [n.id] and _audited(env, n, "notice.court_updates_reviewed") == 1


def test_a_missing_field_is_422_before_anything_changes(env):
    """'Set department' with no department must be refused up front, not report every id as done."""
    n = env.notice(owner_user_id=env.admin.id)
    for a in ("set_department", "set_risk", "reassign"):
        _raises(422, env.svc.bulk, env.admin, s.BulkRequest(notice_ids=[n.id], action=a))
    _raises(422, env.svc.bulk, env.admin, s.BulkRequest(
        notice_ids=[n.id], action="set_department", department="Not a department"))
    assert _audited(env, n, "notice.edited") == 0


def test_more_than_100_ids_or_none_is_refused_by_the_schema():
    """A bulk call is one request: the cap keeps it from holding the audit lock for minutes."""
    with pytest.raises(ValidationError):
        s.BulkRequest(notice_ids=[str(i) for i in range(101)], action="set_risk", risk="low")
    with pytest.raises(ValidationError):
        s.BulkRequest(notice_ids=[], action="set_risk", risk="low")

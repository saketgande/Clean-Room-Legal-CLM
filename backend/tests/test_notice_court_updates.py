"""Court updates review on a case file (spec 018 A5.6).

Failure modes guarded: a Review button shown to someone who would get 403, an id from another case accepted,
a second press that writes a second audit row, a reviewed update still counted, a closed case still holding
updates 'to review', and the day-one 'On file' items offering a button or counting as work.
Service level, one rolled-back transaction."""

from datetime import timedelta

from app.core.database import new_uuid, utcnow
from app.notices import case_status
from app.notices import schemas as s
from app.notices.court.models import CourtCase, CourtCaseChange, CourtCaseOrder
from tests import test_notice_actions as _base
from tests.test_notice_actions import _audited, _kinds
from tests.test_notice_workflow import _raises

env = _base.env
TODAY = case_status.local_today()


def _setup(env, n_changes=2, **kw):
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False, **kw)
    env.db.add(c)
    env.db.flush()
    n = env.notice(owner_user_id=env.admin.id, court_case_id=c.id)
    ch = []
    for i in range(n_changes):
        x = CourtCaseChange(org_id=env.org, court_case_id=c.id, field="status", old_value="a", new_value=str(i),
                            source="court_record", fetched_at=utcnow() - timedelta(hours=i), alert_kind="status")
        env.db.add(x)
        ch.append(x)
    env.db.flush()
    return c, n, ch


def test_detail_lists_updates_with_can_review_and_the_to_review_count(env):
    """can_review is decided by the server so no button can answer 403."""
    _, n, _ = _setup(env)
    d = env.svc.get_detail(env.admin, n.id)
    assert d.to_review == 2 and len(d.court_updates) == 2 and all(u.can_review for u in d.court_updates)
    assert "review_updates" in d.allowed_actions
    env.perms["value"] = {"notice:assigned", "notice:read"}
    other = env.person()
    d = env.svc.get_detail(other, n.id)
    assert d.to_review == 2 and not any(u.can_review for u in d.court_updates)
    assert "review_updates" not in d.allowed_actions


def test_owner_reviews_some_and_a_repeat_is_a_no_op(env):
    """A double click must not write a second audit row or move the first reviewer's stamp."""
    _, n, ch = _setup(env)
    d = env.svc.review_updates(env.admin, n.id, s.ReviewUpdatesRequest(change_ids=[ch[0].id], note="seen"))
    assert d.to_review == 1
    done = next(u for u in d.court_updates if u.id == ch[0].id)
    assert done.reviewed_at and done.reviewed_by.id == env.admin.id and done.review_note == "seen"
    assert not done.can_review
    env.svc.review_updates(env.admin, n.id, s.ReviewUpdatesRequest(change_ids=[ch[0].id]))
    assert _audited(env, n, "notice.court_updates_reviewed") == 1
    assert _kinds(env, n).count("court_updates_reviewed") == 1
    d = env.svc.review_updates(env.admin, n.id, s.ReviewUpdatesRequest())  # null = all that remain
    assert d.to_review == 0 and _audited(env, n, "notice.court_updates_reviewed") == 2


def test_review_refuses_a_stranger_and_an_unknown_id(env):
    """Another case's change id must 404, and a non-owner without notice:update must 403."""
    _, n, ch = _setup(env, 1)
    _, _, other_ch = _setup(env, 1)
    _raises(404, env.svc.review_updates, env.admin, n.id, s.ReviewUpdatesRequest(change_ids=[other_ch[0].id]))
    _raises(404, env.svc.review_updates, env.admin, n.id, s.ReviewUpdatesRequest(change_ids=["nope"]))
    assert ch[0].reviewed_at is None
    env.perms["value"] = {"notice:assigned", "notice:read"}
    _raises(403, env.svc.review_updates, env.person(), n.id, s.ReviewUpdatesRequest())


def test_legal_team_can_review_a_case_it_does_not_own(env):
    """notice:update opens review for the legal team."""
    _, n, _ = _setup(env, 1)
    n.owner_user_id = env.person().id
    d = env.svc.review_updates(env.admin, n.id, s.ReviewUpdatesRequest())
    assert d.to_review == 0


def test_closing_a_case_reviews_the_rest(env):
    """A closed case must not keep nagging with updates nobody can act on."""
    _, n, ch = _setup(env)
    d = env.svc.close(env.admin, n.id, s.NoteRequest(note="done"))
    assert d.to_review == 0 and all(c.reviewed_at for c in ch)
    assert "court_updates_reviewed" in _kinds(env, n)


def test_day_one_items_are_on_file_and_never_to_review(env):
    """A baseline link writes no change rows; recent orders and a decision still show, without a button."""
    c, n, _ = _setup(env, 0, decision_date=TODAY - timedelta(days=3))
    env.db.add(CourtCaseOrder(org_id=env.org, court_case_id=c.id, baseline=True, order_date=TODAY - timedelta(days=2),
                              provider_order_ref=new_uuid()[:8], kind="interim", description="Order on bail"))
    env.db.add(CourtCaseOrder(org_id=env.org, court_case_id=c.id, baseline=True, order_date=TODAY - timedelta(days=40),
                              provider_order_ref=new_uuid()[:8], kind="interim", description="Old order"))
    env.db.flush()
    d = env.svc.get_detail(env.admin, n.id)
    assert [(u.kind, u.source, u.can_review) for u in d.court_updates] == [
        ("order", "record", False), ("decided", "record", False)]
    assert d.to_review == 0

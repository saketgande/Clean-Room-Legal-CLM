"""Register screen additions (spec 018, T050): unassigned + court_stale filters, the unassigned
tile and counterparty_name on list rows. Same harness as test_notice_search_reports."""

import pytest
from sqlalchemy import select

import app.models
from app.auth.models import User
from app.core import deps, org_access
from app.core.database import SessionLocal, new_uuid
from app.main import app
from app.notices import access
from app.notices import routes as nr
from app.notices.court.models import CourtCase
from app.notices.models import Notice
from app.parties.models import LegalEntity

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
LIST, SUMMARY = "/api/v1/notices", "/api/v1/notices/summary"


@pytest.fixture
def env(monkeypatch, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    who = {"perms": set(ALL)}
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: who["perms"])
    monkeypatch.setattr(org_access, "effective_permission_values", lambda _db, *, user: who["perms"])
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[nr._NOTICES_VIEW] = lambda: None

    class E:
        pass

    e = E()
    e.db, e.admin, e.client, e.who = db, admin, client, who
    ent = LegalEntity(org_id=admin.org_id, name=f"Reg {new_uuid()[:8]}")
    db.add(ent)
    db.flush()
    e.ent = ent

    def notice(**kw):
        n = Notice(**{"org_id": admin.org_id, "direction": "received", "source": "upload",
                      "review_state": "passed", "status": "open", "subject": "Demand",
                      "legal_entity_id": ent.id, **kw})
        db.add(n)
        db.flush()
        return n

    def case(state, n):
        c = CourtCase(org_id=admin.org_id, provider_case_id=f"{new_uuid()[:8]}{n}".ljust(16, "0"),
                      is_official_cnr=False, sync_state=state)
        db.add(c)
        db.flush()
        return c

    def ids(**params):
        r = client.get(LIST, params={"legal_entity_id": ent.id, "page_size": 200, **params})
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    e.notice, e.case, e.ids = notice, case, ids
    e.unassigned = lambda: client.get(SUMMARY).json()["unassigned"]
    yield e
    app.dependency_overrides.pop(nr._NOTICES_VIEW, None)
    db.rollback()
    db.close()


def test_unassigned_filter_alone_and_with_open_tab(env):
    """A notice with an owner (or a closed one under tab=open) must not leak into the unassigned list."""
    free = env.notice()
    env.notice(owner_user_id=env.admin.id)
    closed = env.notice(status="closed", closure_reason="closed")
    assert env.ids(tab="all", unassigned=True) == {free.id, closed.id}
    assert env.ids(tab="open", unassigned=True) == {free.id}


def test_court_stale_filter_alone_and_with_open_tab(env):
    """Healthy or case-less notices must not match; the filter uses the summary's definition."""
    bad = env.notice(court_case_id=env.case("failing", 1).id)
    env.notice(court_case_id=env.case("ok", 2).id)
    env.notice()
    shut = env.notice(status="closed", closure_reason="closed", court_case_id=env.case("stale", 3).id)
    assert env.ids(tab="all", court_stale=True) == {bad.id, shut.id}
    assert env.ids(tab="open", court_stale=True) == {bad.id}


def test_new_filters_combine_with_each_other(env):
    """Both flags together are an AND, not an OR."""
    both = env.notice(court_case_id=env.case("stale", 4).id)
    env.notice(court_case_id=env.case("stale", 5).id, owner_user_id=env.admin.id)
    env.notice()
    assert env.ids(unassigned=True, court_stale=True) == {both.id}


def test_unassigned_tile_ignores_closed_and_invisible_notices(env):
    """The tile counts open ownerless notices the viewer can see: not closed, not another user's."""
    before = env.unassigned()
    env.notice()
    env.notice(status="closed", closure_reason="closed")
    assert env.unassigned() == before + 1
    stranger = User(org_id=env.admin.org_id, email=f"{new_uuid()}@t.example", full_name="Other",
                    hashed_password="x", status="active")
    env.db.add(stranger)
    env.db.flush()
    env.notice(owner_user_id=stranger.id)  # has an owner anyway: never counted
    env.who["perms"] = {"notice:assigned"}  # admin is neither owner nor member of the ownerless one
    assert env.unassigned() <= before + 1
    env.who["perms"] = set(ALL)
    assert env.unassigned() == before + 1


def test_list_rows_carry_counterparty_name(env):
    """The Register shows the counterparty; the row must carry it (null when unknown)."""
    a = env.notice(counterparty_name="Acme Pvt Ltd")
    b = env.notice()
    rows = {i["id"]: i for i in env.client.get(
        LIST, params={"legal_entity_id": env.ent.id}).json()["items"]}
    assert rows[a.id]["counterparty_name"] == "Acme Pvt Ltd" and rows[b.id]["counterparty_name"] is None
    assert env.client.get(f"{LIST}/{a.id}").json()["counterparty_name"] == "Acme Pvt Ltd"

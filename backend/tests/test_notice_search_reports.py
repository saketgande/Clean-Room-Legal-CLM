"""Notice list search, tabs and reports through the HTTP routes (spec 018: AC-036..038).

Same harness as test_notice_visibility: real router, caller and session swapped in,
rolled back at the end.
"""

import pytest
from sqlalchemy import select

import app.models
from app.auth.models import User
from app.core import deps, org_access
from app.core.database import SessionLocal, new_uuid
from app.integrations.storage import StorageService
from app.main import app
from app.notices import access
from app.notices import routes as nr
from app.notices.models import Notice
from app.notices.registration import IncomingFile, register_notice

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}


@pytest.fixture
def env(monkeypatch, tmp_path, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr("app.notices.service.storage_service", StorageService(root=tmp_path))
    who = {"perms": set(ALL)}
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: who["perms"])
    monkeypatch.setattr(org_access, "effective_permission_values", lambda _db, *, user: who["perms"])
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    app.dependency_overrides[deps.get_db] = lambda: db
    for guard in (nr._NOTICES_VIEW, nr._NOTICES_ADD, nr._NOTICES_EDIT, nr._NOTICES_DELETE):
        app.dependency_overrides[guard] = lambda: None

    class E:
        pass

    e = E()
    e.db, e.admin, e.client, e.who, e.store = db, admin, client, who, StorageService(root=tmp_path)
    e.tag = new_uuid()[:8]

    def notice(**kw):
        n = Notice(**{"org_id": admin.org_id, "direction": "received", "source": "upload",
                      "review_state": "passed", "status": "open", "subject": "Demand", **kw})
        db.add(n)
        db.flush()
        return n

    e.notice = notice
    yield e
    db.rollback()
    db.close()


def _ids(r):
    assert r.status_code == 200, r.text
    return {row["id"] for row in r.json()["items"]}


def test_search_by_case_number_and_status_filter(env):
    """AC-036: a case number finds the notice, and the status filter narrows it."""
    a = env.notice(case_number=f"CS/{env.tag}/2026", status="open")
    b = env.notice(case_number=f"CS/{env.tag}/2025", status="responded")
    env.notice(case_number="CS/other/1")
    ids = _ids(env.client.get("/api/v1/notices", params={"tab": "all", "q": env.tag}))
    assert ids == {a.id, b.id}
    only = _ids(env.client.get("/api/v1/notices", params={"tab": "all", "q": env.tag,
                                                          "status": "responded"}))
    assert only == {b.id}


def test_search_finds_a_phrase_in_the_notice_text(env):
    """AC-036: full-text search reads the extracted document text."""
    word = f"zebraquartz{env.tag}"
    n = register_notice(
        env.db, org_id=env.admin.org_id, actor_user_id=env.admin.id, direction="received",
        source="upload", files=[IncomingFile("n.txt", "text/plain",
                                             f"Please remit the {word} amount.".encode(), "original")],
        review_state="passed", storage=env.store)
    env.db.execute(
        __import__("sqlalchemy").text("UPDATE notice_document SET extracted_text = :t WHERE notice_id = :n"),
        {"t": f"Please remit the {word} amount.", "n": n.id})
    env.notice(subject="Unrelated")
    assert _ids(env.client.get("/api/v1/notices", params={"tab": "all", "q": word})) == {n.id}


def test_each_tab_holds_only_its_notices(env):
    """AC-037: open excludes closed, closed holds only closed, the queues hold theirs."""
    open_n = env.notice(subject=f"o{env.tag}")
    closed = env.notice(status="closed", closure_reason="closed", subject=f"c{env.tag}")
    review = env.notice(review_state="needs_review", subject=f"r{env.tag}")
    match = env.notice(court_match_state="needs_confirmation", subject=f"m{env.tag}")

    def tab(name):
        return _ids(env.client.get("/api/v1/notices", params={"tab": name, "page_size": 200}))

    assert open_n.id in tab("open") and closed.id not in tab("open")
    assert closed.id in tab("closed") and open_n.id not in tab("closed")
    assert review.id in tab("needs_review") and open_n.id not in tab("needs_review")
    assert match.id in tab("confirm_match") and open_n.id not in tab("confirm_match")
    tabs = env.client.get("/api/v1/notices/summary").json()["tabs"]
    assert tabs["needs_review"] >= 1 and tabs["closed"] >= 1


def test_summary_counts_distinct_stale_cases_the_viewer_can_see(env):
    """F1: the stale-court warning counts each unhealthy case, and only one behind an open,
    visible notice (not an ok case, not a closed notice's case, not another person's)."""
    from app.notices.court.models import CourtCase

    def case(state, n):
        c = CourtCase(org_id=env.admin.org_id, provider_case_id=f"{env.tag}{n}".ljust(16, "0"),
                      is_official_cnr=False, sync_state=state)
        env.db.add(c)
        env.db.flush()
        return c

    def stale():
        r = env.client.get("/api/v1/notices/summary")
        assert r.status_code == 200, r.text
        return r.json()["court_stale"]

    base = stale()
    env.who["perms"] = {"notice:assigned"}
    base_low = stale()
    env.who["perms"] = set(ALL)
    stranger = User(org_id=env.admin.org_id, email=f"{new_uuid()}@t.example", full_name="Other",
                    hashed_password="x", status="active")
    env.db.add(stranger)
    env.db.flush()
    stale_c, failing_c, ok_c, closed_c, hidden_c = (
        case("stale", 1), case("failing", 2), case("ok", 3), case("failing", 4), case("stale", 5))
    env.notice(court_case_id=stale_c.id)  # one case file per court case, so each case counts once
    env.notice(court_case_id=failing_c.id)
    env.notice(court_case_id=ok_c.id)
    env.notice(court_case_id=closed_c.id, status="closed", closure_reason="closed")
    env.notice(court_case_id=hidden_c.id, owner_user_id=stranger.id)
    assert stale() == base + 3  # stale, failing, and the stranger's (notice:read sees all)
    env.who["perms"] = {"notice:assigned"}
    assert stale() == base_low  # without notice:read, none of these are the viewer's own

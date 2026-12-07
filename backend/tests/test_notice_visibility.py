"""Who can reach a notice through the HTTP routes, and that every change is on the record
(spec 018: AC-052, AC-080..083, FR-099..103).

Drives the real router with the caller and the session swapped in (commit -> flush, rolled
back at the end). Permissions are patched per user, screen guards are bypassed because
they are covered by test_screen_level_enforcement.
"""

from datetime import date

import pytest
from sqlalchemy import select

import app.models
from app.auth.models import User
from app.core import deps, org_access
from app.core.audit import AuditLog
from app.core.database import SessionLocal, new_uuid
from app.intake.models import IntakeTeam, IntakeTeamMember
from app.integrations.storage import StorageService
from app.main import app
from app.notices import access
from app.notices import routes as nr
from app.notices.models import Notice, NoticeEvent
from app.notices.registration import IncomingFile, register_notice
from app.organizations.models import Organization

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
HR = {"notice:assigned"}


@pytest.fixture
def env(monkeypatch, tmp_path, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    org = admin.org_id
    store = StorageService(root=tmp_path)
    monkeypatch.setattr("app.notices.service.storage_service", store)

    def person(org_id=org):
        u = User(org_id=org_id, email=f"{new_uuid()}@t.example", full_name="Hr Person",
                 hashed_password="x", status="active")
        db.add(u)
        db.flush()
        return u

    perms: dict[str, set] = {admin.id: set(ALL)}
    who = {"user": admin}

    def effective(_db, *, user):
        return perms.get(user.id, set())

    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: effective(_db, user=user))
    monkeypatch.setattr(org_access, "effective_permission_values", effective)
    app.dependency_overrides[deps.get_current_user] = lambda: who["user"]
    app.dependency_overrides[deps.get_db] = lambda: db
    for guard in (nr._NOTICES_VIEW, nr._NOTICES_ADD, nr._NOTICES_EDIT, nr._NOTICES_DELETE):
        app.dependency_overrides[guard] = lambda: None

    def notice(**kw):
        n = Notice(**{"org_id": org, "direction": "received", "source": "upload",
                      "review_state": "passed", "status": "open", "subject": "Demand", **kw})
        db.add(n)
        db.flush()
        return n

    def as_user(u, p):
        perms[u.id] = set(p)
        who["user"] = u

    class E:
        pass

    e = E()
    e.__dict__.update(db=db, admin=admin, org=org, person=person, notice=notice, as_user=as_user,
                      store=store, client=client)
    yield e
    db.rollback()
    db.close()


def _team(e, members):
    t = IntakeTeam(org_id=e.org, key=f"t-{new_uuid()[:8]}", name=f"HR {new_uuid()[:6]}",
                   strategy="round_robin")
    e.db.add(t)
    e.db.flush()
    for u in members:
        e.db.add(IntakeTeamMember(org_id=e.org, team_id=t.id, user_id=u.id))
    e.db.flush()
    return t


def test_a_user_without_read_sees_only_own_and_team_notices(env):
    """AC-080: the HR member's list holds what is assigned to them or their team, and
    the queue tabs are closed to them."""
    hr = env.person()
    team = _team(env, [hr])
    mine = env.notice(owner_user_id=hr.id)
    theirs_by_team = env.notice(team_id=team.id)
    other = env.notice(owner_user_id=env.admin.id)
    env.as_user(hr, HR)
    r = env.client.get("/api/v1/notices", params={"tab": "all", "page_size": 200})
    assert r.status_code == 200
    ids = {row["id"] for row in r.json()["items"]}
    assert {mine.id, theirs_by_team.id} <= ids and other.id not in ids
    for tab in ("needs_review", "confirm_match"):
        assert env.client.get("/api/v1/notices", params={"tab": tab}).status_code == 403


@pytest.mark.parametrize("method,suffix,body", [
    ("get", "", None),
    ("get", "/documents/x/content", None),
    ("post", "/acknowledge", None),
    ("post", "/deadlines", {"due_date": "2030-01-01", "title": "x"}),
    ("post", "/close", {}),
    ("patch", "", {"subject": "x"}),
])
def test_an_invisible_notice_is_not_found_never_forbidden(env, method, suffix, body):
    """AC-052: a notice the caller may not see answers 404, so its existence is not
    confirmed."""
    hidden = env.notice(owner_user_id=env.admin.id)
    env.as_user(env.person(), HR)
    r = env.client.request(method, f"/api/v1/notices/{hidden.id}{suffix}", json=body)
    assert r.status_code == 404 and r.json()["detail"] == "Notice not found"


def test_a_visible_non_owner_without_update_is_told_why(env):
    """The owner-or-legal rule: a team member who is not the owner gets the plain 403."""
    hr = env.person()
    team = _team(env, [hr])
    n = env.notice(team_id=team.id, owner_user_id=env.admin.id)
    env.as_user(hr, HR)
    r = env.client.post(f"/api/v1/notices/{n.id}/close", json={})
    assert r.status_code == 403
    assert r.json()["detail"] == "Only the notice's owner or the legal team can do this."


@pytest.mark.parametrize("method,path,body", [
    ("get", "/categories", None),  # readable by A, so only the writes below are closed
    ("post", "/categories", {"key": "zz_cat", "name": "Zed"}),
    ("get", "/routing-rules", None),
    ("post", "/routing-rules/reorder", {"ids": ["x"]}),
    ("post", "/categories/reorder", {"ids": ["x"]}),
])
def test_admin_routes_refuse_a_non_admin(env, method, path, body):
    """AC-081: categories (write) and routing rules are administration."""
    env.as_user(env.person(), HR)
    r = env.client.request(method, f"/api/v1/notices{path}", json=body)
    assert r.status_code == (200 if path == "/categories" and method == "get" else 403)


def test_a_notice_of_another_org_is_not_found(env):
    """AC-083: org Y asking for org X's notice gets the same 404."""
    n = env.notice(owner_user_id=env.admin.id)
    other_org = Organization(name="Other", slug=f"o-{new_uuid()[:8]}")
    env.db.add(other_org)
    env.db.flush()
    stranger = env.person(other_org.id)
    env.as_user(stranger, ALL)
    assert env.client.get(f"/api/v1/notices/{n.id}").status_code == 404


def _count_audit(env, n, action):
    return env.db.query(AuditLog).filter_by(resource_id=n.id, action=action).count()


def _count_event(env, n, kind):
    return env.db.query(NoticeEvent).filter_by(notice_id=n.id, kind=kind).count()


@pytest.mark.parametrize("method,suffix,body,action,kind", [
    ("post", "/acknowledge", None, "notice.acknowledged", "acknowledged"),
    ("post", "/close", {"note": "done"}, "notice.closed", "closed"),
    ("post", "/not-ours", {"reason": "not addressed to us"}, "notice.not_ours", "not_ours"),
    ("post", "/response", {"summary": "Replied", "responded_on": str(date.today())},
     "notice.response_recorded", "response_recorded"),
    ("post", "/deadlines", {"due_date": "2030-01-01", "title": "File reply"},
     "notice.deadline.created", "deadline_created"),
    ("post", "/legal-hold", {"on": True}, "notice.legal_hold_changed", "legal_hold_changed"),
    ("patch", "", {"subject": "A new subject"}, "notice.edited", "edited"),
    ("delete", "", None, "notice.deleted", "deleted"),
])
def test_every_mutation_writes_an_audit_row_and_a_timeline_event(
        env, method, suffix, body, action, kind):
    """AC-082: each change leaves an audit row and a timeline event in the same
    transaction (a mutation that skips either is invisible to compliance)."""
    n = env.notice(owner_user_id=env.admin.id)
    before = (_count_audit(env, n, action), _count_event(env, n, kind))
    r = env.client.request(method, f"/api/v1/notices/{n.id}", json=body) if not suffix else \
        env.client.request(method, f"/api/v1/notices/{n.id}{suffix}", json=body)
    assert r.status_code in (200, 201, 204), r.text
    assert _count_audit(env, n, action) == before[0] + 1
    assert _count_event(env, n, kind) == before[1] + 1


def test_viewing_and_downloading_an_original_is_audited(env):
    """AC-082: opening or downloading the file is itself on the record, with the right
    headers."""
    n = register_notice(
        env.db, org_id=env.org, actor_user_id=env.admin.id, direction="received", source="upload",
        files=[IncomingFile("n.txt", "text/plain", b"Pay in 15 days.", "original")],
        review_state="passed", storage=env.store)
    doc_id = n.documents[0].id if hasattr(n, "documents") else \
        env.client.get(f"/api/v1/notices/{n.id}").json()["documents"][0]["id"]
    r = env.client.get(f"/api/v1/notices/{n.id}/documents/{doc_id}/content")
    assert r.status_code == 200 and r.content == b"Pay in 15 days."
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["x-content-type-options"] == "nosniff"
    d = env.client.get(f"/api/v1/notices/{n.id}/documents/{doc_id}/content", params={"download": True})
    assert d.headers["content-disposition"].startswith("attachment")
    assert _count_audit(env, n, "notice.document.viewed") == 1
    assert _count_audit(env, n, "notice.document.downloaded") == 1


def test_delete_under_legal_hold_is_refused_and_audited(env):
    """AC-039: the refusal is a 409 and the attempt stays on the record."""
    n = env.notice(owner_user_id=env.admin.id, legal_hold=True)
    r = env.client.delete(f"/api/v1/notices/{n.id}")
    assert r.status_code == 409
    assert _count_audit(env, n, "notice.delete_refused") == 1

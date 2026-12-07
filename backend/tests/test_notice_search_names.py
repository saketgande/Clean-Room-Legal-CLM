"""Search names (spec 018 addendum A1): AC-086..AC-089, AC-091 and the no-discovery-yet path.

Service-level on the test database in a rolled-back transaction (commit swapped for flush),
like test_notice_admin.py; one route test pins the 401 and the permission gate."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.audit import AuditLog
from app.core.database import SessionLocal
from app.notices import search_names as sn
from app.notices.checks import normalize_entity_name
from app.parties.models import LegalEntity


@pytest.fixture
def db(monkeypatch):
    session = SessionLocal()
    monkeypatch.setattr(session, "commit", session.flush)
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def user(db):
    u = db.scalar(select(User).order_by(User.created_at))
    if u is None:
        pytest.skip("needs a seeded user")
    return u


@pytest.fixture
def entity(db, user):
    tag = uuid.uuid4().hex[:6]
    e = sn.create_entity(db, user, f"ABC{tag} India Pvt Ltd")
    return e


def test_rule_variants_cover_suffix_forms_and_never_repeat_the_name():
    """AC-088: 'Pvt Ltd' must offer 'Private Limited' and 'Pvt. Ltd.'; the name itself is never offered."""
    v = sn.rule_variants("ABC India Pvt Ltd")
    assert "ABC India Private Limited" in v and "ABC India Pvt. Ltd." in v
    assert "ABC India Pvt Ltd" not in v and len(v) == len({x.lower() for x in v}) and len(v) <= 20
    assert "Tata and Sons Limited" in sn.rule_variants("Tata & Sons Ltd")
    assert "Acme Ltd" in sn.rule_variants("The Acme Ltd")


def test_resolve_ignores_punctuation_and_suffix_spelling(db, user, entity):
    """AC-087: 'abc... private limited' finds the 'Pvt Ltd' entity instead of offering a duplicate."""
    typed = entity.name.lower().replace("pvt ltd", "private limited")
    assert sn.resolve(db, user.org_id, typed).entity.id == entity.id
    assert sn.resolve(db, user.org_id, "Nobody Here Inc").entity is None
    with pytest.raises(HTTPException) as e:
        sn.create_entity(db, user, typed)
    assert e.value.status_code == 409


def test_suggest_returns_rule_and_ai_without_saved_names(db, user, entity):
    """AC-088: rule-made first, AI after (mock), nothing already saved."""
    sn.save(db, user, entity.id, ["ABC India Private Limited"])
    out = sn.suggest(db, user, entity.id)
    names = [x.name for x in out.suggestions]
    assert out.ai_available and "ABC India Private Limited" not in names
    assert {x.source for x in out.suggestions} == {"rule", "ai"}
    assert [x.source for x in out.suggestions] == sorted((x.source for x in out.suggestions), reverse=True)


def test_ai_failure_keeps_rule_variants(db, user, entity, monkeypatch):
    """FR-109: a failing AI must not block; rule names still come back with a plain message."""
    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(sn, "ai_aliases", boom)
    out = sn.suggest(db, user, entity.id)
    assert not out.ai_available and out.ai_message and out.suggestions
    assert all(x.source == "rule" for x in out.suggestions)


def test_save_updates_admin_list_audits_and_never_calls_the_provider(db, user, entity, monkeypatch):
    """AC-089/AC-091 (A3): exactly the ticked names land on LegalEntity.aliases with before/after audit,
    and saving never searches: a person starts the (paid) search from Entities."""
    from app.notices.court import provider_calls as pc

    def no_call(*a, **k):
        raise AssertionError("saving names must not call the court provider")
    monkeypatch.setattr(pc.CourtCalls, "_call", no_call)
    saved = sn.save(db, user, entity.id, ["ABC India Private Limited", "ABC India Pvt. Ltd."])
    assert saved.added == ["ABC India Private Limited", "ABC India Pvt. Ltd."] and saved.removed == []
    assert db.get(LegalEntity, entity.id).aliases == saved.entity.aliases
    assert not hasattr(saved, "search")
    row = db.scalars(select(AuditLog).where(AuditLog.resource_id == entity.id,
                                            AuditLog.action == "legal_entity.updated")).first()
    assert row.before["aliases"] == [] and len(row.after["aliases"]) == 2
    again = sn.save(db, user, entity.id, ["ABC India Pvt. Ltd."])
    assert again.added == [] and again.removed == ["ABC India Private Limited"]


def test_suggestion_kinds_and_too_broad(db, user, entity, monkeypatch):
    """A3: every suggestion carries a kind; a one-word or short name is offered as too_broad, unticked."""
    monkeypatch.setattr(sn, "ai_aliases", lambda *a: [("ABC Old Name Limited", "renamed", "former_name"),
                                                     ("ABC", "short", "short_form")])
    got = {x.name: x for x in sn.suggest(db, user, entity.id).suggestions}
    assert got["ABC Old Name Limited"].kind == "former_name" and got["ABC Old Name Limited"].preselected
    assert got["ABC"].kind == "too_broad" and not got["ABC"].preselected
    assert got["ABC"].note == "Too broad: would match other parties' cases."
    assert {x.kind for x in got.values() if x.source == "rule" and x.preselected} == {"spelling"}


def test_save_rejects_duplicates_and_unknown_entity(db, user, entity):
    """Same rules as Admin (422 for a repeated name); another id is a 404, never a leak."""
    with pytest.raises(HTTPException) as e:
        sn.save(db, user, entity.id, ["A b", "a B"])
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        sn.save(db, user, "nope", [])
    assert e.value.status_code == 404


def test_normalize_is_the_checks_one():
    assert normalize_entity_name("ABC Private Limited") == normalize_entity_name("abc pvt. ltd.")


def test_routes_require_login(client=None):
    """The five static paths exist ahead of /{notice_id} and are not public."""
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app)
    assert c.get("/api/v1/notices/search-names").status_code == 401
    assert c.put("/api/v1/notices/search-names/x", json={"aliases": []}).status_code == 401


@pytest.mark.parametrize("method,path,body", [
    ("get", "/search-names", None),
    ("post", "/search-names/resolve", {"name": "Acme Ltd"}),
    ("post", "/search-names/x/suggest", None),
    ("post", "/search-names/entities", {"name": "Acme Ltd"}),
    ("put", "/search-names/x", {"aliases": []}),
])
def test_search_names_routes_are_permission_gated(client, method, path, body):
    """AC-086: no notice:read -> 403 on the read routes; read without notice:update -> 403 on the
    write routes. A route left on the wrong guard lets a viewer rewrite the names the court search uses."""
    from app.core import deps, org_access
    from app.main import app
    from app.notices import routes as nr

    write = path in ("/search-names/entities", "/search-names/x")
    granted = {"notice:assigned", "notice:read"} if write else {"notice:assigned"}
    me = SimpleNamespace(id="u", org_id="o", status="active")
    orig = org_access.effective_permission_values
    org_access.effective_permission_values = lambda _db, *, user: granted
    app.dependency_overrides[deps.get_current_user] = lambda: me
    app.dependency_overrides[deps.get_db] = lambda: None
    guards = (nr._NOTICES_VIEW, nr._NOTICES_EDIT)  # screen level is not what is under test
    for g in guards:
        app.dependency_overrides[g] = lambda: None
    try:
        r = getattr(client, method)(f"/api/v1/notices{path}", **({"json": body} if body else {}))
    finally:
        org_access.effective_permission_values = orig
        app.dependency_overrides.pop(deps.get_current_user, None)
        app.dependency_overrides.pop(deps.get_db, None)
        for g in guards:
            app.dependency_overrides.pop(g, None)
    assert r.status_code == 403, r.text

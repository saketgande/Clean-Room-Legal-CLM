"""Notice categories, routing rules and entity aliases (spec 018: FR-012,
FR-017, FR-018, FR-019, FR-046, FR-058).

Runs on the test database inside one transaction that is rolled back (commit is
swapped for flush), so nothing is left behind. Routes for categories and rules are
wired separately; these tests drive the service functions the routes call.
"""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.models  # noqa: F401  (registers every mapper)
from app.auth.models import User
from app.core.database import SessionLocal
from app.intake.models import IntakeTeam
from app.notices import admin
from app.notices import schemas as s
from app.notices.models import Notice, NoticeDeadline
from app.parties import service as parties
from app.parties.routes import EntityIn, EntityPatch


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
def team(db, user):
    t = IntakeTeam(org_id=user.org_id, key=f"t{uuid.uuid4().hex[:8]}", name=f"Team {uuid.uuid4().hex[:6]}")
    db.add(t)
    db.flush()
    return t


def _rule(team, **over):
    base = dict(name="Rule", team_id=team.id, ack_limit_minutes=60, priority="High")
    return s.NoticeRoutingRuleCreate(**{**base, **over})


# ---------------------------------------------------------------- categories


def test_defaults_seed_commercial_and_court_categories_once(db, user):
    """The old register's categories must survive next to the court ones, and seeding twice
    must not duplicate them."""
    first = admin.list_categories(db, user.org_id)
    keys = [c.key for c in first]
    assert {"demand", "breach", "cease_and_desist", "civil_lawsuit", "subpoena", "tax_levy"} <= set(keys)
    assert set(keys) >= {k for k, _ in admin.DEFAULT_CATEGORIES}
    assert admin.ensure_default_categories(db, user.org_id) == []


def test_create_rename_conflict_and_deactivate(db, user):
    """AC-016: a deactivated category stays in the list (and on notices) but is flagged inactive."""
    key = f"k{uuid.uuid4().hex[:8]}"
    made = admin.create_category(db, user, s.NoticeCategoryCreate(key=key, name=f"Cat {key}"))
    assert made.active and made.sort_order > 0
    with pytest.raises(HTTPException) as e:
        admin.create_category(db, user, s.NoticeCategoryCreate(key=key, name="Other name"))
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        admin.create_category(db, user, s.NoticeCategoryCreate(key=key + "x", name=f"cat {key.upper()}"))
    assert e.value.status_code == 409  # name clash ignores case
    out = admin.patch_category(db, user, made.id, s.NoticeCategoryPatch(name="Renamed " + key, active=False))
    assert out.name == "Renamed " + key and out.active is False
    assert made.id in {c.id for c in admin.list_categories(db, user.org_id)}


def test_patch_unknown_category_is_404(db, user):
    with pytest.raises(HTTPException) as e:
        admin.patch_category(db, user, "nope", s.NoticeCategoryPatch(active=False))
    assert e.value.status_code == 404


def test_reorder_categories_needs_exactly_the_orgs_set(db, user):
    """A stale screen listing too few (or an unknown) id must be refused, not silently drop rows."""
    ids = [c.id for c in admin.list_categories(db, user.org_id)]
    for bad in (ids[:-1], ids + ["ghost"], ids + [ids[0]]):
        with pytest.raises(HTTPException) as e:
            admin.reorder_categories(db, user, bad)
        assert e.value.status_code == 422
    out = admin.reorder_categories(db, user, list(reversed(ids)))
    assert [c.id for c in out] == list(reversed(ids))


# --------------------------------------------------------------------- rules


def test_rule_crud_specificity_and_clear_condition(db, user, team):
    cat = admin.list_categories(db, user.org_id)[0]
    rule = admin.create_rule(db, user, _rule(team, category_id=cat.id, court_level="HC"))
    assert rule.specificity == 2 and rule.category.id == cat.id and rule.team.id == team.id
    out = admin.patch_rule(db, user, rule.id, s.NoticeRoutingRulePatch(category_id=None, ack_limit_minutes=120))
    assert out.category is None and out.specificity == 1 and out.ack_limit_minutes == 120
    assert rule.id in {r.id for r in admin.list_rules(db, user.org_id)}


def test_rule_refs_must_belong_to_the_org(db, user, team):
    """A team/category/entity id from elsewhere is a 404, never a quiet cross-org link."""
    for over in ({"category_id": "ghost"}, {"legal_entity_id": "ghost"}):
        with pytest.raises(HTTPException) as e:
            admin.create_rule(db, user, _rule(team, **over))
        assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        admin.create_rule(db, user, _rule(team).model_copy(update={"team_id": "ghost"}))
    assert e.value.status_code == 404
    rule = admin.create_rule(db, user, _rule(team))
    with pytest.raises(HTTPException) as e:
        admin.patch_rule(db, user, rule.id, s.NoticeRoutingRulePatch(team_id="ghost"))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        admin.patch_rule(db, user, rule.id, s.NoticeRoutingRulePatch(team_id=None))
    assert e.value.status_code == 422


def test_rule_reorder(db, user, team):
    admin.create_rule(db, user, _rule(team, name="A"))
    admin.create_rule(db, user, _rule(team, name="B"))
    ids = [r.id for r in admin.list_rules(db, user.org_id)]
    with pytest.raises(HTTPException) as e:
        admin.reorder_rules(db, user, ids[:-1])
    assert e.value.status_code == 422
    out = admin.reorder_rules(db, user, list(reversed(ids)))
    assert [r.id for r in out] == list(reversed(ids))


# ------------------------------------------------------------------- aliases


def test_aliases_trimmed_unique_and_bounded(db, user):
    name = f"test-notice-admin {uuid.uuid4().hex[:8]}"
    made = parties.create(db, actor=user, kind="legal_entity",
                          payload=EntityIn(name=name, aliases=["  Acme   Ltd ", "ACME Limited"]))
    assert made["aliases"] == ["Acme Ltd", "ACME Limited"]
    upd = parties.update(db, actor=user, kind="legal_entity", record_id=made["id"],
                         payload=EntityPatch(aliases=["Only One"]))
    assert upd["aliases"] == ["Only One"]
    keep = parties.update(db, actor=user, kind="legal_entity", record_id=made["id"],
                          payload=EntityPatch(jurisdiction="India"))
    assert keep["aliases"] == ["Only One"]  # an edit that omits aliases leaves them alone
    for bad in (["a", "A"], [" "], ["x" * 201], [str(i) for i in range(21)]):
        with pytest.raises(HTTPException) as e:
            parties.update(db, actor=user, kind="legal_entity", record_id=made["id"],
                           payload=EntityPatch(aliases=bad))
        assert e.value.status_code == 422
    assert parties.search(db, actor=user, kind="legal_entity", q=name)[0]["aliases"] == ["Only One"]




def _notice(db, user, **over):
    n = Notice(org_id=user.org_id, direction="received", source="upload", status="open",
               review_state="passed", subject="rpt", owner_user_id=user.id, **over)
    db.add(n)
    db.flush()
    return n


def _deadline(db, n, due, kind="notice"):
    d = NoticeDeadline(org_id=n.org_id, notice_id=n.id, kind=kind, due_date=due,
                       source_kind="person", source_label="entered")
    db.add(d)
    db.flush()
    return d




def test_reading_categories_saves_the_defaults_once_with_stable_ids(user):
    """A first GET used to flush defaults the route never committed, so the list showed new ids on
    every read and none was ever stored. Real commits here: a second session must see the same rows."""
    from app.notices.models import NoticeCategory

    first_db = SessionLocal()
    try:
        first = admin.list_categories(first_db, user.org_id)
    finally:
        first_db.close()
    second_db = SessionLocal()
    try:
        second = admin.list_categories(second_db, user.org_id)
        stored = second_db.scalars(select(NoticeCategory.id).where(
            NoticeCategory.org_id == user.org_id)).all()
    finally:
        second_db.close()
    assert [c.id for c in first] == [c.id for c in second]
    assert set(stored) >= {c.id for c in first}
    assert len([c for c in second if c.key in {k for k, _ in admin.DEFAULT_CATEGORIES}]) == len(
        admin.DEFAULT_CATEGORIES)

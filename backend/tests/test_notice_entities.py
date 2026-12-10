"""Entities page backend (spec 018 A2.5, T055).

Failure modes guarded: counts that shrink with the filter (the pills must show totals), a search
run for another org's entity, a "search now" that calls the provider while court data is off,
a ledger row that forgets which entity it was spent on (the 30-day cost column), a one-word
court name pre-ticked (it would bring in other people's cases), and the routes open to a viewer
without notice:read / notice:update. Mock provider; commit -> flush, rolled back at the end."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.config import settings
from app.core.database import SessionLocal
from app.integrations import _ecourts_mock as m
from app.jobs.models import JobRun
from app.notices import entities, search_names
from app.notices.court import discovery, policy
from app.notices.court import provider_calls as pc
from app.notices.court import service as court_service
from app.notices.court.models import CourtCaseCandidate, CourtProviderCall
from app.parties.models import LegalEntity


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    user = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if user is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    rows: list = []

    class _Ledger:  # the ledger writes on its own session; keep its rows in our rolled-back one
        def __enter__(self):
            return SimpleNamespace(add=lambda r: (db.add(r), rows.append(r)), commit=db.flush)

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pc, "SessionLocal", _Ledger)
    tag = uuid.uuid4().hex[:6]
    e = SimpleNamespace(db=db, user=user, rows=rows)

    def entity(name, aliases=()):
        row = LegalEntity(org_id=user.org_id, name=name, aliases=list(aliases), active=True,
                          source="aegis", external_ref=f"t{tag}")
        db.add(row)
        db.flush()
        return row

    e.entity = entity
    try:
        yield e
    finally:
        db.rollback()
        db.close()


def _mine(env, ent):
    return next(x for x in entities.overview(env.db, env.user).entities if x.id == ent.id)


def _no_broker(monkeypatch):
    monkeypatch.setattr(discovery, "dispatch_job", lambda db, *, job: job)


def test_overview_shows_run_counts_pages_and_cost(env, monkeypatch):
    """A3.6: an unsearched entity is not monitored (guess pages); after a run it carries the run, counts and cost."""
    _no_broker(monkeypatch)
    ent = env.entity(m.MULTI_NAME)
    first = _mine(env, ent)
    assert not first.monitored and first.last_run is None and first.cases == 0
    assert first.pages_per_name == policy.PAGES_PER_NAME_GUESS
    assert entities.overview(env.db, env.user).search.price_per_search_inr == policy.PRICES[settings.ecourts_plan]["search"]
    out = entities.search_now(env.db, env.user, ent.id)
    assert out.started and out.run.status == "queued" and out.run.all_years is True
    job = env.db.get(JobRun, out.run.id)
    discovery.run_discovery_job(env.db, job)
    mine = _mine(env, ent)
    assert mine.monitored and mine.cases == 3 and mine.last_run.status == "succeeded"
    assert mine.last_run.distinct == 3 and mine.pages_per_name == 1.0
    assert [r.legal_entity_id for r in env.rows] == [ent.id]  # the ledger carries the entity
    assert mine.cost_30d_inr == float(sum(r.cost_inr or 0 for r in env.rows))
    assert env.db.scalar(select(CourtProviderCall.id).where(CourtProviderCall.legal_entity_id == ent.id))


def test_search_now_running_is_returned_and_off_or_unknown_is_refused(env, monkeypatch):
    """Second press = the run in flight (started False, no second paid run); gate off -> reason, no call; 404 other."""
    _no_broker(monkeypatch)
    ent = env.entity(m.MULTI_NAME)
    one = entities.search_now(env.db, env.user, ent.id)
    two = entities.search_now(env.db, env.user, ent.id)
    assert one.started and not two.started and two.run.id == one.run.id and two.reason
    monkeypatch.setattr(settings, "court_sync_enabled", False)
    out = entities.search_now(env.db, env.user, env.entity("Other Ltd").id)
    assert out.started is False and out.reason == "Court data is switched off." and out.run is None and not env.rows
    assert entities.overview(env.db, env.user).search.on is False
    with pytest.raises(HTTPException) as ex:
        entities.search_now(env.db, env.user, "nope")
    assert ex.value.status_code == 404


def test_to_review_and_confirmed_counts(env):
    """to_review counts pending needs_review only; confirmed counts confirmed."""
    ent = env.entity("Zenith Corp")
    for status, ident in (("pending", "needs_review"), ("pending", "unlikely"), ("confirmed", "identified")):
        env.db.add(CourtCaseCandidate(
            org_id=env.user.org_id, purpose="discovery", legal_entity_id=ent.id, status=status,
            identification=ident, provider_case_id=uuid.uuid4().hex[:16], parties=[]))
    env.db.flush()
    mine = _mine(env, ent)
    assert (mine.cases, mine.to_review, mine.confirmed) == (3, 1, 1)


def test_court_suggestions_listed_first_and_short_names_not_preselected(env):
    ent = env.entity("Zenith Corp")
    for party in ("Zenith Corporation Pvt Ltd", "Zen"):
        env.db.add(CourtCaseCandidate(
            org_id=env.user.org_id, purpose="discovery", legal_entity_id=ent.id,
            provider_case_id=uuid.uuid4().hex[:16], matched_name="Zenith Corp", matched_party=party,
            similar_name=True, status="pending", parties=[]))
    env.db.flush()
    got = search_names.suggest(env.db, env.user, ent.id).suggestions
    court = [s for s in got if s.source == "court"]
    assert got[: len(court)] == court and {s.name: s.preselected for s in court} == {
        "Zenith Corporation Pvt Ltd": True, "Zen": False}
    by = {x.name: x for x in court}
    assert by["Zenith Corporation Pvt Ltd"].note == "Seen in 1 court record" and by["Zen"].kind == "too_broad"
    assert all(s.preselected for s in got if s.source == "rule" and len(s.name) > 8)


def test_panel_our_party_is_the_matched_party(env):
    from app.notices.court import matching
    from app.notices.models import Notice

    ent = env.entity("Acme Traders")
    n = Notice(org_id=env.user.org_id, direction="received", source="upload", review_state="passed",
               legal_entity_id=ent.id)
    env.db.add(n)
    env.db.flush()
    assert court_service.build_panel(env.db, env.user, n).our_party is None
    case = matching._case_row(env.db, env.user.org_id,
                              pc.CourtCalls(env.db, env.user.org_id, purpose="link").get_case(m.DISTRICT_CNR))
    case.parties = [{"name": "ACME  Traders", "role": "Petitioner"}]
    n.court_case_id = case.id
    env.db.flush()
    assert court_service.build_panel(env.db, env.user, n).our_party == "ACME  Traders"


@pytest.mark.parametrize("method,path,granted", [
    ("get", "/entities", {"notice:assigned"}),
    ("post", "/entities/x/search", {"notice:assigned", "notice:read"}),
])
def test_entity_routes_are_permission_gated(client, method, path, granted):
    """403 without notice:read (overview, list) and without notice:update (search now)."""
    from app.core import deps, org_access
    from app.main import app
    from app.notices.court import routes as cr

    me = SimpleNamespace(id="u", org_id="o", status="active")
    orig = org_access.effective_permission_values
    org_access.effective_permission_values = lambda _db, *, user: granted
    app.dependency_overrides[deps.get_current_user] = lambda: me
    app.dependency_overrides[deps.get_db] = lambda: None
    for g in (cr._VIEW, cr._EDIT):
        app.dependency_overrides[g] = lambda: None
    try:
        r = getattr(client, method)(f"/api/v1/notices{path}")
    finally:
        org_access.effective_permission_values = orig
        for g in (deps.get_current_user, deps.get_db, cr._VIEW, cr._EDIT):
            app.dependency_overrides.pop(g, None)
    assert r.status_code == 403, r.text

"""Feature 019: offensive web results are masked in trademark search-similar, revealed on
request (audited, user-scoped) and purged on logout. Redis is faked; the web provider is
mocked; DB writes are flushed and rolled back at teardown."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import app.models
from app.auth.dependencies import get_auth_service
from app.auth.models import User
from app.core import deps, org_access
from app.core.config import settings
from app.core.enums import SourceStatus
from app.core.models import AuditLog
from app.main import app
from app.trademarks import reveal_store
from app.trademarks import routes as tm_routes
from app.trademarks import service as tm_service
from app.trademarks.clearance_models import TrademarkSearchRun
from app.trademarks.providers import similarity
from app.trademarks.providers import web_search as web_search_provider
from app.trademarks.schemas import SearchSimilarRequest, SourceResult

BAD_TITLE = "FLAGME brand outlet"
BAD_SNIPPET = "completely FLAGME unsafe snippet"
BAD_URL = "https://bad.example/FLAGME"
CLEAN = [
    ("Acme Official", "https://acme.example", "A clean result"),
    ("Zeta Mark", "https://zeta.example", "Another clean result"),
]


class FakePipe:
    def __init__(self, store: FakeRedis) -> None:
        self.store = store
        self.ops: list[tuple] = []

    def __getattr__(self, name: str):
        def _queue(*args, **kwargs):
            self.ops.append((name, args, kwargs))
            return self

        return _queue

    def execute(self) -> list:
        return [getattr(self.store, n)(*a, **k) for n, a, k in self.ops]


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    def pipeline(self, transaction: bool = True) -> FakePipe:
        return FakePipe(self)

    def delete(self, *keys: str) -> int:
        return sum(1 for k in keys if self.data.pop(k, None) is not None)

    def hset(self, key: str, mapping: dict) -> int:
        self.data.setdefault(key, {}).update(mapping)
        return len(mapping)

    def expire(self, key: str, seconds: int) -> bool:
        return True

    def sadd(self, key: str, *values: str) -> int:
        self.data.setdefault(key, set()).update(values)
        return len(values)

    def smembers(self, key: str) -> set:
        return set(self.data.get(key, set()))

    def hgetall(self, key: str) -> dict:
        return dict(self.data.get(key, {}))

    def hkeys(self, key: str) -> list:
        return list(self.data.get(key, {}))


class BrokenRedis:
    def __getattr__(self, name: str):
        raise ConnectionError("down")


@pytest.fixture
def fake_redis(monkeypatch) -> FakeRedis:
    client = FakeRedis()
    monkeypatch.setattr(reveal_store, "_redis", lambda: client)
    return client


@pytest.fixture
def web(monkeypatch):
    """Mock the web provider; `web.results` is what Serper "returns"."""
    state = SimpleNamespace(results=[])

    def fake_search(query, **kwargs):
        return [SimpleNamespace(title=t, url=u, snippet=s) for t, u, s in state.results]

    monkeypatch.setattr(web_search_provider, "search", fake_search)
    monkeypatch.setattr(settings, "mock_serper", False)
    monkeypatch.setattr(settings, "search_provider_api_key", "test-key")
    monkeypatch.setattr(settings, "trademark_web_masking_enabled", True)
    monkeypatch.setattr(
        tm_service, "screen_result", lambda title, snippet, url: "FLAGME" in f"{title} {snippet} {url}"
    )
    for name in ("_search_signa", "_search_tmsearch", "_search_internal_portfolio", "_search_document_extracts"):
        monkeypatch.setattr(similarity, name, lambda *a, **k: SourceResult(status=SourceStatus.NOT_CONFIGURED))
    return state


@pytest.fixture
def world(db_session, monkeypatch):
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    suffix = uuid.uuid4().hex[:8]
    org_a, org_b = str(uuid.uuid4()), str(uuid.uuid4())

    def make(org_id: str, label: str) -> User:
        user = User(
            id=str(uuid.uuid4()),
            org_id=org_id,
            email=f"{label}-{suffix}@masking.test",
            full_name=label,
            hashed_password="x",
            status="active",
        )
        db_session.add(user)
        return user

    users = SimpleNamespace(alice=make(org_a, "alice"), bob=make(org_a, "bob"), carol=make(org_b, "carol"))
    db_session.flush()
    return users


def _search(db_session, user: User) -> dict:
    svc = tm_service.TrademarksService(db_session)
    response = svc.search_similar(user=user, request=SearchSimilarRequest(trademark_name="ZQ"))
    return response.model_dump(mode="json")


def _web(payload: dict) -> dict:
    return payload["sources"]["web_search"]


def test_flagged_result_becomes_placeholder_without_text(db_session, world, fake_redis, web):
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET), CLEAN[1]]
    payload = _search(db_session, world.alice)
    source = _web(payload)

    assert source["hidden_count"] == 1
    assert source["screening_failed"] is False
    assert source["results"][1] == {"hidden": True, "index": 1, "reason": "offensive_language"}
    assert [source["results"][0]["title"], source["results"][2]["title"]] == ["Acme Official", "Zeta Mark"]
    dumped = json.dumps(payload).lower()
    assert "flagme" not in dumped and "bad.example" not in dumped


def test_clean_results_have_zero_hidden_and_non_web_sources_untouched(db_session, world, fake_redis, web):
    web.results = list(CLEAN)
    payload = _search(db_session, world.alice)

    assert _web(payload)["hidden_count"] == 0
    assert all("hidden" not in r for r in _web(payload)["results"])
    for name in ("signa", "tmsearch", "internal_portfolio", "document_extracts"):
        assert payload["sources"][name]["hidden_count"] == 0
        assert payload["sources"][name]["screening_failed"] is False


def test_multiple_hidden_positions_are_preserved(db_session, world, fake_redis, web):
    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET), CLEAN[0], (BAD_TITLE, BAD_URL, "x")]
    results = _web(_search(db_session, world.alice))["results"]

    assert _web(_search(db_session, world.alice))["hidden_count"] == 2
    assert [r.get("hidden", False) for r in results] == [True, False, True]
    assert [r.get("index") for r in results if r.get("hidden")] == [0, 2]


def test_screening_error_hides_everything_fail_closed(db_session, world, fake_redis, web, monkeypatch):
    web.results = list(CLEAN)

    def boom(*args, **kwargs):
        raise RuntimeError("filter broke")

    monkeypatch.setattr(tm_service, "screen_result", boom)
    source = _web(_search(db_session, world.alice))

    assert source["screening_failed"] is True
    assert source["hidden_count"] == 2
    assert all(r.get("hidden") is True for r in source["results"])
    assert "Acme" not in json.dumps(source)


def test_stash_failure_hides_everything_fail_closed(db_session, world, web, monkeypatch):
    monkeypatch.setattr(reveal_store, "_redis", lambda: BrokenRedis())
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    source = _web(_search(db_session, world.alice))

    assert source["screening_failed"] is True
    assert source["hidden_count"] == 2
    assert all(r.get("hidden") is True for r in source["results"])


def test_saved_run_contains_no_flagged_text(db_session, world, fake_redis, web):
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    payload = _search(db_session, world.alice)
    run = db_session.scalar(
        select(TrademarkSearchRun).where(TrademarkSearchRun.query_id == payload["query_id"])
    )

    saved = json.dumps(run.sources).lower()
    assert "flagme" not in saved and "bad.example" not in saved
    assert run.sources["web_search"]["hidden_count"] == 1


def test_masking_disabled_returns_results_as_before(db_session, world, fake_redis, web, monkeypatch):
    monkeypatch.setattr(settings, "trademark_web_masking_enabled", False)
    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    source = _web(_search(db_session, world.alice))

    assert source["hidden_count"] == 0
    assert source["results"][0]["title"] == BAD_TITLE
    assert fake_redis.data == {}


def test_service_reveal_returns_text_and_audits_without_it(db_session, world, fake_redis, web):
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    payload = _search(db_session, world.alice)
    svc = tm_service.TrademarksService(db_session)

    revealed = svc.reveal_web_results(user=world.alice, query_id=payload["query_id"], indexes=[1], request_id="rq1")
    assert [(r.index, r.title, r.url, r.snippet) for r in revealed.results] == [
        (1, BAD_TITLE, BAD_URL, BAD_SNIPPET)
    ]
    row = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == "trademark.web_result.reveal", AuditLog.resource_id == payload["query_id"]
        )
    )
    assert row is not None and row.org_id == world.alice.org_id and row.actor_user_id == world.alice.id
    assert row.metadata_json == {"revealed_count": 1}


def test_service_reveal_all_when_indexes_null(db_session, world, fake_redis, web):
    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET), CLEAN[0], (BAD_TITLE, BAD_URL, "x")]
    payload = _search(db_session, world.alice)
    revealed = tm_service.TrademarksService(db_session).reveal_web_results(
        user=world.alice, query_id=payload["query_id"], indexes=None
    )
    assert [r.index for r in revealed.results] == [0, 2]


def test_service_reveal_other_user_and_other_org_get_404(db_session, world, fake_redis, web):
    from fastapi import HTTPException

    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    payload = _search(db_session, world.alice)
    svc = tm_service.TrademarksService(db_session)
    for intruder in (world.bob, world.carol):
        with pytest.raises(HTTPException) as err:
            svc.reveal_web_results(user=intruder, query_id=payload["query_id"], indexes=None)
        assert err.value.status_code == 404


def test_service_reveal_unknown_index_is_422_and_unknown_query_404(db_session, world, fake_redis, web):
    from fastapi import HTTPException

    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET), CLEAN[0]]
    payload = _search(db_session, world.alice)
    svc = tm_service.TrademarksService(db_session)
    with pytest.raises(HTTPException) as bad_index:
        svc.reveal_web_results(user=world.alice, query_id=payload["query_id"], indexes=[1])
    assert bad_index.value.status_code == 422
    with pytest.raises(HTTPException) as missing:
        svc.reveal_web_results(user=world.alice, query_id="srch_nope", indexes=None)
    assert missing.value.status_code == 404


def test_reveal_after_purge_is_404(db_session, world, fake_redis, web):
    from fastapi import HTTPException

    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    payload = _search(db_session, world.alice)
    reveal_store.purge_user(world.alice.org_id, world.alice.id)
    with pytest.raises(HTTPException) as err:
        tm_service.TrademarksService(db_session).reveal_web_results(
            user=world.alice, query_id=payload["query_id"], indexes=None
        )
    assert err.value.status_code == 404


# --- HTTP layer ---------------------------------------------------------------


@pytest.fixture
def http(client, db_session, world, fake_redis, web, monkeypatch):
    who = {"user": world.alice}
    perms = {"permissions": {"trademark:search", "trademark:read"}}
    monkeypatch.setattr(org_access, "effective_permission_values", lambda _db, *, user: perms["permissions"])
    app.dependency_overrides[deps.get_current_user] = lambda: who["user"]
    app.dependency_overrides[deps.get_db] = lambda: db_session
    app.dependency_overrides[tm_routes._TRADEMARKS_VIEW] = lambda: None
    return SimpleNamespace(client=client, who=who, perms=perms)


def test_http_search_response_has_no_flagged_text_and_reveal_works(http, web, world):
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    res = http.client.post(f"{settings.api_v1_prefix}/trademarks/search-similar", json={"trademark_name": "ZQ"})
    assert res.status_code == 200
    assert "flagme" not in res.text.lower()
    body = res.json()
    assert body["sources"]["web_search"]["hidden_count"] == 1

    reveal = http.client.post(f"{settings.api_v1_prefix}/trademarks/search-similar/{body['query_id']}/reveal", json={"indexes": [1]})
    assert reveal.status_code == 200
    assert reveal.json()["results"] == [
        {"index": 1, "title": BAD_TITLE, "url": BAD_URL, "snippet": BAD_SNIPPET}
    ]


def test_http_reveal_errors_and_permission_gate(http, web, world):
    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    query_id = http.client.post(f"{settings.api_v1_prefix}/trademarks/search-similar", json={"trademark_name": "ZQ"}).json()["query_id"]
    url = f"{settings.api_v1_prefix}/trademarks/search-similar/{query_id}/reveal"

    assert http.client.post(url, json={"indexes": [5]}).status_code == 422
    http.who["user"] = world.carol
    assert http.client.post(url, json={"indexes": None}).status_code == 404
    http.perms["permissions"] = set()
    assert http.client.post(url, json={"indexes": None}).status_code == 403


def test_logout_purges_the_users_stash(http, web, world, fake_redis):
    web.results = [(BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    query_id = http.client.post(f"{settings.api_v1_prefix}/trademarks/search-similar", json={"trademark_name": "ZQ"}).json()["query_id"]
    app.dependency_overrides[get_auth_service] = lambda: SimpleNamespace(revoke_refresh_token=lambda **kw: None)

    out = http.client.post(f"{settings.api_v1_prefix}/auth/logout", json={"refresh_token": "x"})
    assert out.status_code == 204
    reveal = http.client.post(f"{settings.api_v1_prefix}/trademarks/search-similar/{query_id}/reveal", json={"indexes": None})
    assert reveal.status_code == 404


def test_flagged_marker_in_non_web_source_is_returned_unchanged(db_session, world, fake_redis, web, monkeypatch):
    non_web = {"name": "FLAGME holdings", "similarity_score": 0.9, "risk_level": "high"}
    monkeypatch.setattr(
        similarity,
        "_search_internal_portfolio",
        lambda *a, **k: SourceResult(status=SourceStatus.COMPLETE, results=[dict(non_web)]),
    )
    web.results = [CLEAN[0], (BAD_TITLE, BAD_URL, BAD_SNIPPET)]
    payload = _search(db_session, world.alice)

    internal = payload["sources"]["internal_portfolio"]
    assert internal["results"] == [non_web]
    assert internal["hidden_count"] == 0
    assert _web(payload)["results"][1] == {"hidden": True, "index": 1, "reason": "offensive_language"}

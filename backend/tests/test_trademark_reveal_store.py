from __future__ import annotations

import pytest

from app.trademarks import reveal_store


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
        self.ttl: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> FakePipe:
        return FakePipe(self)

    def delete(self, *keys: str) -> int:
        n = 0
        for k in keys:
            if self.data.pop(k, None) is not None:
                n += 1
            self.ttl.pop(k, None)
        return n

    def hset(self, key: str, mapping: dict) -> int:
        self.data.setdefault(key, {}).update(mapping)
        return len(mapping)

    def expire(self, key: str, seconds: int) -> bool:
        self.ttl[key] = seconds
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


ORIGINALS = {
    0: {"title": "t0", "url": "https://a", "snippet": "s0"},
    2: {"title": "t2", "url": "https://b", "snippet": "s2"},
}


@pytest.fixture()
def fake(monkeypatch) -> FakeRedis:
    client = FakeRedis()
    monkeypatch.setattr(reveal_store, "_redis", lambda: client)
    return client


def test_stash_then_fetch_selected_and_all(fake: FakeRedis) -> None:
    assert reveal_store.stash("o", "u", "q", ORIGINALS) is True
    assert reveal_store.fetch("o", "u", "q", [2]) == {2: ORIGINALS[2]}
    assert reveal_store.fetch("o", "u", "q", None) == ORIGINALS
    assert reveal_store.hidden_indexes("o", "u", "q") == {0, 2}


def test_other_user_and_org_get_none(fake: FakeRedis) -> None:
    reveal_store.stash("o", "u", "q", ORIGINALS)
    assert reveal_store.fetch("o", "other", "q", None) is None
    assert reveal_store.fetch("other", "u", "q", None) is None


def test_unknown_index_raises(fake: FakeRedis) -> None:
    reveal_store.stash("o", "u", "q", ORIGINALS)
    with pytest.raises(ValueError):
        reveal_store.fetch("o", "u", "q", [1])


def test_ttl_applied_to_key_and_index(fake: FakeRedis) -> None:
    reveal_store.stash("o", "u", "q", ORIGINALS)
    expected = reveal_store.settings.refresh_token_expire_days * 86400
    assert fake.ttl["tm:webhide:o:u:q"] == expected
    assert fake.ttl["tm:webhide:idx:o:u"] == expected


def test_empty_originals_not_stashed(fake: FakeRedis) -> None:
    assert reveal_store.stash("o", "u", "q", {}) is False


def test_purge_removes_everything(fake: FakeRedis) -> None:
    reveal_store.stash("o", "u", "q1", ORIGINALS)
    reveal_store.stash("o", "u", "q2", ORIGINALS)
    reveal_store.stash("o", "v", "q3", ORIGINALS)
    assert reveal_store.purge_user("o", "u") == 2
    assert reveal_store.fetch("o", "u", "q1", None) is None
    assert "tm:webhide:idx:o:u" not in fake.data
    assert reveal_store.fetch("o", "v", "q3", None) == ORIGINALS


def test_redis_errors_are_swallowed(monkeypatch) -> None:
    monkeypatch.setattr(reveal_store, "_redis", lambda: BrokenRedis())
    assert reveal_store.stash("o", "u", "q", ORIGINALS) is False
    assert reveal_store.fetch("o", "u", "q", None) is None
    assert reveal_store.hidden_indexes("o", "u", "q") == set()
    assert reveal_store.purge_user("o", "u") == 0

"""Short-lived Redis stash for web search results hidden by the offensive-language screen.

Originals live under a per-org, per-user, per-search key so only the user who ran
the search can reveal them. Nothing here ever logs the stashed text, and no
function raises on Redis failure: callers fail closed (results stay hidden).
"""

from __future__ import annotations

import json
import logging

from app.core.config import settings

logger = logging.getLogger(__name__)


class UnknownIndexError(ValueError):
    """Raised when a requested index was never stashed for this search."""


def _redis():
    import redis

    return redis.Redis.from_url(
        settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=5
    )


def _key(org_id: str, user_id: str, query_id: str) -> str:
    return f"tm:webhide:{org_id}:{user_id}:{query_id}"


def _index_key(org_id: str, user_id: str) -> str:
    return f"tm:webhide:idx:{org_id}:{user_id}"


def _ttl_seconds() -> int:
    return int(settings.refresh_token_expire_days) * 86400


def stash(org_id: str, user_id: str, query_id: str, originals: dict[int, dict]) -> bool:
    """Store originals; returns False if there is nothing to store or Redis fails."""
    if not originals:
        return False
    key = _key(org_id, user_id, query_id)
    idx = _index_key(org_id, user_id)
    ttl = _ttl_seconds()
    try:
        mapping = {str(i): json.dumps(v) for i, v in originals.items()}
        pipe = _redis().pipeline(transaction=False)
        pipe.delete(key)
        pipe.hset(key, mapping=mapping)
        pipe.expire(key, ttl)
        pipe.sadd(idx, query_id)
        pipe.expire(idx, ttl)
        pipe.execute()
        return True
    except Exception:
        logger.warning("trademark web stash: could not store hidden results", exc_info=False)
        return False


def fetch(
    org_id: str, user_id: str, query_id: str, indexes: list[int] | None
) -> dict[int, dict] | None:
    """Return requested originals, or None when the stash is missing or Redis fails.

    Raises UnknownIndexError (a ValueError) if a requested index was not stashed.
    """
    try:
        raw = _redis().hgetall(_key(org_id, user_id, query_id))
    except Exception:
        logger.warning("trademark web stash: could not read hidden results", exc_info=False)
        return None
    if not raw:
        return None
    stored = {int(k): json.loads(v) for k, v in raw.items()}
    if indexes is None:
        return stored
    missing = [i for i in indexes if i not in stored]
    if missing:
        raise UnknownIndexError("Unknown result index")
    return {i: stored[i] for i in indexes}


def hidden_indexes(org_id: str, user_id: str, query_id: str) -> set[int]:
    try:
        keys = _redis().hkeys(_key(org_id, user_id, query_id))
    except Exception:
        logger.warning("trademark web stash: could not list hidden results", exc_info=False)
        return set()
    return {int(k) for k in keys}


def purge_user(org_id: str, user_id: str) -> int:
    """Delete all of a user's stashed searches (logout). Best-effort; returns keys removed."""
    idx = _index_key(org_id, user_id)
    try:
        client = _redis()
        query_ids = list(client.smembers(idx))
        keys = [_key(org_id, user_id, q) for q in query_ids]
        removed = int(client.delete(*keys)) if keys else 0
        client.delete(idx)
        return removed
    except Exception:
        logger.warning("trademark web stash: could not purge user stash", exc_info=False)
        return 0

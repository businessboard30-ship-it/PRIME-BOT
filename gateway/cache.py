"""Shared cache with TTL categories, per-(namespace,guild,clone) versioned invalidation and request coalescing.

Backend: Redis if GATEWAY_REDIS_URL is set (shared by every clone), else an in-process dict (single process, for
dev/tests). PostgreSQL stays the source of truth: a cache miss or any cache error falls through to the database.
Only put non-secret, narrow rows in the cache.
"""
import asyncio
import hashlib
import json
import time

TTL_SECONDS = {
    "guild_config": 300,
    "welcome": 300,
    "moderation_config": 120,
    "leveling_config": 300,
    "economy_config": 120,
    "feature_flags": 60,
    "dashboard_summary": 30,
    "clone_meta": 300,
    "leaderboard": 60,
}


class MemoryBackend:
    def __init__(self):
        self._d = {}

    async def get(self, key):
        item = self._d.get(key)
        if not item:
            return None
        if item[1] < time.monotonic():
            self._d.pop(key, None)
            return None
        return item[0]

    async def set(self, key, value, ttl):
        self._d[key] = (value, time.monotonic() + ttl)

    async def incr(self, key):
        v = int((self._d.get(key) or ("0", 0))[0]) + 1
        self._d[key] = (str(v), time.monotonic() + 86400 * 30)
        return v

    async def seen_or_add(self, key, ttl):
        key = "nonce:" + key
        if await self.get(key) is not None:
            return True
        await self.set(key, "1", ttl)
        return False


class RedisBackend:
    def __init__(self, url):
        import redis.asyncio as aioredis
        self.r = aioredis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)

    async def get(self, key):
        return await self.r.get(key)

    async def set(self, key, value, ttl):
        await self.r.set(key, value, ex=ttl)

    async def incr(self, key):
        return int(await self.r.incr(key))

    async def seen_or_add(self, key, ttl):
        return not await self.r.set("nonce:" + key, "1", ex=ttl, nx=True)


class Cache:
    def __init__(self, backend):
        self.backend = backend
        self._inflight = {}

    @staticmethod
    def _scope(ns, guild_id, clone_id):
        return f"pb:{ns}:{guild_id}:{clone_id}"

    async def _version(self, ns, guild_id, clone_id):
        try:
            return await self.backend.get(self._scope(ns, guild_id, clone_id) + ":ver") or "0"
        except Exception:
            return "0"

    async def invalidate(self, ns, guild_id, clone_id):
        """Bump the scope version; every older key for it becomes unreachable and expires by TTL."""
        await self.backend.incr(self._scope(ns, guild_id, clone_id) + ":ver")

    async def get_or_load(self, ns, ttl_cat, guild_id, clone_id, params, loader):
        """Returns (value, hit). Identical concurrent misses share one loader call."""
        ver = await self._version(ns, guild_id, clone_id)
        phash = hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:16]
        key = f"{self._scope(ns, guild_id, clone_id)}:v{ver}:{phash}"
        try:
            raw = await self.backend.get(key)
            if raw is not None:
                return json.loads(raw), True
        except Exception:
            pass  # cache trouble must never break a read
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(loader())
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        value = await task
        try:
            await self.backend.set(key, json.dumps(value, default=str), TTL_SECONDS[ttl_cat])
        except Exception:
            pass
        return value, False


def make_cache(redis_url: str = None) -> Cache:
    import os
    redis_url = os.environ.get("GATEWAY_REDIS_URL", "") if redis_url is None else redis_url
    if redis_url:
        try:
            return Cache(RedisBackend(redis_url))
        except Exception as exc:  # missing redis package or unusable URL: keep the gateway up on the in-process cache
            import logging
            logging.getLogger(__name__).warning("GATEWAY_REDIS_URL unusable (%s); using the in-process cache", type(exc).__name__)
    return Cache(MemoryBackend())

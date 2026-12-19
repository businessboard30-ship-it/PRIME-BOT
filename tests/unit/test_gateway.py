import asyncio
import json
import time

import httpx
import pytest

from gateway.auth import AuthError, Authenticator, load_clone_config, sign
from gateway.cache import Cache, MemoryBackend
from gateway.client import CircuitBreaker, GatewayClient, GatewayUnavailable
from gateway.metering import Meter
from gateway.service import GatewayService

CFG = json.dumps({"main": {"keys": {"k1": "s1", "k2": "s2"}, "guilds": "*"},
                  "12": {"keys": {"k1": "c12"}, "guilds": [111]}})


class FakePool:
    def __init__(self):
        self.calls = 0

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(s):
                return s

            async def __aexit__(s, *a):
                return False

            async def fetchrow(s, sql, guild, clone):
                pool.calls += 1
                await asyncio.sleep(0.01)
                return {"guild_id": guild, "clone_id": clone, "xp_rate": "default"}
        return Ctx()


def build():
    pool, cache, meter = FakePool(), Cache(MemoryBackend()), Meter()

    async def get_pool():
        return pool
    auth = Authenticator(load_clone_config(CFG), cache.backend)
    return pool, cache, meter, auth, GatewayService(get_pool, cache, meter)


def headers(clone, key, secret, body, nonce="n1", ts=None, path="/api/gateway"):
    ts = str(ts or time.time())
    return {"X-Clone-Id": clone, "X-Key-Id": key, "X-Timestamp": ts, "X-Nonce": nonce,
            "X-Signature": sign(secret, ts, nonce, "POST", path, body)}


def run(c):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def test_auth_ok_rotation_and_rejections():
    _, _, _, auth, _ = build()
    body = b"{}"
    assert run(auth.authenticate(headers("main", "k2", "s2", body), "POST", "/api/gateway", body)).clone_id == "main"
    for bad in (headers("main", "k1", "WRONG", body, nonce="a"), headers("nope", "k1", "s1", body, nonce="b"),
                headers("main", "k1", "s1", body, nonce="c", ts=time.time() - 600)):
        with pytest.raises(AuthError):
            run(auth.authenticate(bad, "POST", "/api/gateway", body))
    with pytest.raises(AuthError):  # tampered body
        run(auth.authenticate(headers("main", "k1", "s1", body, nonce="d"), "POST", "/api/gateway", b'{"x":1}'))


def test_replay_rejected():
    _, _, _, auth, _ = build()
    h = headers("main", "k1", "s1", b"{}", nonce="same")
    run(auth.authenticate(h, "POST", "/api/gateway", b"{}"))
    with pytest.raises(AuthError) as e:
        run(auth.authenticate(h, "POST", "/api/gateway", b"{}"))
    assert e.value.code == "replay"


def test_guild_isolation_and_clone_scope_from_identity():
    pool, _, _, auth, svc = build()
    ident = run(auth.authenticate(headers("12", "k1", "c12", b"{}"), "POST", "/api/gateway", b"{}"))
    with pytest.raises(AuthError) as e:
        run(svc.call(ident, {"op": "leveling.config.get", "guild_id": 222}))
    assert e.value.status == 403 and pool.calls == 0
    res = run(svc.call(ident, {"op": "leveling.config.get", "guild_id": 111, "clone_id": 999}))
    assert res["data"]["clone_id"] == 12  # body clone_id ignored


def test_unknown_op_rejected():
    _, _, _, auth, svc = build()
    ident = run(auth.authenticate(headers("main", "k1", "s1", b"{}"), "POST", "/api/gateway", b"{}"))
    with pytest.raises(AuthError):
        run(svc.call(ident, {"op": "DROP TABLE", "guild_id": 1}))


def test_cache_hit_coalescing_and_invalidation():
    pool, _, meter, auth, svc = build()
    ident = run(auth.authenticate(headers("main", "k1", "s1", b"{}"), "POST", "/api/gateway", b"{}"))

    async def burst():
        return await asyncio.gather(*[svc.call(ident, {"op": "leveling.config.get", "guild_id": 5}) for _ in range(10)])
    loop = asyncio.new_event_loop()
    loop.run_until_complete(burst())
    assert pool.calls == 1  # ten identical simultaneous reads -> one query
    assert loop.run_until_complete(svc.call(ident, {"op": "leveling.config.get", "guild_id": 5}))["cached"] is True
    assert pool.calls == 1
    loop.run_until_complete(svc.call(ident, {"op": "cache.invalidate", "namespace": "leveling", "guild_id": 5}))
    assert loop.run_until_complete(svc.call(ident, {"op": "leveling.config.get", "guild_id": 5}))["cached"] is False
    assert pool.calls == 2
    s = meter.summary()
    assert s["totals"]["db_queries"] == 2 and s["cache_hit_rate"] is not None


def test_cache_failure_falls_through_to_db():
    class Broken(MemoryBackend):
        async def get(self, k):
            raise RuntimeError("redis down")

        async def set(self, *a):
            raise RuntimeError("redis down")
    cache = Cache(Broken())
    v, hit = run(cache.get_or_load("leveling", "leveling_config", 1, None, {}, lambda: asyncio.sleep(0, {"a": 1})))
    assert v == {"a": 1} and hit is False


def test_breaker_opens_then_half_opens():
    t = [0.0]
    b = CircuitBreaker(threshold=2, cooldown=10, now=lambda: t[0])
    b.fail(); b.fail()
    assert not b.allow()
    t[0] = 11
    assert b.allow()


def test_client_bounded_retries_and_no_4xx_retry():
    calls = []

    def fail(req):
        calls.append(1)
        return httpx.Response(503)
    c = GatewayClient("https://gw.test", "main", "k1", "s1", max_retries=2, transport=httpx.MockTransport(fail))
    with pytest.raises(GatewayUnavailable):
        run(c.call("leveling.config.get", 1))
    assert len(calls) == 3

    calls.clear()
    c2 = GatewayClient("https://gw.test", "main", "k1", "s1", transport=httpx.MockTransport(
        lambda r: (calls.append(1), httpx.Response(403))[1]))
    with pytest.raises(GatewayUnavailable):
        run(c2.call("leveling.config.get", 1))
    assert len(calls) == 1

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

            async def execute(s, *a):
                return None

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


# ---- database.py integration (opt-in path) ----
import database as _database  # noqa: E402
from gateway import hooks as _hooks  # noqa: E402

DEFAULT_KEYS = {"guild_id", "clone_id", "announce_channel_id", "announce_auto_created", "xp_rate", "card_style",
                "wizard_channel_id", "wizard_message_id", "wizard_invoker_id", "leaderboard_autopost_channel_id",
                "leaderboard_last_posted_at", "leaderboard_last_levelup_at"}


class _FakeClient:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.calls = result, exc, []

    async def call(self, op, guild_id, **kw):
        self.calls.append((op, guild_id, kw))
        if self.exc:
            raise self.exc
        return self.result


def _fresh_db():
    d = _database.Database.__new__(_database.Database)
    d._leveling_config_cache = {}
    return d


def test_leveling_config_via_gateway_keeps_same_shape(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.test")
    fc = _FakeClient({"ok": True, "data": {"guild_id": 7, "clone_id": None, "announce_channel_id": 5,
                                           "announce_auto_created": False, "xp_rate": "fast", "card_style": "card",
                                           "wizard_channel_id": None, "wizard_message_id": None,
                                           "wizard_invoker_id": None, "leaderboard_autopost_channel_id": None}})
    monkeypatch.setattr(_hooks, "_client", fc)
    d = run(_fresh_db().get_leveling_config(7, None))
    assert set(d) == DEFAULT_KEYS and d["xp_rate"] == "fast" and fc.calls == [("leveling.config.get", 7, {})]
    # no row at the gateway -> same defaults the database path returns
    fc2 = _FakeClient({"ok": True, "data": None})
    monkeypatch.setattr(_hooks, "_client", fc2)
    d2 = run(_fresh_db().get_leveling_config(8, None))
    assert set(d2) == DEFAULT_KEYS and d2["xp_rate"] == "default" and d2["announce_channel_id"] is None


def test_gateway_down_falls_back_loudly_unless_strict(monkeypatch, caplog):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.test")
    monkeypatch.setattr(_hooks, "_client", _FakeClient(exc=GatewayUnavailable("circuit_open")))
    pool = FakePool()

    async def fake_get_pool():
        return pool
    monkeypatch.setattr(_database, "get_pool", fake_get_pool)
    with caplog.at_level("WARNING"):
        d = run(_fresh_db().get_leveling_config(9, None))
    assert pool.calls == 1 and d["guild_id"] == 9
    assert "gateway unavailable" in caplog.text
    monkeypatch.setenv("GATEWAY_STRICT", "1")
    with pytest.raises(GatewayUnavailable):
        run(_fresh_db().get_leveling_config(10, None))
    assert pool.calls == 1  # strict mode never touched the database


def test_gateway_disabled_by_default_uses_database(monkeypatch):
    monkeypatch.delenv("GATEWAY_URL", raising=False)
    pool = FakePool()

    async def fake_get_pool():
        return pool
    monkeypatch.setattr(_database, "get_pool", fake_get_pool)
    run(_fresh_db().get_leveling_config(11, None))
    assert pool.calls == 1


def test_writing_leveling_config_invalidates_gateway_cache(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.test")
    fc = _FakeClient({"ok": True, "data": None})
    monkeypatch.setattr(_hooks, "_client", fc)

    async def fake_get_pool():
        return FakePool()
    monkeypatch.setattr(_database, "get_pool", fake_get_pool)
    run(_fresh_db().set_leveling_config(12, None, xp_rate="fast"))
    assert ("cache.invalidate", 12, {"namespace": "leveling"}) in fc.calls


# ---- derived keys (no per-clone typing) ----
from gateway.keys import DERIVED_KEY_ID, derive_key  # noqa: E402


def test_derived_key_auth_and_isolation():
    cache = Cache(MemoryBackend())
    auth = Authenticator({}, cache.backend, master="M")
    body = b"{}"
    ok = run(auth.authenticate(headers("12", DERIVED_KEY_ID, derive_key("M", "12"), body), "POST", "/api/gateway", body))
    assert ok.clone_id == "12"
    # clone 12's key cannot be used as clone 13, nor as main
    for cid, n in (("13", "x1"), ("main", "x2")):
        with pytest.raises(AuthError):
            run(auth.authenticate(headers(cid, DERIVED_KEY_ID, derive_key("M", "12"), body, nonce=n), "POST", "/api/gateway", body))
    with pytest.raises(AuthError):  # junk clone ids are not derivable
        run(auth.authenticate(headers("../x", DERIVED_KEY_ID, derive_key("M", "../x"), body, nonce="x3"), "POST", "/api/gateway", body))


def test_client_derives_from_master_and_argv(monkeypatch):
    monkeypatch.delenv("GATEWAY_KEY_SECRET", raising=False)
    monkeypatch.delenv("GATEWAY_CLONE_ID", raising=False)
    monkeypatch.setenv("GATEWAY_MASTER_SECRET", "M")
    monkeypatch.setattr("sys.argv", ["x", "--clone-id", "12"])
    c = GatewayClient("https://gw.test")
    assert (c.clone_id, c.key_id, c._secret) == ("12", DERIVED_KEY_ID, derive_key("M", "12"))


def test_gateway_settings_are_database_manageable():
    from modules import owner_env
    for n in ("GATEWAY_URL", "GATEWAY_STRICT", "GATEWAY_REDIS_URL", "GATEWAY_MASTER_SECRET", "GATEWAY_ADMIN_TOKEN"):
        assert n in owner_env.BY_NAME
    assert owner_env.BY_NAME["GATEWAY_MASTER_SECRET"].secret and owner_env.BY_NAME["GATEWAY_REDIS_URL"].secret


def test_clone_id_from_argv_both_spellings(monkeypatch):
    from gateway.client import _clone_id_from_argv
    for argv, want in ((["x", "--clone-id", "7"], "7"), (["x", "--clone-id=7"], "7"), (["x"], "main"), (["x", "--clone-id", "abc"], "main")):
        monkeypatch.setattr("sys.argv", argv)
        assert _clone_id_from_argv() == want


# ---- db_meter ----
def test_db_meter_counts_without_capturing_parameters(monkeypatch):
    import asyncpg
    from modules import db_meter
    db_meter._stats.clear()

    class Rec(dict):
        pass

    async def fake_fetch(self, q, *a, **k):
        return [Rec(a="x" * 10, b=1)] * 3

    async def fake_fetchrow(self, q, *a, **k):
        return None
    monkeypatch.setattr(asyncpg.Connection, "fetch", fake_fetch)
    monkeypatch.setattr(asyncpg.Connection, "fetchrow", fake_fetchrow)
    c = object.__new__(db_meter.MeteredConnection)
    run(c.fetch("SELECT  a,\n b FROM t WHERE id = $1", "SECRET-PASSWORD"))
    run(c.fetchrow("SELECT 1", "SECRET-PASSWORD"))
    snap = db_meter.snapshot()
    top = snap["queries"][0]
    assert top["sql"] == "SELECT a, b FROM t WHERE id = $1" and top["calls"] == 1 and top["rows"] == 3 and top["est_bytes"] > 0
    assert "SECRET" not in json.dumps(snap)
    assert "est. MB" in db_meter.report([snap])


def test_db_meter_can_be_disabled(monkeypatch):
    from modules import db_meter
    monkeypatch.setenv("DBMETER", "0")
    assert db_meter.pool_kwargs() == {}


# ---- autoresponders (multi-row op) ----

class _RowsPool:
    def __init__(self, rows):
        self.rows, self.calls, self.seen = rows, 0, []

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(s):
                return s

            async def __aexit__(s, *a):
                return False

            async def fetch(s, sql, guild, clone):
                pool.calls += 1
                pool.seen.append((guild, clone))
                return pool.rows
        return Ctx()


def test_rows_op_cached_scoped_metered_and_invalidated():
    pool = _RowsPool([{"id": 1, "guild_id": 111, "clone_id": 12, "trigger": "hi", "response": "yo", "created_by": 5}])
    cache, meter = Cache(MemoryBackend()), Meter()

    async def get_pool():
        return pool
    auth = Authenticator(load_clone_config(CFG), cache.backend)
    svc = GatewayService(get_pool, cache, meter)
    body = json.dumps({"op": "automation.autoresponders.get", "guild_id": 111}).encode()
    ident = run(auth.authenticate(headers("12", "k1", "c12", body, nonce="r1"), "POST", "/api/gateway", body))
    r1 = run(svc.call(ident, json.loads(body), len(body)))
    r2 = run(svc.call(ident, json.loads(body), len(body)))
    assert r1["data"] == r2["data"] and isinstance(r1["data"], list) and r2["cached"] is True
    assert pool.calls == 1 and pool.seen == [(111, 12)]  # clone scope came from the key, not the body
    row = [x for x in meter.summary()["rows"] if x["op"] == "automation.autoresponders.get"][0]
    assert row["hits"] == 1 and row["misses"] == 1 and row["resp_bytes"] > 0
    inv = json.dumps({"op": "cache.invalidate", "guild_id": 111, "namespace": "automation"}).encode()
    ident2 = run(auth.authenticate(headers("12", "k1", "c12", inv, nonce="r2"), "POST", "/api/gateway", inv))
    run(svc.call(ident2, json.loads(inv), len(inv)))
    run(svc.call(ident, json.loads(body), len(body)))
    assert pool.calls == 2


def test_get_autoresponders_via_gateway_and_invalidates_on_write(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.test")
    fc = _FakeClient({"ok": True, "data": [{"id": 1, "trigger": "hi", "response": "yo", "created_by": 5}]})
    monkeypatch.setattr(_hooks, "_client", fc)
    d = _fresh_db()
    d._autoresponders_cache = {}
    d._AUTORESPONDERS_CACHE_TTL_SECONDS = 300
    rows = run(d.get_autoresponders(7, None))
    assert rows[0]["trigger"] == "hi" and fc.calls == [("automation.autoresponders.get", 7, {})]
    run(d.get_autoresponders(7, None))
    assert len(fc.calls) == 1  # in-process cache still sits in front

    class _P:
        def acquire(s):
            class C:
                async def __aenter__(c): return c
                async def __aexit__(c, *a): return False
                async def fetchrow(c, *a): return {"id": 2}
                async def execute(c, *a): return "DELETE 1"
            return C()

    async def gp():
        return _P()
    monkeypatch.setattr(_database, "get_pool", gp)
    run(d.add_autoresponder(7, "a", "b", 1, None))
    run(d.remove_autoresponder(7, 2, None))
    assert fc.calls.count(("cache.invalidate", 7, {"namespace": "automation"})) == 2


def test_autoresponders_gateway_down_falls_back_to_database(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.test")
    monkeypatch.delenv("GATEWAY_STRICT", raising=False)
    monkeypatch.setattr(_hooks, "_client", _FakeClient(exc=GatewayUnavailable("circuit_open")))
    pool = _RowsPool([{"id": 3, "trigger": "x", "response": "y"}])

    async def gp():
        return pool
    monkeypatch.setattr(_database, "get_pool", gp)
    d = _fresh_db()
    d._autoresponders_cache = {}
    d._AUTORESPONDERS_CACHE_TTL_SECONDS = 300
    assert run(d.get_autoresponders(9, None))[0]["id"] == 3 and pool.calls == 1


def test_unusable_redis_falls_back_to_memory_cache(monkeypatch):
    import gateway.cache as gc

    def boom(url):
        raise ImportError("no redis")
    monkeypatch.setattr(gc, "RedisBackend", boom)
    assert isinstance(gc.make_cache("redis://x").backend, gc.MemoryBackend)

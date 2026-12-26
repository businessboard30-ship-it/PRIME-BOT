"""Owner Support Access store against a real Postgres. Set CLONE_TEST_DSN to a DISPOSABLE database.

Covers the rules that live in SQL: one live request per server+bot (even under a race), a session can only start while consent is
active and never outlives it, ending a session also deletes its login session exactly once, and expiry sweeps pick the right reason."""
import asyncio
import json
import os
from pathlib import Path

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")

MIGRATION = Path(__file__).resolve().parents[2] / "database" / "migrations" / "109_owner_support_access.sql"
INVITES_MIGRATION = MIGRATION.parent / "110_support_invites.sql"
OWNER = "1534574875274903562"


def _run(coro_fn, monkeypatch):
    import asyncpg
    import database

    async def go():
        pool = await asyncpg.create_pool(DSN, min_size=1, max_size=6)

        async def get_pool():
            return pool
        monkeypatch.setattr(database, "get_pool", get_pool)
        try:
            async with pool.acquire() as c:
                await c.execute("DROP TABLE IF EXISTS support_audit, support_sessions, support_requests, discord_login_sessions CASCADE")
                await c.execute("CREATE TABLE discord_login_sessions (session_id TEXT PRIMARY KEY, payload JSONB NOT NULL, "
                                "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
                await c.execute(MIGRATION.read_text())
                await c.execute(INVITES_MIGRATION.read_text())
                await c.execute(MIGRATION.read_text())          # idempotent: a second run must change nothing and not fail
                await c.execute(INVITES_MIGRATION.read_text())
            await coro_fn(pool)
        finally:
            await pool.close()
    asyncio.run(go())


async def _req(st, guild=111, clone=None, customer="42"):
    return await st.create_request(clone, guild, "Guild", customer, "cust", "PRIME BOT", "please set up my welcome message")


async def _login(pool, support_id):
    async with pool.acquire() as c:
        await c.execute("INSERT INTO discord_login_sessions (session_id, payload) VALUES ($1, $2::jsonb)",
                        "login-" + support_id, json.dumps({"kind": "dash", "support": {"id": support_id}}))


async def _login_count(pool):
    async with pool.acquire() as c:
        return await c.fetchval("SELECT COUNT(*) FROM discord_login_sessions")


def test_one_live_request_per_server_and_bot_even_in_a_race(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        results = await asyncio.gather(*[_req(st) for _ in range(5)])
        assert sum(1 for r in results if r) == 1                      # exactly one winner
        assert await _req(st, clone=7) is not None                    # same server, a different bot: allowed
        assert await _req(st, guild=222) is not None                  # another server: allowed
        first = next(r for r in results if r)
        await st.set_status(first["id"], "resolved")
        assert await _req(st) is not None                             # once the first is over, a new one can be opened
    _run(body, monkeypatch)


def test_session_needs_active_consent_and_never_outlives_it(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r = await _req(st)
        assert st.consent_state(r) == "none"
        assert await st.create_session(r["id"], OWNER, "owner", 60) is None           # no consent yet
        r = await st.grant_consent(r["id"], 0.5)                                       # half an hour
        assert st.consent_state(r) == "active"
        s = await st.create_session(r["id"], OWNER, "owner", 60)                       # asks for an hour...
        assert s and (s["expires_at"] - s["started_at"]).total_seconds() <= 30 * 60 + 2  # ...gets capped at the consent
        assert s["guild_id"] == 111 and s["clone_id"] == 0 and s["customer_id"] == "42"
        got = await st.get_request(r["id"])
        assert got["status"] == "in_progress"
        chk = await st.check_session(s["id"])
        assert st.session_problem(chk) is None
        # revoke -> the very next check says so
        await st.revoke_consent(r["id"])
        chk = await st.check_session(s["id"])
        assert st.session_problem(chk) == "revoked_by_customer"
        assert await st.create_session(r["id"], OWNER, "owner", 60) is None            # and no new session can start
        # granting again clears the revocation
        await st.grant_consent(r["id"], 1)
        assert await st.create_session(r["id"], OWNER, "owner", 60) is not None
    _run(body, monkeypatch)


def test_closed_request_cannot_be_granted_or_entered(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r = await _req(st)
        await st.grant_consent(r["id"], 2)
        await st.set_status(r["id"], "closed")
        closed = await st.get_request(r["id"])
        assert st.consent_state(closed) == "closed" and closed["consent_revoked_at"] is not None   # closing withdraws consent too
        assert await st.grant_consent(r["id"], 2) is None
        assert await st.create_session(r["id"], OWNER, "owner", 60) is None
    _run(body, monkeypatch)


def test_new_session_supersedes_old_and_end_is_reported_once(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r = await st.grant_consent((await _req(st))["id"], 4)
        a = await st.create_session(r["id"], OWNER, "owner", 60)
        await _login(pool, a["id"])
        b = await st.create_session(r["id"], OWNER, "owner", 60)
        assert b["superseded"] == [a["id"]]
        await _login(pool, b["id"])
        assert (await st.check_session(a["id"]))["end_reason"] == "superseded"
        assert await _login_count(pool) == 1                                           # a's login session was deleted with it
        first, second = await asyncio.gather(st.end_session(b["id"], "exit"), st.end_session(b["id"], "exit"))
        assert (first is None) != (second is None)                                      # only one caller "ended" it, so one audit row
        assert await _login_count(pool) == 0
        assert st.session_problem(await st.check_session(b["id"])) == "ended"
    _run(body, monkeypatch)


def test_expire_due_picks_the_right_reason(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r1 = await st.grant_consent((await _req(st, guild=1))["id"], 4)
        s_time = await st.create_session(r1["id"], OWNER, "owner", 60)
        r2 = await st.grant_consent((await _req(st, guild=2))["id"], 4)
        s_revoked = await st.create_session(r2["id"], OWNER, "owner", 60)
        r3 = await st.grant_consent((await _req(st, guild=3))["id"], 4)
        s_fine = await st.create_session(r3["id"], OWNER, "owner", 60)
        for s in (s_time, s_revoked, s_fine):
            await _login(pool, s["id"])
        async with pool.acquire() as c:
            await c.execute("UPDATE support_sessions SET expires_at = NOW() - INTERVAL '1 second' WHERE id = $1", s_time["id"])
        await st.revoke_consent(r2["id"])
        ended = {row["id"]: row["end_reason"] for row in await st.expire_due()}
        assert ended == {s_time["id"]: "expired", s_revoked["id"]: "revoked_by_customer"}
        assert st.session_problem(await st.check_session(s_fine["id"])) is None
        assert await _login_count(pool) == 1                                           # only the healthy session keeps its login
        assert await st.expire_due() == []                                             # nothing left to do
    _run(body, monkeypatch)


def test_consent_expiry_ends_the_session_with_consent_ended(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r = await st.grant_consent((await _req(st))["id"], 4)
        s = await st.create_session(r["id"], OWNER, "owner", 60)
        async with pool.acquire() as c:
            await c.execute("UPDATE support_requests SET consent_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1", r["id"])
        assert st.session_problem(await st.check_session(s["id"])) == "consent_ended"
        assert {x["id"]: x["end_reason"] for x in await st.expire_due()} == {s["id"]: "consent_ended"}
    _run(body, monkeypatch)


def test_audit_roundtrip_filters_and_search(monkeypatch):
    from modules import support_access_store as st

    async def body(pool):
        r = await st.grant_consent((await _req(st))["id"], 4)
        s = await st.create_session(r["id"], OWNER, "owner", 60)
        kw = dict(request_id=r["id"], owner_id=OWNER, owner_name="owner", customer_id="42", guild_id=111, clone_id=None)
        await st.audit_add(s["id"], "session_start", result="ok", **kw)
        aid = await st.audit_add(s["id"], "action", action="save", module="welcome", **kw)
        await st.audit_set(aid, "ok", changes={"message_template": {"from": "hi", "to": "welcome!"}})
        await st.audit_add(s["id"], "action", action="config", module="welcome", result="ok", detail={"read": True}, **kw)
        rows = await st.audit_list(request_id=r["id"])
        assert [x["action"] for x in rows][:2] == ["config", "save"]
        save = next(x for x in rows if x["action"] == "save")
        assert save["result"] == "ok" and save["changes"] == {"message_template": {"from": "hi", "to": "welcome!"}}
        only = await st.audit_list(request_id=r["id"], only_changes=True)
        assert {x["event"] for x in only} == {"session_start", "action"} and all(x["action"] != "config" for x in only)
        assert await st.audit_list(session_id="nope") == []
        # queue: search + status filter + live counter
        await st.create_request(5, 999, "Moon Base", "77", "Zed", "Cloney", "my anti raid keeps firing")
        assert {x["guild_name"] for x in await st.list_requests("live", "moon")} == {"Moon Base"}
        assert {x["guild_name"] for x in await st.list_requests("live", "999")} == {"Moon Base"}
        assert {x["guild_name"] for x in await st.list_requests("live", "anti raid")} == {"Moon Base"}
        assert len(await st.list_requests("live", None)) == 2
        assert await st.list_requests("resolved", None) == []
        live = next(x for x in await st.list_requests("live", "Guild") if x["guild_id"] == 111)
        assert live["live_sessions"] == 1 and live["session_count"] == 1
    _run(body, monkeypatch)

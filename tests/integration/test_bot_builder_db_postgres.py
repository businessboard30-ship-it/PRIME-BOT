"""Real-Postgres isolation tests for the built-bot database provisioner (modules/bot_builder_db.py).

Skipped unless BOT_BUILDER_TEST_DSN is set to the ADMIN url of a DISPOSABLE Postgres instance (the tests create and drop bb_* databases
and revoke PUBLIC connect on postgres/template1). Example:

    BOT_BUILDER_TEST_DSN=postgresql://postgres:smoke@127.0.0.1:5432/postgres \
        python -m pytest -q tests/integration/test_bot_builder_db_postgres.py
"""
import asyncio
import os
from urllib.parse import urlparse

import pytest

DSN = os.environ.get("BOT_BUILDER_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="BOT_BUILDER_TEST_DSN not set")

A, B = 9101, 9102


def scenario(fn):
    """Runs fn(admin, helpers) against the instance, always dropping the test bots afterwards."""
    import asyncpg
    from modules import bot_builder_db as bdb

    async def main():
        admin = await asyncpg.connect(DSN)
        u = urlparse(DSN)

        async def as_bot(build_id, password, database=None):
            return await asyncpg.connect(host=u.hostname, port=u.port or 5432, user=bdb.role_name(build_id),
                                         password=password, database=database or bdb.db_name(build_id))
        try:
            for i in (A, B):
                await bdb.drop(admin, i)
            await bdb.harden_instance(admin)
            await fn(admin, as_bot, bdb, asyncpg)
        finally:
            for i in (A, B):
                await bdb.drop(admin, i)
            await admin.close()
    asyncio.new_event_loop().run_until_complete(main())


def test_a_bot_sees_only_its_own_database():
    async def go(admin, as_bot, bdb, asyncpg):
        a = await bdb.provision(admin, A)
        b = await bdb.provision(admin, B)
        conn_b = await as_bot(B, b["password"])
        await conn_b.execute("CREATE TABLE secrets (v TEXT)")
        await conn_b.execute("INSERT INTO secrets VALUES ('B-only')")
        await conn_b.close()

        conn_a = await as_bot(A, a["password"])
        # it can build the schema database.py needs (tables, indexes, add column if not exists) ...
        await conn_a.execute("CREATE TABLE t (id BIGSERIAL PRIMARY KEY, v TEXT)")
        await conn_a.execute("CREATE INDEX IF NOT EXISTS t_v ON t (v)")
        await conn_a.execute("ALTER TABLE t ADD COLUMN IF NOT EXISTS w TEXT")
        await conn_a.execute("INSERT INTO t (v) VALUES ('mine')")
        assert await conn_a.fetchval("SELECT count(*) FROM t") == 1
        # ... but cannot reach anyone else's data or the instance
        for other in (bdb.db_name(B), "postgres", "template1"):
            with pytest.raises(asyncpg.PostgresError, match="permission denied"):
                await as_bot(A, a["password"], database=other)
        with pytest.raises(asyncpg.PostgresError):
            await conn_a.execute("CREATE ROLE sneaky LOGIN")
        with pytest.raises(asyncpg.PostgresError):
            await conn_a.execute("CREATE DATABASE sneaky")
        assert await conn_a.fetchval("SHOW statement_timeout") in ("2min", "120s")
        await conn_a.close()
    scenario(go)


def test_disable_kicks_the_bot_and_enable_brings_it_back_with_its_data():
    async def go(admin, as_bot, bdb, asyncpg):
        a = await bdb.provision(admin, A)
        live = await as_bot(A, a["password"])
        await live.execute("CREATE TABLE keep (v TEXT)")
        await live.execute("INSERT INTO keep VALUES ('still here')")
        assert (await bdb.usage(admin, A))["can_login"] is True

        assert await bdb.disable(admin, A) >= 1
        with pytest.raises(Exception):
            await live.fetchval("SELECT 1")                                  # its open connection was killed
        with pytest.raises(asyncpg.PostgresError):
            await as_bot(A, a["password"])                                   # and it cannot log in again
        assert (await bdb.usage(admin, A))["can_login"] is False

        await bdb.enable(admin, A)
        again = await as_bot(A, a["password"])
        assert await again.fetchval("SELECT v FROM keep") == "still here"
        await again.close()
    scenario(go)


def test_provision_is_repeatable_and_rotating_the_password_cuts_off_the_old_one():
    async def go(admin, as_bot, bdb, asyncpg):
        first = await bdb.provision(admin, A)
        second = await bdb.provision(admin, A)
        assert first["created"] and not second["created"] and second["password"] is None
        new = await bdb.rotate_password(admin, A)
        with pytest.raises(asyncpg.PostgresError):
            await as_bot(A, first["password"])
        await (await as_bot(A, new)).close()
    scenario(go)


def test_the_connection_limit_is_enforced():
    async def go(admin, as_bot, bdb, asyncpg):
        a = await bdb.provision(admin, A)
        conns = [await as_bot(A, a["password"]) for _ in range(bdb.CONNECTION_LIMIT)]
        with pytest.raises(asyncpg.PostgresError, match="too many|connection limit"):
            await as_bot(A, a["password"])
        for c in conns:
            await c.close()
    scenario(go)


def test_drop_removes_the_database_and_the_role():
    async def go(admin, as_bot, bdb, asyncpg):
        a = await bdb.provision(admin, A)
        live = await as_bot(A, a["password"])
        await live.execute("CREATE TABLE x (v INT)")
        assert (await bdb.usage(admin, A))["size_bytes"] > 0
        await bdb.drop(admin, A)                                             # works even with a connection still open
        assert await bdb.usage(admin, A) is None
        assert await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", bdb.role_name(A)) is None
        await bdb.drop(admin, A)                                             # and is safe to run twice
    scenario(go)

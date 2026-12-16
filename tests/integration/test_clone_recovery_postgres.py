"""Changed-row recovery and live progress against a real Postgres. Set CLONE_TEST_DSN to a DISPOSABLE database."""
import asyncio
import os

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")


def test_edited_rows_come_back_with_their_edits_and_progress_is_visible(monkeypatch):
    import asyncpg
    import database
    from modules import clone_progress as cp
    from modules import clone_recovery as rc
    from modules import clone_server_takeover as sv
    from modules import clone_takeover as tk

    async def go():
        pool = await asyncpg.create_pool(DSN, min_size=1, max_size=4)

        async def get_pool():
            return pool
        monkeypatch.setattr(database, "get_pool", get_pool)
        try:
            async with pool.acquire() as c:
                await c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
                await sv._ensure(c)
                await c.execute("CREATE TABLE pts (guild_id BIGINT, clone_id INTEGER, user_id BIGINT, n INTEGER, "
                                "PRIMARY KEY (guild_id, clone_id, user_id))")
                await c.execute("INSERT INTO pts VALUES (10,1,1,5), (10,1,2,5), (10,1,3,5)")
                await sv.backup_guild(c, {"pts": 3}, 10, 1, 2, "r")
                # after the move: user 1 edited, user 2 edited AND recreated on the old clone, user 3 deleted
                await c.execute("UPDATE pts SET clone_id = 2; UPDATE pts SET n = 9; DELETE FROM pts WHERE user_id = 3; "
                                "INSERT INTO pts VALUES (10,1,2,1)")
                await c.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, run_key, changed_left) "
                                "VALUES (10, 1, 2, 'rolled_back', 'r', 3)")
                await tk._ensure_approvals(c)
                await c.execute("CREATE TABLE IF NOT EXISTS clone_takeover_events (id BIGSERIAL PRIMARY KEY, "
                                "at TIMESTAMPTZ DEFAULT NOW(), kind TEXT, actor BIGINT, detail JSONB)")

            preview = await rc.recover(10, 1, 7, apply=False)
            assert (preview["recovered"], preview["conflict"], preview["missing"]) == (1, 1, 1)
            async with pool.acquire() as c:
                assert await c.fetchval("SELECT COUNT(*) FROM pts WHERE clone_id = 2") == 2      # preview changed nothing
            done = await rc.recover(10, 1, 7, apply=True)
            assert done["recovered"] == 1
            async with pool.acquire() as c:
                assert await c.fetchval("SELECT n FROM pts WHERE clone_id = 1 AND user_id = 1") == 9     # edit kept
                assert await c.fetchval("SELECT n FROM pts WHERE clone_id = 1 AND user_id = 2") == 1     # never overwritten
                assert await c.fetchval("SELECT changed_left FROM clone_takeover_servers") == 1

            await cp.report(10, 1, 2, 4, "pts")
            assert (await cp.read(10, 1))["percent"] == 50
            assert (await cp.read(99, 1)) == {"known": False}
        finally:
            await pool.close()
    asyncio.new_event_loop().run_until_complete(go())

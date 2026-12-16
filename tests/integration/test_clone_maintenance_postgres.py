"""Backup purge and rollback guards against a real Postgres. Set CLONE_TEST_DSN to a DISPOSABLE database."""
import asyncio
import os

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")


def test_purge_keeps_unverified_and_fresh_backups_and_blocks_rollback_after_purge(monkeypatch):
    import asyncpg
    import database
    from modules import clone_maintenance as cm
    from modules import clone_server_takeover as sv
    from modules import clone_takeover as tk
    from modules import clone_transfer as ct

    async def go():
        pool = await asyncpg.create_pool(DSN, min_size=1, max_size=3)

        async def get_pool():
            return pool
        monkeypatch.setattr(database, "get_pool", get_pool)
        monkeypatch.setattr(ct, "_ready", False)

        async def state():
            return {"selected": 2, "approvals": {}, "paused": False}
        monkeypatch.setattr(tk, "get_approval_state", state)
        try:
            async with pool.acquire() as c:
                await c.execute("DROP TABLE IF EXISTS clone_takeover_servers, clone_transfer_backup, clone_transfer_log, clone_backup_settings")
                await cm._ensure(c)
                for gid, key, verified in ((10, "old-ok", True), (11, "old-bad", False), (12, "new-ok", True)):
                    await c.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, moved, verified, run_key) "
                                    "VALUES ($1, 1, 2, 'completed', 1, $2, $3)", gid, verified, key)
                    await c.execute("INSERT INTO clone_transfer_backup (run_key, guild_id, table_name, from_clone, to_clone, row_data, created_at) "
                                    "VALUES ($1, $2, 't', 1, 2, '{}', NOW() - make_interval(days => $3))",
                                    key, gid, 1 if key == "new-ok" else 90)
            assert await cm.purge_expired(1) == 1
            left = {r["run_key"] for r in (await cm.backups())["runs"]}
            assert left == {"old-bad", "new-ok"}
            r = await sv.rollback(10, 1, 1)
            assert r["ok"] is False and "purged" in r["why"]
            res = await cm.results(11, 1)
            assert res["tables"][0]["backed_up"] == 1
            await cm.set_retention(120, 1)
            assert (await cm.backups())["retention_days"] == 120
        finally:
            await pool.close()
    asyncio.new_event_loop().run_until_complete(go())

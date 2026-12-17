"""The fleet monitor's real SQL against Postgres: every server is listed, statuses and counts are real."""
import asyncio
import os
from contextlib import asynccontextmanager

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")


def test_fleet_monitor(monkeypatch):
    import asyncpg
    from modules import clone_progress as cp
    from modules import clone_server_takeover as sv
    from modules import clone_takeover as tk
    from modules import clone_transfer as ct
    from modules import clone_transfer_monitor as m

    async def run():
        conn = await asyncpg.connect(DSN)
        schema = "clone_monitor_fleet_test"
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE; CREATE SCHEMA {schema}; SET search_path TO {schema}")

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield conn

        async def pool():
            return Pool()

        async def state():
            return {"selected": 11, "source": None, "paused": False, "approvals": {}}

        async def no_events(limit=50):
            return []

        monkeypatch.setattr(sv, "_pool", pool)
        monkeypatch.setattr(tk, "get_approval_state", state)
        monkeypatch.setattr(tk, "usable", lambda *a: True)
        monkeypatch.setattr(m, "events", no_events)
        monkeypatch.setattr(ct, "_ready", False)
        m.clear_cache()
        try:
            await conn.execute("""
                CREATE TABLE discord_guilds (guild_id BIGINT, clone_id INT, guild_name TEXT, member_count INT,
                    joined_at TIMESTAMPTZ DEFAULT NOW(), left_at TIMESTAMPTZ);
                CREATE TABLE discord_cloned_bots (clone_id INT, bot_username TEXT, status TEXT, last_heartbeat TIMESTAMPTZ);
                CREATE TABLE discord_xp (guild_id BIGINT, clone_id INT, user_id INT);
                INSERT INTO discord_cloned_bots VALUES (5, 'old', 'inactive', NULL), (11, 'new', 'active', NOW());
                INSERT INTO discord_guilds (guild_id, clone_id, guild_name) VALUES
                    (1, 11, 'fresh'), (2, 11, 'ready'), (2, 5, 'ready'), (3, 5, 'old only'), (4, 11, 'done'),
                    (5, 11, 'empty'), (5, 5, 'empty'), (6, 11, 'departed');
                INSERT INTO discord_guilds VALUES (6, 5, 'departed', NULL, NOW(), NOW());
                INSERT INTO discord_xp VALUES (2, 5, 1), (2, 5, 2), (2, 5, 3), (3, 5, 1);
                INSERT INTO discord_guilds (guild_id, clone_id, guild_name)
                    SELECT g, 11, 'bulk ' || g FROM generate_series(1000, 1249) g;
            """)
            await sv._ensure(conn)
            await ct._ensure(conn)
            await cp._ensure(conn)
            await conn.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, planned, moved, skipped, failed, verified, run_key) "
                               "VALUES (4, 5, 11, 'completed', 2, 2, 0, 0, TRUE, 'r4')")
            await sv.backup_guild(conn, {}, 4, 5, 11, "r4")
            await conn.execute("INSERT INTO clone_transfer_backup (run_key, guild_id, table_name, from_clone, to_clone, row_data) "
                               "SELECT 'r4', 4, 'discord_xp', 5, 11, '{}' FROM generate_series(1, 2)")
            await ct.log_run(conn, 4, 5, 11, "moved", {"moved": {"discord_xp": 2}})

            async def one(name):
                r = await m.monitor(search=name)
                return next(s for s in r["servers"] if s["guild_name"] == name)

            all_ = await m.monitor()
            assert all_["total"] == all_["summary"]["detected"] == 256
            seen = set()
            for p in range(1, all_["pages"] + 1):
                seen |= {s["guild_id"] for s in (await m.monitor(page=p))["servers"]}
            assert len(seen) == 256

            s = await one("fresh")
            assert (s["presence"], s["migration"], s["has_data"]) == ("new_detected", "no_data", False)
            s = await one("ready")
            assert (s["presence"], s["migration"]) == ("both", "ready")
            assert s["pairs"][0]["records_available"] == 3 and s["pairs"][0]["tables_discovered"] == 1
            s = await one("old only")
            assert (s["presence"], s["migration"]) == ("old_only", "no_replacement")
            s = await one("done")
            p = s["pairs"][0]
            assert s["migration"] == "verified"
            assert (p["records_backed_up"], p["records_transferred"], p["records_available"]) == (2, 2, 0)
            assert s["history"][0]["moved"] == 2
            assert (await one("empty"))["migration"] == "no_data"
            assert (await one("departed"))["presence"] == "departed"
            assert (await m.monitor(status="verified"))["total"] == 1
            assert (await m.monitor(clone=5))["total"] == 5

            await cp._ensure(conn)
            await conn.execute("INSERT INTO clone_transfer_progress VALUES (2, 5, 1, 9, 'x', NOW())")
            assert (await one("ready"))["migration"] == "in_progress"
        finally:
            await conn.execute(f"DROP SCHEMA {schema} CASCADE")
            await conn.close()
            m.clear_cache()

    asyncio.run(run())

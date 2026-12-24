"""Automatic clone migration: detection of servers (new joins and servers that already had both bots), old-bot-wins merging,
duplicate / concurrent protection, recovery after a restart, and verification. Database tests need a real Postgres
(TEST_PG_URL or one on :5433) and skip otherwise."""
import asyncio
import os
import zlib
from pathlib import Path

import pytest

from modules import clone_quiet as cq
from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct

ROOT = Path(__file__).resolve().parents[2]
PG_URL = os.environ.get("TEST_PG_URL", "postgresql://postgres@localhost:5433/postgres")


def run(c):
    return asyncio.run(c)


def _pg_available():
    async def go():
        import asyncpg
        c = await asyncpg.connect(PG_URL, timeout=2)
        await c.close()
    try:
        run(go())
        return True
    except Exception:
        return False


needs_pg = pytest.mark.skipif(not _pg_available(), reason="no Postgres reachable (set TEST_PG_URL)")

SCHEMA = """
CREATE TABLE discord_guilds (guild_id BIGINT, clone_id INTEGER, left_at TIMESTAMPTZ, guild_name TEXT, member_count INT, joined_at TIMESTAMPTZ);
CREATE TABLE discord_cloned_bots (clone_id INTEGER PRIMARY KEY, status TEXT, last_heartbeat TIMESTAMPTZ, bot_username TEXT);
CREATE TABLE discord_xp (guild_id BIGINT NOT NULL, user_id BIGINT NOT NULL, clone_id INTEGER, xp INT, UNIQUE (guild_id, user_id, clone_id));
CREATE TABLE discord_inventory (id SERIAL PRIMARY KEY, guild_id BIGINT NOT NULL, clone_id INTEGER, user_id BIGINT, item TEXT,
  UNIQUE (guild_id, clone_id, user_id, item));
CREATE TABLE discord_settings (guild_id BIGINT NOT NULL, clone_id INTEGER, k TEXT, v TEXT);
CREATE UNIQUE INDEX settings_key ON discord_settings (guild_id, COALESCE(clone_id, -1), k);
CREATE TABLE discord_twokeys (guild_id BIGINT NOT NULL, clone_id INTEGER, a INT, b INT, UNIQUE (clone_id, a), UNIQUE (clone_id, b));
"""


class OneConnPool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(self_):
                return pool.conn

            async def __aexit__(self_, *a):
                return False
        return Ctx()


def with_db(fn, data=""):
    async def go():
        import asyncpg
        conn = await asyncpg.connect(PG_URL)
        schema = "am_test_" + os.urandom(3).hex()
        try:
            # Each test gets a fresh schema. Clear per-process DDL memoization so
            # CREATE TABLE IF NOT EXISTS runs in this isolated schema as well.
            from modules import clone_redirect
            clone_redirect._ready.clear()
            await conn.execute(f"CREATE SCHEMA {schema}; SET search_path TO {schema}")
            await conn.execute(SCHEMA)
            if data:
                await conn.execute(data)
            ct._ready = False
            cq._retry_after.clear()
            return await fn(conn, OneConnPool(conn))
        finally:
            await conn.execute("SET search_path TO public")
            await conn.execute(f"DROP SCHEMA {schema} CASCADE")
            await conn.close()
    return run(go())


# ---- old bot wins -------------------------------------------------------------------------------------------------------

MERGE_DATA = """
INSERT INTO discord_xp VALUES (1,7,1,500), (1,8,1,300), (1,7,2,10), (1,9,2,40), (2,7,1,99), (1,7,3,1);
INSERT INTO discord_inventory (guild_id,clone_id,user_id,item) VALUES (1,1,7,'sword'), (1,2,7,'sword'), (1,1,7,'shield'), (1,2,8,'bow');
INSERT INTO discord_settings VALUES (1,1,'prefix','!'), (1,2,'prefix','?'), (1,1,'lang','en'), (1,2,'theme','dark');
"""


@needs_pg
def test_old_value_wins_old_only_moves_replacement_only_stays_and_nothing_is_lost():
    async def body(conn, pool):
        tables, _ = await ct.discover_tables(conn)
        res = await ct.transfer_guild(conn, tables, 1, 1, 2, run_key="run-a")
        assert not res["failed"] and not res["skipped"]
        xp = {r["user_id"]: r["xp"] for r in await conn.fetch("SELECT user_id, xp FROM discord_xp WHERE guild_id = 1 AND clone_id = 2")}
        assert xp == {7: 500, 8: 300, 9: 40}                     # conflict -> old (500); old-only moved (8); replacement-only kept (9)
        assert res["replaced"] == {"discord_xp": 1, "discord_settings": 1} and res["merged"] == {"discord_inventory": 1}
        inv = sorted((r["user_id"], r["item"]) for r in await conn.fetch("SELECT user_id, item FROM discord_inventory WHERE clone_id = 2"))
        assert inv == [(7, "shield"), (7, "sword"), (8, "bow")]   # identical 'sword' merged, no duplicate
        cfg = {r["k"]: r["v"] for r in await conn.fetch("SELECT k, v FROM discord_settings WHERE clone_id = 2")}
        assert cfg == {"prefix": "!", "lang": "en", "theme": "dark"}
        assert await conn.fetchval("SELECT COUNT(*) FROM discord_xp WHERE guild_id = 1 AND clone_id = 1") == 0      # nothing left behind
        # never mixes servers or clones
        assert await conn.fetchval("SELECT xp FROM discord_xp WHERE guild_id = 2 AND clone_id = 1") == 99
        assert await conn.fetchval("SELECT xp FROM discord_xp WHERE clone_id = 3") == 1
        # never silently discarded: each overwritten / merged replacement row is backed up and each conflict recorded
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_transfer_replaced WHERE run_key = 'run-a'") == 3
        kinds = {(r["table_name"], r["resolution"]) for r in await conn.fetch("SELECT table_name, resolution FROM clone_migration_conflicts WHERE run_key = 'run-a'")}
        assert kinds == {("discord_xp", "replaced"), ("discord_settings", "replaced"), ("discord_inventory", "merged")}
        saved = await conn.fetchval("SELECT row_data->>'xp' FROM clone_transfer_replaced WHERE table_name = 'discord_xp'")
        assert saved == "10"                                      # the replacement's overwritten value is still recoverable
    with_db(body, MERGE_DATA)


@needs_pg
def test_overwritten_replacement_rows_can_be_restored_after_a_rollback():
    async def body(conn, pool):
        tables, _ = await ct.discover_tables(conn)
        await ct.transfer_guild(conn, tables, 1, 1, 2, run_key="run-b")
        await conn.execute("UPDATE discord_xp SET clone_id = 1 WHERE guild_id = 1 AND user_id = 7 AND clone_id = 2")    # what rollback does
        await sv.restore_replaced(conn, "run-b")
        assert await conn.fetchval("SELECT xp FROM discord_xp WHERE guild_id = 1 AND user_id = 7 AND clone_id = 2") == 10
    with_db(body, MERGE_DATA)


@needs_pg
def test_an_old_row_colliding_on_two_constraints_replaces_both_and_backs_both_up():
    async def body(conn, pool):
        res = await ct.transfer_guild(conn, ["discord_twokeys"], 1, 1, 2, run_key="run-c")
        assert res["skipped"] == {} and res["moved"] == {"discord_twokeys": 1} and res["removed"] == {"discord_twokeys": 2}
        assert await conn.fetchval("SELECT COUNT(*) FROM discord_twokeys WHERE clone_id = 2") == 1
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_transfer_replaced WHERE run_key = 'run-c'") == 2
    with_db(body, "INSERT INTO discord_twokeys VALUES (1,1,1,1), (1,2,1,9), (1,2,8,1);")


@needs_pg
def test_running_the_move_twice_creates_no_duplicates():
    async def body(conn, pool):
        tables, _ = await ct.discover_tables(conn)
        await ct.transfer_guild(conn, tables, 1, 1, 2, run_key="r1")
        before = await conn.fetchval("SELECT COUNT(*) FROM discord_xp")
        again = await ct.transfer_guild(conn, tables, 1, 1, 2, run_key="r2")
        assert again["moved"] == {} and await conn.fetchval("SELECT COUNT(*) FROM discord_xp") == before
    with_db(body, MERGE_DATA)


# ---- verification (pure) -------------------------------------------------------------------------------------------------

def test_verification_counts_conflicts_and_requires_the_destination_to_hold_the_rows():
    result = {"moved": {"a": 3}, "skipped": {}, "failed": {}, "replaced": {"a": 1}, "merged": {"a": 1}}
    ok = sv.verify_transfer({"a": 3}, result, {}, {"a": 5})
    assert ok["verified"] and ok["replaced"] == 1 and ok["merged"] == 1 and ok["status"] == "completed"
    short = sv.verify_transfer({"a": 3}, result, {}, {"a": 2})               # rows vanished from the destination
    assert not short["verified"] and short["destination_short"] == 1 and short["status"] == "partial"
    assert not sv.verify_transfer({"a": 3}, result, {"a": 1}, {"a": 5})["verified"]    # rows left under the old clone


# ---- detection: new joins AND servers that already had both bots --------------------------------------------------------------

DETECT = """
INSERT INTO discord_guilds (guild_id, clone_id, left_at) VALUES (10,5,NULL), (10,9,NULL), (11,5,NULL), (11,9,NULL), (12,5,NULL), (13,9,NULL), (14,5,now()), (14,9,NULL),
  (15,NULL,NULL), (15,9,NULL), (16,5,NULL), (16,9,NULL), (17,6,NULL), (17,9,NULL), (18,5,NULL), (18,9,NULL);
"""


async def _prepare(conn):
    await sv._ensure(conn)
    await conn.execute(cq._SCHEMA)


@needs_pg
def test_servers_that_already_had_both_bots_are_found_without_any_join_event():
    async def body(conn, pool):
        await _prepare(conn)
        await conn.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, verified) VALUES (11,5,9,'completed',TRUE)")
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone) VALUES (16,5)")
        await conn.execute("INSERT INTO clone_quiet_servers VALUES (18,5,9)")
        found = await cq.pending_servers(conn, 9, [5], limit=10)
        # 10 and 18 qualify; 11 is done, 12/13 lack a bot, 14: old left but still recorded -> qualifies, 15: the main bot is never a source,
        # 16 is on hold, 17 belongs to a different old clone that is not in scope. 18 was left quiet by a restart: it comes first.
        assert found == [(18, 5), (10, 5), (14, 5)]
        assert await cq.pending_servers(conn, 9, [5, 6], limit=10) == [(18, 5), (10, 5), (14, 5), (17, 6)]
        assert await cq.pending_servers(conn, 9, [], limit=10) == []
        assert await cq.pending_servers(conn, 9, [5], guild_ids=[10], limit=10) == [(10, 5)]     # the old clone's own process only looks at its guilds
        assert len(await cq.pending_servers(conn, 9, [5, 6], limit=2)) == 2                    # bounded batch
    with_db(body, DETECT)


# ---- migrate_pair: one server, start to finish --------------------------------------------------------------------------

class Harness:
    def __init__(self, monkeypatch, pool, plan=None, execute=None):
        self.executed, self.rolled_back = [], []
        self.plan = plan or {"approved": True, "source_refusal": "", "held": False, "checks": [], "records": 4}
        self.execute = execute or {"ok": True, "verification": {"verified": True}, "plan": self.plan}

        async def _pool():
            return pool

        async def plan(g, o):
            return self.plan

        async def execute_server(g, o, by, replace_fresh=False, automatic=False):
            self.executed.append((g, o, automatic))
            return self.execute

        async def rollback(g, o, by):
            self.rolled_back.append((g, o))
            return {"ok": True}

        async def refresh(my):
            return None
        monkeypatch.setattr(sv, "_pool", _pool)
        monkeypatch.setattr(sv, "plan", plan)
        monkeypatch.setattr(sv, "execute_server", execute_server)
        monkeypatch.setattr(sv, "rollback", rollback)
        monkeypatch.setattr(cq, "refresh", refresh)
        monkeypatch.setattr(cq, "SETTLE_SECONDS", 0)


@needs_pg
def test_a_live_old_bot_is_quieted_not_stopped_and_the_migration_runs_automatically(monkeypatch):
    async def body(conn, pool):
        h = Harness(monkeypatch, pool, plan={"approved": True, "source_refusal": "Clone #5 is still ONLINE. Shut it down first.",
                                              "held": False, "checks": [], "records": 4})
        assert await cq.migrate_pair(10, 5, 9) == "verified"
        assert h.executed == [(10, 5, True)] and h.rolled_back == []
        assert await conn.fetchval("SELECT to_clone FROM clone_quiet_servers WHERE guild_id = 10 AND clone_id = 5") == 9   # quiet in that server only
    with_db(body, DETECT)


@needs_pg
def test_a_recorded_hold_or_paid_redirect_or_the_main_bot_is_never_migrated(monkeypatch):
    async def body(conn, pool):
        h = Harness(monkeypatch, pool)
        await _prepare(conn)
        await conn.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, verified) VALUES (11,5,9,'completed',TRUE)")
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone) VALUES (16,5)")
        assert await cq.migrate_pair(11, 5, 9) == "skipped"          # already migrated: never twice
        assert await cq.migrate_pair(16, 5, 9) == "skipped"          # on hold
        assert await cq.migrate_pair(15, None, 9) == "skipped"       # the main bot is never a source
        assert await cq.migrate_pair(10, 9, 9) == "skipped"          # not its own source
        assert h.executed == []
    with_db(body, DETECT)


@needs_pg
def test_pause_or_an_offline_replacement_waits_and_retries_later_without_holding_or_silencing(monkeypatch):
    async def body(conn, pool):
        h = Harness(monkeypatch, pool, plan={"approved": False, "source_refusal": "", "held": False, "checks": [], "records": 4})
        assert await cq.migrate_pair(10, 5, 9) is None
        h.plan = {"approved": True, "source_refusal": "", "held": False, "records": 4,
                  "checks": [{"name": "Replacement is online", "status": "fail"}]}
        cq._retry_after.clear()
        assert await cq.migrate_pair(10, 5, 9) is None
        assert h.executed == []
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_quiet_servers") == 0       # the old bot keeps working
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_takeover_holds") == 0
        assert await cq.migrate_pair(10, 5, 9) == "skipped"                              # backed off, not retried every pass
    with_db(body, DETECT)


@needs_pg
def test_an_unverified_move_is_rolled_back_and_held_the_old_bot_is_not_touched(monkeypatch):
    async def body(conn, pool):
        h = Harness(monkeypatch, pool, execute={"ok": False, "verification": {"verified": False}, "plan": {}})
        assert await cq.migrate_pair(10, 5, 9) == "held"
        assert h.rolled_back == [(10, 5)]
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_takeover_holds WHERE guild_id = 10 AND from_clone = 5") == 1
    with_db(body, DETECT)


@needs_pg
def test_a_migration_running_in_another_process_is_not_duplicated(monkeypatch):
    async def body(conn, pool):
        h = Harness(monkeypatch, pool, execute={"ok": False, "busy": True, "why": "A migration for this server is already running."})
        assert await cq.migrate_pair(10, 5, 9) == "busy"
        assert h.rolled_back == [] and await conn.fetchval("SELECT COUNT(*) FROM clone_takeover_holds") == 0
    with_db(body, DETECT)


@needs_pg
def test_no_data_to_move_is_recorded_as_done_and_the_old_bot_keeps_working(monkeypatch):
    async def body(conn, pool):
        plan = {"approved": True, "source_refusal": "", "held": False, "checks": [], "records": 0, "allowed": False}
        Harness(monkeypatch, pool, plan=plan, execute={"ok": False, "why": "nothing", "plan": plan})
        assert await cq.migrate_pair(10, 5, 9) == "verified"
        assert await conn.fetchval("SELECT status FROM clone_takeover_servers WHERE guild_id = 10") == "completed"
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_quiet_servers") == 0
    with_db(body, DETECT)


@needs_pg
def test_execute_server_refuses_to_run_twice_at_once(monkeypatch):
    async def body(conn, pool):
        import asyncpg
        other = await asyncpg.connect(PG_URL)
        try:
            key = (zlib.crc32(b"clone-migrate-10") - 2**31, 5)
            assert await other.fetchval("SELECT pg_try_advisory_lock($1::int, $2::int)", *key)    # another process is mid-migration
            async def _pool():
                return pool
            monkeypatch.setattr(sv, "_pool", _pool)
            res = await sv.execute_server(10, 5, 0, automatic=True)
            assert res["busy"] and not res["ok"]
            assert await conn.fetchval("SELECT COUNT(*) FROM discord_xp") == 0                    # and it moved nothing
        finally:
            await other.close()
    with_db(body, DETECT)


# ---- recovery and safeguards ---------------------------------------------------------------------------------------------

def test_a_server_left_quiet_by_a_crash_is_finished_before_new_work():
    src = (ROOT / "modules/clone_quiet.py").read_text()
    assert "ORDER BY EXISTS (SELECT 1 FROM clone_quiet_servers" in src         # tested for real in the detection test above


def test_automatic_migration_never_removes_or_stops_the_old_bot():
    for name in ("modules/clone_quiet.py", "modules/clone_server_takeover.py", "modules/clone_transfer.py"):
        code = "\n".join(l for l in (ROOT / name).read_text().splitlines() if not l.strip().startswith("#"))
        for word in (".leave(", ".kick(", "set_discord_clone_status", "retire("):
            assert word not in code, (name, word)
    quiet = (ROOT / "modules/clone_quiet.py").read_text()
    assert "request_departure" not in quiet and "clone_departure" not in quiet.split("from __future__")[1]


@needs_pg
def test_both_sides_are_backed_up_before_anything_is_applied():
    async def body(conn, pool):
        tables, _ = await ct.discover_tables(conn)
        plan = await ct.plan_guild(conn, tables, 1, 1)
        src = await sv.backup_guild(conn, plan, 1, 1, 2, "rk")
        dst = await sv.backup_destination(conn, plan, 1, 2, "rk")
        assert src == {"discord_xp": 2, "discord_inventory": 2, "discord_settings": 2}
        assert dst == {"discord_xp": 2, "discord_inventory": 2, "discord_settings": 2}
        assert sv.backup_complete(plan, src)
        # the destination snapshot is kept apart, so a rollback of moved rows can never pick it up
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_transfer_backup WHERE run_key = 'rk' AND to_clone = 2") == 6
        assert await conn.fetchval("SELECT COUNT(*) FROM clone_transfer_backup_dest WHERE run_key = 'rk' AND clone_id = 2") == 6
        assert await conn.fetchval("SELECT COUNT(*) FROM discord_xp WHERE clone_id = 1") == 3               # backing up changed no data
    with_db(body, MERGE_DATA)


def test_the_join_handler_never_blocks_on_the_migration():
    bot = (ROOT / "discord_bot/bot.py").read_text()
    assert "await clone_transfer.auto_migrate_on_join" not in bot.split("async def _auto_migrate_after_join")[0].split("async def _handle_new_guild")[0]
    assert "asyncio.create_task(self._auto_migrate_after_join(guild.id))" in bot


def test_the_reconciliation_pass_is_bounded_and_scans_wide_only_rarely():
    assert cq.BATCH <= 5 and cq.ORPHAN_SCAN_TICKS * cq.REFRESH_SECONDS >= 3600 and cq.RETRY_SECONDS >= 300
    assert tk.in_scope(5, None) and not tk.in_scope(6, 5)
    assert tk.in_scope(5, [5, 6]) and tk.in_scope(6, [5, 6])
    assert not tk.in_scope(7, [5, 6])
    assert not tk.in_scope(5, [])


# ---- dashboard payload (pure) --------------------------------------------------------------------------------------------

def test_dashboard_pair_view_shows_replaced_merged_and_automatic_runs():
    from modules import clone_transfer_monitor as mon
    row = {"status": "completed", "verified": True, "planned": 10, "moved": 10, "skipped": 0, "failed": 0, "replaced": 2, "merged": 3,
           "automatic": True, "updated_at": None, "run_key": "k"}
    v = mon.server_view(1, None, 5, 9, row, True, None, None, None)
    assert (v["records_replaced"], v["records_merged"], v["conflicts_resolved"], v["automatic"]) == (2, 3, 5, True)
    assert v["status"] == "completed" and v["verified"] and v["progress"] == 100.0
    idle = mon.server_view(1, None, 5, 9, None, True, 4, None, None)
    assert idle["records_replaced"] is None and idle["status_label"] == "Queued (automatic)"


@needs_pg
def test_dashboard_monitor_marks_servers_with_both_bots_as_queued_and_shows_conflicts(monkeypatch):
    from modules import clone_transfer_monitor as mon

    async def body(conn, pool):
        await _prepare(conn)
        await ct._ensure(conn)
        await conn.execute("CREATE TABLE clone_replacement_selection (id SMALLINT PRIMARY KEY, clone_id INTEGER)")
        await conn.execute("CREATE TABLE clone_transfer_progress (guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, done INT, total INT, "
                           "table_name TEXT, updated_at TIMESTAMPTZ DEFAULT now())")
        await conn.execute("INSERT INTO discord_cloned_bots VALUES (5,'active',NULL,'old'), (9,'active',now(),'new')")
        await conn.execute("INSERT INTO discord_xp VALUES (10,1,5,1)")
        await conn.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, planned, moved, skipped, failed, verified, run_key, replaced, merged) "
                           "VALUES (11,5,9,'completed',2,2,0,0,TRUE,'rk',1,0)")
        await conn.execute("INSERT INTO clone_migration_conflicts (run_key, guild_id, table_name, from_clone, to_clone, resolution, old_row, new_row) "
                           "VALUES ('rk',11,'discord_xp',5,9,'replaced','{\"xp\":500}','{\"xp\":10}')")

        async def state():
            return {"selected": 9, "approvals": {}, "paused": False, "source": None}

        async def _pool():
            return pool
        monkeypatch.setattr(tk, "get_approval_state", state)
        monkeypatch.setattr(sv, "_pool", _pool)
        mon.clear_cache()
        out = await mon.monitor(fresh=True)
        by = {s["guild_id"]: s for s in out["servers"]}
        assert out["approved"] is True
        assert by["10"]["migration"] == "ready" and by["10"]["presence"] == "both"
        pair = by["11"]["pairs"][0]
        assert pair["migration"] == "verified" and pair["records_replaced"] == 1
        assert pair["conflicts"] == [{"table": "discord_xp", "resolution": "replaced", "old": {"xp": 500}, "replacement": {"xp": 10}}]
    with_db(body, DETECT)

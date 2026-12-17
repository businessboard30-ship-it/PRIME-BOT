"""End-to-end execute_server on real Postgres: exact backups, retry, automatic conflict resolution, all-or-nothing."""
import pytest

from modules import clone_progress as cp
from modules import clone_server_takeover as sv
from modules import clone_takeover as tk

from .test_clone_auto_migration import needs_pg, with_db

TABLES = [f"discord_t{i:02d}" for i in range(11)]
# 11 tables, 28 old rows; 18 of them collide with replacement rows; one replacement-only row per table.
OLD = [3] * 6 + [2] * 5
HIT = [2] * 7 + [1] * 4
DATA = "".join(
    f"CREATE TABLE {t} (id SERIAL PRIMARY KEY, guild_id BIGINT NOT NULL, clone_id INTEGER, k INT, v TEXT,"
    f" clone_key INT GENERATED ALWAYS AS (COALESCE(clone_id, -1)) STORED, UNIQUE (guild_id, clone_key, k));"
    + "".join(f"INSERT INTO {t} (guild_id, clone_id, k, v) VALUES (1,1,{k},'old');" for k in range(n))
    + "".join(f"INSERT INTO {t} (guild_id, clone_id, k, v) VALUES (1,2,{k},'new');" for k in range(h))
    + f"INSERT INTO {t} (guild_id, clone_id, k, v) VALUES (1,2,99,'only-new');"
    for t, n, h in zip(TABLES, OLD, HIT))


def patch(monkeypatch, pool, planned):
    async def _pool():
        return pool

    async def plan(g, o):
        return {"allowed": True, "replacement": 2, "tables": planned, "records": sum(planned.values())}

    async def report(*a):
        return None
    monkeypatch.setattr(sv, "_pool", _pool)
    monkeypatch.setattr(sv, "plan", plan)
    monkeypatch.setattr(cp, "report", report)


async def total(conn, where):
    return sum([await conn.fetchval(f"SELECT COUNT(*) FROM {t} WHERE {where}") for t in TABLES])


async def snapshot(conn):
    return [sorted(tuple(r) for r in await conn.fetch(f"SELECT * FROM {t}")) for t in TABLES]


@needs_pg
def test_regression_28_records_18_conflicts_all_move_even_with_a_stale_plan(monkeypatch):
    assert sum(OLD) == 28 and sum(HIT) == 18

    async def body(conn, pool):
        patch(monkeypatch, pool, {TABLES[0]: 1})             # plan is stale: fewer rows than really exist
        res = await sv.execute_server(1, 1, 0)
        assert res["ok"], res
        assert res["backed_up"] == 28 and res["verification"]["planned"] == res["verification"]["moved"] == 28
        assert res["verification"]["replaced"] == 18 and res["verification"]["skipped"] == 0
        assert await total(conn, "clone_id = 1") == 0
        assert await total(conn, "clone_id = 2 AND v = 'old'") == 28
        assert await total(conn, "clone_id = 2 AND v = 'only-new'") == 11
        assert await total(conn, "clone_id = 2") == 39
        for t in res["report"]["tables"].values():
            assert t["planned"] == t["backed_up"] and t["expected"] == t["actual"]
        again = await sv.execute_server(1, 1, 0)             # retry creates no duplicates
        assert again["verification"]["moved"] == 0 and await total(conn, "clone_id = 2") == 39
    with_db(body, DATA)


@needs_pg
@pytest.mark.parametrize("failures,ok", [(1, True), (99, False)])
def test_incomplete_backup_is_retried_and_otherwise_nothing_moves(monkeypatch, failures, ok):
    async def body(conn, pool):
        patch(monkeypatch, pool, {TABLES[0]: 3})
        real, calls = sv.backup_guild, []

        async def flaky(c, tables, g, o, n, key):
            done = await real(c, tables, g, o, n, key)
            calls.append(key)
            if len(calls) <= failures:
                await c.execute("DELETE FROM clone_transfer_backup WHERE id = (SELECT MIN(id) FROM clone_transfer_backup WHERE run_key = $1)", key)
            return done
        monkeypatch.setattr(sv, "backup_guild", flaky)
        before = await snapshot(conn)
        res = await sv.execute_server(1, 1, 0)
        assert res["ok"] is ok, res
        if ok:
            assert len(calls) == 2 and res["report"]["backup_retries"][0]["mismatches"][0]["missing"] == 1
        else:
            assert len(calls) == 3 and "missing from the backup" in res["why"] and await snapshot(conn) == before
    with_db(body, DATA)


@needs_pg
def test_one_unresolvable_conflict_changes_nothing_and_names_the_constraint(monkeypatch):
    extra = """
    CREATE TABLE discord_parent (guild_id BIGINT, clone_id INTEGER, k INT, CONSTRAINT parent_key UNIQUE (guild_id, clone_id, k));
    CREATE TABLE discord_child (g BIGINT, c INTEGER, k INT, FOREIGN KEY (g, c, k) REFERENCES discord_parent (guild_id, clone_id, k) ON DELETE CASCADE);
    INSERT INTO discord_parent VALUES (1,1,1), (1,2,1);
    INSERT INTO discord_child VALUES (1,2,1);
    """

    async def body(conn, pool):
        patch(monkeypatch, pool, {TABLES[0]: 3})
        before = await snapshot(conn)
        res = await sv.execute_server(1, 1, 0)
        assert not res["ok"] and res["aborted"] and res["verification"]["moved"] == 0
        problem = res["report"]["problems"][0]
        assert problem["table"] == "discord_parent" and problem["constraint"] == "parent_key" and "cascade" in problem["reason"]
        assert await snapshot(conn) == before
        assert await conn.fetchval("SELECT COUNT(*) FROM discord_child") == 1
        row = await conn.fetchrow("SELECT status, verified, moved FROM clone_takeover_servers")
        assert tuple(row) == ("failed", False, 0)
        gate = sv.departure_gate(verification=res["verification"], replacement_state="live", approvals={}, selected=2,
                                 paused=False, old=1, auto=True)
        assert not gate["allowed"]
        assert sv.rollback_refusal({"run_key": "x", "status": "failed", "moved": 0}, 1)
    with_db(body, DATA + extra)


@needs_pg
def test_rollback_after_a_verified_move_restores_both_bots_and_keeps_later_edits(monkeypatch):
    async def body(conn, pool):
        patch(monkeypatch, pool, {TABLES[0]: 3})

        async def state():
            return {"selected": 2, "approvals": {}, "paused": False, "source": None}
        monkeypatch.setattr(tk, "get_approval_state", state)
        before = await snapshot(conn)
        assert (await sv.execute_server(1, 1, 0))["ok"]
        res = await sv.rollback(1, 1, 0)
        assert res["ok"], res
        assert await snapshot(conn) == before
    with_db(body, DATA)

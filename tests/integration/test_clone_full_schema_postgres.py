"""The real production schema on an empty Postgres: it must build cleanly, and backup -> transfer -> rollback must work
on every movable table. Set CLONE_TEST_DSN to a DISPOSABLE database (its public schema is dropped)."""
import asyncio
import datetime as dt
import os

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")

GUILD, OLD, NEW = 111, 1, 2
NOW = dt.datetime(2026, 1, 1)


def _value(data_type: str):
    if data_type in ("bigint", "integer", "smallint"):
        return "1"
    if data_type in ("numeric", "real", "double precision"):
        return "1"
    if data_type == "boolean":
        return "false"
    if data_type in ("json", "jsonb"):
        return "'{}'"
    if data_type == "ARRAY":
        return "'{}'"
    if data_type.startswith("timestamp") or data_type == "date":
        return "'2026-01-01'"
    return "'x'"


async def _seed(conn, table: str) -> bool:
    cols = await conn.fetch(
        "SELECT column_name, data_type, is_nullable, column_default, is_identity, is_generated FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = $1", table)
    names, values = ["guild_id", "clone_id"], [str(GUILD), str(OLD)]
    for c in cols:
        if c["column_name"] in names or c["is_nullable"] == "YES" or c["column_default"] or c["is_identity"] == "YES" or c["is_generated"] == "ALWAYS":
            continue
        names.append(c["column_name"])
        values.append(_value(c["data_type"]))
    quoted = ", ".join(f'"{n}"' for n in names)
    try:
        await conn.execute(f'INSERT INTO "{table}" ({quoted}) VALUES ({", ".join(values)})')
        return True
    except Exception as e:                     # a CHECK or foreign key the generic values cannot satisfy
        print(f"not seeded: {table}: {e}")
        return False


def test_fresh_schema_builds_and_every_movable_table_round_trips(monkeypatch):
    import asyncpg
    from database import db
    from modules import clone_server_takeover as sv
    from modules import clone_transfer as ct

    async def go():
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
            await db._create_tables(conn)
            await db._create_tables(conn)      # and it is safe to run again
            tables, _ = await ct.discover_tables(conn)
            seeded = [t for t in tables if await _seed(conn, t)]
            assert len(seeded) >= 0.9 * len(tables), (len(seeded), len(tables))
            planned = await ct.plan_guild(conn, tables, GUILD, OLD)
            backed = await sv.backup_guild(conn, planned, GUILD, OLD, NEW, "full")
            assert sv.backup_complete(planned, backed)
            result = await ct.transfer_guild(conn, tables, GUILD, OLD, NEW)
            v = sv.verify_transfer(planned, result, await ct.plan_guild(conn, tables, GUILD, OLD))
            assert v["verified"], (v, result)
            for t in planned:                  # the exact match rollback() relies on, for every real column type
                skip = await sv.generated_columns(conn, t)
                n = await conn.fetchval(
                    f'SELECT COUNT(*) FROM "{t}" y JOIN clone_transfer_backup bk ON bk.run_key = \'full\' AND bk.table_name = $1 '
                    "AND to_jsonb(y) - $2::text[] = (bk.row_data - $2::text[]) || jsonb_build_object('clone_id', bk.to_clone)", t, skip)
                assert n == planned[t], t
            print("tables", len(tables), "seeded", len(seeded))
        finally:
            await conn.close()
    asyncio.new_event_loop().run_until_complete(go())

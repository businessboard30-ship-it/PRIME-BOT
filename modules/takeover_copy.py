"""One-time COPY of main-bot server settings to Welcome Bot (clone #1). Deletes and overwrites nothing."""
import logging

from modules import clone_transfer as ct

logger = logging.getLogger(__name__)
_DONE = "CREATE TABLE IF NOT EXISTS takeover_copy_done (clone_id INTEGER PRIMARY KEY)"
_LOG = ("CREATE TABLE IF NOT EXISTS takeover_copy_log (guild_id BIGINT NOT NULL, table_name TEXT NOT NULL, "
        "row_data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")


async def copy_once(conn, clone_id: int = 1) -> dict:
    await conn.execute(_DONE)
    await conn.execute(_LOG)
    if await conn.fetchval("SELECT 1 FROM takeover_copy_done WHERE clone_id = $1", clone_id):
        return {"already_done": True, "rows": 0, "failed": []}
    tables, _ = await ct.discover_tables(conn)
    # rows that other rows point to by id cannot be copied safely
    parents = {r["t"] for r in await conn.fetch(
        "SELECT c.relname AS t FROM pg_constraint k JOIN pg_class c ON c.oid = k.confrelid WHERE k.contype = 'f'")}
    guilds = [r["guild_id"] for r in await conn.fetch(
        "SELECT guild_id FROM discord_guilds WHERE clone_id IS NULL AND left_at IS NULL")]
    rows, failed = 0, []
    for table in tables:
        if table in parents or table.startswith("takeover_"):
            continue
        skip = await ct._ignored_cols(conn, table)
        cols = [r["column_name"] for r in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = $1", table) if r["column_name"] not in skip]
        names = ", ".join(f'"{c}"' for c in cols)
        sql = (f'WITH added AS (INSERT INTO "{table}" AS t ({names}, clone_id) '
               f'SELECT {names}, {int(clone_id)} FROM "{table}" WHERE guild_id = $1 AND clone_id IS NULL '
               f'AND NOT EXISTS (SELECT 1 FROM "{table}" WHERE guild_id = $1 AND clone_id = {int(clone_id)}) '
               f'ON CONFLICT DO NOTHING RETURNING to_jsonb(t.*) AS j) '
               f'INSERT INTO takeover_copy_log (guild_id, table_name, row_data) SELECT $1, $2::text, j FROM added')
        for guild_id in guilds:
            try:
                async with conn.transaction():
                    status = await conn.execute(sql, guild_id, table)
                rows += int(status.split()[-1])
            except Exception:
                logger.exception("[takeover copy] %s failed for guild %s", table, guild_id)
                failed.append(f"{table}:{guild_id}")
    if not failed:  # a failed table is retried on the next start; copied rows are not duplicated
        await conn.execute("INSERT INTO takeover_copy_done (clone_id) VALUES ($1) ON CONFLICT DO NOTHING", clone_id)
    return {"already_done": False, "rows": rows, "failed": failed}

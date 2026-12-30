"""Read-only report: what moving the main bot's server data to a clone would involve. Changes nothing.

Usage:  DATABASE_URL=... python -m scripts.main_to_welcome_dry_run [--clone 1] [--out report.json]
Does not import config.py, so it only connects to the database you give it.
"""
import argparse
import asyncio
import json
import os

from modules.clone_transfer import deny_reason

SCHEMA_SQL = """SELECT c.table_name, array_agg(c.column_name::text) AS cols
FROM information_schema.columns c JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE' GROUP BY 1 ORDER BY 1"""


def classify(table: str, cols: set) -> str:
    """'move', 'skip: why', 'review: why' (needs a decision), or '' (not per-server data)."""
    if "guild_id" not in cols:
        return ""
    why = deny_reason(table)
    if why:
        return f"skip: {why}"
    if "clone_id" in cols:
        return "move"
    if "clone_key" in cols:
        return "review: keyed by clone_key"
    return "review: no bot column"


async def report(conn, clone_id: int) -> dict:
    guilds = {r["guild_id"]: {"name": r["guild_name"], "welcome_bot_present": False, "tables": {}}
              for r in await conn.fetch("SELECT guild_id, guild_name FROM discord_guilds "
                                        "WHERE clone_id IS NULL AND left_at IS NULL")}
    ids = list(guilds)
    for r in await conn.fetch("SELECT guild_id FROM discord_guilds WHERE clone_id = $1 AND left_at IS NULL "
                              "AND guild_id = ANY($2::bigint[])", clone_id, ids):
        guilds[r["guild_id"]]["welcome_bot_present"] = True

    skipped, review = {}, {}
    for row in await conn.fetch(SCHEMA_SQL):
        table, cols = row["table_name"], set(row["cols"])
        kind = classify(table, cols)
        if not kind or not table.replace("_", "").isalnum():
            continue
        if kind.startswith("review"):
            review[table] = kind[8:]
            continue
        # billing tables are counted too, so the owner sees which servers have paid records
        main = "clone_id IS NULL" if "clone_id" in cols else "TRUE"
        if kind != "move":
            skipped[table] = kind[6:]
            if not kind.endswith("billing / entitlements"):
                continue
        welcome = f"COUNT(*) FILTER (WHERE clone_id = {int(clone_id)})" if "clone_id" in cols else "0"
        for r in await conn.fetch(
                f'SELECT guild_id, COUNT(*) FILTER (WHERE {main}) AS main, {welcome} AS welcome '
                f'FROM "{table}" WHERE guild_id::text = ANY($1::text[]) GROUP BY guild_id', [str(i) for i in ids]):
            if r["main"]:
                guilds[int(r["guild_id"])]["tables"][table] = {
                    "main": r["main"], "welcome": r["welcome"],
                    "action": "move" if kind == "move" else "not moved: billing"}
    return {"clone_id": clone_id, "guilds": guilds, "skipped": skipped, "needs_review": review}


def summary(data: dict) -> str:
    g = data["guilds"].values()
    paid = sum(1 for x in g if any(t["action"] != "move" for t in x["tables"].values()))
    both = sum(1 for x in g if any(t["welcome"] for t in x["tables"].values()))
    return "\n".join([
        f"Main bot servers: {len(g)}",
        f"  already have Welcome Bot: {sum(x['welcome_bot_present'] for x in g)}",
        f"  have billing records (need a premium decision): {paid}",
        f"  have rows for both bots in a table (possible conflicts): {both}",
        f"Tables needing review: {', '.join(data['needs_review']) or 'none'}",
    ])


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clone", type=int, default=1)
    ap.add_argument("--out", default="main_to_welcome_report.json")
    a = ap.parse_args()
    import asyncpg
    conn = await asyncpg.connect(os.environ["DATABASE_URL"], statement_cache_size=0)
    try:
        async with conn.transaction(readonly=True):
            data = await report(conn, a.clone)
    finally:
        await conn.close()
    with open(a.out, "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(summary(data))
    print(f"Full report: {a.out}")


if __name__ == "__main__":
    asyncio.run(main())

"""What the quiet rebuild got back from Discord, for the owner dashboard (Recovery page).

Logging must never break a recovery, so every write swallows its own errors.
"""
import logging

logger = logging.getLogger(__name__)


async def _tables(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS recovery_log (kind TEXT NOT NULL, clone_id INTEGER NOT NULL, guild_id BIGINT NOT NULL, "
        "message_id BIGINT NOT NULL, role_id BIGINT NOT NULL DEFAULT 0, channel_name TEXT, label TEXT, "
        "found_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (kind, clone_id, guild_id, message_id, role_id))")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS recovery_scan (clone_id INTEGER PRIMARY KEY, total INTEGER NOT NULL, done INTEGER NOT NULL, "
        "unreadable INTEGER NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")


async def _run(sql, *args) -> None:
    try:
        from database import get_pool
        async with (await get_pool()).acquire() as conn:
            await _tables(conn)
            await conn.execute(sql, *args)
    except Exception:
        logger.warning("[recovery-log] write failed", exc_info=True)


async def record(kind, clone_id, guild_id, message_id, role_id=0, channel_name=None, label=None) -> None:
    await _run("INSERT INTO recovery_log (kind, clone_id, guild_id, message_id, role_id, channel_name, label) "
               "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT DO NOTHING",
               kind, clone_id or 0, guild_id, message_id, role_id, channel_name, label)


async def progress(clone_id, total, done, unreadable) -> None:
    await _run("INSERT INTO recovery_scan (clone_id, total, done, unreadable) VALUES ($1, $2, $3, $4) "
               "ON CONFLICT (clone_id) DO UPDATE SET total = $2, done = $3, unreadable = $4, updated_at = NOW()",
               clone_id or 0, total, done, unreadable)


async def report() -> dict:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await _tables(conn)
        await conn.execute("CREATE TABLE IF NOT EXISTS quiet_baseline (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                           "PRIMARY KEY (guild_id, clone_id))")
        scans = await conn.fetch("SELECT clone_id, total, done, unreadable, updated_at FROM recovery_scan ORDER BY clone_id")
        servers = await conn.fetch(
            "SELECT b.guild_id, b.clone_id, g.guild_name FROM quiet_baseline b LEFT JOIN discord_guilds g "
            "ON g.guild_id = b.guild_id AND COALESCE(g.clone_id, 0) = b.clone_id")
        items = await conn.fetch("SELECT kind, clone_id, guild_id, message_id, channel_name, label, found_at FROM recovery_log "
                                 "ORDER BY found_at, label")
    return build(scans, servers, items)


def build(scans, servers, items) -> dict:
    """Group the flat rows per server. Ids are strings: they don't fit in a JavaScript number."""
    out = {}

    def entry(guild_id, clone_id):
        return out.setdefault((guild_id, clone_id), {"guild_id": str(guild_id), "clone_id": clone_id, "name": None,
                                                     "background": False, "panels": {}})

    for s in servers:
        entry(s["guild_id"], s["clone_id"])["name"] = s["guild_name"]
    for i in items:
        e = entry(i["guild_id"], i["clone_id"])
        if i["kind"] == "background":
            e["background"] = True
        else:
            panel = e["panels"].setdefault(i["message_id"], {"message_id": str(i["message_id"]),
                                                             "channel": i["channel_name"], "roles": []})
            panel["roles"].append(i["label"] or "Role")
    rows = [{**e, "panels": list(e["panels"].values())} for e in out.values()]
    rows.sort(key=lambda r: (-(len(r["panels"]) + r["background"]), (r["name"] or r["guild_id"]).lower()))
    return {"rows": rows,
            "totals": {"servers": len(rows), "panels": sum(len(r["panels"]) for r in rows),
                       "roles": sum(len(p["roles"]) for r in rows for p in r["panels"]),
                       "backgrounds": sum(r["background"] for r in rows)},
            "scans": [{"clone_id": s["clone_id"], "total": s["total"], "done": s["done"], "unreadable": s["unreadable"],
                       "updated_at": s["updated_at"].isoformat()} for s in scans]}

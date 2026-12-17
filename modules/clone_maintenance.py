# path: modules/clone_maintenance.py
"""
Backup retention/cleanup, per-table transfer results, and undoing a retirement or departure.
Everything here is owner-dashboard only and manual: nothing expires, purges, unretires or rejoins on a timer.
A backup is never purged while its transfer is unverified (that is when a rollback is most likely to be needed).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from modules import clone_takeover as tk
from modules import main_bot_guard as mb

DEFAULT_RETENTION_DAYS = 30
MIN_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 365


def retention_refusal(days: Optional[int]) -> str:
    if days is None or not MIN_RETENTION_DAYS <= days <= MAX_RETENTION_DAYS:
        return f"Retention must be between {MIN_RETENTION_DAYS} and {MAX_RETENTION_DAYS} days."
    return ""


def table_rows(backed: Dict[str, int], moved: dict, skipped: dict, failed: dict,
               replaced: Optional[dict] = None, merged: Optional[dict] = None) -> List[Dict[str, Any]]:
    """Pure. One row per table seen anywhere in the run. backed None/absent = no backup left for that table."""
    out = []
    for t in sorted(set(backed) | set(moved) | set(skipped) | set(failed)):
        status = "failed" if t in failed else "skipped" if skipped.get(t) else "moved" if moved.get(t) else "nothing moved"
        out.append({"table": t, "backed_up": backed.get(t), "moved": moved.get(t, 0), "skipped": skipped.get(t, 0),
                    "error": failed.get(t), "status": status,
                    "replaced": (replaced or {}).get(t, 0), "merged": (merged or {}).get(t, 0)})
    return out


async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    from modules import clone_server_takeover as sv
    from modules import clone_transfer as ct
    from modules import clone_retirement as cr
    await sv._ensure(conn)
    await ct._ensure(conn)
    await cr._ensure(conn)
    await tk._ensure_approvals(conn)
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_transfer_backup (id BIGSERIAL PRIMARY KEY, run_key TEXT NOT NULL, "
                       "guild_id BIGINT NOT NULL, table_name TEXT NOT NULL, from_clone INTEGER NOT NULL, to_clone INTEGER NOT NULL, "
                       "row_data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_backup_settings (id INTEGER PRIMARY KEY CHECK (id = 1), retention_days INTEGER NOT NULL)")


async def _retention(conn) -> int:
    return int(await conn.fetchval("SELECT retention_days FROM clone_backup_settings WHERE id = 1") or DEFAULT_RETENTION_DAYS)


_EXPIRED = ("b.created_at < NOW() - make_interval(days => $1) AND NOT EXISTS (SELECT 1 FROM clone_takeover_servers s "
            "WHERE s.run_key = b.run_key AND ((NOT s.verified AND s.status <> 'rolled_back') OR s.changed_left > 0))")


async def backups() -> Dict[str, Any]:
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        days = await _retention(conn)
        rows = await conn.fetch(
            "SELECT b.run_key, b.guild_id, b.from_clone, b.to_clone, COUNT(*) AS rows, MIN(b.created_at) AS created_at, "
            f"MIN(b.created_at) + make_interval(days => $1) AS expires_at, bool_and({_EXPIRED}) AS purgeable "
            "FROM clone_transfer_backup b GROUP BY 1, 2, 3, 4 ORDER BY created_at DESC LIMIT 200", days)
    return {"retention_days": days, "min_days": MIN_RETENTION_DAYS, "max_days": MAX_RETENTION_DAYS,
            "runs": [{**dict(r), "guild_id": str(r["guild_id"])} for r in rows]}


async def set_retention(days: int, by_user: int) -> None:
    why = retention_refusal(days)
    if why:
        raise ValueError(why)
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        await conn.execute("INSERT INTO clone_backup_settings (id, retention_days) VALUES (1, $1) "
                           "ON CONFLICT (id) DO UPDATE SET retention_days = EXCLUDED.retention_days", days)
        await tk._log(conn, "backup_retention", by_user, {"days": days})


async def purge_expired(by_user: int) -> int:
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        days = await _retention(conn)
        res = await conn.execute(f"DELETE FROM clone_transfer_backup b WHERE {_EXPIRED}", days)
        n = int((res or "DELETE 0").split()[-1])
        await tk._log(conn, "backups_purged", by_user, {"rows": n, "older_than_days": days})
    return n


async def results(guild_id: int, old: int) -> Dict[str, Any]:
    """Per-table outcome of the latest takeover transfer of one server."""
    def js(v):
        return json.loads(v) if isinstance(v, str) else (v or {})
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT * FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 "
                                  "ORDER BY updated_at DESC LIMIT 1", guild_id, old)
        if not row:
            return {"found": False, "tables": []}
        log = await conn.fetchrow("SELECT * FROM clone_transfer_log WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3 "
                                  "AND note = 'takeover phase 5' ORDER BY id DESC LIMIT 1", guild_id, old, row["to_clone"])
        backed = {r["table_name"]: int(r["n"]) for r in await conn.fetch(
            "SELECT table_name, COUNT(*) AS n FROM clone_transfer_backup WHERE run_key = $1 GROUP BY 1", row["run_key"])}
    log = dict(log) if log else {}
    return {"found": True, "guild_id": str(guild_id), "from_clone": old, "to_clone": row["to_clone"], "status": row["status"],
            "verified": row["verified"], "at": row["updated_at"],
            "tables": table_rows(backed, js(log.get("moved")), js(log.get("skipped")), js(log.get("failed")),
                                 js(js(log.get("detail")).get("replaced")), js(js(log.get("detail")).get("merged"))),
            "replaced": row["replaced"], "merged": row["merged"]}


async def unretire(clone_id: int, by_user: int) -> Dict[str, Any]:
    """Make a retired clone active again. Every takeover approval and pending departure is switched off first."""
    from database import db
    if mb.is_main(clone_id):
        return {"ok": False, "why": mb.MAIN_MSG}
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        if not await conn.fetchval("SELECT 1 FROM clone_retired WHERE clone_id = $1", clone_id):
            return {"ok": False, "why": "That clone is not retired."}
    await tk.revoke_all(by_user)
    async with (await _pool()).acquire() as conn:
        await conn.execute("UPDATE clone_takeover_servers SET departure_ready = FALSE WHERE from_clone = $1", clone_id)
    await db.set_discord_clone_status(clone_id, "active")
    async with (await _pool()).acquire() as conn:
        await conn.execute("DELETE FROM clone_retired WHERE clone_id = $1", clone_id)
        await tk._log(conn, "clone_unretired", by_user, {"clone_id": clone_id})
    return {"ok": True, "message": f"Clone #{clone_id} is active again. All takeover approvals were switched off."}


def rejoin_refusal(row: Optional[dict], installed: bool, retired: bool) -> str:
    if not row or not row.get("departed_at"):
        return "That clone has not departed this server."
    if retired:
        return "Unretire the clone first."
    if not installed:
        return "Invite the clone back to the server first, then confirm the rejoin."
    return ""


async def rejoin(guild_id: int, old: int, by_user: int) -> Dict[str, Any]:
    """Record that a departed clone is back. It cannot invite itself; the owner re-invites it in Discord first.
    Moves no data: use Roll back afterwards if its rows should return."""
    if mb.is_main(old):
        return {"ok": False, "why": mb.MAIN_MSG}
    async with (await _pool()).acquire() as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT * FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 "
                                  "AND departed_at IS NOT NULL ORDER BY updated_at DESC LIMIT 1", guild_id, old)
        installed = bool(await conn.fetchval("SELECT 1 FROM discord_guilds WHERE guild_id = $1 AND clone_id = $2 AND left_at IS NULL",
                                             guild_id, old))
        retired = bool(await conn.fetchval("SELECT 1 FROM clone_retired WHERE clone_id = $1", old))
        why = rejoin_refusal(dict(row) if row else None, installed, retired)
        if why:
            return {"ok": False, "why": why}
    await tk.revoke_all(by_user)
    async with (await _pool()).acquire() as conn:
        await conn.execute("UPDATE clone_takeover_servers SET departed_at = NULL, departure_ready = FALSE, updated_at = NOW() "
                           "WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3", guild_id, old, row["to_clone"])
        await tk._log(conn, "clone_rejoined", by_user, {"guild_id": guild_id, "from": old})
    return {"ok": True, "message": "Rejoin recorded. All takeover approvals were switched off. No data was moved."}

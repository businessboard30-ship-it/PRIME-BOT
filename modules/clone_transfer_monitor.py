# path: modules/clone_transfer_monitor.py
"""
Clone takeover phase 6: read-only transfer monitor. Changes nothing.

Every figure comes from rows actually recorded (clone_takeover_servers, clone_transfer_log, the live tables). Progress is
(moved + skipped + failed) / planned, so it is None (shown as unavailable) when nothing was planned. Transfers run as one
transaction per server, so a server is either waiting, finished (completed / partially completed / failed) or never started;
there is no invented "in progress" percentage. Statuses we cannot observe (paused / cancelled per server) are never shown.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from modules import clone_takeover as tk
from modules import clone_transfer as ct

logger = logging.getLogger(__name__)

STATUS_LABEL = {"cancelled": "Cancelled", "rolled_back": "Rolled back", "waiting": "Waiting for approval", "approved": "Approved", "completed": "Completed",
                "partial": "Partially completed", "failed": "Failed"}


def progress(planned: Optional[int], moved: int, skipped: int, failed: int) -> Optional[float]:
    """Pure. Share of planned records actually dealt with; None when there was no plan to measure against."""
    if not planned:
        return None
    return round(min(100.0, 100.0 * (moved + skipped + failed) / planned), 1)


def status_for(row: Optional[dict], approved: bool, held: bool = False) -> str:
    """Pure. A recorded run wins; otherwise waiting (not approved) or approved (approved, not run yet)."""
    if row:
        return row["status"] if row["status"] in STATUS_LABEL else "failed"
    if held:
        return "cancelled"
    return "approved" if approved else "waiting"


def server_view(guild_id: int, name: Optional[str], old: int, new: int, row: Optional[dict], approved: bool,
                records_found: Optional[int], tables_found: Optional[int], log: Optional[dict],
                held: bool = False) -> Dict[str, Any]:
    st = status_for(row, approved, held)
    moved = int(row["moved"]) if row and row.get("moved") is not None else 0
    skipped = int(row["skipped"]) if row and row.get("skipped") is not None else 0
    failed = int(row["failed"]) if row and row.get("failed") is not None else 0
    planned = row.get("planned") if row else records_found
    return {"guild_id": str(guild_id), "guild_name": name, "from_clone": old, "to_clone": new,
            "status": st, "status_label": STATUS_LABEL[st], "tables_discovered": tables_found,
            "records_identified": planned, "records_transferred": moved if row else None,
            "records_skipped": skipped if row else None, "records_failed": failed if row else None,
            "progress": progress(planned, moved, skipped, failed) if row else (0.0 if planned else None),
            "verified": bool(row and row.get("verified")), "departure_ready": bool(row and row.get("departure_ready")),
            "departed": bool(row and row.get("departed_at")),
            "finished_at": row.get("updated_at") if row else None,
            "failed_tables": (log or {}).get("failed") or {}, "skipped_tables": (log or {}).get("skipped") or {},
            "retry_available": st in ("partial", "failed", "rolled_back") and approved and not held,
            "rollback_available": bool(row and row.get("run_key") and not row.get("departed_at") and st in ("completed", "partial", "failed")),
            "held": held,
            "stage": "Done" if row else "Not started"}


async def monitor(limit: int = 200) -> Dict[str, Any]:
    import json
    from modules import clone_server_takeover as sv
    st = await tk.get_approval_state()
    sel = st["selected"]
    approved = tk.usable("server_transfer", st["approvals"], sel, st["paused"])
    pool = await sv._pool()
    out: List[Dict[str, Any]] = []
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await ct._ensure(conn)
        recorded = {(r["guild_id"], r["from_clone"], r["to_clone"]): dict(r) for r in await conn.fetch(
            "SELECT * FROM clone_takeover_servers ORDER BY updated_at DESC LIMIT $1", limit)}
        logs = {}
        for r in await conn.fetch("SELECT DISTINCT ON (guild_id, from_clone, to_clone) guild_id, from_clone, to_clone, skipped, failed, note, created_at "
                                  "FROM clone_transfer_log ORDER BY guild_id, from_clone, to_clone, id DESC"):
            logs[(r["guild_id"], r["from_clone"], r["to_clone"])] = {
                "skipped": json.loads(r["skipped"]) if isinstance(r["skipped"], str) else r["skipped"],
                "failed": json.loads(r["failed"]) if isinstance(r["failed"], str) else r["failed"]}
        names = {r["guild_id"]: r["guild_name"] for r in await conn.fetch(
            "SELECT DISTINCT ON (guild_id) guild_id, guild_name FROM discord_guilds ORDER BY guild_id, joined_at DESC")}
        holds = {(r["guild_id"], r["from_clone"]) for r in await conn.fetch("SELECT guild_id, from_clone FROM clone_takeover_holds")}
        for key, row in recorded.items():
            out.append(server_view(key[0], names.get(key[0]), key[1], key[2], row, approved, None, None, logs.get(key),
                                   held=(key[0], key[1]) in holds))
        waiting = 0
        holds = {(r["guild_id"], r["from_clone"]) for r in await conn.fetch("SELECT guild_id, from_clone FROM clone_takeover_holds")}
        if sel is not None:
            tables, _ = await ct.discover_tables(conn)
            olds = {r["clone_id"] for r in await conn.fetch("SELECT clone_id FROM discord_cloned_bots WHERE clone_id <> $1", sel)}
            for old in sorted(olds):
                for gid in await ct.servers_to_move(conn, tables, old, sel):
                    if (gid, old, sel) in recorded:
                        continue
                    plan = await ct.plan_guild(conn, tables, gid, old)
                    out.append(server_view(gid, names.get(gid), old, sel, None, approved, sum(plan.values()), len(plan), None,
                                           held=(gid, old) in holds))
                    waiting += 1
    return {"selected": sel, "approved": approved, "paused": st["paused"], "servers": out[:limit], "waiting": waiting,
            "events": await events(20)}


async def events(limit: int = 50) -> List[Dict[str, Any]]:
    """Audit-style timeline from clone_takeover_events (who approved, selection, transfers, errors)."""
    from modules import clone_server_takeover as sv
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await tk._ensure_approvals(conn)
        rows = await conn.fetch("SELECT at, kind, actor, detail FROM clone_takeover_events ORDER BY id DESC LIMIT $1", limit)
    return [{"at": r["at"], "kind": r["kind"], "actor": None if r["actor"] is None else str(r["actor"]), "detail": r["detail"]} for r in rows]

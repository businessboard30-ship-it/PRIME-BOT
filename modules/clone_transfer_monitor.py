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
    """Return a bounded, lightweight transfer list for large clone networks.

    Detailed per-table counts are calculated by the explicit per-server plan
    endpoint, not for every waiting server while the dashboard is loading.
    """
    import json
    from modules import clone_server_takeover as sv
    st = await tk.get_approval_state()
    sel = st["selected"]
    approved = tk.usable("server_transfer", st["approvals"], sel, st["paused"])
    pool = await sv._pool()
    limit = max(1, min(int(limit or 200), 200))
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await ct._ensure(conn)
        recorded_rows = await conn.fetch(
            "SELECT * FROM clone_takeover_servers ORDER BY updated_at DESC LIMIT $1", limit)
        recorded = {(r["guild_id"], r["from_clone"], r["to_clone"]): dict(r) for r in recorded_rows}

        logs = {}
        if recorded:
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_clone_transfer_log_pair_latest "
                "ON clone_transfer_log (guild_id, from_clone, to_clone, id DESC)")
            for r in await conn.fetch(
                "SELECT DISTINCT ON (l.guild_id, l.from_clone, l.to_clone) "
                "l.guild_id, l.from_clone, l.to_clone, l.skipped, l.failed "
                "FROM clone_transfer_log l JOIN clone_takeover_servers s "
                "ON s.guild_id = l.guild_id AND s.from_clone = l.from_clone AND s.to_clone = l.to_clone "
                "WHERE (s.guild_id, s.from_clone, s.to_clone) IN "
                "(SELECT guild_id, from_clone, to_clone FROM clone_takeover_servers "
                "ORDER BY updated_at DESC LIMIT $1) "
                "ORDER BY l.guild_id, l.from_clone, l.to_clone, l.id DESC", limit):
                logs[(r["guild_id"], r["from_clone"], r["to_clone"])] = {
                    "skipped": json.loads(r["skipped"]) if isinstance(r["skipped"], str) else r["skipped"],
                    "failed": json.loads(r["failed"]) if isinstance(r["failed"], str) else r["failed"]}

        waiting_keys = []
        if sel is not None and len(recorded) < limit:
            source = st.get("source")
            olds = {r["clone_id"] for r in await conn.fetch(
                "SELECT clone_id FROM discord_cloned_bots WHERE clone_id <> $1", sel)
                if tk.in_scope(r["clone_id"], source)}
            tables, _ = await ct.discover_tables(conn)
            remaining = limit - len(recorded)
            for old in sorted(olds):
                if remaining <= 0:
                    break
                excluded = [gid for gid, from_id, to_id in recorded if from_id == old and to_id == sel]
                candidates = await ct.servers_to_move(
                    conn, tables, old, sel, limit=remaining, exclude=excluded)
                for gid in candidates:
                    waiting_keys.append((gid, old, sel))
                remaining -= len(candidates)

        all_keys = list(recorded) + waiting_keys
        guild_ids = list({int(k[0]) for k in all_keys})
        names, holds = {}, set()
        if guild_ids:
            for r in await conn.fetch(
                "SELECT DISTINCT ON (guild_id) guild_id, guild_name FROM discord_guilds "
                "WHERE guild_id = ANY($1::bigint[]) ORDER BY guild_id, joined_at DESC", guild_ids):
                names[r["guild_id"]] = r["guild_name"]
            for r in await conn.fetch(
                "SELECT guild_id, from_clone FROM clone_takeover_holds "
                "WHERE guild_id = ANY($1::bigint[])", guild_ids):
                holds.add((r["guild_id"], r["from_clone"]))

        out = []
        for key, row in recorded.items():
            gid, old, new = key
            out.append(server_view(gid, names.get(gid), old, new, row, approved,
                                   None, None, logs.get(key), held=(gid, old) in holds))
        for gid, old, new in waiting_keys:
            out.append(server_view(gid, names.get(gid), old, new, None, approved,
                                   None, None, None, held=(gid, old) in holds))

    return {"selected": sel, "approved": approved, "paused": st["paused"],
            "servers": out[:limit],
            "waiting": sum(1 for x in out if x["status"] in ("waiting", "approved")),
            "has_more": len(out) >= limit, "events": await events(20)}


async def events(limit: int = 50) -> List[Dict[str, Any]]:
    """Audit-style timeline from clone_takeover_events (who approved, selection, transfers, errors)."""
    from modules import clone_server_takeover as sv
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await tk._ensure_approvals(conn)
        rows = await conn.fetch("SELECT at, kind, actor, detail FROM clone_takeover_events ORDER BY id DESC LIMIT $1", limit)
    return [{"at": r["at"], "kind": r["kind"], "actor": None if r["actor"] is None else str(r["actor"]), "detail": r["detail"]} for r in rows]

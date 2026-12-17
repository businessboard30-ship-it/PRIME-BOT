# path: modules/clone_recovery.py
"""
Recover rows that changed on the replacement after a transfer, so rollback left them there.
A row is found by the table's primary key / unique index and moved back with its CURRENT values (edits are kept).
Owner-only and manual. Never overwrites an old-clone row, never re-creates a deleted row, and skips tables with no usable key.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct
from modules import main_bot_guard as mb

logger = logging.getLogger(__name__)


async def key_columns(conn, table: str) -> List[str]:
    """Columns (other than clone_id) of the primary key, else a plain unique index, that include no generated column."""
    gen = set(await sv.generated_columns(conn, table))
    rows = await conn.fetch(
        "SELECT i.indisprimary, array_agg(a.attname::text) AS cols FROM pg_index i "
        "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
        "WHERE i.indrelid = to_regclass($1) AND i.indisunique AND i.indexprs IS NULL AND i.indpred IS NULL "
        "GROUP BY i.indexrelid, i.indisprimary ORDER BY i.indisprimary DESC", f'"{table}"')
    for r in rows:
        cols = [c for c in r["cols"] if c != "clone_id"]
        if cols and not gen.intersection(cols):
            return cols
    return []


def recovery_refusal(row: Optional[dict], old) -> str:
    if mb.is_main(old):
        return mb.MAIN_MSG
    if not row or not row.get("run_key"):
        return "No recorded transfer with a backup for this server."
    if row.get("departed_at"):
        return "The old clone has already left this server."
    if row.get("status") != "rolled_back":
        return "Roll back first. Recovery only handles rows the rollback had to leave behind."
    return ""


async def recover(guild_id: int, old: int, by_user: int, apply: bool) -> Dict[str, Any]:
    """apply=False is a preview: it does the same work inside a transaction that is always rolled back."""
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await tk._ensure_approvals(conn)
        row = await conn.fetchrow("SELECT * FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 "
                                  "ORDER BY updated_at DESC LIMIT 1", guild_id, old)
        row = dict(row) if row else None
        why = recovery_refusal(row, old)
        if why:
            return {"ok": False, "why": why}
        new, run_key = row["to_clone"], row["run_key"]
        backups = await conn.fetch("SELECT table_name, row_data FROM clone_transfer_backup WHERE run_key = $1 ORDER BY id", run_key)
        if not backups:
            return {"ok": False, "why": "The backup for this transfer has been purged."}
        tables: Dict[str, Dict[str, int]] = {}
        keys: Dict[str, List[str]] = {}
        outer = conn.transaction()
        await outer.start()
        try:
            for b in backups:
                t = b["table_name"]
                if not ct.is_movable(t):
                    continue
                c = tables.setdefault(t, {"recovered": 0, "conflict": 0, "missing": 0, "no_key": 0, "already_back": 0})
                if t not in keys:
                    keys[t] = await key_columns(conn, t)
                if not keys[t]:
                    c["no_key"] += 1
                    continue
                data = b["row_data"] if isinstance(b["row_data"], str) else json.dumps(b["row_data"])
                match = " AND ".join(f'x."{k}" IS NOT DISTINCT FROM r."{k}"' for k in keys[t])
                source = f'jsonb_populate_record(NULL::"{t}", $1::jsonb) r'
                where = f"{match} AND x.guild_id = $2 AND x.clone_id = $3"
                if await conn.fetchval(f'SELECT 1 FROM "{t}" x, {source} WHERE {where} LIMIT 1', data, guild_id, old):
                    # Restored by the rollback already, unless the replacement ALSO has a row for this key.
                    both = await conn.fetchval(f'SELECT 1 FROM "{t}" x, {source} WHERE {where} LIMIT 1', data, guild_id, new)
                    c["conflict" if both else "already_back"] += 1
                    continue
                try:
                    async with conn.transaction():
                        res = await conn.execute(f'UPDATE "{t}" x SET clone_id = $4 FROM {source} WHERE {match} '
                                                 "AND x.guild_id = $2 AND x.clone_id = $3", data, guild_id, new, old)
                    c["recovered" if int(res.split()[-1]) else "missing"] += 1
                except Exception:
                    logger.exception("[takeover] recovery of a %s row failed for guild %s", t, guild_id)
                    c["conflict"] += 1
        except BaseException:
            await outer.rollback()
            raise
        total = {k: sum(c[k] for c in tables.values()) for k in ("recovered", "conflict", "missing", "no_key")}
        if apply:
            await conn.execute("UPDATE clone_takeover_servers SET changed_left = $4, updated_at = NOW() "
                               "WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3",
                               guild_id, old, new, total["conflict"] + total["no_key"])
            await tk._log(conn, "rows_recovered", by_user, {"guild_id": guild_id, "from": old, "to": new, **total})
            await outer.commit()
        else:
            await outer.rollback()
    verb = "Recovered" if apply else "Would recover"
    return {"ok": True, "applied": apply, "tables": tables, **total,
            "message": f"{verb} {total['recovered']} row(s). Conflicts: {total['conflict']}, deleted since: {total['missing']}, "
                       f"no usable key: {total['no_key']}."}


async def recover_all(by_user: int) -> Dict[str, Any]:
    """Recover every eligible rolled-back server with a retained backup.

    Each server is recovered in its own transaction by recover(), so one bad server
    cannot prevent the remaining eligible servers from being processed.
    """
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        rows = await conn.fetch(
            "SELECT DISTINCT ON (guild_id, from_clone) guild_id, from_clone "
            "FROM clone_takeover_servers s "
            "WHERE s.status = 'rolled_back' AND s.departed_at IS NULL AND s.run_key IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM clone_transfer_backup b WHERE b.run_key = s.run_key) "
            "ORDER BY guild_id, from_clone, updated_at DESC"
        )
    results = []
    totals = {"recovered": 0, "conflict": 0, "missing": 0, "no_key": 0, "failed": 0}
    for item in rows:
        gid, old = int(item["guild_id"]), int(item["from_clone"])
        try:
            result = await recover(gid, old, by_user, True)
            if not result.get("ok"):
                totals["failed"] += 1
                results.append({"guild_id": str(gid), "old_clone": old, "ok": False, "message": result.get("why", "Recovery refused.")})
                continue
            for key in ("recovered", "conflict", "missing", "no_key"):
                totals[key] += int(result.get(key, 0))
            results.append({"guild_id": str(gid), "old_clone": old, "ok": True, "message": result["message"]})
        except Exception as exc:
            logger.exception("[takeover] bulk recovery failed for guild %s", gid)
            totals["failed"] += 1
            results.append({"guild_id": str(gid), "old_clone": old, "ok": False, "message": str(exc)[:240]})
    return {"ok": True, "servers_checked": len(rows), "servers_recovered": sum(1 for r in results if r["ok"]),
            "servers_failed": totals["failed"], **totals, "results": results,
            "message": f"Recovery finished: {sum(1 for r in results if r['ok'])} server(s) processed, "
                       f"{totals['recovered']} row(s) recovered, {totals['failed']} server(s) failed or were refused."}

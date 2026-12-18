# path: modules/clone_transfer_monitor.py
"""
Clone takeover phase 6: read-only transfer monitor. Changes nothing.

Every figure comes from rows actually recorded (clone_takeover_servers, clone_transfer_log, the live tables). Progress is
(moved + skipped + failed) / planned, so it is None (shown as unavailable) when nothing was planned. Transfers run as one
transaction per server, so a server is either waiting, finished (completed / partially completed / failed) or never started;
there is no invented "in progress" percentage. Statuses we cannot observe (paused / cancelled per server) are never shown.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from modules import clone_takeover as tk
from modules import clone_transfer as ct

logger = logging.getLogger(__name__)

STATUS_LABEL = {"cancelled": "Cancelled", "rolled_back": "Rolled back", "waiting": "Paused", "approved": "Queued (automatic)", "completed": "Completed",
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
    replaced = int(row.get("replaced") or 0) if row else 0
    merged = int(row.get("merged") or 0) if row else 0
    return {"guild_id": str(guild_id), "guild_name": name, "from_clone": old, "to_clone": new,
            "status": st, "status_label": STATUS_LABEL[st], "tables_discovered": tables_found,
            "records_identified": planned, "records_transferred": moved if row else None,
            "records_skipped": skipped if row else None, "records_failed": failed if row else None,
            "records_replaced": replaced if row else None, "records_merged": merged if row else None,
            "conflicts_resolved": replaced + merged if row else None, "automatic": bool(row and row.get("automatic")),
            "progress": progress(planned, moved, skipped, failed) if row else (0.0 if planned else None),
            "verified": bool(row and row.get("verified")), "departure_ready": bool(row and row.get("departure_ready")),
            "departed": bool(row and row.get("departed_at")),
            "finished_at": row.get("updated_at") if row else None,
            "failed_tables": (log or {}).get("failed") or {}, "skipped_tables": (log or {}).get("skipped") or {},
            "retry_available": st in ("partial", "failed", "rolled_back") and approved and not held,
            "rollback_available": bool(row and row.get("run_key") and not row.get("departed_at") and st in ("completed", "partial", "failed") and not (st == "failed" and moved == 0)),
            "held": held, "report": _json(row.get("report")) if row else None,
            "stage": "Done" if row else "Not started"}


# ───────────────────────── fleet view: every server, paginated ─────────────────────────
# Installation (presence) and data migration are two separate facts. A replacement joining a server never makes it "transferred";
# only a recorded takeover run that passed verification does.

PRESENCE_LABEL = {"new_detected": "New bot detected", "both": "Both bots present", "old_only": "Old bot only",
                  "departed": "Old bot departed", "none": "Neither bot present"}
MIGRATION_LABEL = {"in_progress": "Transfer in progress", "failed": "Failed / needs attention", "partial": "Partially transferred",
                   "ready": "Queued: starts automatically", "waiting": "Paused (resumes when operations resume)", "no_replacement": "Waiting for new bot to join",
                   "verified": "Transferred and verified", "no_data": "No movable data"}
# a server with several old clones shows its most urgent pair
MIGRATION_ORDER = ["in_progress", "failed", "partial", "ready", "waiting", "no_replacement", "verified", "no_data"]

PER_PAGE_DEFAULT, PER_PAGE_MAX = 25, 100
DATA_TTL, COUNT_TTL, COUNT_CACHE_MAX = 120.0, 60.0, 5000
HISTORY_PER_SERVER = 10
CONFLICT_SAMPLE = 10          # conflict examples shown per migration; the full record is in clone_migration_conflicts

_data_cache: Dict[Any, Any] = {}      # tuple(old clone ids) -> (expires, {(guild_id, clone_id)})
_count_cache: Dict[Any, Any] = {}     # (guild_id, clone_id) -> (expires, {table: rows})


def clear_cache() -> None:
    _data_cache.clear()
    _count_cache.clear()


def presence_for(new_here: bool, old_here: bool, old_left: bool) -> str:
    """Pure. Who is installed. Says nothing about data."""
    if new_here:
        return "both" if old_here else ("departed" if old_left else "new_detected")
    return "old_only" if old_here else ("departed" if old_left else "none")


def migration_for(row: Optional[dict], *, running: bool, held: bool, has_data: bool, new_here: bool, approved: bool,
                  legacy: Optional[str]) -> "tuple[str, str]":
    """Pure. (status, note) for one old clone -> replacement pair. 'verified' needs a recorded, verified run."""
    if running:
        return "in_progress", ""
    if row:
        st = row.get("status")
        if st == "completed" and row.get("verified"):
            return "verified", ""
        if st == "partial":
            return "partial", ""
        if st == "rolled_back":
            return "failed", "The transfer was rolled back."
        return "failed", "" if st == "failed" else "A run is recorded but it was not verified."
    if held:
        return "failed", "On hold: the transfer was cancelled for this server."
    if legacy == "partial" or (legacy == "moved" and has_data):
        return "partial", "Some data was moved outside the dashboard and was not verified."
    if legacy == "moved":
        return "failed", "Data was moved outside the dashboard (automatic or /admin). It was never verified."
    if not has_data:
        return "no_data", ""
    if not new_here:
        return "no_replacement", ""
    return ("ready" if approved else "waiting"), ""


def overall_migration(statuses: List[str]) -> str:
    for k in MIGRATION_ORDER:
        if k in statuses:
            return k
    return "no_data"


def summarize_servers(servers: List[dict]) -> Dict[str, int]:
    def n(f):
        return sum(1 for s in servers if f(s))
    return {"detected": len(servers), "both": n(lambda s: s["presence"] == "both"),
            "awaiting": n(lambda s: s["migration"] in ("ready", "waiting")),
            "verified": n(lambda s: s["migration"] == "verified"),
            "attention": n(lambda s: s["migration"] in ("failed", "partial")),
            "departed": n(lambda s: s["presence"] == "departed")}


def matches(s: dict, search: str, clone: Optional[int], status: str) -> bool:
    if search and search not in s["guild_id"] and search not in (s["guild_name"] or "").casefold():
        return False
    if clone is not None and clone not in s["clone_ids"]:
        return False
    if not status:
        return True
    if status == "awaiting":
        return s["migration"] in ("ready", "waiting")
    if status == "attention":
        return s["migration"] in ("failed", "partial")
    return status in (s["presence"], s["migration"]) or any(p["migration"] == status for p in s["pairs"])


def paginate(items: List[Any], page: int, per_page: int) -> "tuple[List[Any], int, int]":
    """Pure. (slice, clamped page, pages)."""
    pages = max(1, -(-len(items) // per_page))
    page = min(max(1, page), pages)
    return items[(page - 1) * per_page:page * per_page], page, pages


async def _data_pairs(conn, tables: List[str], olds: List[int], fresh: bool) -> set:
    """(guild, clone) pairs that own at least one movable row. One existence query, shared by all refreshes for DATA_TTL."""
    if not tables or not olds:
        return set()
    key, now = tuple(olds), time.monotonic()
    hit = _data_cache.get(key)
    if hit and hit[0] > now and not fresh:
        return hit[1]
    q = " UNION ".join(f'SELECT DISTINCT guild_id, clone_id FROM "{t}" WHERE clone_id = ANY($1::int[]) AND guild_id IS NOT NULL'
                       for t in tables)
    pairs = {(r["guild_id"], r["clone_id"]) for r in await conn.fetch(q, olds)}
    _data_cache.clear()
    _data_cache[key] = (now + DATA_TTL, pairs)
    return pairs


async def _counts(conn, tables: List[str], pairs: List["tuple[int, int]"], fresh: bool) -> Dict[Any, Dict[str, int]]:
    """Rows per table, only for the pairs on the visible page, in one query, cached for COUNT_TTL."""
    now, out, miss = time.monotonic(), {}, []
    for p in pairs:
        hit = _count_cache.get(p)
        if hit and hit[0] > now and not fresh:
            out[p] = hit[1]
        else:
            miss.append(p)
    if miss and tables:
        got: Dict[Any, Dict[str, int]] = {p: {} for p in miss}
        q = " UNION ALL ".join(
            f"SELECT '{t}' AS t, guild_id, clone_id, COUNT(*) AS n FROM \"{t}\" "
            "WHERE guild_id = ANY($1::bigint[]) AND clone_id = ANY($2::int[]) GROUP BY guild_id, clone_id" for t in tables)
        for r in await conn.fetch(q, list({p[0] for p in miss}), list({p[1] for p in miss})):
            p = (r["guild_id"], r["clone_id"])
            if p in got:
                got[p][r["t"]] = int(r["n"])
        if len(_count_cache) > COUNT_CACHE_MAX:
            _count_cache.clear()
        for p, v in got.items():
            _count_cache[p] = (now + COUNT_TTL, v)
            out[p] = v
    return out


def _json(v):
    return json.loads(v) if isinstance(v, str) else v


def _total(v) -> int:
    return sum(int(x) for x in (_json(v) or {}).values())


async def monitor(page: int = 1, per_page: int = PER_PAGE_DEFAULT, search: str = "", clone: Optional[int] = None,
                  status: str = "", fresh: bool = False) -> Dict[str, Any]:
    """Every server the replacement or an in-scope old clone is in, plus every recorded transfer, one entry per server.

    Fleet-wide work is presence rows and a cached existence check. Row counts, backup counts and history are read only
    for the servers on the requested page.
    """
    from modules import clone_server_takeover as sv
    from modules import clone_progress as cp
    st = await tk.get_approval_state()
    sel = st["selected"]
    approved = sel is not None and not st["paused"]            # migration is automatic: only a pause holds it back
    per_page = min(max(1, int(per_page)), PER_PAGE_MAX)
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await ct._ensure(conn)
        await cp._ensure(conn)
        bots = {r["clone_id"]: dict(r) for r in await conn.fetch(
            "SELECT clone_id, bot_username, status, last_heartbeat FROM discord_cloned_bots")}
        olds = sorted(c for c in bots if sel is not None and c != sel and tk.in_scope(c, st.get("source")))
        recorded = {(r["guild_id"], r["from_clone"], r["to_clone"]): dict(r)
                    for r in await conn.fetch("SELECT * FROM clone_takeover_servers")}
        watched = olds + ([sel] if sel is not None else [])
        gids = {r["guild_id"] for r in await conn.fetch(
            "SELECT DISTINCT guild_id FROM discord_guilds WHERE clone_id = ANY($1::int[]) AND left_at IS NULL", watched)}
        gids |= {k[0] for k in recorded}
        ids = list(gids)
        installs: Dict[int, Dict[int, dict]] = {}
        holds, running, legacy = set(), set(), {}
        if ids:
            for r in await conn.fetch(
                    "SELECT guild_id, clone_id, guild_name, member_count, joined_at, left_at FROM discord_guilds "
                    "WHERE clone_id IS NOT NULL AND guild_id = ANY($1::bigint[])", ids):
                installs.setdefault(r["guild_id"], {})[r["clone_id"]] = dict(r)
            holds = {(r["guild_id"], r["from_clone"]) for r in await conn.fetch(
                "SELECT guild_id, from_clone FROM clone_takeover_holds WHERE guild_id = ANY($1::bigint[])", ids)}
            running = {(r["guild_id"], r["from_clone"]) for r in await conn.fetch(
                "SELECT guild_id, from_clone FROM clone_transfer_progress WHERE done < total "
                "AND updated_at > NOW() - make_interval(secs => $1)", float(cp.STALE_SECONDS))}
            if sel is not None:
                legacy = {(r["guild_id"], r["from_clone"]): r["status"] for r in await conn.fetch(
                    "SELECT DISTINCT ON (guild_id, from_clone) guild_id, from_clone, status FROM clone_transfer_log "
                    "WHERE to_clone = $1 AND status IN ('moved', 'partial') AND guild_id = ANY($2::bigint[]) "
                    "ORDER BY guild_id, from_clone, id DESC", sel, ids)}
        movable, _ = await ct.discover_tables(conn)
        data = await _data_pairs(conn, movable, olds, fresh)

        servers = []
        for gid in ids:
            inst = installs.get(gid, {})
            here = {c for c, r in inst.items() if r["left_at"] is None}
            keys = {(o, t) for g, o, t in recorded if g == gid}
            if sel is not None:
                keys |= {(o, sel) for o in olds if o in inst or (gid, o) in data or (gid, o) in legacy}
            pairs = []
            for old, new in sorted(keys):
                row = recorded.get((gid, old, new))
                held = (gid, old) in holds
                mig, note = migration_for(row, running=(gid, old) in running, held=held, has_data=(gid, old) in data,
                                          new_here=new in here, approved=approved,
                                          legacy=legacy.get((gid, old)) if new == sel else None)
                rep = _json(row.get("report")) if row else None
                if mig == "verified" and isinstance(rep, dict) and rep.get("reset"):
                    note = "Transferred. Reset to fresh defaults on the new bot (could not be moved): " + ", ".join(rep["reset"])
                v = server_view(gid, None, old, new, row, approved, None, None, None, held=held)
                v.update(migration=mig, migration_label=MIGRATION_LABEL[mig], note=note, recorded=bool(row),
                         has_data=(gid, old) in data, old_present=old in here,
                         old_left=bool(row and row.get("departed_at")) or bool(inst.get(old) and inst[old]["left_at"]),
                         _run_key=row.get("run_key") if row else None)
                pairs.append(v)
            new_here = sel in here
            old_here = sorted(c for c in here if c != sel)
            old_left = any(p["old_left"] and not p["old_present"] for p in pairs)
            pres = presence_for(new_here, bool(old_here), old_left)
            named = inst.get(sel) or next(iter(inst.values()), {})
            joined = inst.get(sel, {}).get("joined_at") if new_here else None
            times = [p["finished_at"] for p in pairs if p["finished_at"]]
            mig = overall_migration([p["migration"] for p in pairs])
            servers.append({
                "guild_id": str(gid), "guild_name": named.get("guild_name"), "member_count": named.get("member_count"),
                "presence": pres, "presence_label": PRESENCE_LABEL[pres], "migration": mig, "migration_label": MIGRATION_LABEL[mig],
                "replacement_present": new_here, "joined_at": joined, "last_transfer_at": max(times) if times else None,
                "has_data": any(p["has_data"] for p in pairs),
                "old_present": [{"clone_id": c, "name": (bots.get(c) or {}).get("bot_username")} for c in old_here],
                "clone_ids": set(here) | {p["from_clone"] for p in pairs} | {p["to_clone"] for p in pairs},
                "pairs": pairs})

        summary = summarize_servers(servers)
        search = (search or "").strip().casefold()
        found = [s for s in servers if matches(s, search, clone, status)]
        rank = {k: i for i, k in enumerate(MIGRATION_ORDER)}
        found.sort(key=lambda s: (rank[s["migration"]], (s["guild_name"] or "").casefold(), s["guild_id"]))
        shown, page, pages = paginate(found, int(page), per_page)

        page_ids = [int(s["guild_id"]) for s in shown]
        counts = await _counts(conn, movable, [(int(s["guild_id"]), p["from_clone"]) for s in shown for p in s["pairs"]], fresh)
        backed: Dict[str, int] = {}
        runs = [p["_run_key"] for s in shown for p in s["pairs"] if p["_run_key"]]
        if runs and await conn.fetchval("SELECT to_regclass('clone_transfer_backup') IS NOT NULL"):
            backed = {r["run_key"]: int(r["n"]) for r in await conn.fetch(
                "SELECT run_key, COUNT(*) AS n FROM clone_transfer_backup WHERE run_key = ANY($1::text[]) GROUP BY run_key", runs)}
        conflicts: Dict[str, List[dict]] = {}
        if runs and await conn.fetchval("SELECT to_regclass('clone_migration_conflicts') IS NOT NULL"):
            for r in await conn.fetch(
                    "SELECT * FROM (SELECT run_key, table_name, resolution, old_row, new_row, ROW_NUMBER() OVER (PARTITION BY run_key ORDER BY id) AS rn "
                    "FROM clone_migration_conflicts WHERE run_key = ANY($1::text[])) x WHERE rn <= $2 ORDER BY run_key, rn", runs, CONFLICT_SAMPLE):
                conflicts.setdefault(r["run_key"], []).append({
                    "table": r["table_name"], "resolution": r["resolution"],
                    "old": _json(r["old_row"]), "replacement": _json(r["new_row"])})
        history: Dict[int, List[dict]] = {}
        if page_ids:
            for r in await conn.fetch(
                    "SELECT * FROM (SELECT guild_id, from_clone, to_clone, status, moved, skipped, failed, note, created_at, detail, "
                    "ROW_NUMBER() OVER (PARTITION BY guild_id ORDER BY id DESC) AS rn FROM clone_transfer_log "
                    "WHERE guild_id = ANY($1::bigint[])) x WHERE rn <= $2 ORDER BY guild_id, rn", page_ids, HISTORY_PER_SERVER):
                history.setdefault(r["guild_id"], []).append({
                    "at": r["created_at"], "from_clone": r["from_clone"], "to_clone": r["to_clone"], "status": r["status"],
                    "moved": _total(r["moved"]), "skipped": _total(r["skipped"]), "failed_tables": _json(r["failed"]) or {},
                    "skipped_tables": _json(r["skipped"]) or {}, "note": r["note"] or "",
                    "replaced": _total((_json(r["detail"]) or {}).get("replaced")), "merged": _total((_json(r["detail"]) or {}).get("merged"))})
        for s in shown:
            gid = int(s["guild_id"])
            s["history"] = history.get(gid, [])
            for p in s["pairs"]:
                c = counts.get((gid, p["from_clone"]))
                p["records_available"] = None if c is None else sum(c.values())
                p["tables_discovered"] = None if c is None else len(c)
                p["records_backed_up"] = backed.get(p["_run_key"]) if p["_run_key"] else None
                p["conflicts"] = conflicts.get(p["_run_key"], []) if p["_run_key"] else []
                if not p["recorded"]:
                    p["records_identified"] = p["records_available"]
                last = next((e for e in s["history"] if (e["from_clone"], e["to_clone"]) == (p["from_clone"], p["to_clone"])), None)
                p["failed_tables"] = last["failed_tables"] if last else {}
                p["skipped_tables"] = last["skipped_tables"] if last else {}
        for s in servers:
            s.pop("clone_ids")
            for p in s["pairs"]:
                p.pop("_run_key")

    def bot(cid):
        r = bots.get(cid)
        state = ct.classify_source(r, r.get("last_heartbeat") if r else None)
        return {"clone_id": cid, "name": (r or {}).get("bot_username"), "online": state == ct.LIVE, "state": state,
                "last_activity": (r or {}).get("last_heartbeat")}

    return {"selected": sel, "approved": approved, "paused": st["paused"],
            "replacement": bot(sel) if sel is not None else None,
            "clones": [{"clone_id": c, "name": r.get("bot_username")} for c, r in sorted(bots.items())],
            "summary": summary, "servers": shown, "total": len(found), "page": page, "pages": pages, "per_page": per_page,
            "statuses": {**PRESENCE_LABEL, **MIGRATION_LABEL}, "events": await events(20)}


async def events(limit: int = 50) -> List[Dict[str, Any]]:
    """Audit-style timeline from clone_takeover_events (who approved, selection, transfers, errors)."""
    from modules import clone_server_takeover as sv
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await tk._ensure_approvals(conn)
        rows = await conn.fetch("SELECT at, kind, actor, detail FROM clone_takeover_events ORDER BY id DESC LIMIT $1", limit)
    return [{"at": r["at"], "kind": r["kind"], "actor": None if r["actor"] is None else str(r["actor"]), "detail": r["detail"]} for r in rows]

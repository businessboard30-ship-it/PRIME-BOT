# path: modules/clone_server_takeover.py
"""
Clone takeover phase 5: controlled, one-server-at-a-time takeover. Reuses modules/clone_transfer.py for the
actual row moving and modules/clone_takeover.py for the dashboard approvals.

Hard rules (pure functions, unit tested):
  * nothing runs unless a replacement is proposed and operations are not paused (no per-switch approval: migration is automatic);
  * the OLD clone wins every data conflict (clone_transfer._move_table); both sides are backed up first;
  * the main bot (clone_id None) is never a source, and the replacement is never its own source;
  * a LIVE source is refused (clone_transfer.check_pair), the replacement must be installed in the server, online
    and its database reachable, otherwise nothing is moved;
  * every transfer is verified afterwards; only a verified, fully moved server can ever be eligible to depart;
  * a failed, partial or unverified transfer never makes a clone eligible to leave;
  * this module never makes a bot leave. It only answers "may it?" and records a ready-to-depart request that the
    owner (or the separately enabled auto-departure switch) acts on in a later phase.
Checks we cannot read (bot permissions, setup completeness) are reported as "unavailable", never guessed.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import zlib
from typing import Any, Dict, List, Optional

from modules import clone_takeover as tk
from modules import clone_transfer as ct

logger = logging.getLogger(__name__)

OK, FAIL, UNAVAILABLE = "ok", "fail", "unavailable"


def _check(name: str, status: str, detail: str = "") -> Dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def preflight_checks(*, replacement_row: Optional[dict], replacement_state: str, installed: bool,
                     db_ok: bool, permissions_ok: Optional[bool] = None,
                     setup_ok: Optional[bool] = None) -> List[Dict[str, str]]:
    """Pure. permissions_ok / setup_ok None = we have no way to read it = unavailable (not a pass, not a fail)."""
    out = [
        _check("Replacement is an active clone", OK if replacement_row and replacement_row.get("status") == "active" else FAIL),
        _check("Replacement is installed in this server", OK if installed else FAIL),
        _check("Replacement is online", OK if replacement_state == ct.LIVE else FAIL,
               "" if replacement_state == ct.LIVE else f"state: {replacement_state}"),
        _check("Database is reachable", OK if db_ok else FAIL),
    ]
    for label, v in (("Replacement has the needed permissions", permissions_ok), ("Replacement setup is complete", setup_ok)):
        out.append(_check(label, UNAVAILABLE if v is None else OK if v else FAIL))
    return out


def preflight_passed(checks: List[Dict[str, str]]) -> bool:
    """No FAIL. Unavailable checks do not block but are shown to the owner on the confirmation screen."""
    return not any(c["status"] == FAIL for c in checks)


def source_refusal(old: Optional[int], replacement: Optional[int], source_state: str, replacement_row: Optional[dict]) -> str:
    """Pure. Why this old clone may not be a source ('' = allowed)."""
    from modules import main_bot_guard as mb
    if mb.is_main(old):
        return mb.MAIN_MSG
    if replacement is None:
        return "Propose a replacement clone first."
    if mb.is_main(replacement):
        return mb.MAIN_MSG
    ok, why = ct.check_pair(old, replacement, source_state, replacement_row)
    return "" if ok else why


def verify_transfer(before: Dict[str, int], result: Dict[str, dict], remaining: Dict[str, int],
                    destination: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """Pure. before = rows planned per table, result = transfer_guild output, remaining = rows still under the old clone,
    destination = rows now under the replacement per table (when given, it must hold at least what moved).
    Verified only if nothing failed, nothing was skipped (an unresolvable conflict the owner must look at), nothing remains
    and the destination really holds the moved rows."""
    moved = sum(result.get("moved", {}).values())
    skipped = sum(result.get("skipped", {}).values())
    failed = len(result.get("failed", {}))
    left = sum(remaining.values())
    planned = sum(before.values())
    short = 0
    if destination is not None:
        short = sum(1 for t, n in result.get("moved", {}).items() if destination.get(t, 0) < n)
    verified = failed == 0 and skipped == 0 and left == 0 and moved == planned and short == 0
    status = "completed" if verified else ("failed" if moved == 0 and (failed or left) else "partial")
    return {"verified": verified, "status": status, "planned": planned, "moved": moved, "skipped": skipped,
            "failed": failed, "remaining": left, "replaced": sum(result.get("replaced", {}).values()),
            "merged": sum(result.get("merged", {}).values()), "destination_short": short}


def departure_gate(*, verification: Optional[dict], replacement_state: str, approvals: Dict[str, dict],
                   selected: Optional[int], paused: bool, old: Optional[int], auto: bool) -> Dict[str, Any]:
    """Pure. May this old clone leave this server? `auto` asks about the automatic path (needs the auto_departure switch);
    otherwise the owner is asking by hand, which still needs replacement mode and a verified transfer."""
    from modules import main_bot_guard as mb
    if mb.is_main(old):
        return {"allowed": False, "why": mb.MAIN_MSG}
    if not verification or not verification.get("verified"):
        return {"allowed": False, "why": "Transfer is missing, failed, partial or not verified."}
    if replacement_state != ct.LIVE:
        return {"allowed": False, "why": "Replacement is offline."}
    if not tk.usable("replacement_mode", approvals, selected, paused):
        return {"allowed": False, "why": "Replacement mode is not approved (or operations are paused)."}
    if auto and not tk.usable("auto_departure", approvals, selected, paused):
        return {"allowed": False, "why": "Automatic departure is not approved."}
    return {"allowed": True, "why": ""}


# ───────────────────────── phase 7: backup and checklist ─────────────────────────

NOT_TRANSFERABLE = ("Discord messages, buttons, menus and panels belong to the old bot and cannot be moved or edited by the "
                    "replacement. Anything that was posted by the old clone must be posted again from the replacement.")


def backup_complete(planned: Dict[str, int], backed_up: Dict[str, int]) -> bool:
    """Pure. The transfer may start only if every planned table has at least as many backed-up rows as planned."""
    return all(backed_up.get(t, 0) >= n for t, n in planned.items())


def post_migration_checklist(moved_tables) -> List[str]:
    """Pure. Fixed note about old-bot messages plus the per-feature steps for the tables that actually moved."""
    return [NOT_TRANSFERABLE] + ct.panel_checklist(moved_tables)


async def backup_guild(conn, tables: Dict[str, int], guild_id: int, old: int, new: int, run_key: str) -> Dict[str, int]:
    """Copy the rows about to move into clone_transfer_backup (committed on its own, so it survives a failed transfer)."""
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_transfer_backup (id BIGSERIAL PRIMARY KEY, run_key TEXT NOT NULL, guild_id BIGINT NOT NULL, "
        "table_name TEXT NOT NULL, from_clone INTEGER NOT NULL, to_clone INTEGER NOT NULL, row_data JSONB NOT NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_clone_transfer_backup_run ON clone_transfer_backup (run_key)")
    done: Dict[str, int] = {}
    for t in tables:
        if not ct.is_movable(t):
            continue
        res = await conn.execute(
            f'INSERT INTO clone_transfer_backup (run_key, guild_id, table_name, from_clone, to_clone, row_data) '
            f'SELECT $1, $2::bigint, $3, $4::integer, $5, to_jsonb(x) FROM "{t}" x WHERE guild_id = $2::bigint AND clone_id = $4::integer',
            run_key, guild_id, t, old, new)
        done[t] = int((res or "INSERT 0 0").split()[-1])
    return done


async def backup_destination(conn, tables: Dict[str, int], guild_id: int, new: int, run_key: str) -> Dict[str, int]:
    """Snapshot of the replacement's own rows in every table the old clone is about to merge into (kept apart from the source backup,
    which rollback reads). Restoring a replaced row uses clone_transfer_replaced; this is the full before-picture."""
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_transfer_backup_dest (id BIGSERIAL PRIMARY KEY, run_key TEXT NOT NULL, guild_id BIGINT NOT NULL, "
        "table_name TEXT NOT NULL, clone_id INTEGER NOT NULL, row_data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_clone_transfer_backup_dest_run ON clone_transfer_backup_dest (run_key)")
    done: Dict[str, int] = {}
    for t in tables:
        if not ct.is_movable(t):
            continue
        res = await conn.execute(
            f'INSERT INTO clone_transfer_backup_dest (run_key, guild_id, table_name, clone_id, row_data) '
            f'SELECT $1, $2::bigint, $3, $4::integer, to_jsonb(x) FROM "{t}" x WHERE guild_id = $2::bigint AND clone_id = $4::integer',
            run_key, guild_id, t, new)
        done[t] = int((res or "INSERT 0 0").split()[-1])
    return done


async def generated_columns(conn, table: str) -> List[str]:
    """Computed columns (e.g. clone_key from clone_id) change with the move, so row matching must ignore them."""
    return [r["column_name"] for r in await conn.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = $1 "
        "AND is_generated = 'ALWAYS'", table)]


BACKUP_ATTEMPTS = 3


class BackupMismatch(Exception):
    def __init__(self, mismatches: List[dict]):
        super().__init__("; ".join(f"{m['table']} ({m['side']}): {m['missing']} row(s) missing from the backup, "
                                   f"{m['stale']} stale" for m in mismatches))
        self.mismatches = mismatches


SOFT_TABLES = tuple(t.strip() for t in __import__("os").environ.get(
    "CLONE_SOFT_TABLES", "discord_automod_config,discord_clan_cards,discord_clan_chiefs").split(",") if t.strip())


async def reset_failed_soft_tables(conn, result: Dict[str, Any], guild_id: int, old: int) -> List[str]:
    """A soft table that could not be moved (still failing after its lock retries) is RESET instead of failing the server: the old
    clone's rows for it are removed (they are already in clone_transfer_backup) and the replacement keeps / creates its own fresh ones.
    Every other table must still move. Returns the tables that were reset; they are taken out of result['failed']."""
    done: List[str] = []
    for t in SOFT_TABLES:
        if t not in (result.get("failed") or {}):
            continue
        try:
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.clone_transfer', 'on', true)")
                await conn.execute(f'DELETE FROM "{t}" WHERE guild_id = $1 AND clone_id = $2', guild_id, old)
        except Exception:
            logger.warning("[takeover] could not reset %s for guild %s", t, guild_id, exc_info=True)
            continue
        result["failed"].pop(t, None)
        result["problems"] = [x for x in result.get("problems", []) if x.get("table") != t]
        done.append(t)
    return done


class _Abort(Exception):
    """Raised inside the move transaction so that a run that is not fully verified changes nothing."""


async def backup_mismatches(conn, tables, guild_id: int, old: int, new: int, run_key: str) -> List[dict]:
    """Record-by-record comparison of the live rows with both backups. Call with the tables locked."""
    out = []
    for t in tables:
        for side, store, clone in (("old clone", "clone_transfer_backup", old), ("replacement", "clone_transfer_backup_dest", new)):
            live = f'SELECT to_jsonb(x) AS r FROM "{t}" x WHERE guild_id = $1 AND clone_id = $2'
            saved = f"SELECT row_data AS r FROM {store} WHERE run_key = $3 AND table_name = $4"
            r = await conn.fetchrow(
                f"SELECT (SELECT COUNT(*) FROM (({live}) EXCEPT ALL ({saved})) a) AS missing, "
                f"(SELECT COUNT(*) FROM (({saved}) EXCEPT ALL ({live})) b) AS stale", guild_id, clone, run_key, t)
            if r["missing"] or r["stale"]:
                out.append({"table": t, "side": side, "missing": r["missing"], "stale": r["stale"]})
    return out


# ───────────────────────── database side ─────────────────────────

async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_takeover_servers (guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, "
        "to_clone INTEGER NOT NULL, status TEXT NOT NULL, planned INTEGER, moved INTEGER, skipped INTEGER, failed INTEGER, "
        "verified BOOLEAN NOT NULL DEFAULT FALSE, departure_ready BOOLEAN NOT NULL DEFAULT FALSE, by_user BIGINT, "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, from_clone, to_clone))")
    await conn.execute("ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS departed_at TIMESTAMPTZ")
    await conn.execute("ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS run_key TEXT")
    await conn.execute("ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS report JSONB")
    await conn.execute("ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS changed_left INTEGER NOT NULL DEFAULT 0")
    for col in ("replaced", "merged", "conflicts"):
        await conn.execute(f"ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS {col} INTEGER NOT NULL DEFAULT 0")
    await conn.execute("ALTER TABLE clone_takeover_servers ADD COLUMN IF NOT EXISTS automatic BOOLEAN NOT NULL DEFAULT FALSE")
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_takeover_holds (guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, "
                       "held_by BIGINT, held_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, from_clone))")


async def _replacement_context(conn, guild_id: int, replacement: int) -> Dict[str, Any]:
    from database import db
    row = await db.get_discord_clone(replacement)
    state = ct.classify_source(row, await db.get_discord_clone_heartbeat(replacement)) if row else ct.REMOVED
    installed = bool(await conn.fetchval(
        "SELECT 1 FROM discord_guilds WHERE guild_id = $1 AND clone_id = $2 AND left_at IS NULL", guild_id, replacement))
    try:
        db_ok = (await conn.fetchval("SELECT 1")) == 1
    except Exception:
        db_ok = False
    return {"row": row, "state": state, "installed": installed, "db_ok": db_ok}


async def plan(guild_id: int, old: int) -> Dict[str, Any]:
    """Read-only: preflight checks + the data-transfer plan (rows per table) for one server. Moves nothing."""
    st = await tk.get_approval_state()
    sel = st["selected"]
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        if sel is None:
            return {"allowed": False, "why": "Propose a replacement clone first.", "checks": [], "tables": {}, "records": 0}
        ctx = await _replacement_context(conn, guild_id, sel)
        checks = preflight_checks(replacement_row=ctx["row"], replacement_state=ctx["state"],
                                  installed=ctx["installed"], db_ok=ctx["db_ok"])
        # A live source is safe to migrate only through clone_quiet.migrate_pair(), which
        # pauses writes/events for this guild, waits for in-flight work, then re-checks
        # the plan. Keep the read-only plan actionable and tell the caller that pausing
        # is required; never let execute_server() bypass the quieting workflow.
        from modules import clone_quiet as cq
        state = await ct.source_state(old) if old is not None else ""
        already_quiet = bool(old is not None and await cq.is_quiet(conn, guild_id, old))
        source_pause_required = state == ct.LIVE and not already_quiet
        if already_quiet and state == ct.LIVE:
            state = ct.INACTIVE
        why = source_refusal(old, sel, state, ctx["row"]) if old is not None and not source_pause_required else (
            source_refusal(None, sel, "", None) if old is None else "")
        tables, skipped = await ct.discover_tables(conn)
        rows = await ct.plan_guild(conn, tables, guild_id, old) if old is not None else {}
        held = bool(old is not None and await conn.fetchval(
            "SELECT 1 FROM clone_takeover_holds WHERE guild_id = $1 AND from_clone = $2", guild_id, old))
        if not tk.in_scope(old, st.get("source")):
            why = "This clone is not the one chosen to move."
        if held:
            why = "This server's transfer is cancelled (on hold). Resume it first."
        done = await conn.fetchval(
            "SELECT 1 FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3 AND verified "
            "AND status = 'completed'", guild_id, old, sel)
        if done:
            why = "This server was already transferred and verified."
    approved = sel is not None and not st["paused"]       # automatic: only a pause stops it
    return {"replacement": sel, "old": old, "guild_id": guild_id, "checks": checks, "tables": rows,
            "records": sum(rows.values()), "never_moved": skipped, "source_refusal": why,
            "approved": approved, "held": held, "source_pause_required": source_pause_required,
            "allowed": approved and not why and preflight_passed(checks) and bool(rows),
            "why": why or ("" if approved else "Clone operations are paused on the dashboard.")}


FRESH_JOIN_SECONDS = 60 * 60     # a replacement that joined this recently only holds its own join defaults


async def _just_joined(conn, guild_id: int, clone_id: int) -> bool:
    """joined_at is kept across rejoins, so a returning bot counts as NOT fresh and its data is left alone."""
    return bool(await conn.fetchval(
        "SELECT 1 FROM discord_guilds WHERE guild_id = $1 AND clone_id = $2 AND left_at IS NULL "
        "AND joined_at > NOW() - make_interval(secs => $3)", guild_id, clone_id, float(FRESH_JOIN_SECONDS)))


async def execute_server(guild_id: int, old: int, by_user: int, replace_fresh: bool = False, automatic: bool = False) -> Dict[str, Any]:
    """Move ONE server's data old -> replacement (old wins conflicts). Refuses unless every gate passes. Never makes a clone leave.
    replace_fresh is accepted for older callers and ignored: a freshly joined replacement is merged into like any other.
    A per-(server, old clone) database lock keeps two processes from running the same migration."""
    pool = await _pool()
    async with pool.acquire() as lock_conn:
        lock = (zlib.crc32(f"clone-migrate-{guild_id}".encode()) - 2**31, int(old))
        if not await lock_conn.fetchval("SELECT pg_try_advisory_lock($1::int, $2::int)", *lock):
            return {"ok": False, "busy": True, "why": "A migration for this server is already running."}
        try:
            return await _execute_locked(guild_id, old, by_user, automatic)
        finally:
            try:
                await lock_conn.execute("SELECT pg_advisory_unlock($1::int, $2::int)", *lock)
            except Exception:
                logger.exception("[takeover] could not release the migration lock for guild %s", guild_id)


async def _execute_locked(guild_id: int, old: int, by_user: int, automatic: bool) -> Dict[str, Any]:
    p = await plan(guild_id, old)
    pool = await _pool()
    if not p.get("allowed"):
        why = p.get("why") or "Preflight failed or there is nothing to move."
        async with pool.acquire() as conn:
            await tk._ensure_approvals(conn)
            await tk._log(conn, "transfer_refused", by_user, {"guild_id": guild_id, "from": old, "to": p.get("replacement"), "why": why})
        return {"ok": False, "why": why, "plan": p}
    new = p["replacement"]
    async with _long(pool) as conn:
        await _ensure(conn)
        await tk._ensure_approvals(conn)
        await ct._ensure(conn)                              # the transfer log + conflict tables
        await tk._log(conn, "transfer_started", by_user, {"guild_id": guild_id, "from": old, "to": new, "planned": p["records"],
                                                          "automatic": automatic})
        tables, _ = await ct.discover_tables(conn)
        import uuid
        from modules import clone_progress as cp

        async def on_table(done: int, total: int, table: str) -> None:
            await cp.report(guild_id, old, done, total, table)

        history: List[dict] = []
        out = None
        for attempt in range(1, BACKUP_ATTEMPTS + 1):
            run_key = f"{guild_id}-{old}-{new}-{uuid.uuid4().hex[:12]}"
            try:
                involved = sorted(set(await ct.plan_guild(conn, tables, guild_id, old))
                                  | set(await ct.plan_guild(conn, tables, guild_id, new)))
                backed = await backup_guild(conn, dict.fromkeys(involved, 0), guild_id, old, new, run_key)
                await backup_destination(conn, dict.fromkeys(involved, 0), guild_id, new, run_key)
                async with conn.transaction():
                    await conn.execute("SET LOCAL lock_timeout = '5s'")
                    # Lock only THIS server's rows (old and replacement) so nobody can change them between the check and the move.
                    # A whole-table lock stalled every other server's writes on these tables and timed the bot out. Rows added
                    # to this server after this point are caught by the verification below and the move is undone.
                    for t in involved:
                        await conn.execute(f'SELECT 1 FROM "{t}" WHERE guild_id = $1 AND clone_id = ANY($2::int[]) FOR UPDATE',
                                           guild_id, [int(old), int(new)])
                    bad = await backup_mismatches(conn, involved, guild_id, old, new, run_key)
                    late = await ct.plan_guild(conn, [t for t in tables if t not in involved], guild_id, old)
                    bad += [{"table": t, "side": "old clone", "missing": n, "stale": 0} for t, n in late.items()]
                    if bad:
                        raise BackupMismatch(bad)
                    planned = await ct.plan_guild(conn, tables, guild_id, old)
                    before = await ct.plan_guild(conn, tables, guild_id, new)
                    result = await ct.transfer_guild(conn, involved, guild_id, old, new, on_table=on_table, run_key=run_key)
                    reset = await reset_failed_soft_tables(conn, result, guild_id, old)
                    remaining = await ct.plan_guild(conn, tables, guild_id, old)
                    after = await ct.plan_guild(conn, tables, guild_id, new)
                    v = verify_transfer({t: n for t, n in planned.items() if t not in reset}, result, remaining, after)
                    v["reset"] = reset
                    report_tables = {}
                    for t in sorted(set(planned) | set(before)):
                        moved, removed = result["moved"].get(t, 0), result["removed"].get(t, 0)
                        report_tables[t] = {
                            "planned": planned.get(t, 0), "backed_up": backed.get(t, 0), "moved": moved,
                            "replaced": result["replaced"].get(t, 0), "merged": result["merged"].get(t, 0),
                            "skipped": result["skipped"].get(t, 0), "preserved": before.get(t, 0) - removed,
                            "expected": before.get(t, 0) - removed + moved, "actual": after.get(t, 0)}
                        if after.get(t, 0) != before.get(t, 0) - removed + moved:
                            v.update(verified=False, status="failed")
                    out = (v, result, report_tables, planned)
                    if not v["verified"]:
                        raise _Abort()
            except _Abort:
                pass
            except Exception as e:
                logger.warning("[takeover] attempt %s for guild %s did not run: %s", attempt, guild_id, e, exc_info=True)
                history.append({"attempt": attempt, "reason": f"{e.__class__.__name__}: {e}"[:400],
                                "mismatches": getattr(e, "mismatches", [])})
                out = None
                continue
            break
        if out is None:
            why = f"Backup or move failed {BACKUP_ATTEMPTS} times, so nothing was moved. {history[-1]['reason']}"
            await tk._log(conn, "transfer_error", by_user, {"guild_id": guild_id, "from": old, "to": new, "why": why})
            await ct.log_run(conn, guild_id, old, new, "failed", None, why, by_user)
            from modules import clone_log_report as lr
            await lr.post(f"transfer failed {guild_id}", lr.format_report("Transfer could not run (nothing moved)", guild_id, old, new, {}, {"problems": [{"table": "backup", "reason": why}]}))
            return {"ok": False, "why": why, "plan": p, "attempts": history}
        v, result, report_tables, planned = out
        aborted = not v["verified"]
        if aborted:                                         # the whole move was undone: report that truthfully
            v.update(status="failed", attempted=v["moved"], moved=0, replaced=0, merged=0, remaining=sum(planned.values()))
        report = {"aborted": aborted, "reset": [] if aborted else v.get("reset", []), "tables": report_tables, "problems": result["problems"], "backup_retries": history}
        await cp.report(guild_id, old, len(tables), len(tables))
        await ct.log_run(conn, guild_id, old, new, "moved" if v["verified"] else "failed",
                         {**result, "moved": {}, "replaced": {}, "merged": {}} if aborted else result,
                         "not verified: nothing was changed" if aborted else (
                             "takeover phase 5" + (f"; reset to defaults on the new bot: {', '.join(v['reset'])}" if v.get("reset") else "")), by_user)
        await conn.execute(
            "INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, planned, moved, skipped, failed, verified, by_user, run_key, "
            "replaced, merged, conflicts, automatic) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15) ON CONFLICT (guild_id, from_clone, to_clone) DO UPDATE SET status = EXCLUDED.status, "
            "planned = EXCLUDED.planned, moved = EXCLUDED.moved, skipped = EXCLUDED.skipped, failed = EXCLUDED.failed, "
            "verified = EXCLUDED.verified, departure_ready = FALSE, by_user = EXCLUDED.by_user, run_key = EXCLUDED.run_key, "
            "replaced = EXCLUDED.replaced, merged = EXCLUDED.merged, conflicts = EXCLUDED.conflicts, automatic = EXCLUDED.automatic, updated_at = NOW()",
            guild_id, old, new, v["status"], v["planned"], v["moved"], v["skipped"], v["failed"], v["verified"], by_user, run_key,
            v["replaced"], v["merged"], v["replaced"] + v["merged"], automatic)
        await conn.execute("UPDATE clone_takeover_servers SET report = $4::jsonb WHERE guild_id = $1 AND from_clone = $2 "
                           "AND to_clone = $3", guild_id, old, new, json.dumps(report, default=str))
        await tk._ensure_approvals(conn)
        await tk._log(conn, "server_transfer", by_user, {"guild_id": guild_id, "from": old, "to": new, "automatic": automatic, **v})
    if not v["verified"]:
        from modules import clone_log_report as lr
        await lr.post(f"transfer not verified {guild_id}", lr.format_report(
            "Transfer NOT verified" + (" (rolled back automatically, nothing moved)" if aborted else ""), guild_id, old, new,
            {"status": v["status"], "planned": v["planned"], "moved": v.get("attempted", v["moved"]), "skipped": v["skipped"],
             "failed": v["failed"], "remaining": v.get("remaining")}, result))
    else:
        from modules import clone_log_report as lr
        await lr.post(f"transfer ok {guild_id}", lr.format_report(
            "Transfer SUCCEEDED (verified)", guild_id, old, new,
            {"status": v["status"], "planned": v["planned"], "moved": v["moved"], "replaced": v["replaced"], "merged": v["merged"],
             "skipped": v["skipped"], "failed": v["failed"], "automatic": automatic,
             "reset to defaults (could not move)": ", ".join(v.get("reset") or []) or None}, result))
    return {"ok": v["verified"], "verification": v, "panels": [] if aborted else post_migration_checklist(result["moved"]),
            "aborted": aborted, "report": report,
            "backup_run": run_key, "backed_up": sum(backed.values()), "plan": p, "result": result,
            "why": "" if not aborted else "Not fully verified, so nothing was changed."}


LONG_COMMAND_SECONDS = 120     # the shared pool cancels any command after 10s; moving one table's rows can take longer under load


class _LongTimeout:
    """Wraps an asyncpg connection so every query gets LONG_COMMAND_SECONDS instead of the pool's 10s command_timeout.
    Everything else (transaction(), prepared statements...) is passed straight through."""

    def __init__(self, conn, seconds: int = LONG_COMMAND_SECONDS):
        self._c, self._t = conn, seconds

    def __getattr__(self, name):
        return getattr(self._c, name)

    async def execute(self, query, *args, timeout=None):
        return await self._c.execute(query, *args, timeout=timeout or self._t)

    async def fetch(self, query, *args, timeout=None):
        return await self._c.fetch(query, *args, timeout=timeout or self._t)

    async def fetchrow(self, query, *args, timeout=None):
        return await self._c.fetchrow(query, *args, timeout=timeout or self._t)

    async def fetchval(self, query, *args, timeout=None):
        return await self._c.fetchval(query, *args, timeout=timeout or self._t)


@contextlib.asynccontextmanager
async def _long(pool):
    async with pool.acquire() as raw:
        yield _LongTimeout(raw)


class _DryRunDone(Exception):
    """Raised on purpose so the dry-run transaction is always rolled back."""


async def dry_run(guild_id: int, old: int) -> Dict[str, Any]:
    """Try the old -> replacement move for ONE server inside a transaction that is always rolled back.
    Nothing is written, no backup is made, nothing is logged. Returns exactly what would move and why rows would be skipped."""
    st = await tk.get_approval_state()
    new = st["selected"]
    if new is None:
        from modules import clone_log_report as lr
        await lr.post(f"test transfer {guild_id}", f"TEST transfer skipped\nServer: {guild_id}   Clone #{old}\nChoose the replacement bot first.")
        return {"ok": False, "why": "Choose the replacement bot first."}
    pool = await _pool()
    async with _long(pool) as conn:
        lock = (zlib.crc32(f"clone-migrate-{guild_id}".encode()) - 2**31, int(old))
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1::int, $2::int)", *lock):
            from modules import clone_log_report as lr
            await lr.post(f"test transfer {guild_id}", f"TEST transfer skipped\nServer: {guild_id}   Clone #{old}\nA migration for this server is already running.")
            return {"ok": False, "why": "A migration for this server is already running. Try again when it finishes."}
        try:
            await _ensure(conn)
            await ct._ensure(conn)
            tables, _ = await ct.discover_tables(conn)
            out: Dict[str, Any] = {}
            import asyncpg
            for attempt in (1, 2, 3):
                try:
                    async with conn.transaction():
                        await conn.execute("SET LOCAL lock_timeout = '12s'")
                        await conn.execute("SET LOCAL statement_timeout = '110s'")
                        planned = await ct.plan_guild(conn, tables, guild_id, old)
                        before = await ct.plan_guild(conn, tables, guild_id, new)
                        result = await ct.transfer_guild(conn, tables, guild_id, old, new)
                        remaining = await ct.plan_guild(conn, tables, guild_id, old)
                        out = {"planned": planned, "replacement_had": before, "result": result, "remaining": remaining}
                        raise _DryRunDone()
                except _DryRunDone:
                    break
                except asyncpg.LockNotAvailableError:
                    if attempt == 3:
                        holders = await conn.fetch(
                            "SELECT pid, state, application_name AS app, EXTRACT(EPOCH FROM (now() - xact_start))::int AS secs, "
                            "left(regexp_replace(query, '\\s+', ' ', 'g'), 160) AS q FROM pg_stat_activity "
                            "WHERE datname = current_database() AND pid <> pg_backend_pid() AND xact_start IS NOT NULL "
                            "ORDER BY xact_start LIMIT 6")
                        detail = "; ".join(f"pid {h['pid']} {h['state']} {h['secs']}s app={h['app'] or '-'} q={h['q']}" for h in holders) or "none found"
                        raise RuntimeError("Another process kept these tables locked for 3 tries of 12s (a real migration or a long "
                                           "database transaction). Open transactions: " + detail)
                    await asyncio.sleep(2)
        except Exception as e:
            logger.warning("[takeover] dry run failed for guild %s: %s", guild_id, e, exc_info=True)
            why = f"The test could not run: {e.__class__.__name__}: {e}"[:1500]
            from modules import clone_log_report as lr
            await lr.post(f"test transfer {guild_id}", f"TEST transfer could not run\nServer: {guild_id}   Clone #{old}\n{why}")
            return {"ok": False, "why": why}
        finally:
            try:
                await conn.execute("SELECT pg_advisory_unlock($1::int, $2::int)", *lock)
            except Exception:
                logger.exception("[takeover] could not release the dry-run lock for guild %s", guild_id)
    res = out["result"]
    v = verify_transfer(out["planned"], res, out["remaining"])
    from modules import clone_log_report as lr
    await lr.post(f"test transfer {guild_id}", lr.format_report(
        "TEST transfer (nothing changed)", guild_id, old, new,
        {"would_verify": v["verified"], "planned": sum(out["planned"].values()), "moved": v["moved"], "skipped": v["skipped"], "failed": v["failed"]}, res))
    return {"ok": True, "dry_run": True, "guild_id": guild_id, "old": old, "new": new,
            "would_verify": v["verified"], "planned": sum(out["planned"].values()), "moved": v["moved"], "skipped": v["skipped"],
            "failed": v["failed"], "replaced": v["replaced"], "merged": v["merged"],
            "skipped_tables": res["skipped"], "failed_tables": res["failed"], "problems": res["problems"],
            "message": "Test only. Nothing was changed."}


async def request_departure(guild_id: int, old: int, by_user: int, auto: bool = False) -> Dict[str, Any]:
    """Mark a verified server as ready for the old clone to leave. Does NOT make it leave."""
    st = await tk.get_approval_state()
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        sel = st["selected"]
        row = await conn.fetchrow("SELECT verified, to_clone FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3",
                                  guild_id, old, sel if sel is not None else -1)
        ctx = await _replacement_context(conn, guild_id, sel) if sel is not None else {"state": ct.REMOVED}
        gate = departure_gate(verification={"verified": bool(row and row["verified"])} if row else None,
                              replacement_state=ctx["state"], approvals=st["approvals"], selected=sel,
                              paused=st["paused"], old=old, auto=auto)
        if gate["allowed"]:
            await conn.execute("UPDATE clone_takeover_servers SET departure_ready = TRUE, updated_at = NOW() "
                               "WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3", guild_id, old, sel)
        await tk._ensure_approvals(conn)
        await tk._log(conn, "departure_ready" if gate["allowed"] else "departure_refused", by_user,
                      {"guild_id": guild_id, "from": old, "to": sel, "why": gate["why"]})
    return gate


async def cancel_pending(by_user: int) -> int:
    """Cancel pending operations: clear every 'ready for departure' mark that has not been acted on. Returns how many."""
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        res = await conn.execute("UPDATE clone_takeover_servers SET departure_ready = FALSE, updated_at = NOW() WHERE departure_ready")
        n = int((res or "UPDATE 0").split()[-1])
        await tk._ensure_approvals(conn)
        await tk._log(conn, "pending_cancelled", by_user, {"count": n})
    return n


RESUME_BATCH = 3               # servers released per step, so the replacement bot is never hit by every transfer at once
RESUME_GAP_SECONDS = 30
_resume_task = None


async def _release(rows, by_user: int):
    resumed = failed = 0
    for row in rows:
        guild_id, old = int(row["guild_id"]), int(row["from_clone"])
        try:
            await set_hold(guild_id, old, False, by_user)
            resumed += 1
        except Exception:
            logger.exception("[takeover] resume-all failed for guild %s clone %s", guild_id, old)
            failed += 1
    return resumed, failed


async def _drip(rest, by_user: int) -> None:
    """Release the remaining holds a few at a time. Stops if the owner pauses clone operations; unreleased servers stay held."""
    global _resume_task
    done = failed = 0
    try:
        for i in range(0, len(rest), RESUME_BATCH):
            await asyncio.sleep(RESUME_GAP_SECONDS)
            if (await tk.get_approval_state()).get("paused"):
                break
            r, f = await _release(rest[i:i + RESUME_BATCH], by_user)
            done += r
            failed += f
        from modules import clone_log_report as lr
        await lr.post("resume all", f"Resume all finished releasing held servers: {done} more released, {failed} failed.")
    except Exception:
        logger.exception("[takeover] resume-all drip stopped")
    finally:
        _resume_task = None


async def resume_all(by_user: int) -> dict:
    """Release held server transfers in small batches: the first batch now, the rest every RESUME_GAP_SECONDS in the background."""
    global _resume_task
    if _resume_task is not None and not _resume_task.done():
        return {"ok": True, "resumed": 0, "failed": 0, "message": "Resume all is already releasing held servers in small batches."}
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        rows = await conn.fetch(
            "SELECT guild_id, from_clone FROM clone_takeover_holds ORDER BY guild_id, from_clone"
        )
    if not rows:
        return {"ok": True, "resumed": 0, "failed": 0, "message": "No held server transfers to resume."}
    resumed, failed = await _release(rows[:RESUME_BATCH], by_user)
    rest = rows[RESUME_BATCH:]
    if rest:
        _resume_task = asyncio.get_running_loop().create_task(_drip(rest, by_user))
    return {
        "ok": failed == 0,
        "resumed": resumed,
        "failed": failed,
        "message": f"Resumed {resumed} server transfer(s) now" + (
            f"; the other {len(rest)} follow, {RESUME_BATCH} every {RESUME_GAP_SECONDS} seconds. Press Pause everything to stop." if rest else ".")
            + (f" {failed} failed." if failed else "")
    }


async def set_hold(guild_id: int, old: int, hold: bool, by_user: int) -> None:
    """Per-server cancel: a held server is refused by plan()/execute_server() until released. Moves nothing."""
    from modules import main_bot_guard as mb
    if mb.is_main(old):
        raise ValueError(mb.MAIN_MSG)
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        if hold:
            await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING",
                               guild_id, old, by_user)
        else:
            await conn.execute("DELETE FROM clone_takeover_holds WHERE guild_id = $1 AND from_clone = $2", guild_id, old)
        await tk._ensure_approvals(conn)
        await tk._log(conn, "server_held" if hold else "server_released", by_user, {"guild_id": guild_id, "from": old})


async def restore_replaced(conn, run_key: str) -> None:
    """Put back the replacement's own rows that a transfer removed. A row that now collides is left in the backup."""
    if not await conn.fetchval("SELECT to_regclass('clone_transfer_replaced') IS NOT NULL"):
        return
    for r in await conn.fetch("SELECT table_name, row_data::text AS d FROM clone_transfer_replaced WHERE run_key = $1", run_key):
        t = r["table_name"]
        if not ct.is_movable(t):
            continue
        cols = ", ".join(f'"{c["column_name"]}"' for c in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = $1 "
            "AND is_generated = 'NEVER' ORDER BY ordinal_position", t))
        await conn.execute(f'INSERT INTO "{t}" ({cols}) OVERRIDING SYSTEM VALUE SELECT {cols} '
                           f'FROM jsonb_populate_record(NULL::"{t}", $1::jsonb) ON CONFLICT DO NOTHING', r["d"])


def rollback_refusal(row: Optional[dict], main_old) -> str:
    """Pure. Why this server cannot be rolled back ('' = it can)."""
    from modules import main_bot_guard as mb
    if mb.is_main(main_old):
        return mb.MAIN_MSG
    if not row or not row.get("run_key"):
        return "No recorded transfer with a backup for this server."
    if row.get("departed_at"):
        return "The old clone has already left this server; its data cannot be rolled back to it."
    if row.get("status") == "rolled_back":
        return "Already rolled back."
    if row.get("status") == "failed" and row.get("moved") == 0:
        return "Nothing was moved, so there is nothing to roll back."
    return ""


async def rollback(guild_id: int, old: int, by_user: int) -> Dict[str, Any]:
    """Undo a takeover transfer from clone_transfer_backup: rows still exactly as they were moved go back to the old clone.
    Rows changed since the move, or colliding with new rows under the old clone, are reported and left where they are."""
    pool = await _pool()
    st = await tk.get_approval_state()
    async with _long(pool) as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT * FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3 "
                                  "ORDER BY updated_at DESC LIMIT 1", guild_id, old, st["selected"] if st["selected"] is not None else -1)
        row = dict(row) if row else None
        why = rollback_refusal(row, old)
        if why:
            return {"ok": False, "why": why}
        new, run_key = row["to_clone"], row["run_key"]
        from modules import clone_quiet as cq
        # hold first so automatic transfer does not redo it, then let the old clone work here again
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING",
                           guild_id, old, by_user)
        await cq.unquiet(conn, guild_id, old)
        restored: Dict[str, int] = {}
        not_restored: Dict[str, int] = {}
        groups = await conn.fetch("SELECT table_name, COUNT(*) AS n FROM clone_transfer_backup WHERE run_key = $1 GROUP BY table_name", run_key)
        if not groups and row.get("moved"):
            return {"ok": False, "why": "The backup for this transfer has been purged, so it cannot be rolled back."}
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.clone_transfer', 'on', true)")
            for b in groups:
                t = b["table_name"]
                if not ct.is_movable(t):
                    continue
                try:
                    async with conn.transaction():
                        skip = await generated_columns(conn, t)
                        res = await conn.execute(
                            f'UPDATE "{t}" x SET clone_id = $2 WHERE x.ctid IN (SELECT y.ctid FROM "{t}" y JOIN clone_transfer_backup bk '
                            f'ON bk.run_key = $1 AND bk.table_name = $3 AND to_jsonb(y) - $4::text[] = (bk.row_data - $4::text[]) || jsonb_build_object(\'clone_id\', bk.to_clone))',
                            run_key, old, t, skip)
                    restored[t] = int((res or "UPDATE 0").split()[-1])
                except Exception:
                    logger.exception("[takeover] rollback of %s failed for guild %s", t, guild_id)
                    restored[t] = 0
                if restored[t] < int(b["n"]):
                    not_restored[t] = int(b["n"]) - restored[t]
            await restore_replaced(conn, run_key)
            await conn.execute("UPDATE clone_takeover_servers SET status = 'rolled_back', verified = FALSE, departure_ready = FALSE, "
                               "changed_left = $4, updated_at = NOW() WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3",
                               guild_id, old, new, sum(not_restored.values()))
            await ct.log_run(conn, guild_id, new, old, "rolled_back", {"moved": restored, "skipped": not_restored, "failed": {}}, "takeover rollback", by_user)
        await tk._ensure_approvals(conn)
        await tk._log(conn, "rolled_back", by_user, {"guild_id": guild_id, "from": old, "to": new, "restored": sum(restored.values()),
                                                      "not_restored": sum(not_restored.values())})
    from modules import clone_log_report as lr
    await lr.post(f"rollback {guild_id}", lr.format_report(
        "Transfer rolled back", guild_id, old, new,
        {"restored": sum(restored.values()), "not_restored": sum(not_restored.values()), "by": by_user},
        {"skipped": not_restored}))
    return {"ok": not not_restored, "restored": restored, "not_restored": not_restored,
            "message": f"Restored {sum(restored.values())} row(s) to clone #{old}." + (
                f" {sum(not_restored.values())} row(s) changed since the move or collided and were left on clone #{new}." if not_restored else "")}

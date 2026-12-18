# path: modules/clone_transfer.py

"""
Moving a server's data from one clone to another (clone A is retired, clone B replaces it).

Per-server data is keyed by (guild_id, clone_id), so a replacement clone starts empty. This module moves the rows.

Safety rules (all tested):
  * BLOCKER: a source clone that is still LIVE (active and a heartbeat within 20 minutes) can never be migrated from. Two live bots
    in one server would be a real conflict, not a replacement. Shut it down first.
  * AUTOMATIC: no per-pair confirmation. The proposed replacement (dashboard selection) is migrated into automatically, unless the
    dashboard is paused. `/admin clonedata transfer` still works as a manual trigger.
  * Tables are DISCOVERED from the database (every table with guild_id + clone_id) so nothing is forgotten, except an explicit
    deny-list: billing/entitlements, public listings/bump network, tokens, per-bot registry rows, caches, retired features.
  * OLD BOT WINS: when a row from the old clone collides with one the replacement already has, the old clone's value is kept and
    the replacement's row is backed up (clone_transfer_replaced) and recorded (clone_migration_conflicts). Identical duplicates are
    merged. Rows only the replacement has are left alone. A collision that cannot be resolved safely is skipped and reported.
  * Each server is moved in one transaction with a savepoint per table: one broken table cannot undo or block the rest.
  * Every run is recorded in clone_transfer_log (who, which clones, rows moved / skipped / failed).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

LIVE_MAX_AGE_SECONDS = 20 * 60            # same window clone_health calls "delayed": might still be running, so treat as live
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")

# Never moved (reason shown to the owner). Matching is by exact name or prefix.
DENY_EXACT = {
    "discord_premium_groups": "billing / entitlements",
    "discord_guild_subscriptions": "billing / entitlements",
    "discord_pro_guilds": "billing / entitlements",
    "listing_boost_payments": "billing / entitlements",
    "verification_purchases": "billing / entitlements",
    "verification_qualifications": "billing / entitlements",
    "discord_guilds": "each bot keeps its own server registry row",
    "discord_cloned_bots": "clone registry and encrypted bot tokens",
    "discord_new_guild_claims": "join bookkeeping of the old bot",
    "discord_dashboard_tokens": "login tokens",
    "discord_invite_cache": "cache, the new bot rebuilds it",
    "discord_quickstart_dm": "join bookkeeping",
    "auto_listing_offer": "join bookkeeping",
    "guild_terms_acceptance": "must be accepted again for the new bot",
    "market_listings": "public marketplace",
    "disguild_invites": "public listing",
    "server_reviews": "public listing",
    "report_notify_config": "owner report routing",
}
DENY_PREFIX = {
    "bump_": "bump network",
    "listing_": "public server listing",
    "server_listing": "public server listing",
    "heist_": "retired feature",
    "card_": "cards trades are per-bot and money-like",
}

# What to do by hand afterwards: Discord buttons/menus belong to the bot that posted them. Keyed by table.
PANEL_HINTS = {
    "discord_reaction_roles": "Reaction-role panels: run `/reactionrole repost` in the new bot (re-posts them for you).",
    "discord_ticket_config": "Ticket panel: post the panel again from the new bot (its ticket setup).",
    "discord_tickets": "Open tickets: their buttons are dead; close or re-open them from the new bot.",
    "discord_verification_config": "Verification panel: post it again from the new bot.",
    "discord_verification_passes": "Verification panel: post it again from the new bot.",
    "discord_giveaways": "Running giveaways: the Enter buttons are dead; end and re-run them from the new bot.",
    "discord_custom_role_settings": "Custom-role panel: post it again from the new bot.",
    "discord_music_panel": "Music panel: refreshes itself the next time music plays.",
    "discord_application_forms": "Application forms: re-post the apply button from the new bot.",
    "discord_suggestion_config": "Suggestion buttons on old suggestions are dead; new ones work.",
    "discord_autopost_config": "Auto-posts continue from the new bot.",
}


def deny_reason(table: str) -> Optional[str]:
    if table in DENY_EXACT:
        return DENY_EXACT[table]
    for p, why in DENY_PREFIX.items():
        if table.startswith(p):
            return why
    return None


def is_movable(table: str) -> bool:
    return bool(_IDENT.match(table)) and deny_reason(table) is None


# ---- liveness / the blocker (pure) ---------------------------------------------------------------------------------------

LIVE, DOWN, INACTIVE, REMOVED = "live", "down", "inactive", "removed"


def classify_source(row: Optional[dict], heartbeat: Optional[datetime], now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    if row is None:
        return REMOVED
    if row.get("status") != "active":
        return INACTIVE
    if heartbeat is None:
        return DOWN
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=timezone.utc)
    return LIVE if (now - heartbeat).total_seconds() <= LIVE_MAX_AGE_SECONDS else DOWN


def check_pair(old_clone: int, new_clone: int, source_state: str, target_row: Optional[dict]) -> Tuple[bool, str]:
    """(allowed to proceed to the confirmation step, reason when not)."""
    if old_clone == new_clone:
        return False, "Source and target are the same clone."
    if target_row is None or target_row.get("status") != "active":
        return False, f"Clone #{new_clone} is not an active clone."
    if source_state == LIVE:
        return False, (f"Clone #{old_clone} is still ONLINE. Moving its data while it is running would put two live bots in the same "
                       "servers. Shut it down first (or wait until it has been offline for 20 minutes), then run this again.")
    return True, ""


# ---- storage -------------------------------------------------------------------------------------------------------------

_ready = False


async def _ensure(conn) -> None:
    global _ready
    if _ready:
        return
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_transfer_auth (from_clone INTEGER NOT NULL, to_clone INTEGER NOT NULL, "
        "confirmed_by BIGINT NOT NULL, confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (from_clone, to_clone))")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_transfer_log (id BIGSERIAL PRIMARY KEY, guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, "
        "to_clone INTEGER NOT NULL, status TEXT NOT NULL, moved JSONB, skipped JSONB, failed JSONB, note TEXT, by_user BIGINT, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_clone_transfer_log_guild ON clone_transfer_log (guild_id, id DESC)")
    await conn.execute("ALTER TABLE clone_transfer_log ADD COLUMN IF NOT EXISTS detail JSONB")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_transfer_replaced (run_key TEXT NOT NULL, guild_id BIGINT NOT NULL, table_name TEXT NOT NULL, "
        "row_data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_migration_conflicts (id BIGSERIAL PRIMARY KEY, run_key TEXT NOT NULL, guild_id BIGINT NOT NULL, "
        "table_name TEXT NOT NULL, from_clone INTEGER NOT NULL, to_clone INTEGER NOT NULL, resolution TEXT NOT NULL, "
        "old_row JSONB, new_row JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_clone_migration_conflicts_run ON clone_migration_conflicts (run_key)")
    _ready = True


async def _pool():
    from database import get_pool
    return await get_pool()


async def discover_tables(conn) -> Tuple[List[str], Dict[str, str]]:
    """(tables to move, {skipped table: reason}) from the live schema: every base table with both guild_id and clone_id."""
    rows = await conn.fetch(
        "SELECT t.table_name FROM information_schema.tables t WHERE t.table_schema = current_schema() AND t.table_type = 'BASE TABLE' "
        "AND EXISTS (SELECT 1 FROM information_schema.columns c WHERE c.table_schema = t.table_schema AND c.table_name = t.table_name "
        "AND c.column_name = 'guild_id') "
        "AND EXISTS (SELECT 1 FROM information_schema.columns c WHERE c.table_schema = t.table_schema AND c.table_name = t.table_name "
        "AND c.column_name = 'clone_id') ORDER BY 1")
    move, skip = [], {}
    for r in rows:
        name = r["table_name"]
        if not _IDENT.match(name):
            continue
        why = deny_reason(name)
        if why:
            skip[name] = why
        elif not name.startswith("clone_transfer_") and name not in ("clone_quiet_servers", "clone_moved_guilds", "clone_leave_notices", "clone_move_notices"):
            move.append(name)
    return move, skip


async def plan_guild(conn, tables: Iterable[str], guild_id: int, old: int) -> Dict[str, int]:
    """Dry run: {table: rows the old clone has for this server}."""
    out = {}
    for t in tables:
        n = await conn.fetchval(f'SELECT COUNT(*) FROM "{t}" WHERE guild_id = $1 AND clone_id = $2', guild_id, old)
        if n:
            out[t] = int(n)
    return out


LOCK_RETRIES = 4               # a table that hits a lock timeout is undone and tried again this many times before it counts as failed
LOCK_RETRY_PAUSE = 1.5         # seconds, times the attempt number
MAX_CONFLICT_ROWS = 500        # conflict detail rows stored per run (counts are always complete)


async def _ignored_cols(conn, table: str) -> List[str]:
    """Columns that never decide whether two rows are 'the same record': clone_id, computed and serial/identity columns."""
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = $1 "
        "AND (is_generated = 'ALWAYS' OR is_identity = 'YES' OR column_default LIKE 'nextval(%')", table)
    return sorted({"clone_id"} | {r["column_name"] for r in rows})


def _as_dict(v) -> dict:
    return json.loads(v) if isinstance(v, str) else dict(v or {})


class Unresolved(Exception):
    """A collision that cannot be resolved without risking data."""

    def __init__(self, constraint: str, reason: str):
        super().__init__(reason)
        self.constraint, self.reason = constraint, reason


async def _blocker(conn, table: str, guild_id: int, new: int, err):
    """The one replacement row named by a unique violation: (ctid, row)."""
    name, detail = err.constraint_name or "", err.detail or ""
    exprs = [r["e"] for r in await conn.fetch(
        "SELECT pg_get_indexdef(i.indexrelid, k, true) AS e FROM pg_index i "
        "JOIN pg_class c ON c.oid = i.indexrelid, generate_series(1, i.indnkeyatts) k "
        "WHERE i.indrelid = to_regclass($1) AND c.relname = $2 ORDER BY k", f'"{table}"', name)]
    values = re.search(r"\)=\((.*)\) already exists", detail, re.S)
    if not exprs or not values:
        raise Unresolved(name, f"Cannot identify the colliding replacement row. {detail}".strip())
    text = " || ', ' || ".join(f"COALESCE(({e})::text, 'null')" for e in exprs)
    rows = await conn.fetch(f'SELECT ctid, to_jsonb(x) AS full_row FROM "{table}" x '
                            f'WHERE guild_id = $1 AND clone_id = $2 AND {text} = $3 LIMIT 2', guild_id, new, values.group(1))
    if len(rows) != 1:
        raise Unresolved(name, f"The colliding row is not a single replacement row of this server. {detail}")
    return rows[0]["ctid"], _as_dict(rows[0]["full_row"])


async def _resolve_conflict(conn, table: str, guild_id: int, old: int, new: int, old_ctid, old_row: dict, ignored: List[str],
                            key: List[str], run_key: Optional[str]) -> dict:
    """Old wins: back up and remove every replacement row that blocks this old row (it may collide on several constraints),
    then move the old row in. All or nothing for this row; raises Unresolved with the exact reason."""
    import asyncpg
    removed, constraints = [], []
    async with conn.transaction():
        for _ in range(20):
            try:
                async with conn.transaction():
                    await conn.execute(f'UPDATE "{table}" SET clone_id = $2 WHERE ctid = $1', old_ctid, new)
                break
            except asyncpg.UniqueViolationError as e:
                ctid, new_row = await _blocker(conn, table, guild_id, new, e)
                if await conn.fetchval("SELECT 1 FROM pg_constraint WHERE contype = 'f' AND confrelid = to_regclass($1) "
                                       "AND confdeltype IN ('c', 'n', 'd') LIMIT 1", f'"{table}"'):
                    raise Unresolved(e.constraint_name, "Replacing this row would cascade into records that reference it.")
                if run_key:
                    await conn.execute("INSERT INTO clone_transfer_replaced (run_key, guild_id, table_name, row_data) "
                                       "VALUES ($1,$2,$3,$4::jsonb)", run_key, guild_id, table, json.dumps(new_row, default=str))
                await conn.execute(f'DELETE FROM "{table}" WHERE ctid = $1', ctid)
                removed.append(new_row)
                constraints.append(e.constraint_name)
        else:
            raise Unresolved(constraints[-1], "Too many colliding replacement rows.")
    same = all(n.get(c) == old_row.get(c) for n in removed for c in set(old_row) | set(n) if c not in ignored)
    return {"resolution": "merged" if same else "replaced", "key": {k: old_row.get(k) for k in key},
            "old_row": old_row, "new_rows": removed, "constraints": constraints}


async def _move_table(conn, table: str, guild_id: int, old: int, new: int, run_key: Optional[str] = None) -> dict:
    """Moves the old clone's rows of one table. Old wins every collision. Returns
    {moved, merged, replaced, skipped, conflicts}: merged/replaced are subsets of moved; skipped rows stay with the old clone."""
    import asyncpg
    out = {"moved": 0, "merged": 0, "replaced": 0, "skipped": 0, "removed": 0, "conflicts": [], "problems": []}
    try:
        async with conn.transaction():                       # savepoint inside the server's transaction
            res = await conn.execute(f'UPDATE "{table}" SET clone_id = $3 WHERE guild_id = $1 AND clone_id = $2', guild_id, old, new)
        out["moved"] = int((res or "UPDATE 0").split()[-1])
        return out
    except asyncpg.UniqueViolationError:
        pass                                                 # the replacement holds some of the same records: resolve row by row
    from modules import clone_recovery as rc
    ignored = await _ignored_cols(conn, table)
    key = await rc.key_columns(conn, table)
    rows = await conn.fetch(f'SELECT ctid, to_jsonb(x) AS full_row FROM "{table}" x WHERE guild_id = $1 AND clone_id = $2', guild_id, old)
    for r in rows:
        try:
            async with conn.transaction():
                await conn.execute(f'UPDATE "{table}" SET clone_id = $2 WHERE ctid = $1', r["ctid"], new)
            out["moved"] += 1
            continue
        except asyncpg.UniqueViolationError:
            pass
        row = _as_dict(r["full_row"])
        try:
            hit = await _resolve_conflict(conn, table, guild_id, old, new, r["ctid"], row, ignored, key, run_key)
        except (Unresolved, asyncpg.IntegrityConstraintViolationError) as e:
            out["skipped"] += 1
            out["problems"].append({"table": table, "constraint": getattr(e, "constraint", None) or getattr(e, "constraint_name", None),
                                    "key": {k: str(row.get(k)) for k in key}, "reason": str(e)})
            continue
        out["moved"] += 1
        out[hit["resolution"]] += 1
        out["removed"] += len(hit["new_rows"])
        out["conflicts"].append(hit)
    return out


async def transfer_guild(conn, tables: Iterable[str], guild_id: int, old: int, new: int, on_table=None,
                         run_key: Optional[str] = None, replace_run_key: Optional[str] = None) -> dict:
    """Moves one server's rows from `old` to `new` in one transaction (savepoint per table), old clone winning conflicts.
    Returns {moved, skipped, failed, merged, replaced, conflicts}; the first three are {table: n}, conflicts is a bounded list."""
    run_key = run_key or replace_run_key                     # replace_run_key: older name of the same argument
    await _ensure(conn)
    moved, skipped, failed, merged, replaced, conflicts = {}, {}, {}, {}, {}, []
    removed, problems = {}, []
    retries: Dict[str, int] = {}                             # table -> lock timeouts it survived
    stored = 0
    async with conn.transaction():
        await conn.execute("SELECT set_config('app.clone_transfer', 'on', true)")
        tables = list(tables)
        for i, t in enumerate(tables):
            if on_table:
                await on_table(i, len(tables), t)
            has = await conn.fetchval(f'SELECT 1 FROM "{t}" WHERE guild_id = $1 AND clone_id = $2 LIMIT 1', guild_id, old)
            if not has:
                continue
            try:
                for attempt in range(1, LOCK_RETRIES + 1):
                    try:
                        async with conn.transaction():       # a failed table is undone as a whole, with its conflict records
                            r = await _move_table(conn, t, guild_id, old, new, run_key)
                            kept = 0
                            if run_key:
                                for c in r["conflicts"]:
                                    if stored + kept >= MAX_CONFLICT_ROWS:
                                        break
                                    await conn.execute(
                                        "INSERT INTO clone_migration_conflicts (run_key, guild_id, table_name, from_clone, to_clone, resolution, old_row, new_row) "
                                        "VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8::jsonb)", run_key, guild_id, t, old, new, c["resolution"],
                                        json.dumps(c["old_row"], default=str), json.dumps(c["new_rows"][0], default=str))
                                    kept += 1
                            stored += kept
                        break
                    except Exception as e:
                        # Busy tables (another bot writing the same server's rows) time out on a lock now and then. The table's savepoint is
                        # already undone, so wait a moment and try just this table again instead of failing the whole server.
                        if e.__class__.__name__ != "LockNotAvailableError" or attempt == LOCK_RETRIES:
                            raise
                        retries[t] = attempt
                        await asyncio.sleep(LOCK_RETRY_PAUSE * attempt)
            except Exception as e:                           # one broken table must not stop the others
                logger.exception("[clone-transfer] %s failed for guild %s", t, guild_id)
                failed[t] = e.__class__.__name__
                problems.append({"table": t, "constraint": getattr(e, "constraint_name", None), "key": None,
                                 "reason": f"{e.__class__.__name__}: {e}"[:400]})
                continue
            for bucket, k in ((moved, "moved"), (skipped, "skipped"), (merged, "merged"), (replaced, "replaced"), (removed, "removed")):
                if r[k]:
                    bucket[t] = r[k]
            problems += r["problems"]
            conflicts += [{"table": t, "resolution": c["resolution"], "key": c["key"]} for c in r["conflicts"]][:50]
    return {"moved": moved, "skipped": skipped, "failed": failed, "merged": merged, "replaced": replaced, "conflicts": conflicts[:200],
            "removed": removed, "problems": problems[:100], "retries": retries}


async def servers_to_move(conn, tables: List[str], old: int, new: int,
                          limit: Optional[int] = None, exclude: Optional[List[int]] = None) -> List[int]:
    """Servers where NEW is present and OLD still has data; optionally return a bounded page."""
    present = {r["guild_id"] for r in await conn.fetch(
        "SELECT guild_id FROM discord_guilds WHERE clone_id = $1 AND left_at IS NULL", new)}
    if not present or not tables:
        return []
    union = " UNION ALL ".join(
        f'SELECT guild_id FROM "{t}" WHERE clone_id = $1 AND guild_id = ANY($2::bigint[])'
        for t in tables)
    query = ("SELECT DISTINCT guild_id FROM (" + union + ") AS candidates "
             "WHERE NOT (guild_id = ANY($3::bigint[])) ORDER BY guild_id")
    args = [old, list(present), list(exclude or [])]
    if limit is not None:
        query += " LIMIT $4"
        args.append(max(1, int(limit)))
    return [r["guild_id"] for r in await conn.fetch(query, *args)]


async def log_run(conn, guild_id: int, old: int, new: int, status: str, result: Optional[dict] = None, note: str = "",
                  by_user: Optional[int] = None) -> None:
    result = result or {}
    detail = {"merged": result.get("merged", {}), "replaced": result.get("replaced", {})}
    await conn.execute(
        "INSERT INTO clone_transfer_log (guild_id, from_clone, to_clone, status, moved, skipped, failed, note, by_user, detail) "
        "VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb, $8, $9, $10::jsonb)", guild_id, old, new, status,
        json.dumps(result.get("moved", {})), json.dumps(result.get("skipped", {})), json.dumps(result.get("failed", {})), note[:300], by_user,
        json.dumps(detail))


# ---- authorization (the one-time confirmation) -----------------------------------------------------------------------------

async def is_authorized(old: int, new: int) -> bool:
    try:
        pool = await _pool()
        async with pool.acquire() as conn:
            await _ensure(conn)
            return bool(await conn.fetchval("SELECT 1 FROM clone_transfer_auth WHERE from_clone = $1 AND to_clone = $2", old, new))
    except Exception:
        logger.exception("[clone-transfer] couldn't read the authorization; treating as NOT authorized")
        return False


async def authorize(old: int, new: int, by_user: int) -> None:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await conn.execute(
            "INSERT INTO clone_transfer_auth (from_clone, to_clone, confirmed_by) VALUES ($1, $2, $3) "
            "ON CONFLICT (from_clone, to_clone) DO UPDATE SET confirmed_by = EXCLUDED.confirmed_by, confirmed_at = NOW()", old, new, by_user)


async def revoke(old: int, new: int) -> bool:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        return "DELETE 0" not in await conn.execute("DELETE FROM clone_transfer_auth WHERE from_clone = $1 AND to_clone = $2", old, new)


async def list_authorizations() -> List[dict]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        return [dict(r) for r in await conn.fetch("SELECT from_clone, to_clone, confirmed_by, confirmed_at FROM clone_transfer_auth ORDER BY confirmed_at DESC")]


async def source_state(old: int) -> str:
    from database import db
    return classify_source(await db.get_discord_clone(old), await db.get_discord_clone_heartbeat(old))


# ---- the automatic step when the new clone joins a server (replaces the old unconditional migration) ------------------------

async def _takeover_allows(new_clone: int) -> bool:
    """Automatic migration runs for the proposed replacement unless the dashboard is paused. No per-switch approval is needed.
    Anything unreadable counts as not allowed."""
    try:
        from modules import clone_takeover as tk
        st = await tk.get_approval_state()
        return st["selected"] == new_clone and not st["paused"]
    except Exception:
        logger.exception("[clone-transfer] couldn't read the dashboard state; treating as NOT allowed")
        return False


async def auto_migrate_on_join(guild_id: int, new_clone: int) -> List[int]:
    """Called (in the background) after a clone has joined a server. If it is the proposed replacement, every earlier clone with data
    here is migrated into it automatically (backup, old-wins merge, verification). Returns the clone ids that finished verified."""
    done: List[int] = []
    if not await _takeover_allows(new_clone):
        logger.info("[clone-transfer] clone #%s is not the active replacement (or operations are paused): nothing moved for guild %s",
                    new_clone, guild_id)
        return done
    try:
        from modules import clone_quiet as cq
        pool = await _pool()
        async with pool.acquire() as conn:
            await _ensure(conn)
            tables, _ = await discover_tables(conn)
            if not tables:
                return done
            union = " UNION ".join(f'SELECT clone_id FROM "{t}" WHERE guild_id = $1 AND clone_id IS NOT NULL AND clone_id <> $2' for t in tables)
            olds = sorted(r["clone_id"] for r in await conn.fetch(union, guild_id, new_clone))
        for old in olds:
            if await cq.migrate_pair(guild_id, old, new_clone) == "verified":
                done.append(old)
    except Exception:
        logger.exception("[clone-transfer] automatic step failed for guild %s; nothing further moved", guild_id)
    return done


# ---- text ------------------------------------------------------------------------------------------------------------------

def panel_checklist(moved_tables: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for t in sorted(moved_tables):
        h = PANEL_HINTS.get(t)
        if h and h not in seen:
            seen.add(h)
            out.append(h)
    return out


def summarize(results: Dict[int, dict]) -> Tuple[int, int, int, set]:
    moved = skipped = failed = 0
    tables = set()
    for r in results.values():
        moved += sum(r["moved"].values())
        skipped += sum(r["skipped"].values())
        failed += len(r["failed"])
        tables |= set(r["moved"])
    return moved, skipped, failed, tables

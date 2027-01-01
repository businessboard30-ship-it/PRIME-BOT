# path: modules/clone_table_move.py
"""
Deploy-time targeted table move (MAIN BOT ONLY, once per process start).

Moves chosen tables of one server from an old clone to the replacement, using the same safety as a normal takeover:
the old clone goes quiet for that server, both sides are backed up, the old clone wins conflicts, the result is verified and
the whole move is undone if it does not verify. Each table is retried on lock timeouts (clone_transfer.transfer_guild).

Which moves: env CLONE_TABLE_MOVES = "guild:old:new[:table,table];guild:old:new..." (default below). Tables default to
DEFAULT_TABLES. A move that finished ("done") is never repeated, so redeploys are harmless.
Reporting: #clone-logs message, a clone_transfer_log history line + live progress on the dashboard (deep-blue "in progress"
while it runs), a takeover event, and the clone_table_moves record. It never marks the whole server verified and never makes a clone leave.
After a successful move the rest of the server is handed to the normal takeover so the old clone does not recreate default rows.
"""
from __future__ import annotations

from modules import primary_bot
import asyncio
import json
import logging
import os
import uuid
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_TABLES = ("discord_automod_config", "discord_clan_cards", "discord_clan_chiefs")
DEFAULT_MOVES = "1430323177837301792:8:11"
SETTLE_SECONDS = 15
ATTEMPTS = 3
START_DELAY = 40.0


def parse_moves(raw: Optional[str]) -> List[Tuple[int, int, int, Tuple[str, ...]]]:
    """Pure. 'guild:old:new[:t1,t2];...' -> [(guild, old, new, tables)]. Bad entries are ignored."""
    out = []
    for part in (raw or "").replace("\n", ";").split(";"):
        bits = [b.strip() for b in part.strip().split(":")]
        if len(bits) < 3:
            continue
        try:
            g, o, n = int(bits[0]), int(bits[1]), int(bits[2])
        except ValueError:
            continue
        if o == n:
            continue
        tables = tuple(t for t in (bits[3].split(",") if len(bits) > 3 else DEFAULT_TABLES) if t.strip())
        out.append((g, o, n, tuple(t.strip() for t in tables) or DEFAULT_TABLES))
    return out


async def _ensure(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_table_moves (guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, to_clone INTEGER NOT NULL, "
        "tables TEXT NOT NULL, status TEXT NOT NULL, moved INTEGER NOT NULL DEFAULT 0, detail JSONB, "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, from_clone, to_clone, tables))")


async def _record(conn, g: int, o: int, n: int, tables: Tuple[str, ...], status: str, moved: int, detail: dict) -> None:
    await conn.execute(
        "INSERT INTO clone_table_moves (guild_id, from_clone, to_clone, tables, status, moved, detail) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb) "
        "ON CONFLICT (guild_id, from_clone, to_clone, tables) DO UPDATE SET status = EXCLUDED.status, moved = EXCLUDED.moved, "
        "detail = EXCLUDED.detail, updated_at = NOW()", g, o, n, ",".join(tables), status, moved, json.dumps(detail, default=str))


async def run_move(g: int, old: int, new: int, wanted: Tuple[str, ...], settle: float = SETTLE_SECONDS) -> Dict[str, object]:
    """Move `wanted` tables of server g from old -> new. Returns {'status': done|failed|skipped|..., ...}. Never raises."""
    from modules import clone_log_report as lr, clone_progress as cp, clone_quiet as cq, clone_server_takeover as sv
    from modules import clone_takeover as tk, clone_transfer as ct, main_bot_guard as mb
    if mb.is_main(old) or old == new:
        return {"status": "skipped", "why": "main bot is never a source"}
    key = ",".join(wanted)
    pool = await sv._pool()
    try:
        async with pool.acquire() as c0:
            await _ensure(c0)
            if await c0.fetchval("SELECT 1 FROM clone_table_moves WHERE guild_id=$1 AND from_clone=$2 AND to_clone=$3 AND tables=$4 "
                                 "AND status='done'", g, old, new, key):
                return {"status": "skipped", "why": "already done"}
            st = await tk.get_approval_state()
            if st["paused"]:
                return {"status": "skipped", "why": "clone operations are paused"}
            await sv._ensure(c0)
            if await c0.fetchval("SELECT 1 FROM clone_takeover_holds WHERE guild_id=$1 AND from_clone=$2", g, old):
                return {"status": "skipped", "why": "server is on hold"}
            ctx = await sv._replacement_context(c0, g, new)
            checks = sv.preflight_checks(replacement_row=ctx["row"], replacement_state=ctx["state"], installed=ctx["installed"],
                                         db_ok=ctx["db_ok"])
            if not sv.preflight_passed(checks):
                bad = ", ".join(c["name"] for c in checks if c["status"] == sv.FAIL)
                return {"status": "skipped", "why": f"replacement not ready ({bad}); will retry on the next deploy"}
            await cq.quiet(c0, g, old, new)
        await cq.refresh(new)
        await asyncio.sleep(settle)
        async with sv._long(pool) as conn:
            await ct._ensure(conn)
            all_tables, _ = await ct.discover_tables(conn)
            tables = [t for t in wanted if t in all_tables]
            if not tables:
                raise RuntimeError("none of the requested tables are movable: " + key)
            run_key = f"tm-{g}-{old}-{new}-{uuid.uuid4().hex[:10]}"
            last = ""
            for attempt in range(1, ATTEMPTS + 1):
                try:
                    await cp.report(g, old, 0, len(tables), tables[0])          # dashboard: deep-blue "in progress"
                    await sv.backup_guild(conn, dict.fromkeys(tables, 0), g, old, new, run_key)
                    await sv.backup_destination(conn, dict.fromkeys(tables, 0), g, new, run_key)

                    async def on_table(i, total, t):
                        await cp.report(g, old, i, total, t)

                    async with conn.transaction():
                        await conn.execute("SET LOCAL lock_timeout = '12s'")
                        planned = await ct.plan_guild(conn, tables, g, old)
                        res = await ct.transfer_guild(conn, tables, g, old, new, on_table=on_table, run_key=run_key)
                        remaining = await ct.plan_guild(conn, tables, g, old)
                        after = await ct.plan_guild(conn, tables, g, new)
                        v = sv.verify_transfer(planned, res, remaining, after)
                        if not v["verified"]:
                            raise sv._Abort()
                    break
                except sv._Abort:
                    last = "not verified; the move was undone"
                    break
                except Exception as e:
                    last = f"{e.__class__.__name__}: {e}"[:400]
                    logger.warning("[table-move] attempt %s for guild %s failed: %s", attempt, g, last)
                    res, v, planned = None, None, {}
                    await asyncio.sleep(3 * attempt)
            if res is None or not v or not v["verified"]:
                facts = {"tables": key, "status": "failed", "reason": last or "unknown"}
                await ct.log_run(conn, g, old, new, "failed", None, f"table move failed: {last}"[:300], 0)
                await _record(conn, g, old, new, wanted, "failed", 0, facts)
                await tk._log(conn, "table_move_failed", 0, {"guild_id": g, "from": old, "to": new, **facts})
                await cp.report(g, old, len(tables), len(tables))
                await lr.post(f"table move failed {g}", lr.format_report(
                    "Table move NOT done; these tables will be reset on the new bot and the rest of the server moved", g, old, new,
                    {"tables": key, "reason": last or "unknown"}, res or {}))
            if res is None or not v or not v["verified"]:
                if await _finish_server(g, old, new):       # the takeover reset the stuck tables and moved everything else
                    await _record(conn, g, old, new, wanted, "done", 0, {"tables": key, "reset": True, "reason": last})
                    return {"status": "reset", "why": last}
                return {"status": "failed", "why": last}
            await ct.log_run(conn, g, old, new, "moved", res, f"table move: {key}"[:300], 0)
            await _record(conn, g, old, new, wanted, "done", v["moved"], {"tables": key, "moved": res["moved"], "replaced": res["replaced"]})
            await tk._log(conn, "table_move", 0, {"guild_id": g, "from": old, "to": new, "tables": key, **v})
            await cp.report(g, old, len(tables), len(tables))
        await lr.post(f"table move ok {g}", lr.format_report(
            "Table move SUCCEEDED (verified)", g, old, new,
            {"tables": key, "planned": v["planned"], "moved": v["moved"], "replaced": v["replaced"], "merged": v["merged"]}, res))
        await _finish_server(g, old, new)
        return {"status": "done", "moved": v["moved"]}
    except Exception as e:
        logger.exception("[table-move] guild %s crashed", g)
        try:
            async with pool.acquire() as c:
                await cq.unquiet(c, g, old)
            await lr.post(f"table move crashed {g}", f"Table move could not run\nServer: {g}   Clone #{old} -> #{new}\n{e.__class__.__name__}: {e}"[:1500])
        except Exception:
            pass
        return {"status": "failed", "why": str(e)}


async def _finish_server(g: int, old: int, new: int) -> bool:
    """Hand the rest of the server to the normal verified takeover (old stays quiet until then so it cannot recreate default rows).
    Anything that is not a clean verified run releases the old clone so it carries on."""
    from modules import clone_quiet as cq, clone_server_takeover as sv
    pool = await sv._pool()
    try:
        r = await sv.execute_server(g, old, 0, automatic=True)
        if "verification" in r and not r["ok"] and not r.get("aborted"):
            await sv.rollback(g, old, 0)
        if not r.get("ok"):
            async with pool.acquire() as c:
                await cq.unquiet(c, g, old)
        return bool(r.get("ok"))
    except Exception:
        logger.exception("[table-move] full takeover after table move failed for guild %s", g)
        async with pool.acquire() as c:
            await cq.unquiet(c, g, old)
        return False


async def run_once(bot, delay: float = START_DELAY) -> None:
    """Called from the main bot's background jobs after a deploy. Does nothing on a clone."""
    from modules import main_bot_guard as mb
    if not primary_bot.is_primary(getattr(bot, "clone_id", None)):
        return
    await asyncio.sleep(delay)
    for g, o, n, tables in parse_moves(os.environ.get("CLONE_TABLE_MOVES", DEFAULT_MOVES)):
        r = await run_move(g, o, n, tables)
        logger.info("[table-move] guild %s %s->%s: %s", g, o, n, r)

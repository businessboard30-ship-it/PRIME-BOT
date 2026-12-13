"""Command usage tracking for the owner panel ("Top commands" screen).

Every slash / context-menu command run is counted in memory (record) and flushed to command_usage_daily once a
minute (flush). Counts only: no user ids, no message content. guild_id 0 means the command ran in a DM.
Reads (collect) flush first so the screen is never a minute behind. See database/migrations/103_command_usage.sql.
"""
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

RETAIN_DAYS = 120          # rows older than this are deleted by prune()
RANGES = {"today": 1, "7d": 7, "30d": 30, "90d": 90}
_TOP_COMMANDS = 10
_TOP_SERVERS = 5
_MAX_BUFFER_KEYS = 20000   # safety cap if the database stays down for a long time
_SPARK = "▁▂▃▄▅▆▇█"

# (day, command, guild_id, clone_key) -> [uses, errors]
_buffer: Dict[Tuple[date, str, int, int], List[int]] = {}


def _today() -> date:
    return datetime.now(timezone.utc).date()


def command_name(command) -> str:
    """Stable lowercase name such as 'aichat' or 'admin panel'; '' if there is none."""
    if command is None:
        return ""
    name = getattr(command, "qualified_name", None) or getattr(command, "name", None) or ""
    return str(name).strip().lower()[:100]


def record(command, guild_id: Optional[int], clone_id: Optional[int] = None, ok: bool = True) -> None:
    """Count one command run. Never raises: tracking must not be able to break a command."""
    try:
        name = command if isinstance(command, str) else command_name(command)
        if not name:
            return
        key = (_today(), name, int(guild_id or 0), -1 if clone_id is None else int(clone_id))
        if key not in _buffer and len(_buffer) >= _MAX_BUFFER_KEYS:
            return
        row = _buffer.setdefault(key, [0, 0])
        row[0] += 1
        if not ok:
            row[1] += 1
    except Exception:
        logger.debug("[command-usage] record skipped", exc_info=True)


# command -> [exception class, short scrubbed message, count since this process started, last seen (epoch seconds)].
# Lives in memory only (cleared on restart); the panel shows it under the crash counts so a crash has a cause.
_last_errors: Dict[str, list] = {}
_MAX_ERROR_KEYS = 200
_ID_RE = re.compile(r"\d{15,}")


def record_error(command, exc) -> None:
    """Remember what a crashed command raised: class + a short message with long numbers (ids) removed. Never raises."""
    try:
        name = command if isinstance(command, str) else command_name(command)
        if not name or exc is None:
            return
        msg = _ID_RE.sub("#", str(exc)).replace("`", "'").replace("\n", " ")[:120]
        row = _last_errors.get(name)
        if row is None and len(_last_errors) >= _MAX_ERROR_KEYS:
            return
        _last_errors[name] = [type(exc).__name__, msg, (row[2] if row else 0) + 1, time.time()]
    except Exception:
        logger.debug("[command-usage] record_error skipped", exc_info=True)


def recent_errors(limit: int = 6) -> List[Tuple[str, str, str, int, float]]:
    """Newest first: (command, exception class, message, count, last seen)."""
    rows = sorted(((c, r[0], r[1], r[2], r[3]) for c, r in _last_errors.items()), key=lambda x: -x[4])
    return rows[:limit]


def pending() -> int:
    return len(_buffer)


async def _pool():
    from database import get_pool
    return await get_pool()


async def flush() -> int:
    """Write the buffered counts to the database. Returns rows written; on failure the counts are kept for next time."""
    global _buffer
    if not _buffer:
        return 0
    batch, _buffer = _buffer, {}
    rows = [(d, cmd, gid, ck, u, e) for (d, cmd, gid, ck), (u, e) in batch.items()]
    try:
        pool = await _pool()
        async with pool.acquire() as c:
            await c.executemany(
                "INSERT INTO command_usage_daily (day, command, guild_id, clone_key, uses, errors) "
                "VALUES ($1, $2, $3, $4, $5, $6) "
                "ON CONFLICT (day, command, guild_id, clone_key) DO UPDATE SET "
                "uses = command_usage_daily.uses + EXCLUDED.uses, "
                "errors = command_usage_daily.errors + EXCLUDED.errors", rows)
        return len(rows)
    except Exception:
        logger.warning("[command-usage] flush failed, keeping %d rows for the next try", len(rows), exc_info=True)
        for key, (u, e) in batch.items():       # merge back with anything recorded while we were writing
            cur = _buffer.setdefault(key, [0, 0])
            cur[0] += u
            cur[1] += e
        return 0


async def prune(keep_days: int = RETAIN_DAYS) -> None:
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute("DELETE FROM command_usage_daily WHERE day < $1", _today() - timedelta(days=keep_days))


def rising(today: Dict[str, int], prev_avg: Dict[str, float], min_uses: int = 10, limit: int = 3) -> List[Tuple[str, int, float]]:
    """Commands used far more today than their average over the 7 days before. -> [(command, today, avg)], biggest jump first.
    avg 0 means the command is new this week."""
    out = []
    for cmd, n in today.items():
        avg = float(prev_avg.get(cmd, 0.0))
        if n >= min_uses and n >= 2 * avg:
            out.append((cmd, int(n), avg))
    out.sort(key=lambda r: (r[1] - r[2], r[1]), reverse=True)
    return out[:limit]


def sparkline(values: Iterable[int]) -> str:
    vals = [max(0, int(v)) for v in values]
    if not vals:
        return ""
    top = max(vals)
    if top == 0:
        return _SPARK[0] * len(vals)
    return "".join(_SPARK[min(len(_SPARK) - 1, int(v / top * (len(_SPARK) - 1) + 0.5))] for v in vals)


async def collect(days: int = 7) -> Dict:
    """Everything the screen shows for the last `days` UTC days (1 = today)."""
    await flush()
    today = _today()
    since = today - timedelta(days=max(1, days) - 1)
    pool = await _pool()
    async with pool.acquire() as c:
        tot = await c.fetchrow(
            "SELECT COALESCE(SUM(uses), 0) AS uses, COALESCE(SUM(errors), 0) AS errors, "
            "COUNT(DISTINCT command) AS commands, "
            "COUNT(DISTINCT guild_id) FILTER (WHERE guild_id <> 0) AS servers, "
            "COALESCE(SUM(uses) FILTER (WHERE guild_id = 0), 0) AS dm "
            "FROM command_usage_daily WHERE day >= $1", since)
        top = await c.fetch(
            "SELECT command, SUM(uses) AS u, SUM(errors) AS e, COUNT(DISTINCT guild_id) FILTER (WHERE guild_id <> 0) AS s "
            "FROM command_usage_daily WHERE day >= $1 GROUP BY command ORDER BY u DESC, command LIMIT $2",
            since, _TOP_COMMANDS)
        used = await c.fetch("SELECT DISTINCT command FROM command_usage_daily WHERE day >= $1", since)
        servers = await c.fetch(
            "SELECT guild_id, SUM(uses) AS u FROM command_usage_daily WHERE day >= $1 AND guild_id <> 0 "
            "GROUP BY guild_id ORDER BY u DESC LIMIT $2", since, _TOP_SERVERS)
        daily = await c.fetch(
            "SELECT day, SUM(uses) AS u FROM command_usage_daily WHERE day >= $1 GROUP BY day", since)
        t_rows = await c.fetch("SELECT command, SUM(uses) AS u FROM command_usage_daily WHERE day = $1 GROUP BY command", today)
        p_rows = await c.fetch(
            "SELECT command, SUM(uses) AS u FROM command_usage_daily WHERE day >= $1 AND day < $2 GROUP BY command",
            today - timedelta(days=7), today)
    by_day = {r["day"]: int(r["u"]) for r in daily}
    span = min(max(1, days), 30)
    trend = [by_day.get(today - timedelta(days=span - 1 - i), 0) for i in range(span)]
    return {
        "days": days,
        "uses": int(tot["uses"]), "errors": int(tot["errors"]), "commands": int(tot["commands"]),
        "servers": int(tot["servers"]), "dm": int(tot["dm"]),
        "top": [(r["command"], int(r["u"]), int(r["e"]), int(r["s"])) for r in top],
        "used": {r["command"] for r in used},
        "top_servers": [(int(r["guild_id"]), int(r["u"])) for r in servers],
        "trend": trend,
        "rising": rising({r["command"]: int(r["u"]) for r in t_rows}, {r["command"]: float(r["u"]) / 7.0 for r in p_rows}),
    }


def render(stats: Dict, name_of, label: str, registered: Optional[Iterable[str]] = None) -> List[str]:
    """Panel text. name_of(guild_id) -> server name or ''. registered = names of every command the bot has (optional)."""
    uses, errors = stats["uses"], stats["errors"]
    if not uses:
        return [f"**{label}:** no commands recorded yet.",
                "-# Tracking started with this update, so the numbers fill in as people use the bot."]
    rate = f" · {errors:,} crashed ({errors / uses * 100:.1f}%)" if errors else " · no crashes"
    where = f"{stats['servers']:,} servers" + (f" + {stats['dm']:,} runs in DMs" if stats["dm"] else "")
    lines = [f"**{label}:** {uses:,} command runs{rate}", f"{stats['commands']:,} different commands · {where}"]
    if stats["days"] > 1 and any(stats["trend"]):
        lines.append(f"`{sparkline(stats['trend'])}` daily runs, last {len(stats['trend'])} days (oldest → today)")
    lines += ["", "**Most used commands**"]
    for n, (cmd, u, e, s) in enumerate(stats["top"], 1):
        bits = [f"{u / uses * 100:.0f}%"]
        if s:
            bits.append(f"{s:,} servers")
        if e:
            bits.append(f"{e:,} crashed")
        lines.append(f"{n}. `/{cmd}` — {u:,} ({' · '.join(bits)})")
    crashes = recent_errors()
    if crashes:
        lines += ["", "**Recent crash causes** (since the last restart)"]
        for cmd, cls, msg, n, _ts in crashes:
            lines.append(f"• `/{cmd}` ×{n} — `{cls}`" + (f": {msg}" if msg else ""))
    if stats["rising"]:
        lines += ["", "**Rising today**"]
        for cmd, today_n, avg in stats["rising"]:
            lines.append(f"▲ `/{cmd}` — {today_n:,} today, " + ("new this week" if avg == 0 else f"usually ~{avg:,.0f}/day"))
    if stats["top_servers"]:
        lines += ["", "**Busiest servers**"]
        for n, (gid, u) in enumerate(stats["top_servers"], 1):
            name = (name_of(gid) or "").strip()
            lines.append(f"{n}. **{name[:40]}** `{gid}` — {u:,}" if name else f"{n}. `{gid}` — {u:,}")
    if registered is not None:
        names = sorted({str(r).lower() for r in registered})
        unused = [n for n in names if n not in stats["used"]]
        if names and unused:
            shown = ", ".join(f"`/{n}`" for n in unused[:8])
            more = f" +{len(unused) - 8} more" if len(unused) > 8 else ""
            lines += ["", f"**Not used in this window:** {len(unused)} of {len(names)} commands — {shown}{more}"]
    lines.append("-# Counts every slash and context-menu command on the main bot and clones (UTC days). Counts only: no user "
                 f"ids or message text are kept, and rows older than {RETAIN_DAYS} days are deleted.")
    return lines

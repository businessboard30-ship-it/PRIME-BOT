"""Post clone-transfer failures, rollbacks and test results to the shared #bot-logs channel (support server).

Delivery reuses api.cron_error_alerts.deliver (webhook, then channel + bot token), so it works from the API and from the bot
process. Never raises and never blocks a transfer for long: a failed post is only logged.
"""
import asyncio
import logging
from typing import Any, Dict, Iterable, List

logger = logging.getLogger(__name__)
LABEL = "CLONE TRANSFER"
MAX_PROBLEMS = 40


def format_problems(problems: Iterable[dict]) -> List[str]:
    out = []
    for x in list(problems or [])[:MAX_PROBLEMS]:
        key = x.get("key")
        out.append(f"- {x.get('table') or '?'} | {x.get('constraint') or '-'} | {key if key else '-'} | "
                   f"{str(x.get('reason') or 'no reason recorded')[:220]}")
    return out


def format_report(title: str, guild_id: int, old: int, new: Any, facts: Dict[str, Any], result: Dict[str, Any]) -> str:
    lines = [title, f"Server: {guild_id}   Clone #{old} -> #{new}"]
    lines.append("  ".join(f"{k}: {v}" for k, v in facts.items() if v is not None))
    for name in ("skipped", "failed"):
        tables = result.get(name) or result.get(f"{name}_tables") or {}
        if tables:
            lines.append(f"{name.title()} tables: " + ", ".join(f"{t} ({n})" if isinstance(n, int) else f"{t} ({n})" for t, n in tables.items()))
    if result.get("retries"):
        lines.append("Lock timeouts survived by retrying: " + ", ".join(f"{t} ({n}x)" for t, n in result["retries"].items()))
    problems = format_problems(result.get("problems"))
    if problems:
        lines.append("Problems (table | constraint | record | reason):")
        lines += problems
        extra = len(result.get("problems") or []) - len(problems)
        if extra > 0:
            lines.append(f"...and {extra} more")
    elif result.get("skipped") or result.get("skipped_tables") or result.get("failed") or result.get("failed_tables"):
        lines.append("No row-level reason was recorded for this run.")
    return "\n".join(lines)


async def post(source: str, text: str) -> None:
    try:
        from api.cron_error_alerts import deliver
        from modules import clone_feed_store
        # the dedicated #clone-logs channel first; if it is not set up or fails, deliver() falls back to #cron-logs, then #bot-logs
        res = await asyncio.wait_for(deliver(source, text, LABEL, primary=("clone_feed", clone_feed_store)), timeout=12)
        if not res.get("ok"):
            logger.warning("[clone-log] could not post to the support server: %s", res.get("attempts"))
    except Exception:
        logger.warning("[clone-log] could not post to the support server", exc_info=True)

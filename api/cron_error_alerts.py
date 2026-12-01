"""Send cron/broadcast failures to PRIME-BOT's shared private log channel.

The API service reads the same database-backed log destination as the main bot,
so it does not need a duplicated LOG_CHANNEL_ID environment variable. Errors are
never sent as owner DMs.
"""
import logging
import re
import time
import traceback
from datetime import datetime, timezone

import aiohttp

from config import CRON_SECRET, DISCORD_BOT_TOKEN
from modules import log_feed_store

logger = logging.getLogger(__name__)
DISCORD_API = "https://discord.com/api/v10"
_ALERT_COOLDOWN_SECONDS = 600
_last_alert_at = {}


def _redact(value: str) -> str:
    value = str(value or "")
    for secret in (CRON_SECRET, DISCORD_BOT_TOKEN):
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"(?i)(authorization\\s*[:=]\\s*bearer\\s+)\\S+", r"\\1[REDACTED]", value)
    value = re.sub(r"(?i)(token|secret|password)(\\s*[:=]\\s*)[^\\s,;]+", r"\\1\\2[REDACTED]", value)
    value = re.sub(
        r"(?<![A-Za-z0-9])([A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{5,}\\.[A-Za-z0-9_-]{20,})(?![A-Za-z0-9])",
        "[REDACTED_DISCORD_TOKEN]", value,
    )
    return value


def build_error_dm(source: str, exc: BaseException, context: str = "") -> str:
    """Build the diagnostic body (name retained for compatibility with existing tests)."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    message = _redact(f"{type(exc).__name__}: {exc}")
    trace = _redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))).strip()
    header = f"🚨 PRIME-BOT cron/broadcast error\\nTask: {source}\\nTime: {stamp}"
    if context:
        header += f"\\nContext: {_redact(context)}"
    body = f"{header}\\nExact error: {message}\\nTraceback:\\n{trace or '(traceback unavailable)'}"
    if len(body) > 1900:
        fixed = f"{header}\\nExact error: {message}\\nTraceback:\\n"
        body = fixed + "…(traceback truncated)…\\n" + body[-max(0, 1900 - len(fixed) - 28):]
    return body[:1900]


async def _post_owner_log(session, source, content):
    """Post to the exact shared log destination configured by the main bot."""
    channel_id, webhook_url = await log_feed_store.get(force=True)
    chunks = [content[i:i + 1700] for i in range(0, len(content), 1700)] or ["(empty error report)"]
    if webhook_url:
        for index, chunk in enumerate(chunks, 1):
            message = f"[PRIME-BOT CRON ERROR] {source} ({index}/{len(chunks)})\\n{chunk}"
            async with session.post(webhook_url, json={"content": message[:1990], "allowed_mentions": {"parse": []}}) as response:
                if response.status not in (200, 204):
                    logger.error("Shared owner log webhook failed: HTTP %s %s", response.status, (await response.text())[:300])
                    return False
        return True

    # Fallback for older installations where only the channel ID is stored.
    if channel_id and DISCORD_BOT_TOKEN:
        headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
        for index, chunk in enumerate(chunks, 1):
            message = f"[PRIME-BOT CRON ERROR] {source} ({index}/{len(chunks)})\\n{chunk}"
            async with session.post(
                f"{DISCORD_API}/channels/{channel_id}/messages",
                headers=headers,
                json={"content": message[:1990], "allowed_mentions": {"parse": []}},
            ) as response:
                if response.status not in (200, 201):
                    logger.error("Shared owner log channel post failed: HTTP %s %s", response.status, (await response.text())[:300])
                    return False
        return True

    logger.error("Cron error could not be delivered: shared bot log channel is not configured in bot_log_feed")
    return False


async def notify_owner_error(source: str, exc: BaseException, context: str = "",
                             dedupe_key: str = "") -> None:
    """Send a redacted full traceback to the shared owner log channel; never DM."""
    key = dedupe_key or f"{source}:{type(exc).__name__}:{str(exc)[:160]}"
    now = time.monotonic()
    if now - _last_alert_at.get(key, 0) < _ALERT_COOLDOWN_SECONDS:
        return
    _last_alert_at[key] = now

    full_trace = _redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))).strip()
    log_content = (
        f"Task: {source}\\nTime: {datetime.now(timezone.utc).isoformat()}\\n"
        f"Exact error: {type(exc).__name__}: {_redact(str(exc))}\\n"
        f"Context: {_redact(context)}\\n\\nFULL TRACEBACK\\n{full_trace or '(traceback unavailable)'}"
    )
    timeout = aiohttp.ClientTimeout(total=15)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            await _post_owner_log(session, source, log_content)
    except Exception:
        logger.exception("Failed to post cron traceback to shared owner log channel for %s", source)

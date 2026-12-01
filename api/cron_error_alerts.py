"""Private owner DMs for actionable cron/broadcast failures.

Never include request bodies, job payloads, or local variables. Exception messages
and tracebacks are retained for diagnosis, with configured credentials redacted.
"""
import logging
import os
import re
import time
import traceback
from datetime import datetime, timezone

import aiohttp

from config import CRON_SECRET, DISCORD_BOT_TOKEN, DISCORD_OWNER_BROADCAST_IDS

logger = logging.getLogger(__name__)
DISCORD_API = "https://discord.com/api/v10"
_ALERT_COOLDOWN_SECONDS = 600
_last_alert_at = {}


def _redact(value: str) -> str:
    value = str(value or "")
    for secret in (CRON_SECRET, DISCORD_BOT_TOKEN):
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)(token|secret|password)(\s*[:=]\s*)[^\s,;]+", r"\1\2[REDACTED]", value)
    value = re.sub(
        r"(?<![A-Za-z0-9])([A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{20,})(?![A-Za-z0-9])",
        "[REDACTED_DISCORD_TOKEN]", value,
    )
    return value


def build_error_dm(source: str, exc: BaseException, context: str = "") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    message = _redact(f"{type(exc).__name__}: {exc}")
    trace = _redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))).strip()
    header = f"🚨 PRIME-BOT cron/broadcast error\nTask: {source}\nTime: {stamp}"
    if context:
        header += f"\nContext: {_redact(context)}"
    body = f"{header}\nExact error: {message}\nTraceback:\n{trace or '(traceback unavailable)'}"
    # Discord message limit is 2,000 chars. Keep the exception and traceback tail.
    if len(body) > 1900:
        fixed = f"{header}\nExact error: {message}\nTraceback:\n"
        body = fixed + "…(traceback truncated)…\n" + body[-max(0, 1900 - len(fixed) - 28):]
    return body[:1900]



async def _post_owner_log(session, headers, source, content):
    """Post the full redacted traceback to the private owner log channel."""
    channel_id = (os.getenv("LOG_CHANNEL_ID") or "").strip()
    if not channel_id.isdigit():
        logger.warning("Owner error log channel unavailable: LOG_CHANNEL_ID is not set on this service")
        return
    chunks = [content[i:i + 1800] for i in range(0, len(content), 1800)]
    for index, chunk in enumerate(chunks, 1):
        message = f"[PRIME-BOT CRON ERROR] {source} ({index}/{len(chunks)})\n{chunk}"
        async with session.post(
            f"{DISCORD_API}/channels/{channel_id}/messages",
            headers=headers,
            json={"content": message[:1990]},
        ) as response:
            if response.status not in (200, 201):
                logger.error("Owner log channel post failed: HTTP %s %s",
                             response.status, (await response.text())[:300])
                return


async def notify_owner_error(source: str, exc: BaseException, context: str = "",
                             dedupe_key: str = "") -> None:
    """DM configured owners; failures here are logged and never mask the cron error."""
    key = dedupe_key or f"{source}:{type(exc).__name__}:{str(exc)[:160]}"
    now = time.monotonic()
    if now - _last_alert_at.get(key, 0) < _ALERT_COOLDOWN_SECONDS:
        return
    _last_alert_at[key] = now

    if not DISCORD_BOT_TOKEN or not DISCORD_OWNER_BROADCAST_IDS:
        logger.error("Owner error DM is not configured (missing bot token or owner IDs)")
        return

    content = build_error_dm(source, exc, context)
    full_trace = _redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))).strip()
    log_content = (
        f"Task: {source}\nTime: {datetime.now(timezone.utc).isoformat()}\n"
        f"Exact error: {type(exc).__name__}: {_redact(str(exc))}\n"
        f"Context: {_redact(context)}\n\nFULL TRACEBACK\n{full_trace or '(traceback unavailable)'}"
    )
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
            try:
                await _post_owner_log(session, headers, source, log_content)
            except Exception:
                logger.exception("Failed to post cron traceback to owner log channel")
            for owner_id in DISCORD_OWNER_BROADCAST_IDS:
                try:
                    async with session.post(
                        f"{DISCORD_API}/users/@me/channels",
                        headers=headers,
                        json={"recipient_id": int(owner_id)},
                    ) as response:
                        if response.status not in (200, 201):
                            logger.error("Could not open owner error-DM channel: HTTP %s", response.status)
                            continue
                        channel = await response.json()
                    async with session.post(
                        f"{DISCORD_API}/channels/{channel['id']}/messages",
                        headers=headers,
                        json={"content": content},
                    ) as response:
                        if response.status not in (200, 201):
                            logger.error("Could not send owner error DM: HTTP %s", response.status)
                except Exception:
                    logger.exception("Failed to DM owner about %s", source)
    except Exception:
        logger.exception("Owner error notification failed for %s", source)

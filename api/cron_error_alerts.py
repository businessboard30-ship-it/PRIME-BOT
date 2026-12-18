"""Report cron/broadcast/background failures to PRIME-BOT's shared #bot-logs channel. Never DMs anyone.

Delivery tries every available route in order and records WHY each one failed, so a silent miss is impossible:
  1. the shared webhook stored in bot_log_feed (database)
  2. the shared channel id in bot_log_feed + DISCORD_BOT_TOKEN
  3. LOG_CHANNEL_ID env + DISCORD_BOT_TOKEN
  4. LOG_WEBHOOK_URL env (optional last-resort webhook that needs no database)
A failed delivery is logged at ERROR with the per-route reasons and is NOT put on cooldown, so the next failure retries.
"""
import asyncio
import logging
import os
import re
import threading
import time
import traceback
from datetime import datetime, timezone

import aiohttp

from config import CRON_SECRET, DISCORD_BOT_TOKEN
from modules import cron_feed_store, log_feed_store

logger = logging.getLogger(__name__)
DISCORD_API = "https://discord.com/api/v10"
_ALERT_COOLDOWN_SECONDS = 600
_MAX_CHUNKS = 8
_last_alert_at = {}


def _redact(value) -> str:
    value = str(value or "")
    secrets = (CRON_SECRET, DISCORD_BOT_TOKEN, os.getenv("LOG_WEBHOOK_URL") or "")
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+", "[REDACTED_WEBHOOK]", value)
    value = re.sub(r"(?i)(authorization\s*[:=]\s*(?:bearer|bot)\s+)\S+", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)(token|secret|password)(\s*[:=]\s*)[^\s,;]+", r"\1\2[REDACTED]", value)
    value = re.sub(r"(?<![A-Za-z0-9])([A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{20,})(?![A-Za-z0-9])",
                   "[REDACTED_DISCORD_TOKEN]", value)
    value = re.sub(r"\bgh[pousr]_[A-Za-z0-9]{20,}", "[REDACTED_GITHUB_TOKEN]", value)
    return value


def build_report(source: str, exc: BaseException, context: str = "") -> str:
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
    return _redact(
        f"Task: {source}\nTime: {datetime.now(timezone.utc).isoformat()}\n"
        f"Exact error: {type(exc).__name__}: {exc}\nContext: {context or '-'}\n\nFULL TRACEBACK\n{trace or '(unavailable)'}")


def build_error_dm(source: str, exc: BaseException, context: str = "") -> str:
    """Kept for compatibility with older callers/tests."""
    return build_report(source, exc, context)[:1900]


def _chunks(source: str, text: str, label: str = "CRON ERROR"):
    pieces = [text[i:i + 1700] for i in range(0, len(text), 1700)] or ["(empty report)"]
    if len(pieces) > _MAX_CHUNKS:      # keep the start (error) and the end (innermost frames)
        pieces = pieces[:2] + ["…(middle of traceback omitted)…"] + pieces[-(_MAX_CHUNKS - 3):]
    total = len(pieces)
    return [f"🚨 [PRIME-BOT {label}] {source} ({i}/{total})\n```\n{p.replace('```', chr(39) * 3)}\n```"[:1990]
            for i, p in enumerate(pieces, 1)]


async def _post_all(session, url, headers, messages, ok_codes):
    for msg in messages:
        async with session.post(url, headers=headers,
                                json={"content": msg, "allowed_mentions": {"parse": []}}) as r:
            if r.status not in ok_codes:
                return f"HTTP {r.status}: {(await r.text())[:200]}"
    return None


async def deliver(source: str, text: str, label: str = "CRON ERROR", primary=None) -> dict:
    """Try every route. Returns {"ok": bool, "via": str|None, "attempts": {route: reason}}. Never raises."""
    attempts, messages = {}, _chunks(source, text, label)
    feeds = []   # (name, channel_id, webhook_url): the dedicated #cron-logs first, then the shared #bot-logs
    for name, store in (((primary,) if primary else ()) + (("cron_feed", cron_feed_store), ("bot_log_feed", log_feed_store))):
        try:
            cid, url = await store.get_strict()
            if cid or url:
                feeds.append((name, cid, url))
            else:
                attempts[name] = "not set up yet (the main bot creates it when it is online)"
        except Exception as exc:
            attempts[name] = f"database read failed: {type(exc).__name__}: {exc}"
    env_cid = (os.getenv("LOG_CHANNEL_ID") or "").strip()
    routes = []
    bot_headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
    for name, cid, url in feeds:
        if url:
            routes.append((f"{name}_webhook", url, {}, (200, 204)))
        if cid and DISCORD_BOT_TOKEN:
            routes.append((f"{name}_channel", f"{DISCORD_API}/channels/{cid}/messages", bot_headers, (200, 201)))
        elif cid:
            attempts[f"{name}_channel"] = "DISCORD_BOT_TOKEN is not set on this service"
    if env_cid.isdigit() and DISCORD_BOT_TOKEN:
        routes.append(("env_channel", f"{DISCORD_API}/channels/{env_cid}/messages", bot_headers, (200, 201)))
    if os.getenv("LOG_WEBHOOK_URL"):
        routes.append(("env_webhook", os.getenv("LOG_WEBHOOK_URL"), {}, (200, 204)))
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            for label, url, headers, ok in routes:
                try:
                    err = await _post_all(session, url, headers, messages, ok)
                except Exception as exc:
                    err = f"{type(exc).__name__}: {exc}"
                if err is None:
                    return {"ok": True, "via": label, "attempts": attempts}
                attempts[label] = _redact(err)
    except Exception as exc:
        attempts["session"] = f"{type(exc).__name__}: {exc}"
    if not routes:
        attempts["routes"] = "no delivery route configured"
    logger.error("CRON ERROR REPORT NOT DELIVERED for %s. Routes: %s | Original: %s", source, attempts, _redact(text)[:600])
    return {"ok": False, "via": None, "attempts": attempts}


async def notify_owner_error(source: str, exc: BaseException, context: str = "", dedupe_key: str = "",
                             force: bool = False) -> dict:
    """Post the exact exception + full redacted traceback to #bot-logs. Name kept for existing callers. Never raises."""
    try:
        key = dedupe_key or f"{source}:{type(exc).__name__}:{str(exc)[:160]}"
        now = time.monotonic()
        if not force and now - _last_alert_at.get(key, -1e9) < _ALERT_COOLDOWN_SECONDS:
            return {"ok": True, "via": "suppressed_duplicate", "attempts": {}}
        result = await deliver(source, build_report(source, exc, context))
        if result["ok"]:
            _last_alert_at[key] = now          # cooldown only after a real delivery
        return result
    except Exception:
        logger.exception("notify_owner_error itself failed for %s", source)
        return {"ok": False, "via": None, "attempts": {"internal": "notify_owner_error crashed"}}


def report_sync(source: str, exc: BaseException, context: str = "", dedupe_key: str = "") -> dict:
    """Safe from any synchronous handler, with or without a running event loop. Never raises."""
    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(notify_owner_error(source, exc, context, dedupe_key))
        box = {}
        t = threading.Thread(target=lambda: box.update(r=asyncio.run(notify_owner_error(source, exc, context, dedupe_key))))
        t.start()
        t.join(30)
        return box.get("r", {"ok": False})
    except Exception:
        logger.exception("report_sync failed for %s", source)
        return {"ok": False}


async def report_text(source: str, detail: str, force: bool = False) -> dict:
    """For failures that have no exception object (e.g. the Cloudflare worker's HTTP failures)."""
    return await notify_owner_error(source, RuntimeError(str(detail)[:3000]), context="reported from outside the API process",
                                    dedupe_key=f"ext:{source}", force=force)

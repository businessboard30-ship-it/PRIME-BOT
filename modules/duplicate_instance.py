# path: modules/duplicate_instance.py

"""
Spots a bot (a clone, or the main bot) running in TWO places at once, e.g. a clone that is both in the clone manager and in its own
Railway service. Both copies log in with the same token, so every event is handled twice (doubled welcome cards, doubled XP and so on).

Each process records itself in bot_instances (right after login and on every heartbeat). If more than one live process shows up for the
same bot, the owner(s) get ONE DM listing where each copy runs, rate limited across all processes (claim_duplicate_alert).
Best effort: nothing here may ever break the bot.
"""
import logging
import os
import secrets
import socket
import time
from datetime import datetime, timezone

import config

logger = logging.getLogger(__name__)

INSTANCE_ID = secrets.token_hex(4)          # one per process; logged by on_ready so logs and the DM line up
WINDOW_SECONDS = 12 * 60                    # the heartbeat runs every 5 minutes, so a live copy is always seen inside this
ALERT_EVERY_SECONDS = 6 * 60 * 60


def clone_key(bot) -> int:
    cid = getattr(bot, "clone_id", None)
    return 0 if cid is None else int(cid)


def host_info() -> dict:
    return {
        "service": os.environ.get("RAILWAY_SERVICE_NAME") or os.environ.get("RAILWAY_SERVICE_ID") or "",
        "host": os.environ.get("RAILWAY_REPLICA_ID") or socket.gethostname() or "",
        "pid": os.getpid(),
    }


def _age(started) -> str:
    try:
        secs = int((datetime.now(timezone.utc) - started).total_seconds())
    except Exception:
        return "?"
    if secs < 3600:
        return f"{max(secs // 60, 1)} min"
    if secs < 86400:
        return f"{secs // 3600} h"
    return f"{secs // 86400} d"


def build_message(key: int, instances: list) -> str:
    label = "The main bot" if key == 0 else f"Clone #{key}"
    lines = [f"⚠️ **{label} is running {len(instances)} times.**",
             "These copies were all live in the last 12 minutes, logged in with the same token, so every event is handled twice:", ""]
    for i in instances:
        where = " · ".join(x for x in (f"service `{i['service']}`" if i.get("service") else "", f"host `{i['host']}`" if i.get("host") else "",
                                       f"pid {i.get('pid')}", f"up {_age(i.get('started_at'))}", f"instance `{i['instance_id']}`") if x)
        lines.append(f"• {where}")
    lines.append("")
    if key:
        lines.append(f"Most likely it runs in the clone manager AND as its own service. Stop one, or add `{key}` to "
                     "`CLONE_MANAGER_EXCLUDE_IDS` on the manager service.")
    else:
        lines.append("Stop the extra copy, or scale the service to 1 replica.")
    lines.append("I'll remind you at most every 6 hours while it keeps happening.")
    return "\n".join(lines)[:1990]


async def check(bot, db) -> bool:
    """Record this process; DM the owners if another live copy of the same bot exists. True if an alert was sent."""
    try:
        key = clone_key(bot)
        info = host_info()
        await db.upsert_bot_instance(key, INSTANCE_ID, info["service"], info["host"], info["pid"])
        live = await db.live_bot_instances(key, WINDOW_SECONDS)
        if len({i["instance_id"] for i in live}) < 2:
            return False
        if not await db.claim_duplicate_alert(key, ALERT_EVERY_SECONDS):
            return False
        text = build_message(key, live)
        logger.error("[duplicate-instance] %s", text.replace("\n", " | "))
        sent = False
        for uid in sorted(getattr(config, "DASH_OWNER_IDS", None) or getattr(config, "DISCORD_CLONE_ADMIN_IDS", set())):
            try:
                user = bot.get_user(uid) or await bot.fetch_user(uid)
                await user.send(text)
                sent = True
            except Exception:
                logger.warning("[duplicate-instance] couldn't DM owner %s", uid, exc_info=True)
        return sent
    except Exception:
        logger.warning("[duplicate-instance] check failed", exc_info=True)
        return False

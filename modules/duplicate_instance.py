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
WINDOW_SECONDS = 7 * 60                     # heartbeat is every 5 min: a live copy is always inside this, while the copy that a redeploy just
                                            # replaced (its last beat is 5-10 min old by the new copy's first heartbeat) falls outside it
ALERT_EVERY_SECONDS = 6 * 60 * 60

# What this process saw of the OTHER copies on its previous check: {instance_id: last_seen}. A redeploy overlaps the old and new copy for a
# moment, but the old one stops beating. A real duplicate keeps beating, so it is only reported once its last_seen has ADVANCED since we first
# saw it (about 5 minutes later), never on a single sighting.
_seen: dict = {}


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
             "These copies were all live in the last 7 minutes, logged in with the same token, so every event is handled twice:", ""]
    for i in instances:
        where = " · ".join(x for x in (f"service `{i['service']}`" if i.get("service") else "", f"host `{i['host']}`" if i.get("host") else "",
                                       f"pid {i.get('pid')}", f"up {_age(i.get('started_at'))}", f"instance `{i['instance_id']}`") if x)
        lines.append(f"• {where}")
    lines.append("")
    services = {i.get("service") or "" for i in instances}
    hosts = {i.get("host") or "" for i in instances}
    if len(services) == 1 and len(hosts) > 1:
        name = next(iter(services))
        lines.append(f"Both copies are in the SAME service{f' (`{name}`)' if name else ''} on different replicas, so Railway is running it with more than "
                     "one replica. Open that service → Settings → Deploy → set Replicas to **1** (also check there isn't a second, still-active deployment).")
    elif key:
        lines.append(f"The copies are in different services. If one of them is the clone manager, add `{key}` to `CLONE_MANAGER_EXCLUDE_IDS` there; "
                     "otherwise stop the extra service.")
    else:
        lines.append("Stop the extra copy, or scale the service to 1 replica.")
    lines.append("I'll remind you at most every 6 hours while it keeps happening.")
    return "\n".join(lines)[:1990]


async def release(bot, db) -> None:
    """Shutting down: drop this copy's row so its replacement never mistakes it for a second copy. Best effort."""
    try:
        await db.remove_bot_instance(clone_key(bot), INSTANCE_ID)
    except Exception:
        logger.debug("[duplicate-instance] release failed", exc_info=True)


async def check(bot, db, alert: bool = True) -> bool:
    """Record this process; with alert=True, DM the owners if another live copy of the same bot exists. True if an alert was sent.
    The login-time call only records (alert=False): right after a redeploy the copy being replaced is still within the window."""
    try:
        key = clone_key(bot)
        info = host_info()
        await db.upsert_bot_instance(key, INSTANCE_ID, info["service"], info["host"], info["pid"])
        if not alert:
            return False
        live = await db.live_bot_instances(key, WINDOW_SECONDS)
        others = [i for i in live if i["instance_id"] != INSTANCE_ID]
        confirmed = any(i["instance_id"] in _seen and i["last_seen"] > _seen[i["instance_id"]] for i in others)
        _seen.clear()
        _seen.update({i["instance_id"]: i["last_seen"] for i in others})
        if not others or not confirmed:
            return False
        if not await db.claim_duplicate_alert(key, ALERT_EVERY_SECONDS):
            return False
        text = build_message(key, live)
        logger.error("[duplicate-instance] %s", text.replace("\n", " | "))
        sent = False
        if os.environ.get("DUPLICATE_ALERT_DM", "").strip().lower() not in ("1", "true", "yes", "on"):
            return False        # DM off by default: the finding is still logged above, nobody is messaged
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

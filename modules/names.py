# path: modules/names.py
"""Readable names for user IDs.

A `<@id>` mention shows as a raw number in Discord when the viewer's client has never seen that person (owner/admin
lookups, payment lists, people who left, deleted accounts). `resolve` looks the names up (cache first, one REST call
per unknown id, remembered for a while) and `label` writes "Name (`id`)", or just "`id`" when Discord can't say who it is.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, Iterable, Optional

logger = logging.getLogger(__name__)

_CACHE: Dict[int, tuple] = {}          # id -> (name or None, expires_at)
_TTL_FOUND, _TTL_MISSING = 6 * 3600, 600
_MAX_LOOKUPS = 15                       # REST calls per resolve(), so a long list can't become a rate-limit storm
_MAX_CACHE = 2000


def _clean(name: str) -> str:
    return (name or "").replace("`", "'").replace("*", "").replace("_", " ").replace("@", "").strip()[:40]


async def resolve(bot, ids: Iterable) -> Dict[int, Optional[str]]:
    """{user_id: display name or None}. Never raises."""
    out: Dict[int, Optional[str]] = {}
    now = time.monotonic()
    todo = []
    for raw in ids or []:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        if uid in out:
            continue
        user = bot.get_user(uid) if bot is not None else None
        if user is not None:
            name = _clean(getattr(user, "display_name", None) or getattr(user, "name", ""))
            out[uid] = name or None
            continue
        hit = _CACHE.get(uid)
        if hit and hit[1] > now:
            out[uid] = hit[0]
            continue
        out[uid] = None
        todo.append(uid)
    for uid in todo[:_MAX_LOOKUPS]:
        name = None
        try:
            user = await asyncio.wait_for(bot.fetch_user(uid), timeout=4)
            name = _clean(getattr(user, "display_name", None) or getattr(user, "name", "")) or None
        except Exception:
            logger.debug("[names] couldn't look up user %s", uid, exc_info=True)
        out[uid] = name
        if len(_CACHE) >= _MAX_CACHE:
            _CACHE.clear()
        _CACHE[uid] = (name, now + (_TTL_FOUND if name else _TTL_MISSING))
    return out


def label(uid, names: Optional[Dict[int, Optional[str]]] = None) -> str:
    """'Name (`id`)' when the name is known, else just '`id`'."""
    try:
        i = int(uid)
    except (TypeError, ValueError):
        return "unknown"
    name = (names or {}).get(i)
    return f"{name} (`{i}`)" if name else f"`{i}`"


async def labels(bot, ids: Iterable) -> Dict[int, str]:
    """{user_id: label} in one go."""
    ids = [i for i in (ids or [])]
    names = await resolve(bot, ids)
    return {int(i): label(i, names) for i in ids if str(i).lstrip("-").isdigit()}


_BOT = None


def set_bot(bot) -> None:
    """Called once at startup so view code that has no bot handle can still warm and read names."""
    global _BOT
    _BOT = bot


async def warm(ids: Iterable) -> None:
    """Look the names up now (async) so `tag` can write them later in sync code. Never raises."""
    if _BOT is not None:
        try:
            await resolve(_BOT, [i for i in ids or [] if i])
        except Exception:
            logger.debug("[names] warm failed", exc_info=True)


def tag(uid) -> str:
    """Sync: 'Name (`id`)' from what the bot already knows (cache or an earlier warm), else just '`id`'."""
    try:
        i = int(uid)
    except (TypeError, ValueError):
        return "unknown"
    name = None
    user = _BOT.get_user(i) if _BOT is not None else None
    if user is not None:
        name = _clean(getattr(user, "display_name", None) or getattr(user, "name", "")) or None
    elif i in _CACHE:
        name = _CACHE[i][0]
    return f"{name} (`{i}`)" if name else f"`{i}`"

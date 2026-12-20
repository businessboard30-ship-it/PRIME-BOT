"""Owner dashboard: mass-remove (kick) members from ONE server, main bot only, over Discord REST.

Safety, all enforced server-side:
  * the signed-in owner must be the server's own owner (never other people's communities);
  * a preview comes first and the kick must name the same count, or it refuses and asks for a new preview;
  * never touches bots, the server owner, the bot itself, anyone with Administrator / Kick / Ban / Manage Server,
    or anyone whose top role is not below the bot's;
  * at most MAX_KICK people per run, and the run stops at the first permission refusal.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_KICK = 100                    # per run: keeps one web request short
MAX_SCAN = 10_000                 # members read per preview
MODES = {"no_roles": None, "joined_within_hours": (1, 720), "new_accounts_days": (1, 365)}
PROTECTED_BITS = (1 << 3) | (1 << 1) | (1 << 2) | (1 << 5)     # Administrator, Kick, Ban, Manage Server
API = "https://discord.com/api/v10"


def validate(mode: str, value) -> Tuple[Optional[str], Optional[int]]:
    """(error, value). `value` is the hours/days for the two timed modes and ignored for no_roles."""
    if mode not in MODES:
        return "Pick who to remove first.", None
    rng = MODES[mode]
    if rng is None:
        return None, None
    s = str(value if value is not None else "").strip()
    if not s.isdigit() or not rng[0] <= int(s) <= rng[1]:
        return f"Give a whole number from {rng[0]} to {rng[1]}.", None
    return None, int(s)


def _created_at(user_id: int) -> datetime:
    return datetime.fromtimestamp(((user_id >> 22) + 1420070400000) / 1000, tz=timezone.utc)


def _joined(m: dict) -> Optional[datetime]:
    raw = m.get("joined_at")
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except ValueError:
        return None


def select_candidates(members: List[dict], roles: List[dict], guild_id: int, owner_id: Optional[int], bot_id: int,
                      bot_top_position: int, mode: str, value: Optional[int],
                      now: Optional[datetime] = None) -> Tuple[List[dict], int]:
    """Pure filter. Returns (people to remove, how many matched the filter but were protected)."""
    from modules import admin_inspect as ai
    now = now or datetime.now(timezone.utc)
    pos = {int(r["id"]): int(r.get("position") or 0) for r in roles}
    out, protected = [], 0
    for m in members:
        user = m.get("user") or {}
        uid = int(user.get("id") or 0)
        if not uid:
            continue
        role_ids = [int(x) for x in m.get("roles", [])]
        if mode == "no_roles":
            hit = not role_ids
        elif mode == "joined_within_hours":
            j = _joined(m)
            hit = j is not None and j >= now - timedelta(hours=value)
        else:                                                      # new_accounts_days
            hit = _created_at(uid) >= now - timedelta(days=value)
        if not hit:
            continue
        perms = ai.compute_base_permissions(guild_id, None, uid, role_ids, roles)
        top = max([pos.get(r, 0) for r in role_ids] or [0])
        if (user.get("bot") or uid == bot_id or (owner_id is not None and uid == int(owner_id))
                or perms & PROTECTED_BITS or top >= bot_top_position):
            protected += 1
            continue
        out.append({"user_id": uid, "name": user.get("global_name") or user.get("username") or str(uid)})
    return out, protected


async def _session():
    import aiohttp
    from config import DISCORD_BOT_TOKEN
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), headers={"Authorization": f"Bot {DISCORD_BOT_TOKEN}"})


async def find(guild_id: int, owner_id: Optional[int], mode: str, value: Optional[int]) -> dict:
    """Read the server and work out who matches. Never raises: {"ok": False, "message": ...} on any problem."""
    from config import DISCORD_BOT_TOKEN
    if not DISCORD_BOT_TOKEN:
        return {"ok": False, "message": "No bot token on the web process."}
    try:
        async with await _session() as ses:
            async with ses.get(f"{API}/users/@me") as r:
                if r.status != 200:
                    return {"ok": False, "message": f"Discord said {r.status}."}
                bot_id = int((await r.json())["id"])
            async with ses.get(f"{API}/guilds/{guild_id}/members/{bot_id}") as r:
                if r.status != 200:
                    return {"ok": False, "message": "The bot is not in that server."}
                bot_roles = [int(x) for x in (await r.json()).get("roles", [])]
            async with ses.get(f"{API}/guilds/{guild_id}/roles") as r:
                if r.status != 200:
                    return {"ok": False, "message": f"Discord said {r.status}."}
                roles = await r.json()
            from modules import admin_inspect as ai
            bot_bits = ai.compute_base_permissions(guild_id, owner_id, bot_id, bot_roles, roles)
            if not (bot_bits & ((1 << 1) | (1 << 3))):
                return {"ok": False, "message": "The bot doesn't have the Kick Members permission there."}
            pos = {int(r["id"]): int(r.get("position") or 0) for r in roles}
            bot_top = max([pos.get(r, 0) for r in bot_roles] or [0])
            members, after, truncated = [], "0", False
            while True:
                async with ses.get(f"{API}/guilds/{guild_id}/members", params={"limit": 1000, "after": after}) as r:
                    if r.status != 200:
                        return {"ok": False, "message": f"Couldn't read the member list (Discord said {r.status}). "
                                                       "The bot needs the Server Members intent."}
                    page = await r.json()
                members += page
                if len(page) < 1000:
                    break
                after = page[-1]["user"]["id"]
                if len(members) >= MAX_SCAN:
                    truncated = True
                    break
    except Exception:
        logger.exception("member cleanup: lookup failed")
        return {"ok": False, "message": "Couldn't reach Discord."}
    cands, protected = select_candidates(members, roles, guild_id, owner_id, bot_id, bot_top, mode, value)
    return {"ok": True, "candidates": cands, "protected": protected, "scanned": len(members), "truncated": truncated}


async def kick(guild_id: int, user_ids: List[int], reason: str) -> dict:
    """Kick the given members one by one; stops at the first permission refusal. Never raises."""
    import aiohttp
    kicked, failed, stopped = 0, 0, None
    try:
        async with await _session() as ses:
            for uid in user_ids:
                for attempt in range(3):
                    async with ses.delete(f"{API}/guilds/{guild_id}/members/{uid}", headers={"X-Audit-Log-Reason": reason[:100]}) as r:
                        if r.status in (200, 204, 404):             # 404: already gone
                            kicked += 1
                            break
                        if r.status == 429 and attempt < 2:
                            try:
                                wait = float((await r.json()).get("retry_after", 1))
                            except Exception:
                                wait = 1.0
                            await asyncio.sleep(min(wait, 5))
                            continue
                        if r.status == 403:
                            stopped = "Discord refused: the bot lacks permission for this member."
                        failed += 1
                        break
                if stopped:
                    break
                await asyncio.sleep(0.2)
    except Exception:
        logger.exception("member cleanup: kick run failed")
        stopped = "Lost the connection to Discord part-way."
    return {"kicked": kicked, "failed": failed, "stopped": stopped}

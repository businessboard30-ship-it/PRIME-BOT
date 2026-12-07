# path: modules/built_shop.py

"""
Ships inside every built bot. Lets the bot's owner sell their functions to the servers their bot is in: it asks PRIME BOT's shop API (with the
bot's own LICENSE_KEY) what is on sale, starts a checkout on the OWNER's own payment account and learns which functions a server has bought.
The buyer pays the owner directly. Nothing here holds a payment key. If the shop can't be reached the bot stays usable (it never locks a server
because of a network problem).
"""
import os
import time
from typing import Dict, List, Optional

API_BASE = ""        # filled in when the repo is built, e.g. https://example.up.railway.app/api/bot_shop

# cog file -> function key (kept in step with modules/bot_builder.py by a test)
COG_TO_FUNCTION: Dict[str, str] = {}
CACHE_SECONDS = 60
_cache: Dict[str, tuple] = {}


async def call(action: str, **fields) -> Optional[dict]:
    """The shop's JSON answer, or None if it can't be reached or refused."""
    if not API_BASE:
        return None
    import aiohttp
    body = {"action": action, "license": os.environ.get("LICENSE_KEY", ""), **fields}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.post(API_BASE, json=body) as r:
                data = await r.json(content_type=None)
                return data if isinstance(data, dict) else None
    except Exception:
        return None


async def _cached(key: str, loader):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    value = await loader()
    if value is not None:
        _cache[key] = (time.time(), value)
    return value


async def catalog() -> Optional[dict]:
    return await _cached("catalog", lambda: call("catalog"))


async def bought(guild_id: int) -> Optional[List[str]]:
    async def load():
        r = await call("entitlements", guild_id=str(guild_id))
        return r.get("functions") if r and r.get("ok") else None
    return await _cached(f"bought:{guild_id}", load)


def forget(guild_id: int) -> None:
    _cache.pop(f"bought:{guild_id}", None)


async def is_locked(guild_id: int, function_key: str) -> bool:
    """True only when the owner has put a price on this function and this server hasn't bought it. Unknown or unreachable means NOT locked."""
    cat = await catalog()
    if not cat or not cat.get("ok") or function_key not in {i["key"] for i in cat.get("items", [])}:
        return False
    owned = await bought(guild_id)
    return owned is not None and function_key not in owned


def install(bot) -> None:
    """Locks the slash commands of priced, unbought functions. The bot's own owner is never locked out."""
    import discord

    async def check(interaction: discord.Interaction) -> bool:
        cmd = interaction.command
        if cmd is None or interaction.guild is None:
            return True
        module = getattr(getattr(cmd, "binding", None), "__module__", "") or ""
        fn = COG_TO_FUNCTION.get(module.rsplit(".", 1)[-1])
        if not fn or await bot.is_owner(interaction.user):
            return True
        if await is_locked(interaction.guild.id, fn):
            msg = "This function isn't unlocked for this server yet. A server admin can buy it with /shop."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return False
        return True

    bot.tree.interaction_check = check

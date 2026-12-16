# path: modules/clone_redirect.py
"""
Clone takeover phase 4: retiring clones point users at the replacement, but ONLY when the owner has switched the
matching dashboard approval on (modules/clone_takeover.py). Nothing here moves data or makes a bot leave.

Rules, all enforced in compute_state() (pure, unit tested):
  * the main bot (clone_id None) is never redirected;
  * the replacement itself is never redirected;
  * no redirect without an invite link for the replacement;
  * slash commands follow "command_redirect", buttons/menus/modals follow "interaction_redirect", separately;
  * paused, revoked, or a changed selection turn it off (tk.usable already covers all three).

The bot reads a small in-memory state refreshed every REFRESH_SECONDS, so a hot interaction never waits on the
database. If the refresh fails the last known state is KEPT only for STALE_SECONDS, then redirecting stops
(fail open for users: an outage never strands people on a broken redirect).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional

from modules import clone_takeover as tk

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 20
STALE_SECONDS = 120
OFF: Dict[str, Any] = {"commands": False, "interactions": False, "invite": None, "replacement": None}
_state: Dict[str, Any] = dict(OFF)
_at = 0.0


def invite_url(app_id) -> Optional[str]:
    if not app_id:
        return None
    return f"https://discord.com/oauth2/authorize?client_id={int(app_id)}&permissions=8&scope=bot+applications.commands"


def compute_state(my_clone_id: Optional[int], selected: Optional[int], approvals: Dict[str, dict],
                  paused: bool, repl_app_id) -> Dict[str, Any]:
    """Pure: what THIS bot should do right now."""
    if my_clone_id is None or selected is None or my_clone_id == selected:
        return dict(OFF)
    invite = invite_url(repl_app_id)
    if invite is None:
        return dict(OFF)
    commands = tk.usable("command_redirect", approvals, selected, paused)
    interactions = tk.usable("interaction_redirect", approvals, selected, paused)
    if not (commands or interactions):
        return dict(OFF)                       # nothing approved: no invite, no replacement, nothing to say
    return {"commands": commands, "interactions": interactions, "invite": invite, "replacement": selected}


def message(invite: str) -> str:
    return ("This bot is being retired and replaced by a new one. Please add the replacement to your server and "
            f"use it from now on: {invite}")


async def refresh(my_clone_id: Optional[int]) -> Dict[str, Any]:
    global _state, _at
    if my_clone_id is None:
        _state, _at = dict(OFF), time.monotonic()
        return _state
    st = await tk.get_approval_state()
    app_id = None
    if st["selected"] is not None:
        from database import db
        row = await db.get_discord_clone(st["selected"])
        app_id = (row or {}).get("application_id") or (row or {}).get("bot_user_id")
    _state = compute_state(my_clone_id, st["selected"], st["approvals"], st["paused"], app_id)
    if _state["commands"] or _state["interactions"]:
        await load_paid(my_clone_id)
    _at = time.monotonic()
    return _state


# Servers that added a moved clone AFTER the move: they choose between the new bot and paying to keep this one.
# Servers that were already using it are never listed here and keep the plain redirect message.
_paid: set = set()
_paying: Dict[tuple, float] = {}
PAY_PREFIX = "keepclone:"
PAY_WINDOW_SECONDS = 900


async def _table(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_moved_guilds (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                       "paid BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (guild_id, clone_id))")


async def load_paid(my_clone_id: int) -> None:
    global _paid
    async with (await tk._pool()).acquire() as conn:
        await _table(conn)
        _paid = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_moved_guilds WHERE clone_id = $1 AND paid", my_clone_id)}


async def mark_paid(guild_id: int, clone_id: int) -> None:
    async with (await tk._pool()).acquire() as conn:
        await _table(conn)
        await conn.execute("INSERT INTO clone_moved_guilds (guild_id, clone_id, paid) VALUES ($1, $2, TRUE) "
                           "ON CONFLICT (guild_id, clone_id) DO UPDATE SET paid = TRUE", guild_id, clone_id)
    from modules import clone_server_takeover as sv
    async with (await tk._pool()).acquire() as conn:
        await sv._ensure(conn)
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1, $2, 0) "
                           "ON CONFLICT DO NOTHING", guild_id, clone_id)
    _paid.add(guild_id)


def choice_view(guild_id: int, invite: Optional[str] = None):
    import discord
    import config
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Add the new bot (free)", url=invite or _state["invite"]))
    view.add_item(discord.ui.Button(label=f"Keep using this bot (${config.KEEP_CLONE_FEE_USD:g})",
                                    style=discord.ButtonStyle.success, custom_id=f"{PAY_PREFIX}{guild_id}"))
    return view


async def on_join(bot, guild) -> bool:
    """True if this clone has moved and the join card replaced the normal welcome."""
    my_id = getattr(bot, "clone_id", None)
    if my_id is None:
        return False
    await refresh(my_id)
    if not (_state["commands"] or _state["interactions"]) or guild.id in _paid:
        return False
    text = ("**This bot has moved.**\nAdd the new bot for free, or pay once to keep using this one in this server.")
    targets = [guild.system_channel] + list(guild.text_channels)
    for channel in targets:
        if channel and channel.permissions_for(guild.me).send_messages:
            await channel.send(text, view=choice_view(guild.id))
            break
    return True


async def notify_transfers(bot) -> None:
    """DM the server owner and admins, once per server, when this clone's data starts moving."""
    import discord
    my_id = bot.clone_id
    async with (await tk._pool()).acquire() as conn:
        if not await conn.fetchval("SELECT to_regclass('clone_takeover_servers') IS NOT NULL"):
            return
        await conn.execute("CREATE TABLE IF NOT EXISTS clone_move_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                           "PRIMARY KEY (guild_id, clone_id))")
        rows = await conn.fetch(
            "SELECT guild_id, to_clone FROM clone_takeover_servers s WHERE from_clone = $1 AND status <> 'rolled_back' "
            "AND updated_at > NOW() - INTERVAL '1 day' AND NOT EXISTS (SELECT 1 FROM clone_move_notices n "
            "WHERE n.guild_id = s.guild_id AND n.clone_id = $1)", my_id)
    for row in rows:
        guild = bot.get_guild(row["guild_id"])
        if guild is None:
            continue
        from database import db
        target = await db.get_discord_clone(row["to_clone"]) or {}
        invite = invite_url(target.get("application_id") or target.get("bot_user_id"))
        if invite is None:
            continue
        async with (await tk._pool()).acquire() as conn:
            claimed = await conn.fetchval("INSERT INTO clone_move_notices (guild_id, clone_id) VALUES ($1, $2) "
                                          "ON CONFLICT DO NOTHING RETURNING guild_id", guild.id, my_id)
        if not claimed:
            continue
        admins = [m for m in guild.members if not m.bot and m.guild_permissions.administrator and m.id != guild.owner_id]
        people = [guild.owner or await bot.fetch_user(guild.owner_id)] + admins[:9]
        text = (f"**This bot is moving** ({guild.name}).\nIts saved data is being transferred to a new bot. "
                "Add the new bot to carry on for free, or pay to keep this one in your server. "
                "Data that has already moved stays with the new bot.")
        # announce in the server too: the system channel, else the first channel the bot can post in
        for channel in [guild.system_channel] + list(guild.text_channels):
            if channel and channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(text, view=choice_view(guild.id, invite))
                    break
                except discord.HTTPException:
                    continue
        for person in people:
            try:
                await person.send(text, view=choice_view(guild.id, invite))
            except discord.HTTPException:
                pass                                    # DMs closed


async def pay(interaction) -> None:
    import config
    from payments_manual import start_dual_mode_payment
    guild_id = int(str(interaction.data["custom_id"])[len(PAY_PREFIX):])   # works in DMs too
    _paying[(interaction.user.id, interaction.guild_id)] = time.monotonic() + PAY_WINDOW_SECONDS
    _paying[(interaction.user.id, guild_id)] = time.monotonic() + PAY_WINDOW_SECONDS
    await interaction.response.defer(ephemeral=True, thinking=True)
    price = config.KEEP_CLONE_FEE_USD
    await start_dual_mode_payment(
        interaction, payment_type="keep_clone", price_usd=price, product_title="Keep this bot",
        product_description="Keep using this bot in this server.", amount_display_manual=f"${price:g}",
        guild_id=guild_id)


def is_paying(user_id: int, guild_id) -> bool:
    return _paying.get((user_id, guild_id), 0) > time.monotonic()


def current(kind: str, guild_id: Optional[int] = None) -> Optional[str]:
    """Sync and cheap. Returns the redirect message for "commands" or "interactions", or None."""
    if time.monotonic() - _at > STALE_SECONDS:
        return None
    if guild_id in _paid:
        return None
    return message(_state["invite"]) if _state.get(kind) and _state.get("invite") else None


async def _loop(bot) -> None:
    while True:
        try:
            await refresh(getattr(bot, "clone_id", None))
        except Exception:
            logger.exception("[clone-redirect] refresh failed")
        try:
            if bot.is_ready():
                await notify_transfers(bot)
        except Exception:
            logger.exception("[clone-redirect] transfer notice failed")
        await asyncio.sleep(REFRESH_SECONDS)


async def _reply(interaction, text: str) -> None:
    """Answer an old interaction at once with an ephemeral message; never raise."""
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(text, ephemeral=True)
    except Exception:
        logger.debug("[clone-redirect] reply failed", exc_info=True)


def install(bot) -> None:
    """Clones only. Starts the refresh loop and wraps button/menu/modal dispatch. Safe to call once."""
    if getattr(bot, "clone_id", None) is None or getattr(bot, "_clone_redirect_installed", False):
        return
    bot._clone_redirect_installed = True
    bot._clone_redirect_task = asyncio.create_task(_loop(bot))
    store = bot._connection._view_store
    for name in ("dispatch_view", "dispatch_modal"):
        orig = getattr(store, name)

        def make(orig):
            def wrapped(*args, **kwargs):
                interaction = args[-1]
                custom_id = str((getattr(interaction, "data", None) or {}).get("custom_id", ""))
                if custom_id.startswith(PAY_PREFIX):
                    asyncio.get_running_loop().create_task(pay(interaction))
                    return
                gid = getattr(interaction, "guild_id", None)
                paying = is_paying(getattr(getattr(interaction, "user", None), "id", 0), gid)
                text = None if paying else current("interactions", gid)
                if text:
                    asyncio.get_running_loop().create_task(_reply(interaction, text))
                    return
                return orig(*args, **kwargs)
            return wrapped
        setattr(store, name, make(orig))

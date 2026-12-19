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
OFF: Dict[str, Any] = {"commands": False, "interactions": False, "invite": None, "replacement": None, "locked": False}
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
    if not tk.in_scope(my_clone_id, st.get("source")):
        _state = dict(OFF)
    # Manual owner lock is independent of takeover/retirement and never stops the process.
    async with (await tk._pool()).acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS clone_lock_state (clone_id INTEGER PRIMARY KEY, "
            "locked BOOLEAN NOT NULL DEFAULT FALSE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_by BIGINT)"
        )
        _state["locked"] = bool(await conn.fetchval(
            "SELECT locked FROM clone_lock_state WHERE clone_id = $1", my_clone_id
        ))
    _state["timed"] = bool(_state["invite"]) and tk.usable("auto_departure", st["approvals"], st["selected"], st["paused"])
    if _state["commands"] or _state["interactions"] or _state["locked"]:
        await load_paid(my_clone_id)
    _at = time.monotonic()
    return _state


# Servers that added a moved clone AFTER the move: they choose between the new bot and paying to keep this one.
# Servers that were already using it are never listed here and keep the plain redirect message.
_paid: set = set()
PAY_PREFIX = "keepclone:"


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


def choice_text(headline: str, locked: bool = False) -> str:
    """Explain a global clone lock and its per-server one-time unlock."""
    import config
    if locked:
        return (f"🔒 **{headline}**\nThis bot is reserved for premium servers, so its features are paused here. "
                "Want a free alternative? Add our Welcome Bot — it includes welcome cards, moderation, verification, anti-raid protection, leveling, AI tools and community games.\n\n"
                f"**Keep this bot (${config.KEEP_CLONE_FEE_USD:g} once):** unlocks this premium bot for this server only. "
                "Other servers must unlock separately.")
    return (f"**{headline}**\n{config.TRANSFER_REASON}\n\n"
            "**Move to the new bot (free):** add it, and your server's settings and progress can be carried across.\n"
            f"**Keep this bot (${config.KEEP_CLONE_FEE_USD:g} once, for this server):** nothing to re-post or set up again, "
            "and your panels and buttons carry on working.")


def choice_view(guild_id: int, invite: Optional[str] = None):
    import discord
    import config
    view = discord.ui.View(timeout=None)
    target_invite = invite or _state.get("invite")
    # Clone 1 is the free Welcome Bot; the locked clone remains the premium option.
    free_bot_invite = "https://discord.com/oauth2/authorize?client_id=1539561247299604610&permissions=8&scope=bot+applications.commands"
    view.add_item(discord.ui.Button(label="Add This Bot — FREE", url=free_bot_invite))
    view.add_item(discord.ui.Button(label=f"Keep this bot (${config.KEEP_CLONE_FEE_USD:g})",
                                    style=discord.ButtonStyle.success, custom_id=f"{PAY_PREFIX}{guild_id}"))
    if target_invite:
        view.add_item(discord.ui.Button(label="Transfer FAQ", url=config.TRANSFER_FAQ_URL, row=1))
    # Support is useful on every lock notice, even when there is no replacement invite.
    if config.DISCORD_SUPPORT_SERVER_INVITE:
        view.add_item(discord.ui.Button(label="Support server", url=config.DISCORD_SUPPORT_SERVER_INVITE, row=1))
    return view


async def on_join(bot, guild) -> bool:
    """True if this clone has moved and the join card replaced the normal welcome."""
    my_id = getattr(bot, "clone_id", None)
    if my_id is None:
        return False
    await refresh(my_id)
    if not (_state.get("locked") or _state["commands"] or _state["interactions"]) or guild.id in _paid:
        return False
    text = choice_text("This bot is locked" if _state.get("locked") else "This bot has moved",
                       locked=bool(_state.get("locked")))
    targets = [guild.system_channel] + list(guild.text_channels)
    for channel in targets:
        if channel and channel.permissions_for(guild.me).send_messages:
            await channel.send(text, view=choice_view(guild.id))
            break
    return True


LEAVE_AFTER_HOURS = 48
NOTICES_PER_PASS = 20          # paced so a big clone does not send a burst of messages


async def notify_locked_servers(bot) -> None:
    """Tell every existing unpaid guild about the lock, once per lock cycle."""
    import discord
    my_id = getattr(bot, "clone_id", None)
    if my_id is None or not _state.get("locked"):
        return
    async with (await tk._pool()).acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS clone_lock_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
            "sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id))"
        )
        done = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_lock_notices WHERE clone_id = $1", my_id
        )}
    for guild in [g for g in bot.guilds if g.id not in done and g.id not in _paid][:NOTICES_PER_PASS]:
        text = choice_text("This bot is locked", locked=True)
        sent = False
        for channel in [guild.system_channel] + list(guild.text_channels):
            if channel and channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(text, view=choice_view(guild.id))
                    sent = True
                    break
                except discord.HTTPException:
                    continue
        if sent:
            async with (await tk._pool()).acquire() as conn:
                await conn.execute(
                    "INSERT INTO clone_lock_notices (guild_id, clone_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                    guild.id, my_id
                )
        await asyncio.sleep(1)


async def _notice_table(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_leave_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                       "timed BOOLEAN NOT NULL, sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id, timed))")


async def notify_transfers(bot) -> None:
    """Announce the move in each server and DM its owner and admins. The 48 hour clock starts at the timed notice."""
    import discord
    if not (_state["commands"] or _state["interactions"]) or not _state["invite"]:
        return
    my_id, invite, timed = bot.clone_id, _state["invite"], bool(_state.get("timed"))
    async with (await tk._pool()).acquire() as conn:
        await _notice_table(conn)
        done = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_leave_notices WHERE clone_id = $1 AND timed = $2", my_id, timed)}
    for guild in [g for g in bot.guilds if g.id not in done and g.id not in _paid][:NOTICES_PER_PASS]:
        text = choice_text(f"This bot is moving ({guild.name})") + "\nData that has already moved stays with the new bot."
        if timed:
            text += f"\nIf the new bot is not added within {LEAVE_AFTER_HOURS} hours, this bot will leave the server."
        sent = False
        for channel in [guild.system_channel] + list(guild.text_channels):
            if channel and channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(text, view=choice_view(guild.id, invite))
                    sent = True
                    break
                except discord.HTTPException:
                    continue
        admins = [m for m in guild.members if not m.bot and m.guild_permissions.administrator and m.id != guild.owner_id]
        for person in ([guild.owner] if guild.owner else []) + admins[:9]:
            try:
                await person.send(text, view=choice_view(guild.id, invite))
                sent = True
            except discord.HTTPException:
                pass
        if sent:       # nobody told means no countdown; it is retried on a later pass
            async with (await tk._pool()).acquire() as conn:
                await conn.execute("INSERT INTO clone_leave_notices (guild_id, clone_id, timed) VALUES ($1, $2, $3) "
                                   "ON CONFLICT DO NOTHING", guild.id, my_id, timed)
        await asyncio.sleep(2)


async def pay(interaction) -> None:
    import config
    from payments_manual import start_dual_mode_payment
    guild_id = int(str(interaction.data["custom_id"])[len(PAY_PREFIX):])   # works in DMs too
    await interaction.response.defer(ephemeral=True, thinking=True)
    price = config.KEEP_CLONE_FEE_USD
    await start_dual_mode_payment(
        interaction, payment_type="keep_clone", price_usd=price, product_title="Keep this bot",
        product_description="Keep using this bot in this server.", amount_display_manual=f"${price:g}",
        guild_id=guild_id)


def is_keep_clone_payment_interaction(interaction) -> bool:
    """Allow only Keep this bot checkout controls through a clone lock.

    A timed user-wide bypass would make every old server panel usable after
    someone presses Pay. Match the clicked component label instead.
    """
    msg = getattr(interaction, "message", None)
    data = getattr(interaction, "data", None) or {}
    custom_id = data.get("custom_id")
    if msg is None or not custom_id:
        return False
    for row in (getattr(msg, "components", None) or []):
        for component in (getattr(row, "children", None) or []):
            if getattr(component, "custom_id", None) != custom_id:
                continue
            label = (getattr(component, "label", None) or "").strip().casefold()
            return (
                ("verify" in label and "paid" in label)
                or label == "check status"
                or "paystack" in label
                or "gumroad" in label
            )
    return False


def _is_clone_owner(user_id: Optional[int]) -> bool:
    """The configured project owner may use premium clones in every server."""
    if not user_id:
        return False
    try:
        import config
        return int(user_id) in config.DISCORD_CLONE_ADMIN_IDS
    except Exception:
        logger.exception("[clone-redirect] could not check project-owner allowlist")
        return False


def locked_for_guild(guild_id: Optional[int], user_id: Optional[int] = None) -> bool:
    """True while this clone is locked for this guild, except for its owner."""
    if _is_clone_owner(user_id):
        return False
    return bool(_state.get("locked") and guild_id not in _paid)


def current(kind: str, guild_id: Optional[int] = None, user_id: Optional[int] = None) -> Optional[str]:
    """Sync and cheap. Returns a lock/redirect message, except for the project owner."""
    if _is_clone_owner(user_id):
        return None
    if time.monotonic() - _at > STALE_SECONDS:
        return None
    if guild_id in _paid:
        return None
    if _state.get("locked"):
        import config
        return (f"🔒 This bot is locked in this server. An administrator can unlock it once for "
                f"${config.KEEP_CLONE_FEE_USD:g} using the **Keep this bot** button in the lock notice.")
    return message(_state["invite"]) if _state.get(kind) and _state.get("invite") else None


async def _loop(bot) -> None:
    while True:
        try:
            await refresh(getattr(bot, "clone_id", None))
        except Exception:
            logger.exception("[clone-redirect] refresh failed")
        try:
            if bot.is_ready():
                if _state.get("locked"):
                    await notify_locked_servers(bot)
                else:
                    await notify_transfers(bot)
        except Exception:
            logger.exception("[clone-redirect] transfer notice failed")
        await asyncio.sleep(REFRESH_SECONDS)


async def _reply(interaction, text: str) -> None:
    """Answer an old interaction at once; locked replies include the payment/support buttons."""
    try:
        if not interaction.response.is_done():
            guild_id = getattr(interaction, "guild_id", None)
            view = choice_view(guild_id) if guild_id and locked_for_guild(guild_id, getattr(interaction.user, "id", None)) else None
            await interaction.response.send_message(text, ephemeral=True, view=view)
    except Exception:
        logger.debug("[clone-redirect] reply failed", exc_info=True)


def install(bot) -> None:
    """Clones only. Enforce locks on normal views, DynamicItems and modal submits."""
    if getattr(bot, "clone_id", None) is None or getattr(bot, "_clone_redirect_installed", False):
        return
    bot._clone_redirect_installed = True
    bot._clone_redirect_task = asyncio.create_task(_loop(bot))
    store = bot._connection._view_store

    # discord.py routes ordinary persistent Views and DynamicItems through
    # different dispatch methods. Wrapping only dispatch_view leaves every
    # DynamicItem button/menu available while a clone is locked.
    for name in ("dispatch_view", "dispatch_dynamic_items", "dispatch_modal"):
        orig = getattr(store, name, None)
        if orig is None:
            continue

        def make(original):
            def wrapped(*args, **kwargs):
                interaction = args[-1]
                from modules import clone_quiet
                gid = getattr(interaction, "guild_id", None)
                user_id = getattr(getattr(interaction, "user", None), "id", None)
                if clone_quiet.silenced(gid):
                    asyncio.get_running_loop().create_task(
                        _reply(interaction, "This server is moving to the new bot.")
                    )
                    return

                custom_id = str((getattr(interaction, "data", None) or {}).get("custom_id", ""))

                # The project owner never needs to purchase an unlock.
                if _is_clone_owner(user_id):
                    if custom_id.startswith(PAY_PREFIX):
                        asyncio.get_running_loop().create_task(
                            _reply(interaction, "Owner access is free. You can use this premium bot in this server without paying.")
                        )
                        return
                    return original(*args, **kwargs)

                # The only interactive control intentionally left available
                # to everyone on a lock notice is the per-server payment flow.
                if custom_id.startswith(PAY_PREFIX):
                    asyncio.get_running_loop().create_task(pay(interaction))
                    return

                # Keep the checkout's own ephemeral controls working,
                # but never unlock unrelated panels after a buyer starts checkout.
                if is_keep_clone_payment_interaction(interaction):
                    return original(*args, **kwargs)
                text = current("interactions", gid, user_id)
                if text:
                    asyncio.get_running_loop().create_task(_reply(interaction, text))
                    return
                return original(*args, **kwargs)
            return wrapped

        setattr(store, name, make(orig))

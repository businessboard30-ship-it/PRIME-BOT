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
import re
import time
from typing import Any, Dict, Optional

from modules import clone_takeover as tk

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 20
STALE_SECONDS = 120
OFF: Dict[str, Any] = {"commands": False, "interactions": False, "invite": None, "replacement": None, "locked": False}
_state: Dict[str, Any] = dict(OFF)
_at = 0.0
_ready: set = set()      # tables already ensured in this process (no repeated DDL round trips)
_loaded = False            # True once this process has read the lock state at least once
_my_clone_id: Optional[int] = None    # this process's clone id (set by refresh), used to build web checkout links
_free_invite: Optional[str] = None   # Clone 1 (free Welcome Bot) invite, resolved from the database/config
FREE_BOT_CLONE_ID = 1


async def _ensure_once(conn, name: str, ddl: str) -> None:
    if name in _ready:
        return
    await conn.execute(ddl)
    _ready.add(name)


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


async def _resolve_free_invite() -> None:
    """Clone 1's real application id: its database row first, then the configured public application id."""
    global _free_invite
    if _free_invite:          # resolved once per process: no repeated database reads (egress)
        return
    import config
    app_id = None
    try:
        from database import db
        app_id = await db.get_discord_clone_app_id(FREE_BOT_CLONE_ID)
    except Exception:
        logger.exception("[clone-redirect] could not read Clone 1 for the free invite")
    app_id = app_id or getattr(config, "FREE_BOT_APPLICATION_ID", None) or getattr(config, "TOPGG_BOT_ID", None)
    url = invite_url(app_id) if app_id else None
    if url:
        _free_invite = url


def free_bot_invite() -> Optional[str]:
    """Sync; the cached Clone 1 invite (never a made-up URL)."""
    if _free_invite:
        return _free_invite
    import config
    app_id = getattr(config, "FREE_BOT_APPLICATION_ID", None) or getattr(config, "TOPGG_BOT_ID", None)
    return invite_url(app_id) if app_id else None


def message(invite: str) -> str:
    return ("This bot is being retired and replaced by a new one. Please add the replacement to your server and "
            f"use it from now on: {invite}")


async def refresh(my_clone_id: Optional[int]) -> Dict[str, Any]:
    """Build the new state completely, then swap it in. A failure anywhere leaves the PREVIOUS state (including a
    known lock) untouched, so a transient database error can never unlock a clone."""
    global _state, _at, _loaded, _my_clone_id
    _my_clone_id = my_clone_id
    if my_clone_id is None:
        _state, _at, _loaded = dict(OFF), time.monotonic(), True
        return _state
    st = await tk.get_approval_state()
    app_id = None
    if st["selected"] is not None:
        from database import db
        app_id = await db.get_discord_clone_app_id(st["selected"])
    new = compute_state(my_clone_id, st["selected"], st["approvals"], st["paused"], app_id)
    if not tk.in_scope(my_clone_id, st.get("source")):
        new = dict(OFF)
    # Manual owner lock is independent of takeover/retirement and never stops the process.
    async with (await tk._pool()).acquire() as conn:
        await _ensure_once(conn, "clone_lock_state",
            "CREATE TABLE IF NOT EXISTS clone_lock_state (clone_id INTEGER PRIMARY KEY, "
            "locked BOOLEAN NOT NULL DEFAULT FALSE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_by BIGINT)")
        new["locked"] = bool(await conn.fetchval(
            "SELECT locked FROM clone_lock_state WHERE clone_id = $1", my_clone_id
        ))
    new["timed"] = bool(new.get("invite")) and tk.usable("auto_departure", st["approvals"], st["selected"], st["paused"])
    if new["commands"] or new["interactions"] or new["locked"]:
        await load_paid(my_clone_id)
    await _resolve_free_invite()
    try:
        from modules import keep_clone_link
        await keep_clone_link.ensure_secret()      # the web pay link needs the shared secret
    except Exception:
        logger.exception("[clone-redirect] could not load the web checkout secret")
    _state, _at, _loaded = new, time.monotonic(), True
    return _state


# Servers that added a moved clone AFTER the move: they choose between the new bot and paying to keep this one.
# Servers that were already using it are never listed here and keep the plain redirect message.
_paid: set = set()
PAY_PREFIX = "keepclone:"


async def _table(conn) -> None:
    await _ensure_once(conn, "clone_moved_guilds",
                       "CREATE TABLE IF NOT EXISTS clone_moved_guilds (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                       "paid BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (guild_id, clone_id))")


async def load_paid(my_clone_id: int) -> None:
    """Servers that skip the lock: one-time Keep-this-bot unlocks, plus servers with an ACTIVE Premium subscription
    (for this clone or the main bot, within the normal grace period). Any failure keeps the previous set."""
    global _paid
    import config
    async with (await tk._pool()).acquire() as conn:
        await _table(conn)
        paid = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_moved_guilds WHERE clone_id = $1 AND paid", my_clone_id)}
        premium = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM discord_guild_subscriptions WHERE (clone_id = $1 OR clone_id IS NULL) "
            "AND expires_at + make_interval(days => $2) > NOW()",
            my_clone_id, int(getattr(config, "PREMIUM_GRACE_DAYS", 0) or 0))}
    _paid = paid | premium


KEEP_CLONE_PREMIUM_DAYS = 30


async def mark_paid(guild_id: int, clone_id: int, activated_by: int = 0) -> None:
    """Record the one-time Keep-this-bot unlock (permanent: the bot never locks here again) and, the FIRST time only,
    grant this server one month of Premium. Repeat calls (webhook + Verify) are harmless: no second month."""
    if not guild_id or not clone_id:
        raise ValueError("mark_paid needs a real guild_id and clone_id")
    async with (await tk._pool()).acquire() as conn:
        await _table(conn)
        first = not await conn.fetchval(
            "SELECT paid FROM clone_moved_guilds WHERE guild_id = $1 AND clone_id = $2", guild_id, clone_id)
        await conn.execute("INSERT INTO clone_moved_guilds (guild_id, clone_id, paid) VALUES ($1, $2, TRUE) "
                           "ON CONFLICT (guild_id, clone_id) DO UPDATE SET paid = TRUE", guild_id, clone_id)
    from modules import clone_server_takeover as sv
    async with (await tk._pool()).acquire() as conn:
        await sv._ensure(conn)
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1, $2, 0) "
                           "ON CONFLICT DO NOTHING", guild_id, clone_id)
    _paid.add(guild_id)
    if first:
        try:
            from database import db
            await db.activate_guild_premium(guild_id, int(activated_by or 0), KEEP_CLONE_PREMIUM_DAYS, clone_id=clone_id)
        except Exception:
            logger.exception("[keep-clone] unlocked guild %s but the one-month Premium grant failed", guild_id)


def choice_text(headline: str, locked: bool = False) -> str:
    """Explain a global clone lock and its per-server one-time unlock."""
    import config
    if locked:
        return (f"🔒 **{headline}**\nThis bot is reserved for premium servers, so its features are paused here. "
                f"Server administrators can unlock it for a one-time payment of ${config.KEEP_CLONE_FEE_USD:g}, or upgrade the server to Premium to use it. Prefer a free option? Add our Welcome Bot — it includes welcome cards, moderation, verification, anti-raid protection, leveling, AI tools and community games.\n\n"
                f"**Keep this bot (${config.KEEP_CLONE_FEE_USD:g} once):** unlocks this premium bot for this server only. "
                "Other servers must unlock separately. **Premium** also unlocks it for as long as the subscription is active.")
    return (f"**{headline}**\n{config.TRANSFER_REASON}\n\n"
            "**Move to the new bot (free):** add it, and your server's settings and progress can be carried across.\n"
            f"**Keep this bot (${config.KEEP_CLONE_FEE_USD:g} once, for this server):** nothing to re-post or set up again, "
            "and your panels and buttons carry on working.")


def premium_url(guild_id: int) -> Optional[str]:
    """The dashboard's Premium & billing page for this server (this clone's own page when this is a clone)."""
    import config
    base = (getattr(config, "DASH_PAGES_URL", "") or "").rstrip("/")
    if not base or not guild_id:
        return None
    clone = f"c/{int(_my_clone_id)}/" if _my_clone_id else ""
    return f"{base}/#/{clone}g/{int(guild_id)}/billing"


def choice_view(guild_id: int, invite: Optional[str] = None):
    import discord
    import config
    view = discord.ui.View(timeout=None)
    target_invite = invite or _state.get("invite")
    view.add_item(discord.ui.Button(label=f"Keep This Bot — ${config.KEEP_CLONE_FEE_USD:g}",
                                    style=discord.ButtonStyle.success, custom_id=f"{PAY_PREFIX}{guild_id}"))
    if _state.get("locked") and _my_clone_id:
        # Web checkout served by the API service: works even while the supervisor has this clone parked.
        from modules import keep_clone_link
        web = keep_clone_link.checkout_url(guild_id, _my_clone_id)
        if web:
            view.add_item(discord.ui.Button(label="Pay on the web", url=web))
    premium = premium_url(guild_id)
    if premium:
        view.add_item(discord.ui.Button(label="Upgrade to Premium", style=discord.ButtonStyle.link, url=premium, emoji="💎"))
    free_invite = free_bot_invite()
    if free_invite:
        view.add_item(discord.ui.Button(label="Add This Bot — FREE", url=free_invite))
    if target_invite:
        view.add_item(discord.ui.Button(label="Transfer FAQ", url=config.TRANSFER_FAQ_URL, row=1))
    # Support is independent of the free-bot invite and of any replacement invite.
    if config.DISCORD_SUPPORT_SERVER_INVITE:
        view.add_item(discord.ui.Button(label="Support Server", url=config.DISCORD_SUPPORT_SERVER_INVITE, row=1))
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


NOTICE_REV = 2     # bump to make every already-sent lock notice get edited again with the current text and buttons
LEAVE_AFTER_HOURS = 48
NOTICES_PER_PASS = 20          # paced so a big clone does not send a burst of messages


async def notify_locked_servers(bot) -> None:
    """Tell every existing unpaid guild about the lock, once per lock cycle."""
    import discord
    my_id = getattr(bot, "clone_id", None)
    if my_id is None or not _state.get("locked"):
        return
    async with (await tk._pool()).acquire() as conn:
        await _ensure_once(conn, "clone_lock_notices",
            "CREATE TABLE IF NOT EXISTS clone_lock_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
            "sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id))")
        done = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_lock_notices WHERE clone_id = $1", my_id
        )}
    for guild in [g for g in bot.guilds if g.id not in done and g.id not in _paid][:NOTICES_PER_PASS]:
        text = choice_text("This bot is locked", locked=True)
        await _send_lock_notice(guild, my_id, text)
        await asyncio.sleep(1)


async def _notice_cols(conn) -> None:
    await _ensure_once(conn, "clone_lock_notices",
        "CREATE TABLE IF NOT EXISTS clone_lock_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
        "sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id))")
    await _ensure_once(conn, "clone_lock_notices_cols",
        "ALTER TABLE clone_lock_notices ADD COLUMN IF NOT EXISTS channel_id BIGINT, "
        "ADD COLUMN IF NOT EXISTS message_id BIGINT, ADD COLUMN IF NOT EXISTS linked BOOLEAN NOT NULL DEFAULT FALSE")
    if "clone_lock_notices_premium_btn" not in _ready:
        had = await conn.fetchval("SELECT 1 FROM information_schema.columns "
                                  "WHERE table_name = 'clone_lock_notices' AND column_name = 'premium_btn'")
        await conn.execute("ALTER TABLE clone_lock_notices ADD COLUMN IF NOT EXISTS premium_btn BOOLEAN NOT NULL DEFAULT FALSE")
        if not had:
            # First run with the Premium button: mark every old notice "not linked" so the normal relink pass edits them all
            # (and a clone isn't parked until each one has the button).
            await conn.execute("UPDATE clone_lock_notices SET linked = FALSE")
        _ready.add("clone_lock_notices_premium_btn")
    await _ensure_once(conn, "clone_lock_notices_rev",
        "ALTER TABLE clone_lock_notices ADD COLUMN IF NOT EXISTS notice_rev INTEGER NOT NULL DEFAULT 0")


async def _send_lock_notice(guild, my_id: int, text: str) -> bool:
    """Post a fresh lock notice (with the web checkout link) and remember its channel/message ids so it can be edited later."""
    import discord
    for channel in [guild.system_channel] + list(guild.text_channels):
        if channel and channel.permissions_for(guild.me).send_messages:
            try:
                msg = await channel.send(text, view=choice_view(guild.id))
            except discord.HTTPException:
                continue
            async with (await tk._pool()).acquire() as conn:
                await _notice_cols(conn)
                await conn.execute(
                    "INSERT INTO clone_lock_notices (guild_id, clone_id, channel_id, message_id, linked, premium_btn, notice_rev) "
                    "VALUES ($1, $2, $3, $4, TRUE, TRUE, $5) ON CONFLICT (guild_id, clone_id) DO UPDATE SET "
                    "channel_id = EXCLUDED.channel_id, message_id = EXCLUDED.message_id, linked = TRUE, premium_btn = TRUE, "
                    "notice_rev = EXCLUDED.notice_rev",
                    guild.id, my_id, channel.id, msg.id, NOTICE_REV)
            return True
    return False


async def _find_own_notice(guild, bot):
    """Older notices were stored without their message id: look for this bot's own lock message in recent history."""
    import discord
    for channel in ([guild.system_channel] + list(guild.text_channels))[:10]:
        if not channel:
            continue
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.read_message_history):
            continue
        try:
            async for m in channel.history(limit=50):
                if m.author.id != bot.user.id:
                    continue
                for row in getattr(m, "components", None) or []:
                    for child in getattr(row, "children", []) or []:
                        if str(getattr(child, "custom_id", "") or "").startswith(PAY_PREFIX):
                            return m
        except discord.HTTPException:
            continue
    return None


async def _give_up_notice(guild, my_id: int, why: str) -> None:
    """Nothing more can be done for this server's notice. Mark it done so it isn't retried every pass forever and so the
    clone can still be parked."""
    logger.warning("[clone-redirect] giving up on the lock notice in guild %s: %s", guild.id, why)
    async with (await tk._pool()).acquire() as conn:
        await _notice_cols(conn)
        await conn.execute("UPDATE clone_lock_notices SET linked = TRUE, notice_rev = $3 WHERE guild_id = $1 AND clone_id = $2",
                           guild.id, my_id, NOTICE_REV)


async def link_existing_notices(bot) -> None:
    """Edit lock notices sent earlier so they carry the web checkout link (a parked clone can't answer the
    in-Discord button). Servers whose notice is gone get a fresh one. Failures are retried next pass; a clone is only
    parked once every server's notice has the link (see discord_bot/clone_lock_status.py)."""
    import discord
    my_id = getattr(bot, "clone_id", None)
    if my_id is None or not _state.get("locked"):
        return
    async with (await tk._pool()).acquire() as conn:
        await _notice_cols(conn)
        rows = await conn.fetch(
            "SELECT guild_id, channel_id, message_id FROM clone_lock_notices WHERE clone_id = $1 "
            "AND (NOT linked OR notice_rev < $3) LIMIT $2", my_id, NOTICES_PER_PASS, NOTICE_REV)
    for r in rows:
        guild = bot.get_guild(r["guild_id"])
        if guild is None:
            continue                       # not in this guild any more / not cached yet: retried later
        msg = None
        try:
            if r["channel_id"] and r["message_id"]:
                ch = guild.get_channel(r["channel_id"])
                msg = await ch.fetch_message(r["message_id"]) if ch else None
            else:
                msg = await _find_own_notice(guild, bot)
            if msg is not None:
                await msg.edit(content=choice_text("This bot is locked", locked=True), view=choice_view(guild.id))
                async with (await tk._pool()).acquire() as conn:
                    await conn.execute(
                        "UPDATE clone_lock_notices SET channel_id = $3, message_id = $4, linked = TRUE, premium_btn = TRUE, "
                        "notice_rev = $5 WHERE guild_id = $1 AND clone_id = $2", guild.id, my_id, msg.channel.id, msg.id, NOTICE_REV)
            else:
                if not await _send_lock_notice(guild, my_id, choice_text("This bot is locked", locked=True)):
                    await _give_up_notice(guild, my_id, "no channel it can post in")
        except discord.NotFound:
            if not await _send_lock_notice(guild, my_id, choice_text("This bot is locked", locked=True)):
                await _give_up_notice(guild, my_id, "its notice is gone and no channel it can post in")
        except discord.HTTPException as e:
            if e.status == 429 or e.status >= 500:
                logger.warning("[clone-redirect] lock notice in guild %s not updated yet (HTTP %s), retrying next pass", guild.id, e.status)
            else:
                # 403 etc: the bot lost access to the channel the notice is in. Try a fresh notice elsewhere, else stop retrying.
                logger.warning("[clone-redirect] can't edit the lock notice in guild %s (HTTP %s, code %s)", guild.id, e.status, getattr(e, "code", "?"))
                if not await _send_lock_notice(guild, my_id, choice_text("This bot is locked", locked=True)):
                    await _give_up_notice(guild, my_id, f"HTTP {e.status} and no other channel it can post in")
        await asyncio.sleep(1)


async def _notice_table(conn) -> None:
    await _ensure_once(conn, "clone_leave_notices",
                       "CREATE TABLE IF NOT EXISTS clone_leave_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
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


VERIFY_PREFIX = "keepverify:"
_STATUS_KEEP_RE = re.compile(r"^paystatus:\d+:keep_clone:\d+$")


def is_keep_clone_payment_custom_id(custom_id) -> bool:
    """The ONLY controls allowed through a lock: Keep-this-bot checkout, its Verify button, and its Check status.

    Matching is on the component's custom_id (fixed prefixes written by this codebase), never on a label, so another
    feature's "I've Paid — Verify" or any other panel can never ride along. Interactions only reach callbacks that are
    registered in the view store, so a prefix can only ever reach the matching payment view."""
    cid = str(custom_id or "")
    return cid.startswith(PAY_PREFIX) or cid.startswith(VERIFY_PREFIX) or bool(_STATUS_KEEP_RE.match(cid))


def is_keep_clone_payment_interaction(interaction) -> bool:
    return is_keep_clone_payment_custom_id((getattr(interaction, "data", None) or {}).get("custom_id"))


def locked_for_guild(guild_id: Optional[int], user_id: Optional[int] = None) -> bool:
    """True while this clone is locked for this guild. No one is exempt: the project owner unlocks a server like anyone else."""
    return bool(_state.get("locked") and guild_id not in _paid)


def current(kind: str, guild_id: Optional[int] = None, user_id: Optional[int] = None) -> Optional[str]:
    """Sync and cheap. Returns a lock/redirect message (no exemption for anyone, including the project owner).

    A LOCK never goes stale: if refreshing fails, the last known lock keeps being enforced. Only the soft
    retirement redirect fails open after STALE_SECONDS."""
    if guild_id is not None and guild_id in _paid:
        return None
    if _state.get("locked"):
        import config
        return (f"🔒 This bot is locked in this server. An administrator can unlock it once for "
                f"${config.KEEP_CLONE_FEE_USD:g} using the **Keep This Bot** button in the lock notice.")
    if time.monotonic() - _at > STALE_SECONDS:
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
                if _state.get("locked"):
                    await notify_locked_servers(bot)
                    await link_existing_notices(bot)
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


_INTERACTION_ARG = {"dispatch_view": 2, "dispatch_dynamic_items": 2, "dispatch_modal": 1}


def _interaction_of(name: str, args, kwargs):
    if "interaction" in kwargs:
        return kwargs["interaction"]
    idx = _INTERACTION_ARG[name]
    return args[idx] if len(args) > idx else None


def gate(interaction) -> Optional[str]:
    """Pure decision for a component or modal interaction: None = let it run, "pay" = start checkout,
    otherwise the text to show INSTEAD of running the callback."""
    user_id = getattr(getattr(interaction, "user", None), "id", None)
    gid = getattr(interaction, "guild_id", None)
    custom_id = str((getattr(interaction, "data", None) or {}).get("custom_id", ""))
    if custom_id.startswith(PAY_PREFIX):
        return "pay"
    if is_keep_clone_payment_custom_id(custom_id):
        return None
    if not _loaded:
        return "This bot is starting up. Please try again in a moment."
    return current("interactions", gid, user_id)


def install(bot) -> None:
    """Clones only. Enforce locks on normal views, DynamicItems and modal submits BEFORE their callbacks run."""
    if getattr(bot, "clone_id", None) is None or getattr(bot, "_clone_redirect_installed", False):
        return
    bot._clone_redirect_installed = True
    bot._clone_redirect_task = asyncio.create_task(_loop(bot))
    store = bot._connection._view_store

    # discord.py routes persistent Views/selects, DynamicItems and modal submits through three separate methods
    # with DIFFERENT signatures (dispatch_modal is (custom_id, interaction, components, resolved)).
    for name in _INTERACTION_ARG:
        orig = getattr(store, name, None)
        if orig is None:
            continue

        def make(original, method):
            def wrapped(*args, **kwargs):
                interaction = _interaction_of(method, args, kwargs)
                if interaction is None:
                    return original(*args, **kwargs)
                try:
                    from modules import clone_quiet
                    if clone_quiet.silenced(getattr(interaction, "guild_id", None)):
                        asyncio.get_running_loop().create_task(_reply(interaction, "This server is moving to the new bot."))
                        return
                    verdict = gate(interaction)
                except Exception:
                    logger.exception("[clone-redirect] gate failed")
                    verdict = "🔒 This bot is temporarily unavailable." if _state.get("locked") or not _loaded else None
                loop = asyncio.get_running_loop()
                if verdict == "pay":
                    loop.create_task(_safe_pay(interaction))
                    return
                if verdict:
                    loop.create_task(_reply(interaction, verdict))
                    return
                return original(*args, **kwargs)
            return wrapped

        setattr(store, name, make(orig, name))


async def _safe_pay(interaction) -> None:
    try:
        await pay(interaction)
    except Exception:
        logger.exception("[clone-redirect] checkout failed to start")
        await _reply(interaction, "Couldn't start checkout right now. Please try again shortly.")

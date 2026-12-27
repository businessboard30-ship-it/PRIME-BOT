# path: discord_bot/cogs/welcome.py

"""
Welcome cards — Discord equivalent of ProBot's join messages. On
on_member_join, if enabled for the guild, fetches the new member's avatar
and renders it into a card image (modules/welcome_card.py) posted alongside
a templated text message to a configured channel.

Deliberately separate from discord_bot/cogs/automod.py's on_member_join
(the min-account-age raid gate) — a raid kick and a welcome card are
unrelated concerns that happen to share an event, and automod firing first
(kicking the member) naturally means this listener's guild.get_member(...)
lookups still work fine either order since discord.py fires all listeners
for the same event.
"""

from modules import quiet_rebuild
import logging
import io
import asyncio

import aiohttp
import discord
from modules.text_styles import plain_name as _plain_name
from discord import app_commands
from discord.ext import commands, tasks
from discord_bot.cogs._admin_mount import mount_admin_command
from discord_bot.cogs._dm_support import GuildOnlyCog

import config as bot_config
from database import db
import database as db_module
from modules import guild_activity
from modules.welcome_card import render_welcome_card
from modules.welcome_studio import options_for_render, avatar_shape_for_render
from discord_bot.cogs._views_shared import refresh_button
from discord_bot import perm_check
from discord_bot.cogs._views_welcome import build_wizard_view, refresh_posted_wizard, fetch_goodbye, open_wizard_message

from modules import guild_activity as _rest

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL_NAME_HINTS = ("welcome", "general", "lobby", "entrance")


def _require_perm(interaction: discord.Interaction, perm: str) -> bool:
    """Checks the invoking user's permission in the current channel.

    Uses interaction.permissions (always populated by Discord for any
    command run inside a guild channel) rather than
    interaction.user.guild_permissions, because interaction.user comes
    back as a plain discord.User instead of discord.Member when this app
    is invoked via a user-install context — even while run inside a real
    server channel — which made guild_permissions unreachable for anyone
    using the bot as a personal (user-installed) app, including owners.
    """
    if interaction.guild is None:
        return False
    return getattr(interaction.permissions, perm, False)


async def _deny(interaction: discord.Interaction, perm_name: str):
    msg = f"You need the **{perm_name}** permission to do that."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


def _clone_id_of(interaction: discord.Interaction):
    """Same convention as premium.py/leveling.py: None on the main bot, the
    clone's row id on a clone process — keeps welcome config separate per
    clone in a guild more than one process is in."""
    return getattr(interaction.client, "clone_id", None)


def _apply_template(template: str, member: discord.Member) -> str:
    from modules import welcome_vars
    return welcome_vars.fill_for_member(template, member)


def _suggested_template(guild: discord.Guild) -> str:
    """Builds a one-off suggested welcome line for the nudge DM. Uses the
    server's own description (Community servers can set one) so the
    suggestion sounds like it belongs to that server instead of a generic
    default — falls back to the plain default template if the guild has
    no description set."""
    if guild.description:
        desc = guild.description.strip()
        if len(desc) > 120:
            desc = desc[:117] + "..."
        return f"Welcome {{member}} to {{guild}}! {desc} You're member #{{count}}."
    return "Welcome {member} to {guild}! You are member #{count}."


async def _fetch_sticker_bytes(session: aiohttp.ClientSession, sticker_url: str | None) -> bytes | None:
    """Downloads the configured sticker image, if any. Requires a direct
    link to the image file itself (e.g. a media.tenor.com/....gif URL, or
    a link ending in .gif/.webp/.png) — a tenor.com/view/... page URL is
    an HTML page, not an image, and won't decode. On any failure this
    just returns None so the card still renders (with an empty sticker
    spot) instead of failing the whole join event."""
    sticker_url = (sticker_url or "").strip()
    if not sticker_url:
        return None
    try:
        async with session.get(sticker_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            content_type = resp.content_type or ""
            if not content_type.startswith("image/"):
                # The most common cause: an admin pasted a page URL
                # (tenor.com/view/...) instead of the direct media link
                # (media.tenor.com/...) — this downloads HTML, which PIL
                # would otherwise fail to decode with an opaque "cannot
                # identify image file" error further downstream. Catching
                # it here gives a log message that actually points at the
                # fix.
                logger.warning(
                    f"[v0] Sticker URL {sticker_url} returned content-type "
                    f"'{content_type}', not an image — likely a page link "
                    f"instead of a direct media link. Skipping sticker."
                )
                return None
            return await resp.read()
    except Exception as e:
        logger.warning(f"[v0] Couldn't fetch sticker from {sticker_url}: {e}")
        return None


# Ultra-pack custom backgrounds: a much stricter fetch than
# _fetch_sticker_bytes above, since this one is a SET-time admin action
# (must give a clear pass/fail reason) rather than a best-effort render-time
# lookup. Only real image files, capped well under Discord's own upload
# limits so a render never has to decode something huge on every join.
CUSTOM_BG_ALLOWED_CONTENT_TYPES = ("image/png", "image/jpeg", "image/jpg")
CUSTOM_BG_MAX_BYTES = 8 * 1024 * 1024  # 8 MB


async def _fetch_custom_bg_bytes(
    session: aiohttp.ClientSession, url: str
) -> tuple[bytes | None, str | None]:
    """Downloads and validates a candidate ultra-pack background. Returns
    (bytes, None) on success or (None, reason) on failure — the reason is
    meant to be shown straight to the admin who ran /welcome custombg, so
    it stays specific ('not a png/jpeg', 'too large', ...) rather than a
    generic failure like the render-time sticker fetch."""
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None, f"couldn't fetch that URL (HTTP {resp.status})"
            content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type not in CUSTOM_BG_ALLOWED_CONTENT_TYPES:
                return None, f"that URL isn't a png/jpeg (got `{content_type or 'unknown type'}`)"
            content_length = resp.headers.get("Content-Length")
            if content_length and int(content_length) > CUSTOM_BG_MAX_BYTES:
                return None, f"that image is over the {CUSTOM_BG_MAX_BYTES // (1024 * 1024)}MB limit"
            data = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                data.extend(chunk)
                if len(data) > CUSTOM_BG_MAX_BYTES:
                    return None, f"that image is over the {CUSTOM_BG_MAX_BYTES // (1024 * 1024)}MB limit"
            return bytes(data), None
    except Exception as e:
        logger.warning(f"[v0] Couldn't fetch custom background from {url}: {e}")
        return None, "couldn't fetch that URL — make sure it's a direct link to the image file"


async def _get_image_host_channel(bot: commands.Bot) -> discord.TextChannel | None:
    """Resolves the channel /welcome custombg's `image` upload re-posts to, so that channel doubles as free image
    hosting. The owner's /admin hostingchannel setting is tried first, then the shared default channel
    (IMAGE_HOST_CHANNEL_ID); the first one THIS bot (main or clone) can reach wins. See modules/image_host.py."""
    from modules import image_host
    return await image_host.resolve_channel(bot)


async def _upload_custom_bg(
    bot: commands.Bot, attachment: discord.Attachment, guild: discord.Guild
) -> tuple[int | None, int | None, str | None, str | None]:
    """Validates an uploaded background and re-posts it to the bot's
    image-hosting channel. Returns (channel_id, message_id, cdn_url,
    reason) — cdn_url is just an initial cache; channel_id/message_id are
    what actually get stored, since attachment CDN links are signed and
    expire (~24h) while the message itself (and a freshly re-fetched
    attachment URL from it) does not. On failure, everything but reason is
    None, same contract as _fetch_custom_bg_bytes."""
    content_type = (attachment.content_type or "").split(";")[0].strip().lower()
    if content_type not in CUSTOM_BG_ALLOWED_CONTENT_TYPES:
        return None, None, None, f"that file isn't a png/jpeg (got `{content_type or 'unknown type'}`)"
    if attachment.size > CUSTOM_BG_MAX_BYTES:
        return None, None, None, f"that image is over the {CUSTOM_BG_MAX_BYTES // (1024 * 1024)}MB limit"

    host_channel = await _get_image_host_channel(bot)
    if host_channel is None:
        from modules import image_host
        asyncio.create_task(image_host.notify_owners(
            bot, "upload", f"An admin in server `{guild.id}` tried to upload a custom welcome background, but this bot cannot "
                           "reach the image hosting channel. Run **Test image hosting** in the owner panel (System)."))
        return None, None, None, (
            "image uploads aren't working right now — the bot owner has been told. "
            "You can paste a direct image URL instead"
        )

    try:
        image_bytes = await attachment.read()
        file = discord.File(io.BytesIO(image_bytes), filename=attachment.filename)
        posted = await host_channel.send(
            content=f"Custom welcome background — guild `{guild.id}` ({guild.name})",
            file=file,
        )
    except discord.HTTPException as e:
        logger.warning(f"[v0] Couldn't upload custom background to hosting channel: {e}")
        return None, None, None, "couldn't upload that image right now — try again in a moment"

    cdn_url = posted.attachments[0].url if posted.attachments else None
    return host_channel.id, posted.id, cdn_url, None


async def _host_bytes(bot: commands.Bot, data: bytes, guild: discord.Guild | None, guild_id: int):
    """Re-host already-downloaded image bytes (a pasted link) in the hosting channel so the saved background can never
    expire or vanish with the link. Returns (channel_id, message_id, cdn_url) or None when hosting isn't available."""
    from modules import image_host
    name = getattr(guild, "name", "?")
    return await image_host.post_to_host(bot, data, f"Custom welcome background — guild `{guild_id}` ({name})")


async def _refresh_custom_bg_url(bot: commands.Bot, config_row: dict) -> str | None:
    """Re-fetches the hosting message to get a live (non-expired)
    attachment URL. Returns None if the message/channel is gone."""
    guild_id = config_row.get("guild_id")
    channel_id = config_row.get("custom_bg_channel_id")
    message_id = config_row.get("custom_bg_message_id")
    if not channel_id or not message_id:
        # Expected for pasted-URL backgrounds (never went through the
        # hosting-channel upload path) — not an error by itself.
        return None
    channel = bot.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(channel_id))
        except discord.HTTPException as e:
            logger.warning(
                f"[v0] custom-bg refresh for guild {guild_id}: hosting channel {channel_id} "
                f"unreachable ({e}) — bot may have lost access or the channel was deleted"
            )
            return None
    try:
        message = await channel.fetch_message(int(message_id))
    except (discord.HTTPException, discord.NotFound) as e:
        logger.warning(
            f"[v0] custom-bg refresh for guild {guild_id}: hosting message {message_id} in "
            f"channel {channel_id} not found ({e}) — was it deleted?"
        )
        return None
    if not message.attachments:
        logger.warning(
            f"[v0] custom-bg refresh for guild {guild_id}: hosting message {message_id} "
            f"has no attachments anymore"
        )
        return None
    return message.attachments[0].url


async def _custom_bg_bytes_for_render(
    session: aiohttp.ClientSession, config_row: dict, bot: commands.Bot | None = None
) -> bytes | None:
    """Render-time counterpart to the strict fetch above: best-effort,
    silent-fallback (same shape as _fetch_sticker_bytes) so a since-removed
    or now-unreachable custom background never fails a join event — it
    just renders with the stock theme background instead for that join.
    Prefers re-fetching a live URL from the hosting message (uploaded
    backgrounds) since the cached custom_background_url for those can be a
    since-expired signed CDN link; falls back to the stored URL either way
    (covers pasted-URL backgrounds, and uploaded ones if the hosting
    message/channel has since been deleted but the last-known link still
    happens to work)."""
    guild_id = config_row.get("guild_id")
    if not config_row.get("ultra_pack_unlocked"):
        logger.info(f"[v0] custom-bg render skipped for guild {guild_id}: ultra_pack_unlocked is False")
        return None
    url = None
    if bot is not None:
        url = await _refresh_custom_bg_url(bot, config_row)
        if url:
            logger.info(f"[v0] custom-bg render for guild {guild_id}: using refreshed hosting-message URL")
        else:
            logger.info(
                f"[v0] custom-bg render for guild {guild_id}: couldn't refresh a live URL from the hosting "
                f"message (channel_id={config_row.get('custom_bg_channel_id')}, "
                f"message_id={config_row.get('custom_bg_message_id')}) — falling back to stored URL"
            )
    if not url:
        url = (config_row.get("custom_background_url") or "").strip()
        if url:
            logger.info(f"[v0] custom-bg render for guild {guild_id}: using stored custom_background_url")
    if not url:
        logger.info(f"[v0] custom-bg render for guild {guild_id}: no usable URL at all — rendering stock background")
        if bot is not None and (config_row.get("custom_bg_message_id") or config_row.get("custom_background_url")):
            from modules import image_host
            asyncio.create_task(image_host.report_render_problem(
                bot, guild_id, "the saved background could not be found again (its hosting message or channel is gone or unreachable)"))
        return None
    data, reason = await _fetch_custom_bg_bytes(session, url)
    if data is None:
        logger.warning(f"[v0] custom-bg render for guild {guild_id}: fetch of '{url}' failed ({reason}) — rendering stock background")
        if bot is not None:
            from modules import image_host
            asyncio.create_task(image_host.report_render_problem(bot, guild_id, f"the saved image could not be loaded ({reason})"))
    else:
        logger.info(f"[v0] custom-bg render for guild {guild_id}: fetched {len(data)} bytes OK")
    return data


async def _gallery_slot_url(bot: commands.Bot, row: dict) -> tuple[str | None, bool]:
    """Live attachment URL for one gallery picture. Returns (url, gone). `gone` is True ONLY when Discord says the
    hosting message/channel no longer exists (the owner deleted the image); a network blip is (None, False)."""
    channel_id, message_id = row.get("channel_id"), row.get("message_id")
    if not channel_id or not message_id:
        return ((row.get("url_cache") or "").strip() or None), False
    try:
        channel = bot.get_channel(int(channel_id)) or await bot.fetch_channel(int(channel_id))
        message = await channel.fetch_message(int(message_id))
    except (discord.NotFound, discord.Forbidden):
        return None, True
    except Exception:
        logger.warning("swallowed exception in _gallery_slot_url", exc_info=True)
        return ((row.get("url_cache") or "").strip() or None), False
    if not message.attachments:
        return None, True
    return message.attachments[0].url, False


def _dm_template(config: dict) -> str:
    """Phase 6b: the text for a DM: the separate DM text when it has real content, else the normal message."""
    return (config.get("dm_message_template") or "").strip() or config["message_template"]


def _dm_is_closed(err) -> bool:
    """True only when Discord says the member cannot be DMed (403, or 400 with error code 50007).
    A rate limit or a 5xx is NOT "closed": those keep the old log-and-skip behavior (no surprise channel post)."""
    return isinstance(err, discord.Forbidden) or getattr(err, "code", None) == 50007


async def _post_dm_fallback(member, config: dict, card_bytes: bytes, ext: str, content: str) -> bool:
    """Phase 6a: the member's DMs are closed and the admin turned on the fallback, so post the same card and text in
    the welcome channel. Never raises. False when there is no usable channel or the post failed."""
    try:
        raw = config.get("channel_id")
        if not raw:
            return False
        channel = member.guild.get_channel(int(raw))
        if channel is None:
            return False
        await channel.send(content=content, file=discord.File(fp=io.BytesIO(card_bytes), filename=f"welcome.{ext}"))
        return True
    except (discord.Forbidden, discord.HTTPException, ValueError, TypeError) as e:
        logger.info(f"[v0] DM-closed fallback post failed for guild {getattr(member.guild, 'id', '?')}: {e}")
        return False


async def _gallery_pick_for_render(
    session: aiohttp.ClientSession, config_row: dict, bot: commands.Bot | None, member_number: int | None = None
) -> tuple:
    """Welcome Card Studio 2b + 8c: the join picture AND that picture's own tweak (crop / text color, may be empty).
    Premium/Plus servers with gallery pictures rotate through them; anyone else (or any error, or an empty gallery) gets
    exactly the old single picture and no tweak. Never raises."""
    try:
        if bot is None:
            return await _custom_bg_bytes_for_render(session, config_row, bot), {}
        from modules.welcome_studio import studio_unlocked
        from modules import welcome_gallery as wg
        guild_id, clone_id = config_row.get("guild_id"), config_row.get("clone_id")
        if not await studio_unlocked(guild_id, clone_id):
            return await _custom_bg_bytes_for_render(session, config_row, bot), {}
        rows = {int(r["slot"]): r for r in await db.gallery_list(guild_id, clone_id) if not r.get("needs_new_picture")}
        mode = wg.clean_mode(config_row.get("rotation_mode"))
        counter = await db.gallery_next_counter(guild_id, clone_id) if mode == wg.MODE_ORDER and len(rows) > 1 else 0
        for _ in range(wg.MAX_PICTURES):
            slot = wg.pick_slot(mode, list(rows), member_number=member_number,
                                last_slot=config_row.get("last_slot_used"), counter=counter)
            if slot is None:
                break
            url, gone = await _gallery_slot_url(bot, rows[slot])
            if gone:
                await db.gallery_flag_missing(guild_id, clone_id, slot)
                rows.pop(slot, None)
                continue
            data, _reason = await _fetch_custom_bg_bytes(session, url) if url else (None, "no url")
            if data is not None:
                if mode == wg.MODE_RANDOM and len(rows) > 1:
                    await db.gallery_set_last_slot(guild_id, clone_id, slot)
                return data, wg.clean_override(rows[slot].get("options_override_json"))
            rows.pop(slot, None)   # this one would not load right now: try another for this join, keep the slot
        return await _custom_bg_bytes_for_render(session, config_row, bot), {}
    except Exception:
        logger.exception("[welcome-gallery] join picture failed, using the old single picture")
        try:
            return await _custom_bg_bytes_for_render(session, config_row, bot), {}
        except Exception:
            logger.warning("swallowed exception in _gallery_pick_for_render", exc_info=True)
            return None, {}


async def _gallery_bg_bytes_for_render(
    session: aiohttp.ClientSession, config_row: dict, bot: commands.Bot | None, member_number: int | None = None
) -> bytes | None:
    """Welcome Card Studio 2b: just the join picture (see `_gallery_pick_for_render`). Never raises."""
    return (await _gallery_pick_for_render(session, config_row, bot, member_number))[0]


_JOIN_RENDER_LIMIT = 4
_JOIN_RENDER_SEM: dict = {}


def _join_render_slots() -> asyncio.Semaphore:
    """Studio 8d: at most a few welcome cards are drawn at the same time per event loop, so a raid of joins queues
    instead of piling up heavy image work. Joins wait their turn; none is dropped."""
    loop = asyncio.get_running_loop()
    sem = _JOIN_RENDER_SEM.get(loop)
    if sem is None:
        _JOIN_RENDER_SEM.clear()
        sem = _JOIN_RENDER_SEM[loop] = asyncio.Semaphore(_JOIN_RENDER_LIMIT)
    return sem


def _suggested_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """Best-effort guess for where to post welcome cards, so the nudge DM
    can propose a concrete channel instead of asking the owner to pick one
    blind. Prefers the guild's configured system channel (where Discord's
    own join messages go), then falls back to a name match, then the
    first channel the bot can actually post in."""
    if guild.me is None:      # permissions_for(None) raises; without our own member nothing can be checked
        return None
    if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
        return guild.system_channel
    for hint in DEFAULT_CHANNEL_NAME_HINTS:
        for channel in guild.text_channels:
            if hint in _plain_name(channel.name) and channel.permissions_for(guild.me).send_messages:
                return channel
    for channel in guild.text_channels:
        if channel.permissions_for(guild.me).send_messages:
            return channel
    return None


STICKER_PREFIX = "sticker_announce_"
TEMPLATE_PREFIX = "template_announce_"
SPIDER_PREFIX = "spider_announce_"
# The automatic "New welcome card: Spider Realm Pro / Try it free (3 days)" post in #mod-logs is switched OFF: nothing is
# sent to any server. The Try / No thanks buttons on messages that were already posted still work (_handle_spider_button),
# and the table and sender are kept, so turning it back on later is flipping this flag.
SPIDER_ANNOUNCE_ENABLED = False


class StickerAnnounceView(discord.ui.View):
    """Sent once (now in #mod-logs, combined with TemplateAnnounceView's
    buttons when both apply — see _send_card_features_post) letting a
    guild that ALREADY had welcome cards enabled know cards can now
    include an animated sticker (already live for them, since
    card_style defaults to 'gif' and sticker_url now defaults to a real
    working GIF). Fixed-custom_id buttons so on_interaction can handle a
    tap on an old post even after a bot restart."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Looks good", style=discord.ButtonStyle.success, emoji="✅",
            custom_id=f"{STICKER_PREFIX}ack:{guild_id}",
        ))
        self.add_item(discord.ui.Button(
            label="Turn sticker off", style=discord.ButtonStyle.secondary, emoji="🚫",
            custom_id=f"{STICKER_PREFIX}disable:{guild_id}",
        ))


class TemplateAnnounceView(discord.ui.View):
    """Sent once (now in #mod-logs, combined with StickerAnnounceView's
    buttons when both apply — see _send_card_features_post) to a guild
    whose welcome card is still the plain flat-color card (either
    because it was customized before the designed template existed, or
    because colors/shape have been customized since) — invites a tap to
    try the new welcome_bg_wolf.png template card. Purely opt-in:
    tapping "No thanks" leaves the existing card exactly as it is, and
    set_welcome_config never overrides it again once a choice is
    recorded here. Same fixed-custom_id pattern as StickerAnnounceView,
    for the same restart-survival reason."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Try the new look", style=discord.ButtonStyle.success, emoji="✨",
            custom_id=f"{TEMPLATE_PREFIX}try:{guild_id}",
        ))
        self.add_item(discord.ui.Button(
            label="Keep my card", style=discord.ButtonStyle.secondary, emoji="🚫",
            custom_id=f"{TEMPLATE_PREFIX}decline:{guild_id}",
        ))


def _build_card_announce_view(guild_id: int, *, sticker: bool, template: bool) -> discord.ui.View:
    """Combined view for _send_card_features_post — includes only
    whichever group(s) actually apply, same shape as
    _views_combined_join_offer.py's _build_view."""
    view = discord.ui.View(timeout=None)
    if sticker:
        for item in StickerAnnounceView(guild_id).children:
            view.add_item(item)
    if template:
        for item in TemplateAnnounceView(guild_id).children:
            view.add_item(item)
    return view


def _open_card_groups(interaction: discord.Interaction) -> set[str]:
    """Which announcement group(s) still have live buttons on the
    message this interaction fired from — read off the actual
    components rather than tracked state, same approach as
    _views_combined_join_offer.py's _open_groups."""
    groups: set[str] = set()
    for row in interaction.message.components:
        for child in getattr(row, "children", []):
            cid = getattr(child, "custom_id", None) or ""
            if cid.startswith(STICKER_PREFIX):
                groups.add("sticker")
            elif cid.startswith(TEMPLATE_PREFIX):
                groups.add("template")
    return groups


class WelcomeNudgeView(discord.ui.View):
    """Sent to the server owner's DMs when a guild has never turned on
    welcome cards. Approve enables it immediately with the suggested
    channel/template; Deny records that so the owner isn't asked again
    every cycle. No callbacks live on the buttons themselves — the
    custom_id encodes guild_id/channel_id so WelcomeCog.on_interaction can
    handle a tap on an old DM even after a bot restart, the same pattern
    ArchiveCog uses for its vote button (decorator-bound callbacks can't
    survive process restarts; bot.add_view() only reattaches views with
    fixed custom_ids, and this view's state is per-guild, not fixed)."""

    def __init__(self, guild_id: int, channel_id: int | None, template: str):
        super().__init__(timeout=None)
        channel_part = channel_id if channel_id else 0
        self.add_item(discord.ui.Button(
            label="Turn on welcome cards", style=discord.ButtonStyle.success, emoji="✅",
            custom_id=f"welcome_nudge_approve:{guild_id}:{channel_part}",
        ))
        self.add_item(discord.ui.Button(
            label="Not now", style=discord.ButtonStyle.secondary, emoji="✖️",
            custom_id=f"welcome_nudge_deny:{guild_id}",
        ))
        # Kept for reference/display only — approval now reads the live
        # message_template from the DB row (set by _send_nudge, and
        # possibly since changed by an Edit tap) rather than this value.
        self.template = template
        self.add_item(discord.ui.Button(
            label="Edit message", style=discord.ButtonStyle.secondary, emoji="📝",
            custom_id=f"welcome_nudge_edit:{guild_id}",
        ))
        self.add_item(discord.ui.Button(
            label="Customize Card", style=discord.ButtonStyle.primary, emoji="✨",
            custom_id=f"welcome_nudge_ultra:{guild_id}",
        ))


class WelcomeNudgeEditModal(discord.ui.Modal, title="Edit welcome message"):
    template = discord.ui.TextInput(
        label="Message ({member} {guild} {count})",
        style=discord.TextStyle.paragraph, max_length=300,
    )

    def __init__(self, guild_id: int, channel_id: int | None, current_template: str):
        super().__init__()
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.template.default = current_template

    async def on_submit(self, interaction: discord.Interaction):
        # Ack first, same reason as the approve button below: the DB
        # write can outrun Discord's 3-second window, which is what was
        # causing "The application didn't respond in time" here too even
        # though the edit was going through.
        await interaction.response.defer()
        clone_id = getattr(interaction.client, "clone_id", None)
        new_template = str(self.template.value).strip()
        # Saved with enabled left as-is (still False until Approve is
        # tapped) so the row exists and Approve later just flips enabled
        # on, picking up this exact edited wording — no re-derivation.
        await db.set_welcome_config(self.guild_id, clone_id=clone_id, message_template=new_template)
        guild = interaction.client.get_guild(self.guild_id)
        preview_text = new_template
        if guild:
            member = guild.get_member(interaction.user.id) or interaction.user
            preview_text = _apply_template(new_template, member) if hasattr(member, "mention") else new_template
        view = WelcomeNudgeView(self.guild_id, self.channel_id, new_template)
        new_content = f"Updated. Here's the message it'll send:\n\n{preview_text}"
        # Components V2 messages (e.g. the join-DM wizard that also opens this
        # modal) permanently reject content=/embeds= — even on edit — so don't
        # attempt the edit at all; send the update as a fresh classic message.
        source_msg = getattr(interaction, "message", None)
        if source_msg is not None and source_msg.flags.components_v2:
            await interaction.followup.send(content=new_content, view=view, ephemeral=True)
            return
        try:
            await interaction.edit_original_response(content=new_content, view=view)
        except discord.HTTPException as e:
            # The DM message this modal edits was sometimes originally sent
            # with an attachment (see _send_nudge's dm.send(..., file=file,
            # view=view) above) — editing an attachment-bearing message's
            # content together with a fresh view can hit Discord's "content
            # can't be used with this message" family of 400s depending on
            # how that original message was rendered. Falling back to a
            # followup message guarantees the updated text/buttons still
            # reach the owner instead of the interaction silently erroring.
            logger.info(f"[v0] Couldn't edit welcome-nudge message directly, sending followup instead: {e}")
            await interaction.followup.send(content=new_content, view=view)


class WelcomeCog(GuildOnlyCog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._recent_joins = {}  # Track recent joins to prevent duplicate welcome messages

    async def cog_load(self):
        mount_admin_command(
            self.bot, self.hostingchannel, name="hostingchannel",
            description="[Bot owner] Use THIS channel to host images uploaded via /welcome custombg",
        )
        await self._ensure_spider_table()
        self._nudge_owners.start()
        self._announce_card_features.start()
        if SPIDER_ANNOUNCE_ENABLED:
            self._announce_spider_pro.start()
        self._expire_card_trials.start()
        self._expire_ultra_trials.start()

    async def cog_unload(self):
        self._nudge_owners.cancel()
        self._announce_card_features.cancel()
        self._announce_spider_pro.cancel()
        self._expire_card_trials.cancel()
        self._expire_ultra_trials.cancel()

    def _is_duplicate_join(self, member: discord.Member) -> bool:
        """Check if this join event was already processed recently (within 3 seconds).
        Prevents duplicate welcome messages from multiple on_member_join handlers."""
        import time
        key = (member.guild.id, member.id)
        now = time.time()
        
        if key in self._recent_joins:
            elapsed = now - self._recent_joins[key]
            if elapsed < 3:  # Within 3 seconds = duplicate event
                logger.warning(f"[WELCOME] Duplicate join detected for {member.id} in {member.guild.id} "
                              f"(elapsed: {elapsed:.2f}s) — skipping duplicate welcome message")
                return True
            # Cleanup old entries (older than 10 seconds)
            if elapsed > 10:
                del self._recent_joins[key]
        
        # Record this join
        self._recent_joins[key] = now
        return False

    # ---- auto-posted setup wizard, fired from bot.py's on_guild_join ----

    async def post_setup_wizard_on_join(self, guild: discord.Guild):
        """Posts the /welcome setup wizard directly in-channel the moment
        the bot joins — no command needed. Unlike the DM-based quickstart
        (quickstart.py), this is visible to the whole server and usable
        by anyone with Manage Server (invoker_id=None on every dynamic
        item in the wizard), not just whoever happens to read their DMs.
        Best-effort: a guild
        with no postable channel, or a closed system channel, is skipped
        silently rather than blocking the join handler."""
        channel = _suggested_channel(guild)
        if not channel:
            return
        try:
            clone_id = getattr(self.bot, "clone_id", None)
            config = await db.get_welcome_config(guild.id, clone_id=clone_id)
            greeting = (
                f"👋 Thanks for adding me to **{guild.name}**! Let's start with this first — "
                f"set up your welcome cards below (anyone with **Manage Server** can use this):"
            )
            view = build_wizard_view(guild.id, clone_id, None, config, greeting=greeting,
                                     goodbye=await fetch_goodbye(guild.id, clone_id))
            # NOTE: LayoutView (Components V2) rejects content= alongside
            # view= — the greeting text above is rendered inside the view
            # itself instead. See build_wizard_view's greeting param.
            message = await channel.send(view=view)
            await db.set_welcome_wizard_pointer(guild.id, message.channel.id, message.id, None, clone_id=clone_id)
        except (discord.HTTPException, discord.Forbidden) as e:
            logger.info(f"[v0] Auto-posted setup wizard skipped for guild {guild.id}: {e}")
        except Exception as e:
            logger.error(f"[v0] Auto-posted setup wizard failed for guild {guild.id}: {e}")

    async def build_join_notice_field(self, guild: discord.Guild, *, clone_id=None):
        """Returns (title, body) for the combined on-join DM (see bot.py's
        _send_combined_owner_join_dm), or None if this notice has already
        been sent for this guild. One-time-ever, guarded by
        onboarding_dm_sent in the DB (not memory), same pattern as
        ShipCog.build_join_notice_field."""
        config = await db.get_welcome_config(guild.id, clone_id=clone_id)
        if config.get("onboarding_dm_sent"):
            return None

        await db.set_welcome_config(guild.id, clone_id=clone_id, onboarding_dm_sent=True)

        return (
            "🖼️ Welcome cards + Customize Card",
            "I already dropped a setup wizard in the server for welcome-card images. "
            "Want the card background to be your own png/jpg instead of the built-in themes? "
            f"That's Customize Card (${bot_config.ULTRA_PACK_FEE_USD:g} one-time, whole server) — "
            "run `/welcome buyultra` anytime.",
        )

    @commands.Cog.listener()
    async def on_ready(self):
        """Once per process: a quiet check that this bot (main or clone) can use the image hosting channel (owners are told
        only if not), then every 12 hours the mover that keeps every server's saved background in that channel."""
        from modules import image_host
        asyncio.create_task(image_host.background_jobs(self.bot))

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "")
        if custom_id.startswith("welcome_nudge_approve:"):
            _, guild_id_s, channel_id_s = custom_id.split(":")
            guild_id, channel_id = int(guild_id_s), int(channel_id_s)
            if not channel_id:
                await interaction.response.send_message(
                    "I couldn't find a channel I can post in for that server anymore — "
                    "run `/welcome enable` there directly once you've picked one.", ephemeral=True,
                )
                return
            # Ack immediately — the three DB round-trips below can add up
            # to more than Discord's 3-second interaction window,
            # especially on a cold DB connection, which is what was
            # causing "The application didn't respond in time" even
            # though the change was going through. Deferring first buys
            # up to 15 minutes to finish the writes and edit afterward.
            await interaction.response.defer()
            clone_id = getattr(self.bot, "clone_id", None)
            # Read the row instead of recomputing a fresh suggestion — an
            # Edit tap may have already changed message_template, and
            # Approve must not silently discard that.
            config = await db.get_welcome_config(guild_id, clone_id=clone_id)
            await db.set_welcome_config(
                guild_id, clone_id=clone_id, enabled=True, channel_id=channel_id,
                message_template=config.get("message_template"),
            )
            await db.set_welcome_nudge_status(guild_id, "approved", clone_id=clone_id)
            await interaction.edit_original_response(
                content="✅ Welcome cards are on. Fine-tune the message or colors anytime with "
                        "`/welcome message` or `/welcome colors`.",
                view=None, attachments=[],
            )
        elif custom_id.startswith("welcome_nudge_edit:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            config = await db.get_welcome_config(guild_id, clone_id=clone_id)
            channel_id = config.get("channel_id")
            await interaction.response.send_modal(
                WelcomeNudgeEditModal(guild_id, channel_id, config.get("message_template") or "")
            )
        elif custom_id.startswith("welcome_nudge_deny:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            # Deferred first for the same reason as approve/edit above —
            # any one of these DB calls can outrun Discord's 3-second
            # window and surface as "didn't respond in time" even when
            # the write itself succeeds.
            await interaction.response.defer()
            await db.set_welcome_nudge_status(guild_id, "denied", clone_id=clone_id)
            await interaction.edit_original_response(
                content="Got it — won't ask again. Turn it on anytime with `/welcome setup`.",
                view=None, attachments=[],
            )
        elif custom_id.startswith("welcome_nudge_ultra:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            config = await db.get_welcome_config(guild_id, clone_id=clone_id)
            if config.get("ultra_pack_unlocked") and not config.get("ultra_trial_active"):
                await interaction.response.send_message(
                    "This server already owns Customize Card — set your background with `/welcome custombg`.",
                    ephemeral=True,
                )
                return
            # Used to just describe the feature and tell the owner to go
            # type `/welcome buyultra` themselves — pure friction for
            # what should be one tap. Calls the exact same
            # start_ultra_pack_payment flow the slash command and the
            # in-wizard Customize Card button (WelcomeUltraPackButton in
            # _views_welcome.py) already use, so this pulls up the real
            # Selar payment link right here instead of just talking about
            # it. ephemeral+thinking since start_ultra_pack_payment posts
            # its own separate ephemeral embed via followup — there's no
            # existing wizard message here to edit in place.
            await interaction.response.defer(ephemeral=True, thinking=True)
            from discord_bot.views_card_pack import start_ultra_pack_payment
            await start_ultra_pack_payment(interaction, guild_id=guild_id)
        elif custom_id.startswith(f"{STICKER_PREFIX}ack:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            await interaction.response.defer()
            await db.set_sticker_announce_status(guild_id, "acknowledged", clone_id=clone_id)
            await self._finish_sticker_announce(
                interaction, guild_id,
                "✅ Nice — no action needed, it's already live. Change it anytime with "
                "`/welcome sticker` or `/welcome style`.",
            )
        elif custom_id.startswith(f"{STICKER_PREFIX}disable:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            await interaction.response.defer()
            await db.set_welcome_config(guild_id, clone_id=clone_id, card_style="static", sticker_url="")
            await db.set_sticker_announce_status(guild_id, "disabled", clone_id=clone_id)
            await self._finish_sticker_announce(
                interaction, guild_id,
                "🚫 Turned off — your welcome card is back to the plain version. "
                "Re-enable anytime with `/welcome sticker <url>`.",
            )
        elif custom_id.startswith(SPIDER_PREFIX):
            await self._handle_spider_button(interaction, custom_id)
        elif custom_id.startswith(f"{TEMPLATE_PREFIX}try:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            await interaction.response.defer()
            await db.set_welcome_config(guild_id, clone_id=clone_id, use_template=True)
            await db.set_template_announce_status(guild_id, "tried", clone_id=clone_id)
            await self._finish_template_announce(
                interaction, guild_id,
                "✨ Switched on — new members will see the new card starting now. "
                "Change it back anytime with `/welcome colors`.",
            )
        elif custom_id.startswith(f"{TEMPLATE_PREFIX}decline:"):
            guild_id = int(custom_id.split(":", 1)[1])
            clone_id = getattr(self.bot, "clone_id", None)
            await interaction.response.defer()
            await db.set_template_announce_status(guild_id, "declined", clone_id=clone_id)
            await self._finish_template_announce(
                interaction, guild_id, "Got it — your card stays exactly as it is.",
            )

    @tasks.loop(hours=24)
    async def _nudge_owners(self):
        """Once a day, posts a reminder in the #mod-logs channel of any
        guild that has never turned welcome cards on — skipping guilds
        that already said no, and staying quiet for guilds with no
        mod-logs channel set up. The post includes a rendered preview
        built from that server's own name/icon, plus Approve/Deny
        buttons, so turning it on takes one tap instead of a wizard."""
        clone_id = getattr(self.bot, "clone_id", None)
        for guild in _rest.awake("welcome_nudges", quiet_rebuild.fresh(self.bot.guilds)):
            if guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue          # server asleep (no activity for days): promos wait, picked up on the first tick after it wakes
            try:
                config = await db.get_welcome_config(guild.id, clone_id=clone_id)
                if config.get("enabled"):
                    continue
                if config.get("nudge_status") == "denied":
                    continue
                if config.get("nudge_sent_at"):
                    continue  # already nudged once and not denied — don't spam every cycle
                # Fire-and-forget: keeps this guild's mod-logs lookup/post
                # from stalling every other guild in this pass.
                self.bot.loop.create_task(self._send_nudge(guild, clone_id))
            except Exception as e:
                logger.error(f"[v0] welcome nudge failed for guild {guild.id}: {e}")

    @_nudge_owners.before_loop
    async def _before_nudge_owners(self):
        await self.bot.wait_until_ready()

    @tasks.loop(hours=24)
    async def _announce_card_features(self):
        """Combines what used to be two separate daily owner DMs —
        _announce_sticker_feature and _announce_template_feature — into
        ONE post in the guild's #mod-logs channel. Both used to fire
        independently under the exact same guard (welcome enabled,
        use_template False), so any guild matching that got two separate
        DMs in the same pass; this checks both conditions together and
        sends at most one post covering whichever of the two still needs
        announcing. Stays quiet entirely if the guild has no #mod-logs
        channel configured (or it's been deleted) — same as _send_nudge."""
        clone_id = getattr(self.bot, "clone_id", None)
        for guild in _rest.awake("welcome_nudges", quiet_rebuild.fresh(self.bot.guilds)):
            if guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue          # server asleep (no activity for days): promos wait, picked up on the first tick after it wakes
            try:
                config = await db.get_welcome_config(guild.id, clone_id=clone_id)
                if not config.get("enabled"):
                    continue  # covered by _nudge_owners instead
                if config.get("use_template", True):
                    continue  # already on the new card, which also has the sticker — nothing to announce

                sticker_needed = (
                    not config.get("sticker_announce_status")
                    and not config.get("sticker_announced_at")
                )
                # The old "try the new designed (wolf) card" offer is retired --
                # Spider Realm Pro (see _announce_spider_pro) replaces it.
                template_needed = False
                if not sticker_needed and not template_needed:
                    continue
                self.bot.loop.create_task(
                    self._send_card_features_post(guild, config, clone_id, sticker_needed, template_needed)
                )
            except Exception as e:
                logger.error(f"[v0] card-features announcement failed for guild {guild.id}: {e}")

    @_announce_card_features.before_loop
    async def _before_announce_card_features(self):
        await self.bot.wait_until_ready()

    # ── Spider Realm Pro announcement ─────────────────────────────────────
    # Automatic, once per server: posts a preview of the Spider Realm Pro card
    # in the server's #mod-logs with Try / No thanks buttons. Tracked in its
    # own small table (created here, so no schema-version bump is needed).

    async def _ensure_spider_table(self):
        from database import get_pool
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS welcome_spider_announce (
                    guild_id BIGINT NOT NULL,
                    clone_id BIGINT,
                    sent_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    status   TEXT
                )
            """)
            await conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS welcome_spider_announce_uq
                ON welcome_spider_announce (guild_id, (COALESCE(clone_id, -1)))
            """)

    async def _spider_announced_ids(self, clone_id) -> set:
        from database import get_pool
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT guild_id FROM welcome_spider_announce WHERE clone_id IS NOT DISTINCT FROM $1", clone_id,
            )
        return {r["guild_id"] for r in rows}

    async def _mark_spider(self, guild_id: int, clone_id, status: str | None = None):
        from database import get_pool
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO welcome_spider_announce (guild_id, clone_id, status) VALUES ($1, $2, $3)
                ON CONFLICT (guild_id, (COALESCE(clone_id, -1)))
                DO UPDATE SET status = COALESCE($3, welcome_spider_announce.status)
                """,
                guild_id, clone_id, status,
            )

    @tasks.loop(hours=24)
    async def _announce_spider_pro(self):
        if not SPIDER_ANNOUNCE_ENABLED:
            return                                   # offer is off: never post it (belt and braces with cog_load)
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            done = await self._spider_announced_ids(clone_id)
        except Exception as e:
            logger.error(f"[v0] spider announce: couldn't load sent list: {e}")
            return
        for guild in _rest.awake("welcome_nudges", quiet_rebuild.fresh(self.bot.guilds)):
            if guild.id in done:
                continue
            if guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue          # server asleep (no activity for days): promos wait, picked up on the first tick after it wakes
            try:
                config = await db.get_welcome_config(guild.id, clone_id=clone_id)
                if not config.get("enabled") or config.get("card_theme") == "spider_pro":
                    continue
                if await self._send_spider_post(guild, config, clone_id):
                    await asyncio.sleep(2)   # gentle pacing between servers
            except Exception as e:
                logger.error(f"[v0] spider announce failed for guild {guild.id}: {e}")

    @_announce_spider_pro.before_loop
    async def _before_announce_spider_pro(self):
        await self.bot.wait_until_ready()

    async def _send_spider_post(self, guild: discord.Guild, config: dict, clone_id) -> bool:
        """Returns True if a post was actually sent. Servers without a usable
        #mod-logs channel are skipped without being marked, so they still get it
        once they set one up."""
        automod_config = await db.get_automod_config(guild.id, clone_id=clone_id)
        log_channel_id = automod_config.get("log_channel_id")
        log_channel = guild.get_channel(int(log_channel_id)) if log_channel_id else None
        if log_channel is None or not log_channel.permissions_for(guild.me).send_messages:
            return False

        unlocked = bool(config.get("card_pack_unlocked"))
        trial_available = not unlocked and not config.get("card_pack_trial_used")
        if unlocked:
            offer, button = "It's included in your Card Pack, so you can switch to it for free.", "Use Spider Realm Pro"
        elif trial_available:
            offer, button = "Try it **free for 3 days**, no payment needed.", "Try it free (3 days)"
        else:
            offer, button = "Unlock it, and every other premium look, with the Welcome Card Pack.", "How to unlock"

        file = None
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(str(guild.me.display_avatar.replace(size=256).url),
                                       timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    avatar_bytes = await resp.read()
            card_bytes, image_format = await asyncio.to_thread(
                render_welcome_card, avatar_bytes, guild.me.display_name, f"Member #{guild.member_count}",
                guild_name=guild.name, use_template=True, theme="spider_pro",
            )
            ext = "gif" if image_format == "GIF" else "png"
            file = discord.File(fp=io.BytesIO(card_bytes), filename=f"spider_pro.{ext}")
        except Exception as e:
            logger.warning(f"[v0] spider announce: preview render failed for guild {guild.id}: {e}")

        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(
            label=button, style=discord.ButtonStyle.success, emoji="✨",
            custom_id=f"{SPIDER_PREFIX}try:{guild.id}",
        ))
        view.add_item(discord.ui.Button(
            label="No thanks", style=discord.ButtonStyle.secondary, emoji="🚫",
            custom_id=f"{SPIDER_PREFIX}no:{guild.id}",
        ))
        content = (
            f"🕷️ New welcome card for **{guild.name}**: **Spider Realm Pro**. {offer} "
            f"Your current card stays exactly as it is unless you switch.\n\nHere's what it looks like:"
        )
        try:
            if file:
                await log_channel.send(content=content, file=file, view=view)
            else:
                await log_channel.send(content=content, view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.info(f"[v0] spider announce post failed in guild={guild.id}: {e}")
            await self._mark_spider(guild.id, clone_id, "failed")
            return False
        await self._mark_spider(guild.id, clone_id, "sent")
        return True

    async def _handle_spider_button(self, interaction: discord.Interaction, custom_id: str):
        action, guild_id_s = custom_id[len(SPIDER_PREFIX):].split(":", 1)
        guild_id = int(guild_id_s)
        clone_id = getattr(self.bot, "clone_id", None)
        if interaction.guild is None or interaction.guild.id != guild_id:
            await interaction.response.send_message("This button belongs to a different server.", ephemeral=True)
            return
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message("Only someone with **Manage Server** can answer this.", ephemeral=True)
            return
        await interaction.response.defer()

        async def finish(note: str):
            await interaction.edit_original_response(
                content=interaction.message.content + f"\n> {note}", view=None,
            )

        if action == "no":
            await self._mark_spider(guild_id, clone_id, "declined")
            await finish("Got it. Your card stays exactly as it is.")
            return

        config = await db.get_welcome_config(guild_id, clone_id=clone_id)
        if config.get("card_pack_unlocked"):
            await db.set_welcome_config(guild_id, clone_id=clone_id, card_theme="spider_pro", use_template=True)
            note = "✅ Switched to Spider Realm Pro. Change it anytime with `/welcome theme`."
            status = "switched"
        elif not config.get("card_pack_trial_used"):
            await db.start_welcome_card_trial(guild_id, interaction.user.id, clone_id=clone_id)
            await db.set_welcome_config(guild_id, clone_id=clone_id, card_theme="spider_pro", use_template=True)
            note = ("✅ Spider Realm Pro is live for **3 days**. Run `/welcome buypack` to keep it for good. "
                    + ("Otherwise your previous card, with its sticker and colors, comes back on its own."
                       if not config.get("use_template", True) else "Otherwise it switches back to the free Wolf look."))
            status = "trial"
        else:
            await interaction.followup.send(
                "This server already used its free trial. Run `/welcome buypack` to unlock Spider Realm Pro "
                "and every other premium look.", ephemeral=True,
            )
            await self._mark_spider(guild_id, clone_id, "info")
            return
        await self._mark_spider(guild_id, clone_id, status)
        await refresh_posted_wizard(self.bot, guild_id, clone_id)
        await finish(note)

    @tasks.loop(hours=24)
    async def _expire_card_trials(self):
        """Once a day, reverts any guild whose free 3-day premium-theme
        trial (see /welcome theme's `theme` command) has run out and
        hasn't been converted into an actual purchase — back to the free
        'wolf' look — and lets whoever started the trial know. A guild
        that bought the pack, or switched back to wolf itself, is simply
        never returned by get_due_card_trial_expirations, so this only
        ever touches guilds that genuinely need the revert."""
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            due = await db.get_due_card_trial_expirations(clone_id)
        except Exception as e:
            logger.error(f"[v0] Failed to fetch due card-trial expirations: {e}")
            return
        for row in _rest.awake("welcome_trials", due):
            self.bot.loop.create_task(self._expire_one_card_trial(row, clone_id))

    @_expire_card_trials.before_loop
    async def _before_expire_card_trials(self):
        await self.bot.wait_until_ready()

    async def _expire_one_card_trial(self, row: dict, clone_id: int | None):
        """Reverts one guild's expired trial and notifies whoever started
        it — DM first, falling back to the guild's #mod-logs channel
        (discord_automod_config.log_channel_id, same lookup _send_nudge
        uses) if the DM fails for any reason (DMs closed, not in a mutual
        server, etc). Stays completely quiet (but still reverts the theme)
        if neither is available — the revert itself is the part that
        matters; the notification is a courtesy on top."""
        guild_id = row["guild_id"]
        try:
            restored_flat = await db.clear_expired_card_trial(guild_id, clone_id)
        except Exception as e:
            logger.error(f"[v0] Failed to clear expired card trial for guild {guild_id}: {e}")
            return

        guild = self.bot.get_guild(guild_id)
        theme_name = (row.get("card_theme") or "premium").replace("_", " ").title()
        admin_id = row.get("card_pack_trial_admin_id")
        message = (
            f"👋 Your **{theme_name}** welcome-card trial in **{guild.name if guild else 'your server'}** "
            + ("just ended after 3 days, so your previous card (with its animated sticker and colors) is back. "
               if restored_flat else "just ended after 3 days, so it's back to the free Wolf look. ") +
            f"Run `/welcome buypack` in the server anytime to unlock **{theme_name}** (and every other "
            f"premium look) for good."
        )

        dm_sent = False
        if admin_id:
            try:
                admin_user = self.bot.get_user(admin_id) or await self.bot.fetch_user(admin_id)
                await admin_user.send(message)
                dm_sent = True
            except Exception as e:
                logger.info(f"[v0] Card-trial expiry DM failed for user {admin_id} (guild {guild_id}), falling back to mod-logs: {e}")

        if not dm_sent and guild is not None:
            try:
                automod_config = await db.get_automod_config(guild_id, clone_id=clone_id)
                log_channel_id = automod_config.get("log_channel_id")
                log_channel = guild.get_channel(int(log_channel_id)) if log_channel_id else None
                if log_channel is not None:
                    mention = f"<@{admin_id}> " if admin_id else ""
                    await log_channel.send(f"{mention}{message}")
            except Exception as e:
                logger.error(f"[v0] Card-trial expiry mod-logs fallback failed for guild {guild_id}: {e}")

        await refresh_posted_wizard(self.bot, guild_id, clone_id)

    @tasks.loop(hours=6)
    async def _expire_ultra_trials(self):
        """Tells the admin who started a Customize Card trial that it ended.
        The fallback itself needs no work: get_welcome_config stops
        overlaying ultra_pack_unlocked, so joins render the server's normal
        configured card again."""
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            due = await db.get_due_ultra_trial_expirations(clone_id)
        except Exception as e:
            logger.error(f"[v0] Failed to fetch due ultra-trial expirations: {e}")
            return
        for row in _rest.awake("welcome_trials", due):
            guild_id = row["guild_id"]
            try:
                await db.mark_ultra_trial_notified(guild_id, clone_id)
            except Exception as e:
                logger.error(f"[v0] Couldn't mark ultra trial notified for guild {guild_id}: {e}")
                continue
            if row.get("ultra_pack_unlocked"):
                continue  # bought it meanwhile, nothing to announce
            guild = self.bot.get_guild(guild_id)
            admin_id = row.get("ultra_trial_admin_id")
            message = (
                f"👋 Your free {db_module.ULTRA_TRIAL_DAYS}-day **Customize Card** trial in **{guild.name if guild else 'your server'}** just ended, "
                f"so welcomes are back to your server's normal card. Your custom design is saved — "
                f"run `/welcome buyultra` to unlock it for good (${bot_config.ULTRA_PACK_FEE_USD:g}, one-time)."
            )
            sent = False
            if admin_id:
                try:
                    user = self.bot.get_user(admin_id) or await self.bot.fetch_user(admin_id)
                    await user.send(message)
                    sent = True
                except Exception as e:
                    logger.info(f"[v0] Ultra-trial expiry DM failed for {admin_id} (guild {guild_id}): {e}")
            if not sent and guild is not None:
                try:
                    am = await db.get_automod_config(guild_id, clone_id=clone_id)
                    ch_id = am.get("log_channel_id")
                    ch = guild.get_channel(int(ch_id)) if ch_id else None
                    if ch is not None:
                        await ch.send(f"{f'<@{admin_id}> ' if admin_id else ''}{message}")
                except Exception as e:
                    logger.error(f"[v0] Ultra-trial mod-logs fallback failed for guild {guild_id}: {e}")
            try:
                await refresh_posted_wizard(self.bot, guild_id, clone_id)
            except Exception:
                logger.warning("swallowed exception in WelcomeCog._expire_ultra_trials", exc_info=True)
                pass

    @_expire_ultra_trials.before_loop
    async def _before_expire_ultra_trials(self):
        await self.bot.wait_until_ready()

    async def _send_card_features_post(self, guild: discord.Guild, config: dict, clone_id: int | None,
                                        sticker_needed: bool, template_needed: bool):
        """Posts the combined sticker+template announcement ONCE in the
        guild's #mod-logs channel. Marked sent regardless of post
        success/failure (or of the channel not existing) so a guild
        without mod-logs doesn't get re-checked and re-skipped forever."""
        try:
            automod_config = await db.get_automod_config(guild.id, clone_id=clone_id)
            log_channel_id = automod_config.get("log_channel_id")
            log_channel = guild.get_channel(int(log_channel_id)) if log_channel_id else None
            if log_channel is None:
                logger.info(f"[v0] card-features announcement skipped, no mod-logs channel guild={guild.id}")
                return

            preview_member = guild.me
            file = None
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(str(preview_member.display_avatar.replace(size=256).url),
                                            timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        avatar_bytes = await resp.read()
                    if sticker_needed:
                        # Render the guild's ACTUAL current card (with the
                        # sticker) — this is a "here's what you already have"
                        # heads-up, not a preview of something new to opt into.
                        sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
                        custom_bg_bytes = await _custom_bg_bytes_for_render(session, config, self.bot)
                        card_bytes, image_format = await asyncio.to_thread(
                            render_welcome_card,
                            avatar_bytes, preview_member.display_name, f"Member #{guild.member_count}",
                            background_color=config["background_color"], accent_color=config["accent_color"],
                            sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                            guild_name=guild.name, use_template=config.get("use_template", True),
                            theme=config.get("card_theme", "wolf"), custom_background_bytes=custom_bg_bytes,
                            ultra_options=await options_for_render(config),   # studio-only keys dropped unless Premium/Plus
                            avatar_shape=await avatar_shape_for_render(config),
                        )
                    else:
                        # Template-only: PREVIEW of the new template card,
                        # since by definition this guild is still on the flat one.
                        card_bytes, image_format = await asyncio.to_thread(
                            render_welcome_card,
                            avatar_bytes, preview_member.display_name, f"Member #{guild.member_count}",
                            guild_name=guild.name, use_template=True,
                            theme=config.get("card_theme", "wolf"),
                        )
                ext = "gif" if image_format == "GIF" else "png"
                file = discord.File(fp=io.BytesIO(card_bytes), filename=f"preview.{ext}")
            except Exception as e:
                logger.warning(f"[v0] couldn't render card-features announcement preview for guild {guild.id}: {e}")

            parts = []
            if sticker_needed:
                parts.append(
                    f"🎉 **{guild.name}**'s welcome cards can now include an animated sticker, and "
                    f"it's already live (no setup needed)."
                )
            if template_needed:
                parts.append(
                    f"✨ There's also a new designed welcome card available for **{guild.name}**. "
                    f"Current colors/style are untouched either way."
                )
            intro = " ".join(parts) + "\n\nHere's what it looks like now:" if sticker_needed else " ".join(parts) + "\n\nHere's a preview of the new look:"
            view = _build_card_announce_view(guild.id, sticker=sticker_needed, template=template_needed)

            if file:
                await log_channel.send(content=intro, file=file, view=view)
            else:
                await log_channel.send(content=intro, view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.info(f"[v0] card-features announcement post failed in mod-logs guild={guild.id}: {e}")
        except Exception as e:
            logger.error(f"[v0] card-features announcement failed for guild {guild.id}: {e}")
        finally:
            if sticker_needed:
                await db.mark_sticker_announcement_sent(guild.id, clone_id=clone_id)
            if template_needed:
                await db.mark_template_announcement_sent(guild.id, clone_id=clone_id)

    async def _finish_sticker_announce(self, interaction: discord.Interaction, guild_id: int, note: str):
        """Answer the sticker half, keeping the template half's buttons
        (if present and still unanswered)."""
        still_open = _open_card_groups(interaction)
        still_open.discard("sticker")
        template_open = "template" in still_open
        content = interaction.message.content + f"\n> {note}"
        view = _build_card_announce_view(guild_id, sticker=False, template=template_open) if template_open else None
        await interaction.edit_original_response(content=content, view=view, attachments=interaction.message.attachments)

    async def _finish_template_announce(self, interaction: discord.Interaction, guild_id: int, note: str):
        """Answer the template half, keeping the sticker half's buttons
        (if present and still unanswered)."""
        still_open = _open_card_groups(interaction)
        still_open.discard("template")
        sticker_open = "sticker" in still_open
        content = interaction.message.content + f"\n> {note}"
        view = _build_card_announce_view(guild_id, sticker=sticker_open, template=False) if sticker_open else None
        await interaction.edit_original_response(content=content, view=view, attachments=interaction.message.attachments)

    async def _send_nudge(self, guild: discord.Guild, clone_id: int | None):
        """Posts the reminder ONCE in the guild's #mod-logs channel
        (discord_automod_config.log_channel_id) — never to DMs, and never
        fires twice. If the guild has no mod-logs channel configured, or
        the channel was deleted since, this stays completely quiet: no
        DM fallback, no retry, nothing posted anywhere else. Runs as a
        fire-and-forget background task (see _nudge_owners), so it
        catches its own errors instead of relying on a caller's
        try/except.

        Previously this sent the same reminder as an owner DM, twice,
        2 minutes apart — that was the bug: two DMs firing for what's
        meant to be a single one-time nudge, landing in the owner's
        personal inbox instead of a channel mods/admins can actually see
        together. Now it's a single post, mod-logs-channel only."""
        try:
            if guild.me is None:    # not loaded yet, or we were just removed: try again on the next daily pass
                logger.info(f"[v0] welcome nudge skipped, bot member unavailable guild={guild.id}")
                return
            automod_config = await db.get_automod_config(guild.id, clone_id=clone_id)
            log_channel_id = automod_config.get("log_channel_id")
            log_channel = guild.get_channel(int(log_channel_id)) if log_channel_id else None
            if log_channel is None:
                logger.info(f"[v0] welcome nudge skipped, no mod-logs channel guild={guild.id}")
                # Still mark it sent so this guild isn't re-checked (and
                # re-skipped) every single day forever — same as a
                # successful send, this attempt is done either way.
                await db.mark_welcome_nudge_sent(guild.id, clone_id=clone_id)
                return

            template = _suggested_template(guild)
            channel = _suggested_channel(guild)

            # Persist the suggested template/channel now (still
            # enabled=False) so Edit and Approve both read/write the same
            # row instead of Approve silently re-deriving a fresh
            # suggestion that would discard whatever a mod just edited.
            await db.set_welcome_config(
                guild.id, clone_id=clone_id, enabled=False,
                channel_id=channel.id if channel else None, message_template=template,
            )

            await self._send_nudge_post(guild, log_channel, channel, template, clone_id)
            await db.mark_welcome_nudge_sent(guild.id, clone_id=clone_id)
        except Exception as e:
            logger.error(f"[v0] welcome nudge failed for guild {guild.id}: {e}")

    async def _send_nudge_post(self, guild: discord.Guild, log_channel: discord.TextChannel,
                                suggested_channel: discord.TextChannel | None, template: str,
                                clone_id: int | None) -> bool:
        """Renders and posts the reminder once, in log_channel (the
        guild's #mod-logs). Returns False if the bot can't post there."""
        avatar_bytes = None
        sticker_bytes = None
        custom_bg_bytes = None
        config = await db.get_welcome_config(guild.id, clone_id=clone_id)
        preview_member = guild.me
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(str(preview_member.display_avatar.replace(size=256).url),
                                        timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    avatar_bytes = await resp.read()
                sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
                custom_bg_bytes = await _custom_bg_bytes_for_render(session, config, self.bot)
        except Exception:
            logger.warning("swallowed exception in WelcomeCog._send_nudge_post", exc_info=True)
            pass

        try:
            intro = (
                f"👋 **{guild.name}** doesn't have welcome cards set up yet — new members just "
                f"join quietly with no greeting.\n\nHere's what one would look like for the next "
                f"person who joins:"
            )
            ultra_blurb = (
                f"\n\n✨ **Customize Card (${bot_config.ULTRA_PACK_FEE_USD:g} one-time, whole server):** "
                f"use your own PNG/JPEG as the welcome card background instead of a preset theme — "
                f"upload a photo, banner, or logo and every new member's card is rendered on it. "
                f"Tap **Customize Card** below to learn more, or run `/welcome buyultra` anytime."
            )
            view = WelcomeNudgeView(guild.id, suggested_channel.id if suggested_channel else None, template)
            if avatar_bytes:
                # Preview with the sticker/style the guild would actually
                # get if approved — get_welcome_config returns sane
                # defaults (sticker_url + card_style='gif') even before
                # any row exists, so a never-configured guild still sees
                # a representative preview, not a bare card.
                card_bytes, image_format = await asyncio.to_thread(
                    render_welcome_card,
                    avatar_bytes, preview_member.display_name, "Member #1",
                    background_color=config["background_color"], accent_color=config["accent_color"],
                    sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                    guild_name=guild.name, use_template=config.get("use_template", True),
                    theme=config.get("card_theme", "wolf"), custom_background_bytes=custom_bg_bytes,
                    ultra_options=await options_for_render(config),   # studio-only keys dropped unless Premium/Plus
                    avatar_shape=await avatar_shape_for_render(config),
                )
                ext = "gif" if image_format == "GIF" else "png"
                file = discord.File(fp=io.BytesIO(card_bytes), filename=f"preview.{ext}")
                preview_text = _apply_template(template, preview_member)
                channel_note = (
                    f"\nWould post in {suggested_channel.mention}." if suggested_channel
                    else "\nI'd need a channel picked — no postable channel found."
                )
                await log_channel.send(content=f"{intro}\n\n{preview_text}{channel_note}{ultra_blurb}", file=file, view=view)
            else:
                await log_channel.send(content=f"{intro}{ultra_blurb}", view=view)
            return True
        except (discord.Forbidden, discord.HTTPException):
            logger.info(f"[v0] welcome nudge post failed in mod-logs guild={guild.id} channel={log_channel.id}")
            return False

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        # DUPLICATE JOIN CHECK: Prevent duplicate welcome messages
        if self._is_duplicate_join(member):
            return
        
        clone_id = getattr(self.bot, "clone_id", None)
        config = await db.get_welcome_config(member.guild.id, clone_id=clone_id)
        if not config.get("enabled"):
            return

        dm_mode = config.get("delivery_mode") == "dm"
        channel = None
        if not dm_mode:
            if not config.get("channel_id"):
                return
            channel = member.guild.get_channel(int(config["channel_id"]))
            if channel is None:
                return

        # Tracks whether a welcome message actually went out below, so the
        # `except` block only ever sends the plain-text fallback when
        # NOTHING was delivered yet. Previously the whole render+send flow
        # shared one try/except: if channel.send()/dm.send() raised for any
        # reason AFTER Discord had already received/posted the message
        # (e.g. a slow-uploading GIF timing out on the response, or a
        # transient network blip), the except block assumed the send had
        # failed and sent the fallback text too — producing two welcome
        # messages for one join. Now a raised exception only triggers the
        # fallback path if `sent` is still False.
        sent = False
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(str(member.display_avatar.replace(size=256).url), timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    avatar_bytes = await resp.read()
                sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
                custom_bg_bytes, pic_tweak = await _gallery_pick_for_render(
                    session, config, self.bot, member.guild.member_count)
            from modules.welcome_studio import options_for_render, avatar_shape_for_render
            ultra_opts = await options_for_render(config)    # studio-only keys dropped unless Premium/Plus
            if pic_tweak:   # studio 8c: this picture's own crop / text color (only ever non-empty for Premium/Plus)
                from modules.welcome_card import parse_ultra_options
                ultra_opts = {**parse_ultra_options(ultra_opts), **pic_tweak}
            shape_for_card = await avatar_shape_for_render(config)
            async with _join_render_slots():   # studio 8d: a raid renders a few cards at a time, the rest wait
                card_bytes, image_format = await asyncio.to_thread(
                    render_welcome_card,
                    avatar_bytes, member.display_name, f"Member #{member.guild.member_count}",
                    background_color=config["background_color"], accent_color=config["accent_color"],
                    sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                    guild_name=member.guild.name, use_template=config.get("use_template", True),
                    theme=config.get("card_theme", "wolf"), custom_background_bytes=custom_bg_bytes,
                    ultra_options=ultra_opts, avatar_shape=shape_for_card,
                )
            ext = "gif" if image_format == "GIF" else "png"
            file = discord.File(fp=__import__("io").BytesIO(card_bytes), filename=f"welcome.{ext}")
            content = _apply_template(config["message_template"], member)
            # Phase 6b: a separate text for DMs (blank = the normal message). The channel fallback uses the normal one.
            dm_content = _apply_template(_dm_template(config), member)

            if dm_mode:
                try:
                    dm = await member.create_dm()
                    await dm.send(content=dm_content, file=file)
                    sent = True
                except (discord.Forbidden, discord.HTTPException) as dm_err:
                    # Member has DMs closed / blocks the bot — nothing we
                    # can do without a channel fallback the admin didn't
                    # ask for, so just log and move on. Treat as "handled"
                    # so the except block below doesn't also try a fallback.
                    # Discord returns this as a plain 400 HTTPException
                    # (error code 50007, "Cannot send messages to this
                    # user"), NOT a discord.Forbidden (403) — catching only
                    # Forbidden here let it slip through uncaught and crash
                    # the on_member_join listener.
                    logger.info(f"[v0] Couldn't DM welcome card to {member.id} in guild {member.guild.id} (DMs closed): {dm_err}")
                    sent = True
                    # Phase 6a (off by default): DMs closed and the admin asked for it -> post in the channel instead.
                    if config.get("dm_fallback_to_channel") and _dm_is_closed(dm_err):
                        await _post_dm_fallback(member, config, card_bytes, ext, content)
            else:
                await channel.send(content=content, file=file)
                sent = True
                perm_check.clear(member.guild.id, getattr(self.bot, "clone_id", None), "welcome_post")
        except discord.Forbidden as e:
            # Missing Access/Permissions in the target channel — this is a
            # standing configuration problem (bot lost View/Send perms, or
            # the channel was archived), not a one-off blip, so it will
            # recur on every future join until an admin fixes it. Log at
            # info instead of error to avoid alerting on noise, and skip
            # the fallback plain-text retry below since it would just hit
            # the exact same permission wall a second time.
            logger.info(f"[v0] Welcome card skipped for guild {member.guild.id} (missing access): {e}")
            if channel is not None:
                perm_check.flag(
                    member.guild.id, getattr(self.bot, "clone_id", None), "welcome_post",
                    "Welcome cards aren't posting. "
                    + (perm_check.channel_problem(channel, member.guild.me)
                       or f"I can't post in {channel.mention} — check that channel's permission overrides for me."),
                )
        except Exception as e:
            logger.error(f"[v0] Failed to render/send welcome card for guild {member.guild.id}: {e}")
            if sent:
                # The card already went out (or DMs were closed and we've
                # already logged that) — whatever raised happened after the
                # fact, so do NOT send a second, plain-text welcome.
                return
            try:
                fallback_text = _apply_template(config["message_template"], member)
                if dm_mode:
                    dm = await member.create_dm()
                    await dm.send(_apply_template(_dm_template(config), member))
                else:
                    await channel.send(fallback_text)
            except (discord.Forbidden, discord.HTTPException):
                pass

    group = app_commands.guild_only()(app_commands.Group(name="welcome", description="Configure welcome cards for new members"))

    @group.command(name="enable", description="Turn welcome cards on for a channel")
    @app_commands.describe(channel="Text channel to post welcome cards in")
    async def enable(
        self,
        interaction: discord.Interaction,
        channel: app_commands.AppCommandChannel,
    ):
        # AppCommandChannel (not discord.TextChannel) so a channel that isn't
        # in this bot's cache yet (just created, or created after the bot
        # cached the guild) doesn't raise TransformerError before we run.
        # We resolve it ourselves below and fall back to a REST fetch.
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        resolved = interaction.guild.get_channel(channel.id) if interaction.guild else None
        if resolved is None:
            try:
                resolved = await interaction.client.fetch_channel(channel.id)
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                resolved = None
        if not isinstance(resolved, discord.TextChannel):
            await interaction.followup.send(
                f"⚠️ I can't access <#{channel.id}>, or it isn't a regular text channel. "
                "Give me **View Channel**, **Send Messages**, **Embed Links** and "
                "**Attach Files** there, then run the command again.",
                ephemeral=True,
            )
            return
        channel = resolved
        if interaction.guild is None or interaction.guild.me is None:   # not cached yet: nothing to check my permissions against
            await interaction.followup.send("⚠️ I can't see my own permissions in this server yet. Try again in a few seconds.", ephemeral=True)
            return
        problem = perm_check.channel_problem(channel, interaction.guild.me)
        if problem:
            await interaction.followup.send(f"⚠️ Welcome cards not enabled. {problem}", ephemeral=True)
            return
        perm_check.clear(interaction.guild_id, _clone_id_of(interaction), "welcome_post")
        clone_id = _clone_id_of(interaction)
        try:
            await db.set_welcome_config(interaction.guild_id, clone_id=clone_id, enabled=True, channel_id=channel.id)
        except Exception:
            logger.exception("[welcome] /welcome enable couldn't save for guild %s", interaction.guild_id)
            await interaction.followup.send("⚠️ I couldn't save that just now. Try again in a moment.", ephemeral=True)
            return
        try:
            await refresh_posted_wizard(self.bot, interaction.guild_id, clone_id)   # a stale old panel must never fail the enable itself
        except Exception:
            logger.warning("[welcome] enable: refreshing the old control panel failed for guild %s", interaction.guild_id, exc_info=True)
        confirm = f"✅ Welcome cards enabled in {channel.mention}."
        # Post the persistent Components V2 control panel (status, channel,
        # delivery, message, card look, toggles) where the command was run.
        # invoker_id=None so anyone with Manage Server can use it, and every
        # component is a DynamicItem with a DB-stored pointer, so the panel
        # keeps working and keeps refreshing across bot restarts.
        try:
            config = await db.get_welcome_config(interaction.guild_id, clone_id=clone_id)
            goodbye = await fetch_goodbye(interaction.guild_id, clone_id)
            view, tv_kwargs = await open_wizard_message(
                interaction, interaction.guild_id, clone_id, None, config, goodbye=goodbye)
            panel = await interaction.channel.send(view=view, **tv_kwargs) if interaction.channel else None
            if panel is not None:
                await db.set_welcome_wizard_pointer(
                    interaction.guild_id, panel.channel.id, panel.id, None, clone_id=clone_id)
                confirm += f"\nControl panel posted: {panel.jump_url}"
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.info(f"[welcome] enable panel not posted for guild {interaction.guild_id}: {e}")
            confirm += "\nI couldn't post the control panel here — run `/welcome setup` for it."
        except Exception as e:
            logger.error(f"[welcome] enable panel failed for guild {interaction.guild_id}: {e}")
        try:
            await interaction.followup.send(confirm, ephemeral=True)
        except discord.HTTPException:
            logger.info("[welcome] enable: couldn't send the confirmation in guild %s", interaction.guild_id, exc_info=True)

    @group.command(name="disable", description="Turn welcome cards off")
    async def disable(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        try:
            await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), enabled=False)
        except Exception:
            logger.exception("[welcome] /welcome disable couldn't save for guild %s", interaction.guild_id)
            await interaction.followup.send("⚠️ I couldn't save that just now. Try again in a moment.", ephemeral=True)
            return
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send("✅ Welcome cards disabled.", ephemeral=True)

    @group.command(name="message", description="Welcome text: {member} {name} {guild} {count} {count_ordinal} {account_age} {date} {rules}")
    async def message(self, interaction: discord.Interaction, template: str):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        try:
            await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), message_template=template)
        except Exception:
            logger.exception("[welcome] /welcome message couldn't save for guild %s", interaction.guild_id)
            await interaction.followup.send("⚠️ I couldn't save that just now. Try again in a moment.", ephemeral=True)
            return
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send("✅ Welcome message updated.", ephemeral=True)

    NAMED_COLORS = {
        "dark navy": "#1a1a2e", "blurple": "#5865f2", "black": "#000000",
        "white": "#ffffff", "red": "#e94560", "pink": "#ff6b9d",
        "purple": "#9b59b6", "blue": "#3498db", "teal": "#1abc9c",
        "green": "#2ecc71", "orange": "#e67e22", "yellow": "#f1c40f",
        "gray": "#2b2d31", "discord dark": "#2b2d31",
    }

    async def _color_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower()
        return [
            app_commands.Choice(name=f"{name} ({hex_})", value=hex_)
            for name, hex_ in self.NAMED_COLORS.items() if current in name
        ][:25]

    def _resolve_color(self, value: str) -> str | None:
        key = value.strip().lower()
        if key in self.NAMED_COLORS:
            return self.NAMED_COLORS[key]
        if value.startswith("#") and len(value) == 7:
            return value
        return None

    @group.command(name="colors", description="Set the welcome card's background and accent colors (hex or name, e.g. #2b2d31 or 'blurple')")
    @app_commands.autocomplete(background=_color_autocomplete, accent=_color_autocomplete)
    async def colors(self, interaction: discord.Interaction, background: str, accent: str):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        resolved_bg = self._resolve_color(background)
        resolved_accent = self._resolve_color(accent)
        if resolved_bg is None or resolved_accent is None:
            names = ", ".join(sorted(self.NAMED_COLORS))
            await interaction.followup.send(
                f"Colors must be a hex code (e.g. `#2b2d31`) or one of: {names}.", ephemeral=True
            )
            return
        await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), background_color=resolved_bg, accent_color=resolved_accent)
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send(f"✅ Colors updated (`{resolved_bg}` / `{resolved_accent}`).", ephemeral=True)

    @group.command(name="sticker", description="Set (or remove) the GIF/sticker posted after the welcome card")
    async def sticker(self, interaction: discord.Interaction, url: str):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        url = url.strip()
        if url.lower() in ("none", "off", "disable"):
            await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), sticker_url="")
            await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
            await interaction.followup.send("✅ Welcome sticker disabled.", ephemeral=True)
            return
        if not (url.startswith("http://") or url.startswith("https://")):
            await interaction.followup.send(
                "That doesn't look like a URL. Paste a GIF/Tenor/image link, or `none` to disable.", ephemeral=True
            )
            return
        await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), sticker_url=url)
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send(f"✅ Welcome sticker set: {url}", ephemeral=True)

    @group.command(name="buypack", description="Buy the premium welcome-card pack (extra card looks, one-time, unlocks for the whole server)")
    async def buypack(self, interaction: discord.Interaction):
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        from discord_bot.views_card_pack import start_card_pack_payment
        await start_card_pack_payment(interaction)

    @group.command(name="buyultra", description="Customize Card (use your own png/jpeg as the welcome card background, one-time, whole server)")
    async def buyultra(self, interaction: discord.Interaction):
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        from discord_bot.views_card_pack import start_ultra_pack_payment
        await start_ultra_pack_payment(interaction)

    @group.command(name="custombg", description="Open the Customize Card wizard: live preview, styles, and upload your own image")
    async def custombg(self, interaction: discord.Interaction):
        # Same editor as the Customize Card button in /welcome setup. Its Upload image button takes a file or a link, and
        # it starts the free trial / explains how to unlock when the server hasn't got Customize Card yet.
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        from discord_bot.cogs._views_card_customize import open_customize_wizard
        await open_customize_wizard(interaction, interaction.guild_id, _clone_id_of(interaction))

    # Mounted as /admin hostingchannel (see cog_load).
    async def hostingchannel(self, interaction: discord.Interaction):
        if interaction.user.id not in bot_config.DISCORD_OWNER_BROADCAST_IDS:
            await interaction.response.send_message("This command is restricted to bot owners.", ephemeral=True)
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("Run this in a text channel — that's the one that'll store uploads.", ephemeral=True)
            return
        perms = interaction.channel.permissions_for(interaction.guild.me)
        if not (perms.send_messages and perms.attach_files and perms.read_message_history):
            await interaction.response.send_message(
                "I need Send Messages, Attach Files, and Read Message History in this channel to use it for hosting.",
                ephemeral=True,
            )
            return
        await db.set_global_setting("image_host_channel_id", str(interaction.channel.id))
        await interaction.response.send_message(
            f"✅ Uploaded custom backgrounds (`/welcome custombg`'s `image` option) will now be stored in "
            f"#{interaction.channel.name}. Keep this channel private and don't delete old messages in it — "
            f"each guild's background lives in one message here. Servers' saved backgrounds are being moved there now "
            f"(each bot moves its own; clones do it on their next 12-hourly run).",
            ephemeral=True,
        )
        from modules import image_host
        asyncio.create_task(image_host.auto_move(self.bot))

    @group.command(name="theme", description="Pick which welcome-card look this server uses")
    @app_commands.choices(look=[
        app_commands.Choice(name="⭐ Spider Realm Pro (premium)", value="spider_pro"),
        app_commands.Choice(name="Wolf (free, default)", value="wolf"),
        app_commands.Choice(name="Metallic Reaper (premium)", value="reaper"),
        app_commands.Choice(name="Shadow Monarch (premium)", value="shadow"),
        app_commands.Choice(name="Emerald Sorcerer (premium)", value="sorcerer"),
        app_commands.Choice(name="Spider Realm (premium)", value="spider"),
    ])
    async def theme(self, interaction: discord.Interaction, look: app_commands.Choice[str]):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return

        from modules.welcome_card import PREMIUM_THEMES
        if look.value in PREMIUM_THEMES:
            config = await db.get_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction))
            if not config.get("card_pack_unlocked"):
                if not config.get("card_pack_trial_used"):
                    # First-ever premium theme pick for this guild — start
                    # its one free 3-day trial instead of blocking outright.
                    await db.start_welcome_card_trial(interaction.guild_id, interaction.user.id, clone_id=_clone_id_of(interaction))
                    await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), card_theme=look.value, use_template=True)
                    await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
                    await interaction.followup.send(
                        f"✅ **{look.name}** is now active — free for **3 days** as a one-time trial. "
                        f"Run `/welcome buypack` anytime before then to keep every premium look for good, "
                        f"or it'll automatically switch back to the free Wolf look after 3 days.",
                        ephemeral=True,
                    )
                    return
                await interaction.followup.send(
                    f"**{look.name}** is part of the premium card pack — this server's already used its free trial. "
                    f"Run `/welcome buypack` to unlock every premium look for good.",
                    ephemeral=True,
                )
                return

        # Selecting any theme (including the free 'wolf') implies the
        # designed-background card, not the flat color card — same reasoning
        # set_welcome_config already applies when colors are touched.
        await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), card_theme=look.value, use_template=True)
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send(f"✅ Welcome card look set to **{look.name}**.", ephemeral=True)

    @group.command(name="style", description="Switch the welcome card between an animated sticker or a static image")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Animated — sticker dances in the card", value="gif"),
        app_commands.Choice(name="Static — plain image, no animation", value="static"),
    ])
    async def style(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        await interaction.response.defer(ephemeral=True)
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        await db.set_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction), card_style=mode.value)
        await refresh_posted_wizard(self.bot, interaction.guild_id, _clone_id_of(interaction))
        await interaction.followup.send(f"✅ Welcome card style set to **{mode.name}**.", ephemeral=True)

    @group.command(name="setup", description="Set up welcome cards with an interactive wizard")
    async def setup_wizard(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if not _require_perm(interaction, "manage_guild"):
            await _deny(interaction, "Manage Server")
            return
        config = await db.get_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction))
        view, tv_kwargs = await open_wizard_message(
            interaction, interaction.guild_id, _clone_id_of(interaction), interaction.user.id, config,
            goodbye=await fetch_goodbye(interaction.guild_id, _clone_id_of(interaction)))
        # Posted publicly in-channel (not ephemeral) so anyone in the
        # server can see the wizard being configured — only the original
        # invoker can actually use its components, enforced by each
        # dynamic item's _check_access call (invoker_id is baked into
        # every component's custom_id).
        await interaction.followup.send(view=view, **tv_kwargs)
        message = await interaction.original_response()
        await db.set_welcome_wizard_pointer(
            interaction.guild_id, message.channel.id, message.id, interaction.user.id,
            clone_id=_clone_id_of(interaction),
        )

    @group.command(name="preview", description="Preview the welcome card as it would look for you")
    async def preview(self, interaction: discord.Interaction):
        config = await db.get_welcome_config(interaction.guild_id, clone_id=_clone_id_of(interaction))
        await interaction.response.defer(ephemeral=True)
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(str(interaction.user.display_avatar.replace(size=256).url), timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    avatar_bytes = await resp.read()
                sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
                custom_bg_bytes = await _custom_bg_bytes_for_render(session, config, self.bot)
            card_bytes, image_format = await asyncio.to_thread(
                render_welcome_card,
                avatar_bytes, interaction.user.display_name, f"Member #{interaction.guild.member_count}",
                background_color=config["background_color"], accent_color=config["accent_color"],
                sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                guild_name=interaction.guild.name, use_template=config.get("use_template", True),
                theme=config.get("card_theme", "wolf"), custom_background_bytes=custom_bg_bytes,
                ultra_options=await options_for_render(config),   # studio-only keys dropped unless Premium/Plus
                avatar_shape=await avatar_shape_for_render(config),
            )
            ext = "gif" if image_format == "GIF" else "png"
            file = discord.File(fp=__import__("io").BytesIO(card_bytes), filename=f"preview.{ext}")
            buttons = [refresh_button(self, "preview")]
            lines = [_apply_template(config["message_template"], interaction.user), "-# Preview only — visible to you"]
            text = discord.ui.TextDisplay("\n".join(["### Welcome preview", *lines]))
            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(file))
            row = discord.ui.ActionRow()
            for b in buttons:
                row.add_item(b)
            view = discord.ui.LayoutView(timeout=180)
            view.add_item(discord.ui.Container(text, gallery, discord.ui.Separator(), row, accent_colour=discord.Color.blurple()))
            await interaction.followup.send(view=view, file=file, ephemeral=True)
        except Exception as e:
            logger.error(f"[v0] Welcome card preview failed: {e}")
            await interaction.followup.send("Couldn't render a preview — check logs.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(WelcomeCog(bot))

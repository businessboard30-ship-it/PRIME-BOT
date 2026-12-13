# path: discord_bot/cogs/_views_welcome.py

"""
Bumper-style multi-step setup wizard for /welcome setup.

Mirrors the "Setup X in N steps" pattern: one message, a checklist that
fills in with ✅ as each step is completed, and every step done via a
component (Channel Select / Select / Modal / Buttons) instead of a
separate slash command with typed args. Kept in its own file for the
same reason as _views_moderation.py — this is a bespoke multi-piece
flow, not a generic one-button nav aid (that's _views_shared.py).

Built entirely from discord.ui.DynamicItem (same pattern as
_views_join_dm.py's wizard), NOT plain View components with an
in-memory `config` dict. Two consequences of that choice, both
deliberate:

  - timeout=None on the outer LayoutView, and no on_timeout handler —
    there's nothing to "expire": every component re-fetches the
    current DB config itself, so there's no stale in-memory state
    that could go bad while a message sits untouched.
  - it survives bot restarts. A plain View instance disposed on
    restart means Discord still shows the buttons but nothing
    handles their clicks. Dynamic items are matched by a regex
    against custom_id and reconstructed on the fly (guild_id /
    clone_id / invoker_id are encoded straight into the custom_id),
    so a click on a wizard message posted before a restart still
    works exactly the same after one — registered once via
    bot.add_dynamic_items(*DYNAMIC_ITEMS) in setup_hook.
"""

import asyncio
import io
import json
import logging
import re
import secrets

import aiohttp
import discord

from discord_bot import perm_check

from database import db
from discord_bot.cogs._views_shared import check_wizard_access
from modules.welcome_card import render_welcome_card
from modules.welcome_studio import options_for_render, avatar_shape_for_render
from modules.text_styles import plain_name as _plain_name

logger = logging.getLogger(__name__)

# name -> (background_hex, accent_hex). Kept here (rather than
# duplicated in welcome.py) since both the wizard's Select and the
# older /welcome colors autocomplete want the same palette.
THEMES = {
    "Discord Dark": ("#2b2d31", "#5865F2"),
    "Dark Navy": ("#1a1a2e", "#e94560"),
    "Midnight Purple": ("#1a1a2e", "#9b59b6"),
    "Ocean Blue": ("#0f2027", "#3498db"),
    "Forest Green": ("#0d1b1e", "#2ecc71"),
    "Sunset Orange": ("#1a1a2e", "#e67e22"),
    "Hot Pink": ("#1a1a2e", "#ff6b9d"),
}

# name -> direct GIF/PNG/WEBP URL. A curated starter set for the wizard's
# sticker dropdown so most admins never have to go hunting for a direct
# media link themselves — "Custom URL…" still opens WelcomeStickerModal
# for anyone who wants something specific.
STICKER_PRESETS = {
    "Evil Chihuahua": "https://media.tenor.com/HXvyLMZcw_8AAAA1/stan-twt-evil-chihuahua.webp",
    "Hahahaha": "https://media.tenor.com/0gv1aFBwTbUAAAAM/hahahaha.gif",
    "HD Smirk": "https://media.tenor.com/ZARBViZffU4AAAAM/hd-smirk.gif",
    "Archie Malone": "https://media.tenor.com/8TCR7qPoTNIAAAAM/archie-archie-malone.gif",
    "Dark Knight (Joker)": "https://media.tenor.com/viN4goiv9CwAAAAM/the-dark-knight-heath-ledger.gif",
    "Uzi Gun": "https://media.tenor.com/sSY9Hx2Go40AAAAM/uzi-gun.gif",
    "Aura Walk": "https://media4.giphy.com/media/v1.Y2lkPTc5MGI3NjExYTdhZnEyMzN4Z29oNWw5MGg1b3JjMHcwbjMwZ2xyd2Nla3d3bTNrdSZlcD12MV9pbnRlcm5hbF9naWZfYnlfaWQmY3Q9dg/7cjZHladKVmfyjr9wZ/giphy.gif",
    "None (no sticker)": "",
}


def _clone_id_of(interaction: discord.Interaction):
    return getattr(interaction.client, "clone_id", None)


def _apply_template(template: str, member: discord.Member) -> str:
    from modules import welcome_vars
    return welcome_vars.fill_for_member(template, member)


def _theme_name_for(config: dict) -> str | None:
    for name, (bg, accent) in THEMES.items():
        if bg == config.get("background_color") and accent == config.get("accent_color"):
            return name
    return None


async def _fetch_sticker_bytes(session: aiohttp.ClientSession, sticker_url: str | None) -> bytes | None:
    """Same helper as discord_bot/cogs/welcome.py's — duplicated rather
    than imported to avoid a cross-cog import cycle (welcome.py already
    imports this module for the wizard). Requires a direct link to the
    image file itself (e.g. a media.tenor.com/....gif URL), not a
    tenor.com/view/... page URL, which is HTML and won't decode."""
    sticker_url = (sticker_url or "").strip()
    if not sticker_url:
        return None
    try:
        async with session.get(sticker_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            content_type = resp.content_type or ""
            if not content_type.startswith("image/"):
                # See welcome.py's copy of this function for why this
                # check exists — most commonly a page link instead of a
                # direct media link.
                return None
            return await resp.read()
    except Exception:
        logger.warning("swallowed exception in _fetch_sticker_bytes", exc_info=True)
        return None


def _status_color(config: dict) -> discord.Color:
    accent_hex = config.get("accent_color") or "#5865F2"
    try:
        return discord.Color(int(accent_hex.lstrip("#"), 16))
    except (ValueError, AttributeError):
        return discord.Color.blurple()


def render_status_lines(config: dict) -> list:
    """Components V2 counterpart to render_status_embed — a list of body
    lines for a TextDisplay instead of embed fields.

    Branches on use_template: in wolf-card (template) mode, colors/style/
    sticker have no visual effect (see modules/welcome_card.py), so they're
    shown struck through with a note instead of a fake ✅ — only channel,
    delivery, message, and avatar shape are real, live-editable steps
    there. Flat/animated mode shows the original full 7-step checklist."""
    ch = f"<#{config['channel_id']}>" if config.get("channel_id") else "*not set*"
    msg = config.get("message_template") or ""
    msg_preview = (msg[:80] + "…") if len(msg) > 80 else msg
    enabled = bool(config.get("enabled"))
    use_template = config.get("use_template", True)

    step1 = "✅" if config.get("channel_id") else "⬜"
    step2 = "✅" if config.get("message_template") else "⬜"
    shape_label = AVATAR_SHAPE_LABELS.get(config.get("avatar_shape", "circle"), "Circle").split(" — ")[0]
    delivery_mode = config.get("delivery_mode", "channel")
    delivery_label = "DM to member" if delivery_mode == "dm" else "posted in channel"

    if delivery_mode == "dm" and config.get("dm_fallback_to_channel"):
        delivery_label += " (channel if DMs are closed)"
    if delivery_mode == "dm" and (config.get("dm_message_template") or "").strip():
        delivery_label += " (own DM text)"

    lines = [
        f"{step1} **Step 1: Channel** — {ch}",
        f"✅ **Step 2: Delivery** — {delivery_label}",
        f"{step2} **Step 3: Message** — {msg_preview or '*not set*'}",
    ]

    if use_template:
        card_look_name = {"wolf": "Wolf", "reaper": "Metallic Reaper", "shadow": "Shadow Monarch",
                           "sorcerer": "Emerald Sorcerer", "spider": "Spider Realm",
                           "spider_pro": "Spider Realm Pro"}.get(config.get("card_theme", "wolf"), "Wolf")
        lines.append(f"✅ **Step 4: Card look** — {card_look_name}")
        lines.append(f"✅ **Step 7: Avatar shape** — {shape_label}")
        lines.append("-# ~~Colors~~ ~~Style~~ ~~Sticker~~ — only in animated mode (switch below)")
    else:
        theme = _theme_name_for(config) or "custom"
        style_label = "animated" if config.get("card_style", "gif") == "gif" else "static"
        sticker_url = config.get("sticker_url") or ""
        sticker_label = "none" if not sticker_url else next(
            (name for name, url in STICKER_PRESETS.items() if url == sticker_url), "custom"
        )
        step_colors = "✅" if config.get("background_color") else "⬜"
        lines.append(f"{step_colors} **Step 4: Colors** — {theme}")
        lines.append(f"✅ **Step 5: Style** — {style_label}")
        lines.append(f"✅ **Step 6: Sticker** — {sticker_label}")
        lines.append(f"✅ **Step 7: Avatar shape** — {shape_label}")

    card_label = card_look_name if use_template else "animated card"
    lines.append(f"-# Card: {card_label} · Status: {'enabled' if enabled else 'disabled'}")

    ultra_unlocked = bool(config.get("ultra_pack_unlocked"))
    ultra_status = "✅ Unlocked" if ultra_unlocked else "🔒 Locked"
    lines.append(
        f"-# Customize Card ({ultra_status}) — use your own png/jpg as the welcome-card "
        f"background instead of a preset look, one-time purchase for the whole server"
    )
    return lines


async def fetch_goodbye(guild_id: int, clone_id) -> dict | None:
    """The goodbye settings row for this server, or None if it can't be read
    quickly (a slow DB must never delay the wizard render)."""
    try:
        return await asyncio.wait_for(db.get_welcome_extras(guild_id, clone_id), timeout=1.5)
    except asyncio.TimeoutError:
        logger.info("[welcome] goodbye settings not read within 1.5s (slow database); the wizard shows its generic hint")
        return None
    except Exception:
        logger.warning("swallowed exception in fetch_goodbye", exc_info=True)
        return None


def goodbye_status_line(goodbye: dict | None) -> str:
    """One line for the wizard body: welcome and goodbye now live together."""
    if goodbye is None:
        return "-# 👋 **Goodbye** — tap the Goodbye button below to set up a message for members who leave"
    on = bool(goodbye.get("goodbye_enabled"))
    ch = f"<#{goodbye['goodbye_channel_id']}>" if goodbye.get("goodbye_channel_id") else "*no channel yet*"
    return f"{'✅' if on and goodbye.get('goodbye_channel_id') else '⬜'} **Goodbye** — {'on' if on else 'off'} · {ch}"


# ---------------------------------------------------------------------------
# custom_id encoding shared by every dynamic item in this wizard.
# Shape: welcome_wz_<field>:<guild_id>:<clone_id or "-">:<invoker_id or "-">
# invoker_id "-" means "anyone with Manage Server", same meaning as the old
# WelcomeSetupView(invoker_id=None) — used when the wizard is auto-posted
# on join rather than from a command a specific person ran.
# ---------------------------------------------------------------------------

def _encode(field: str, guild_id: int, clone_id, invoker_id) -> str:
    clone_part = "-" if clone_id is None else str(clone_id)
    inv_part = "-" if invoker_id is None else str(invoker_id)
    return f"welcome_wz_{field}:{guild_id}:{clone_part}:{inv_part}"


def _decode(match: "re.Match"):
    guild_id = int(match.group(1))
    clone_part = match.group(2)
    inv_part = match.group(3)
    clone_id = None if clone_part == "-" else int(clone_part)
    invoker_id = None if inv_part == "-" else int(inv_part)
    return guild_id, clone_id, invoker_id


def _id_pattern(field: str) -> str:
    return rf"^welcome_wz_{field}:(\d+):(-|\d+):(-|\d+)$"


async def _check_access(interaction: discord.Interaction, invoker_id, guild_id: int | None = None) -> bool:
    return await check_wizard_access(interaction, invoker_id, "welcome", "manage_guild", "Manage Server", guild_id=guild_id)


async def _get_config_for_modal(guild_id: int, clone_id) -> dict:
    """True cold-path fallback only: a bounded DB fetch, used solely when
    _message_cache (defined below) has nothing yet for this
    (guild_id, clone_id) — i.e. the bot restarted and nobody has
    interacted with or re-posted this wizard message since, so
    build_wizard_view never ran in this process to populate the cache.
    Hard timeout so a slow DB never eats the 3s window a modal must be
    opened within (response.send_modal is the interaction's first and
    only ack here, so nothing can defer() ahead of it the way the other
    callbacks do). On timeout we fall back to an empty dict — the modal
    still opens, just with a blank default instead of the current value,
    which is far better than the whole interaction dying with "The
    application didn't respond in time."."""
    try:
        return await asyncio.wait_for(db.get_welcome_config(guild_id, clone_id=clone_id), timeout=1.0)
    except asyncio.TimeoutError:
        return {}


_message_cache: dict = {}
"""(guild_id, clone_id) -> current message_template, refreshed every time
build_wizard_view renders (i.e. every wizard interaction, plus the two
places that first post/refresh a wizard — welcome.py's setup command and
refresh_posted_wizard). WelcomeEditMessageButton reads this instead of
hitting the DB, because real Discord clicks reconstruct the button via
from_custom_id (no config passed in), so there is no per-instance state to
rely on — this module-level cache is what actually makes the button fast,
not anything stored on the button object itself. Falls back to a bounded
DB fetch only on a true cold click (bot just restarted, nobody has
touched this wizard message since, so build_wizard_view never ran in
this process) — see _get_config_for_modal."""


def build_wizard_view(guild_id: int, clone_id, invoker_id, config: dict, *, greeting: str = None,
                      goodbye: dict | None = None, tv_name: str | None = None) -> discord.ui.LayoutView:
    """Builds a fresh wizard message from a config dict already fetched
    by the caller. Every dynamic item inside re-fetches its own current
    config on interaction rather than trusting this snapshot, so this
    function is only ever used to render — never to hold state between
    clicks.

    timeout=None on the LayoutView (and no on_timeout handler) is
    deliberate, same as the module docstring explains: nothing here is
    ever allowed to "expire" — components re-fetch config themselves and
    are dynamic items, so a wizard message from before a bot restart
    keeps working identically after one.

    Branches on use_template (default True): the wolf card only supports
    live-editing channel/delivery/message/avatar-shape, so template mode
    shows just those rows plus a button to switch to the animated card.
    Flat/animated mode shows the full original row set (colors, style,
    sticker, avatar shape) plus a button to switch back to the wolf card.

    greeting: optional extra line rendered above the usual header — used
    by welcome.py's post_setup_wizard_on_join for its "thanks for adding
    me" text.

    goodbye: the server's discord_welcome_extras row (goodbye on/off, channel,
    message), fetched by the caller with fetch_goodbye(). Only used to show
    the current goodbye state — the 👋 Goodbye button re-reads it on click.
    None (e.g. a caller that didn't fetch it) just shows a generic hint. This view is a LayoutView (Components V2), and Discord
    rejects any message that combines Components V2 with a plain
    content= string, so intro text has to live inside the view itself
    rather than being passed as content on the send() call."""
    _message_cache[(guild_id, clone_id)] = config.get("message_template")
    use_template = config.get("use_template", True)

    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(accent_colour=_status_color(config))

    channel_row = discord.ui.ActionRow()
    channel_row.add_item(WelcomeChannelSelect(guild_id, clone_id, invoker_id, config))
    create_channel_row = discord.ui.ActionRow()
    create_channel_row.add_item(WelcomeCreateChannelButton(guild_id, clone_id, invoker_id))
    delivery_row = discord.ui.ActionRow()
    delivery_row.add_item(WelcomeDeliverySelect(guild_id, clone_id, invoker_id, config))
    shape_row = discord.ui.ActionRow()
    shape_row.add_item(WelcomeAvatarShapeSelect(guild_id, clone_id, invoker_id, config))

    button_row = discord.ui.ActionRow()
    button_row.add_item(WelcomeEditMessageButton(guild_id, clone_id, invoker_id, config))
    button_row.add_item(WelcomeToggleButton(guild_id, clone_id, invoker_id, config))
    button_row.add_item(WelcomePreviewButton(guild_id, clone_id, invoker_id))
    button_row.add_item(WelcomeUltraPackButton(guild_id, clone_id, invoker_id, config))
    button_row.add_item(WelcomeGoodbyeButton(guild_id, clone_id, invoker_id, goodbye))

    mode_row = discord.ui.ActionRow()
    mode_row.add_item(WelcomeModeToggleButton(guild_id, clone_id, invoker_id, config))
    if config.get("delivery_mode") == "dm":
        mode_row.add_item(WelcomeDmFallbackButton(guild_id, clone_id, invoker_id, config))     # Phase 6a
        mode_row.add_item(WelcomeDmTextButton(guild_id, clone_id, invoker_id, config))         # Phase 6b

    header_lines = ["### 🚩 Set up welcome cards", *perm_check.lines(guild_id, clone_id), *render_status_lines(config),
                    goodbye_status_line(goodbye)]
    if greeting:
        header_lines = [greeting, "", *header_lines]
    text = discord.ui.TextDisplay("\n".join(header_lines))

    items = [text]
    if tv_name:
        # The TV: the real card, drawn from the SAVED settings, right under the header. It is an attachment on this
        # same message (see _rerender); callers that have no picture simply leave tv_name as None.
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{tv_name}")))
        items.append(discord.ui.TextDisplay(_tv_caption(config)))
    items += [discord.ui.Separator(), channel_row, create_channel_row, delivery_row]

    if use_template:
        look_row = discord.ui.ActionRow()
        look_row.add_item(WelcomeCardLookSelect(guild_id, clone_id, invoker_id, config))
        items.append(look_row)
        items.append(shape_row)
        items.append(_finish_row(guild_id, clone_id, invoker_id, config))
    else:
        theme_row = discord.ui.ActionRow()
        theme_row.add_item(WelcomeThemeSelect(guild_id, clone_id, invoker_id, config))
        style_row = discord.ui.ActionRow()
        style_row.add_item(WelcomeCardStyleSelect(guild_id, clone_id, invoker_id, config))
        sticker_row = discord.ui.ActionRow()
        sticker_row.add_item(WelcomeStickerPresetSelect(guild_id, clone_id, invoker_id, config))
        items += [theme_row, style_row, sticker_row, shape_row]

    items += [discord.ui.Separator(), button_row, mode_row]

    for item in items:
        container.add_item(item)

    view.add_item(container)
    return view


# -- the TV: live preview drawn inside the setup wizard message -----------------
# Same idea as the Customize Card wizard: the real card is drawn from the saved settings and redrawn after every
# change. It is an attachment on the wizard message itself. Nothing here may ever stop the wizard from updating:
# if the picture can't be drawn or attached, the wizard is edited exactly as it was before the TV existed.

_TV_PREFIX = "wtv-"
_TV_WIDTH = 960               # the TV is a downscaled still copy; the card posted on joins is untouched
_TV_DELAY = 0.35              # taps inside this window collapse into ONE redraw
_TV_STATE_MAX = 1000
_TV_GEN: dict = {}            # wizard message id -> latest redraw request number
_TV_LOCKS: dict = {}          # wizard message id -> asyncio.Lock (one edit at a time per message)
_TV_AVATARS: dict = {}        # (user id, avatar key) -> bytes


def _tv_trim(d: dict) -> None:
    if len(d) > _TV_STATE_MAX:
        for k in list(d)[: len(d) - _TV_STATE_MAX // 2]:
            d.pop(k, None)


def _tv_caption(config: dict) -> str:
    note = "-# Live preview \u2014 redraws after every change \u00b7 shown with your name and picture"
    if not config.get("use_template", True) and config.get("card_style", "gif") == "gif":
        note += " \u00b7 still frame (joins play the animation)"
    return note


def _new_tv_name() -> str:
    """A fresh file name per picture: re-uploading the same name while the old one is still on the message makes the
    picture blink out (found the hard way in the Customize Card wizard)."""
    return f"{_TV_PREFIX}{secrets.token_hex(3)}.png"


def _existing_tv_name(message) -> str | None:
    for a in getattr(message, "attachments", None) or []:
        if str(getattr(a, "filename", "")).startswith(_TV_PREFIX):
            return a.filename
    return None


def _tv_png(card_bytes: bytes) -> bytes:
    from PIL import Image
    img = Image.open(io.BytesIO(card_bytes))
    img.seek(0)                                  # an animated card: first frame only
    img = img.convert("RGB")
    if img.width > _TV_WIDTH:
        img.thumbnail((_TV_WIDTH, _TV_WIDTH * 4))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


async def _render_setup_tv(client, guild, user, config: dict) -> bytes:
    """The card a join would get with these saved settings (same arguments as the Preview button and the real join),
    as a still PNG. Raises on any failure; callers decide what to keep."""
    if guild is None:
        raise RuntimeError("the server isn't available to this bot")
    from discord_bot.cogs.welcome import _custom_bg_bytes_for_render
    asset = user.display_avatar
    akey = (user.id, getattr(asset, "key", None))
    async with aiohttp.ClientSession() as session:
        avatar = _TV_AVATARS.get(akey)
        if avatar is None:
            async with session.get(str(asset.replace(size=256).url), timeout=aiohttp.ClientTimeout(total=10)) as resp:
                avatar = await resp.read()
            _TV_AVATARS[akey] = avatar
            _tv_trim(_TV_AVATARS)
        sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
        custom_bg_bytes = await _custom_bg_bytes_for_render(session, config, client)
    card_bytes, _fmt = await asyncio.to_thread(
        render_welcome_card,
        avatar, user.display_name, f"Member #{guild.member_count}",
        background_color=config.get("background_color", "#2b2d31"),
        accent_color=config.get("accent_color", "#5865F2"),
        sticker_bytes=sticker_bytes, animate=False,
        guild_name=guild.name, use_template=config.get("use_template", True),
        avatar_shape=await avatar_shape_for_render(config),
        theme=config.get("card_theme", "wolf"), custom_background_bytes=custom_bg_bytes,
        ultra_options=await options_for_render(config),   # studio-only keys dropped unless Premium/Plus
    )
    return await asyncio.to_thread(_tv_png, card_bytes)


async def _wizard_view_and_files(client, guild, guild_id: int, clone_id, invoker_id, user, config: dict, goodbye,
                                 keep_name: str | None, greeting: str = None):
    """(view, new_files). new_files is [] when no new picture was drawn; then the view points at keep_name (the
    picture already on the message, if any) and the message's attachments are left alone."""
    try:
        png = await _render_setup_tv(client, guild, user, config)
        name = _new_tv_name()
        view = build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, greeting=greeting, tv_name=name)
        return view, [discord.File(fp=io.BytesIO(png), filename=name)]
    except Exception as e:
        logger.warning(f"[welcome-tv] preview failed for guild {guild_id}: {type(e).__name__}: {e}")
        view = build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, greeting=greeting, tv_name=keep_name)
        return view, []


async def open_wizard_message(interaction: discord.Interaction, guild_id: int, clone_id, invoker_id, config: dict,
                              goodbye=None):
    """For the places that open the wizard for a person: (view, send_kwargs) with the TV already drawn. Pass
    send_kwargs straight into followup.send(view=view, **send_kwargs). A failed picture just means no TV yet."""
    guild = interaction.guild or interaction.client.get_guild(guild_id)
    view, files = await _wizard_view_and_files(interaction.client, guild, guild_id, clone_id, invoker_id,
                                               interaction.user, config, goodbye, None)
    return view, ({"files": files} if files else {})


async def _rerender(interaction: discord.Interaction, guild_id: int, clone_id, invoker_id):
    """Re-fetches config fresh from the DB, redraws the TV and edits the wizard message in place \u2014 the one thing
    every dynamic item does after writing its own change. Callers must defer() the interaction before doing their
    own DB write, so by the time this runs the response is already acknowledged \u2014 hence edit_original_response
    rather than response.edit_message (a second response.* call here would raise InteractionResponded, and
    skipping the early defer is what caused "The application didn't respond in time" on every wizard click).

    Quick taps are batched: only the newest request inside _TV_DELAY draws, and one edit runs at a time per message
    (the older taps return; the newest one reads the latest saved state). A failed redraw keeps the picture that is
    already on the message and never blocks the update of the controls."""
    message = getattr(interaction, "message", None)
    key = getattr(message, "id", None) or (guild_id, clone_id)
    gen = _TV_GEN[key] = _TV_GEN.get(key, 0) + 1
    _tv_trim(_TV_GEN)
    await asyncio.sleep(_TV_DELAY)
    if _TV_GEN.get(key) != gen:
        return
    lock = _TV_LOCKS.setdefault(key, asyncio.Lock())
    _tv_trim(_TV_LOCKS)
    async with lock:
        if _TV_GEN.get(key) != gen:
            return
        config = await db.get_welcome_config(guild_id, clone_id=clone_id)
        goodbye = await fetch_goodbye(guild_id, clone_id)
        guild = interaction.guild or interaction.client.get_guild(guild_id)
        keep = _existing_tv_name(message)
        view, files = await _wizard_view_and_files(interaction.client, guild, guild_id, clone_id, invoker_id,
                                                   interaction.user, config, goodbye, keep)
        if not files:
            keep = await _live_tv_name(interaction)       # the message may have changed since this click arrived
            view = build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, tv_name=keep)
        try:
            if files:
                await interaction.edit_original_response(view=view, attachments=files)
            else:
                await interaction.edit_original_response(view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            if not files:
                raise
            # e.g. the bot may not attach files in this channel: update the controls the way it always has
            logger.warning(f"[welcome-tv] couldn't attach the preview for guild {guild_id}: {type(e).__name__}: {e}")
            keep = await _live_tv_name(interaction)
            await interaction.edit_original_response(
                view=build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, tv_name=keep))


async def _live_tv_name(interaction: discord.Interaction) -> str | None:
    try:
        return _existing_tv_name(await interaction.original_response())
    except Exception:
        logger.warning("swallowed exception in _live_tv_name", exc_info=True)
        return None


async def refresh_posted_wizard(bot, guild_id: int, clone_id=None) -> None:
    """Best-effort wrapper: whatever goes wrong while redrawing an old panel (database hiccup, a view that can't be
    built, an unexpected Discord error) is logged and swallowed, so it can never crash the /welcome command that
    already saved the change. See _refresh_posted_wizard for what it does."""
    try:
        await _refresh_posted_wizard(bot, guild_id, clone_id)
    except Exception:
        logging.getLogger(__name__).warning("[welcome] couldn't refresh the posted control panel for guild %s",
                                            guild_id, exc_info=True)


async def _refresh_posted_wizard(bot, guild_id: int, clone_id=None) -> None:
    """Called by the 6 standalone /welcome commands (enable/disable/
    message/colors/sticker/style) after they write a change directly,
    bypassing the wizard entirely, and by the Customize Card editor after each
    change. Without this, a wizard message left open in a channel would keep
    showing whatever it last rendered until someone happened to click one of
    its own components \u2014 this pushes the DB's current state onto it immediately
    instead. The TV is redrawn too (as the person who opened the wizard, when
    the bot can see them); otherwise the picture already there is kept.

    Best-effort and silent: no pointer recorded yet, channel deleted,
    message deleted, or the bot no longer having access are all normal,
    non-error situations (there may simply be no wizard currently open),
    so any failure here just means there was nothing to refresh."""
    config = await db.get_welcome_config(guild_id, clone_id=clone_id)
    channel_id = config.get("wizard_channel_id")
    message_id = config.get("wizard_message_id")
    if not channel_id or not message_id:
        return
    channel = bot.get_channel(int(channel_id))
    if channel is None:
        return
    try:
        message = await channel.fetch_message(int(message_id))
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return
    invoker_raw = config.get("wizard_invoker_id")
    invoker_id = int(invoker_raw) if invoker_raw is not None else None
    goodbye = await fetch_goodbye(guild_id, clone_id)
    guild = bot.get_guild(guild_id)
    member = guild.get_member(invoker_id) if (guild is not None and invoker_id is not None) else None
    lock = _TV_LOCKS.setdefault(message.id, asyncio.Lock())
    _tv_trim(_TV_LOCKS)
    async with lock:
        try:
            message = await channel.fetch_message(message.id)         # newest attachments, now that we hold the lock
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        keep = _existing_tv_name(message)
        files = []
        if member is not None:
            view, files = await _wizard_view_and_files(bot, guild, guild_id, clone_id, invoker_id, member, config, goodbye, keep)
        else:
            view = build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, tv_name=keep)
        try:
            if files:
                await message.edit(view=view, attachments=files)
            else:
                await message.edit(view=view)
        except (discord.Forbidden, discord.HTTPException):
            if files:
                try:
                    await message.edit(view=build_wizard_view(guild_id, clone_id, invoker_id, config, goodbye=goodbye, tv_name=keep))
                except (discord.Forbidden, discord.HTTPException):
                    pass


class WelcomeMessageModal(discord.ui.Modal, title="Welcome message"):
    def __init__(self, guild_id: int, clone_id, invoker_id, current: str):
        super().__init__()
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        self.template = discord.ui.TextInput(
            label="Message ({member} {guild} {count})",
            style=discord.TextStyle.paragraph,
            default=current or "",
            max_length=300,
            required=True,
        )
        self.add_item(self.template)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        logger.info(
            "[welcome edit] submitted by user_id=%s (%s) in guild_id=%s — new template=%r",
            interaction.user.id, interaction.user, self.guild_id, str(self.template.value),
        )
        await db.set_welcome_config(
            self.guild_id, clone_id=self.clone_id, message_template=str(self.template.value)
        )
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeChannelSelect(discord.ui.DynamicItem[discord.ui.ChannelSelect], template=_id_pattern("chan")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        super().__init__(discord.ui.ChannelSelect(
            placeholder="Step 1 — pick the welcome channel",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1, max_values=1,
            custom_id=_encode("chan", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        channel = self.item.values[0]
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, channel_id=channel.id)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeCreateChannelButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("mkchan")):
    """Companion to WelcomeChannelSelect's Step 1 — that select only lists
    channels that already exist, which is a dead end for a brand new server
    with no obvious welcome channel yet. This creates one (named "welcome",
    read-only for @everyone so members can't post in it) and points the
    welcome config at it in one tap, instead of making the admin leave this
    panel to create a channel manually first."""

    def __init__(self, guild_id: int, clone_id, invoker_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        super().__init__(discord.ui.Button(
            label="Create a welcome channel", emoji="➕",
            style=discord.ButtonStyle.secondary,
            custom_id=_encode("mkchan", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id)

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        guild = (interaction.guild or interaction.client.get_guild(self.guild_id))
        if guild is None:
            await interaction.response.send_message("Couldn't find this server.", ephemeral=True)
            return
        me = guild.me
        if me is None or not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "I need the **Manage Channels** permission to create a welcome channel — "
                "grant it, or pick an existing channel in Step 1 instead.",
                ephemeral=True,
            )
            return
        await interaction.response.defer()

        # A styled channel like 📣【𝐰𝐞𝐥𝐜𝐨𝐦𝐞】 is still "welcome" — reuse it
        # instead of creating a second one next to it.
        existing = discord.utils.find(
            lambda c: _plain_name(c.name) == "welcome", guild.text_channels)
        if existing is not None:
            await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, channel_id=existing.id)
            await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)
            return

        # Read-only for @everyone (view + read history, no sending) —
        # a welcome channel is meant to be announcements-style, not a chat.
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=False, read_message_history=True,
            ),
            me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True,
                attach_files=True, read_message_history=True,
            ),
        }
        try:
            channel = await guild.create_text_channel(
                "welcome", overwrites=overwrites,
                reason=f"Auto-created by PRIME-BOT welcome setup (requested by {interaction.user})",
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Discord refused that — I likely have Manage Channels but not permission "
                "at this exact position in the role/channel hierarchy.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            logger.warning(f"[welcome] create_text_channel failed in guild {self.guild_id}: {e}")
            await interaction.followup.send("Couldn't create the channel — try again in a moment.", ephemeral=True)
            return

        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, channel_id=channel.id)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeDeliverySelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("deliv")):
    """Where the welcome card actually gets sent — posted in the Step 1
    channel (default), or DMed straight to the new member instead, for
    admins who don't want join announcements visible in-channel."""

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        current = config.get("delivery_mode", "channel")
        options = [
            discord.SelectOption(label="Post in channel", value="channel",
                                  description="Send in the Step 1 channel", default=(current == "channel")),
            discord.SelectOption(label="Direct message the member", value="dm",
                                  description="Send privately, nothing posted in-server", default=(current == "dm")),
        ]
        super().__init__(discord.ui.Select(
            placeholder="Step 2 — where to send it", options=options,
            custom_id=_encode("deliv", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, delivery_mode=self.item.values[0])
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeThemeSelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("theme")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        current = _theme_name_for(config)
        options = [discord.SelectOption(label=name, description=f"{bg} / {accent}", default=(name == current))
                   for name, (bg, accent) in THEMES.items()]
        super().__init__(discord.ui.Select(
            placeholder="Step 4 — pick a color theme", options=options,
            custom_id=_encode("theme", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        bg, accent = THEMES[self.item.values[0]]
        # Mirrors set_welcome_config's own customizing check server-side —
        # picking a color theme only has any visible effect in flat-card
        # mode, so drop to it here too (set_welcome_config already does
        # this automatically when background_color/accent_color are in
        # the write and use_template isn't explicitly passed).
        await db.set_welcome_config(
            self.guild_id, clone_id=self.clone_id, background_color=bg, accent_color=accent
        )
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


# Short description of each cover (shown under its name in the picker and in the locked message).
# Discord caps a select option's description at 100 characters.
LOOK_NAMES = {"wolf": "Wolf", "reaper": "Metallic Reaper", "shadow": "Shadow Monarch",
              "sorcerer": "Emerald Sorcerer", "spider": "Spider Realm", "spider_pro": "Spider Realm Pro"}
LOOK_BLURBS = {
    "wolf": "Black-and-white wolf with silver streaks",
    "reaper": "Hooded reaper with a scythe, red accents",
    "shadow": "Shadow Monarch wrapped in purple flames",
    "sorcerer": "Emerald sorcerer in armour, gold frame",
    "spider": "Chrome spider on a glowing blue web",
    "spider_pro": "Spider Realm, roomier layout, big avatar ring",
}


class WelcomeCardLookSelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("look")):
    """Step to pick the designed card look (wolf/reaper/shadow/sorcerer —
    modules.welcome_card.PREMIUM_THEMES), distinct from WelcomeThemeSelect
    above (which is flat-card color palettes, only shown in the other
    branch). Previously this whole concept was only reachable via the
    standalone /welcome theme command — the wizard never surfaced it at
    all, so someone who bought the pack through /welcome buypack had no
    way to find or apply a premium look without already knowing that
    command existed.

    Selecting a locked premium look renders an ephemeral one-off preview
    using that look, but does NOT write card_theme — the config is only
    updated once the guild has actually bought the pack (or the free
    'wolf' look is picked), mirroring /welcome theme's own gate exactly."""

    _LOOKS = [
        ("spider_pro", "⭐ Spider Realm Pro (premium)"),
        ("wolf", "Wolf (free, default)"),
        ("reaper", "Metallic Reaper (premium)"),
        ("shadow", "Shadow Monarch (premium)"),
        ("sorcerer", "Emerald Sorcerer (premium)"),
        ("spider", "Spider Realm (premium)"),
    ]

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        from modules.welcome_card import PREMIUM_THEMES
        current = config.get("card_theme", "wolf")
        unlocked = bool(config.get("card_pack_unlocked"))
        trial_used = bool(config.get("card_pack_trial_used"))
        options = []
        for value, label in self._LOOKS:
            is_premium = value in PREMIUM_THEMES and not unlocked
            trial_available = is_premium and not trial_used
            locked = is_premium and not trial_available
            blurb = LOOK_BLURBS.get(value, "")
            if trial_available:
                desc = f"{blurb} · free 3-day trial"
            elif locked:
                desc = f"{blurb} · Premium or one-time pack"
            else:
                desc = blurb or None
            options.append(discord.SelectOption(
                label=f"🔒 {label}" if locked else label,
                value=value,
                description=desc,
                default=(value == current),
            ))
        super().__init__(discord.ui.Select(
            placeholder="Step 4 — pick a card look", options=options,
            custom_id=_encode("look", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        chosen = self.item.values[0]
        from modules.welcome_card import PREMIUM_THEMES
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        unlocked = bool(config.get("card_pack_unlocked"))

        if chosen in PREMIUM_THEMES and not unlocked:
            if not config.get("card_pack_trial_used"):
                # First-ever premium pick for this guild, from the wizard —
                # same one-time 3-day trial as picking it via the standalone
                # /welcome theme command (see that command's docstring).
                # Actually applies the look this time, rather than just
                # showing a locked preview.
                await db.start_welcome_card_trial(self.guild_id, interaction.user.id, clone_id=self.clone_id)
                await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, card_theme=chosen, use_template=True)
                await interaction.followup.send(
                    f"✅ **{LOOK_NAMES.get(chosen, chosen)}** is now active — free for **3 days** as a one-time trial. "
                    f"To keep it (and every premium look) for good, pick Premium or the one-time pack below.",
                    view=_LockedPackBuyView(self.guild_id, self.clone_id),
                    ephemeral=True,
                )
                await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)
                return
            # Trial already used previously: locked, preview only — same
            # as before this trial system existed.
            await self._send_locked_preview(interaction, chosen, config)
            await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)
            return

        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, card_theme=chosen, use_template=True)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)

    async def _send_locked_preview(self, interaction: discord.Interaction, theme: str, config: dict):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    str(interaction.user.display_avatar.replace(size=256).url),
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    avatar_bytes = await resp.read()
                sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
            card_bytes, image_format = await asyncio.to_thread(
                render_welcome_card,
                avatar_bytes, interaction.user.display_name, f"Member #{(interaction.guild or interaction.client.get_guild(self.guild_id)).member_count}",
                background_color=config.get("background_color"), accent_color=config.get("accent_color"),
                sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                guild_name=(interaction.guild or interaction.client.get_guild(self.guild_id)).name, use_template=True,
                avatar_shape=config.get("avatar_shape", "circle"),
                theme=theme,
            )
            ext = "gif" if image_format == "GIF" else "png"
            file = discord.File(fp=io.BytesIO(card_bytes), filename=f"locked_preview.{ext}")
            await interaction.followup.send(
                content=_locked_text(theme),
                file=file,
                view=_LockedPackBuyView(self.guild_id, self.clone_id),
                ephemeral=True,
            )
        except Exception:
            logger.warning("swallowed exception in WelcomeCardLookSelect._send_locked_preview", exc_info=True)
            await interaction.followup.send(
                _locked_text(theme) + "\n(Couldn't render a live preview right now.)",
                view=_LockedPackBuyView(self.guild_id, self.clone_id),
                ephemeral=True,
            )


def _locked_text(theme: str) -> str:
    return (
        f"🔒 **{LOOK_NAMES.get(theme, theme)}** — {LOOK_BLURBS.get(theme, 'a premium cover')}.\n"
        "This server hasn't unlocked it yet. Two ways to get it:\n"
        "💎 **Premium** — every cover plus the other Premium features, for the whole server.\n"
        "💳 **One-time pack** — pay once to unlock every welcome cover. Nothing else is included."
    )


class _LockedPackBuyView(discord.ui.View):
    """One-off (non-persistent) view on the locked-preview / trial followup: Premium or the one-time card
    pack without leaving the wizard. The server id is carried in explicitly because the wizard may be a
    DM copy (interaction.guild_id is None there). Prices come from config so an owner price change shows up."""

    def __init__(self, guild_id: int = None, clone_id=None):
        super().__init__(timeout=300)
        import config
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.premium.label = f"💎 Premium — ${config.PREMIUM_FEE_USD:g}/month"
        self.buy.label = f"💳 One-time pack — ${config.WELCOME_CARD_PACK_FEE_USD:g}"

    @discord.ui.button(label="💎 Premium", style=discord.ButtonStyle.primary)
    async def premium(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        if self.guild_id is None:
            await interaction.followup.send("Run `/premium` inside your server to go Premium.", ephemeral=True)
            return
        from discord_bot.cogs._views_premium import send_premium_pitch
        await send_premium_pitch(interaction, self.guild_id, self.clone_id)

    @discord.ui.button(label="💳 One-time pack", style=discord.ButtonStyle.success)
    async def buy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        from discord_bot.views_card_pack import start_card_pack_payment
        await start_card_pack_payment(interaction, guild_id=self.guild_id)


class WelcomeCardStyleSelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("style")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        current = config.get("card_style", "gif")
        options = [
            discord.SelectOption(label="Animated — sticker dances in the card", value="gif", default=(current == "gif")),
            discord.SelectOption(label="Static — plain image, no animation", value="static", default=(current == "static")),
        ]
        super().__init__(discord.ui.Select(
            placeholder="Step 5 — sticker animation style", options=options,
            custom_id=_encode("style", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, card_style=self.item.values[0])
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


# value -> display label. Kept here rather than in modules/welcome_card.py
# so the wizard's copy can stay UI-friendly while the renderer's
# AVATAR_SHAPES dict stays a plain value -> mask-fn map.
AVATAR_SHAPE_LABELS = {
    "circle": "Circle — classic frame",
    "rounded_square": "Rounded square — soft, app-icon look",
    "square": "Square — sharp, blocky corners",
    "hexagon": "Hexagon — gamer badge look",
    "diamond": "Diamond — sharp, premium feel",
}


class WelcomeAvatarShapeSelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("shape")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        current = config.get("avatar_shape", "circle")
        options = [
            discord.SelectOption(label=label, value=value, default=(value == current))
            for value, label in AVATAR_SHAPE_LABELS.items()
        ]
        super().__init__(discord.ui.Select(
            placeholder="Step 7 — avatar frame shape", options=options,
            custom_id=_encode("shape", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        # Unlike theme/sticker/style, avatar_shape renders in BOTH card
        # modes (see modules/welcome_card.py's _draw_template_card), so
        # this never needs to touch use_template — it's a plain field set.
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, avatar_shape=self.item.values[0])
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeStickerModal(discord.ui.Modal, title="Custom sticker URL"):
    def __init__(self, guild_id: int, clone_id, invoker_id, current: str):
        super().__init__()
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        self.url = discord.ui.TextInput(
            label="Direct GIF/PNG URL (blank = no sticker)",
            style=discord.TextStyle.short,
            default=current or "",
            max_length=500,
            required=False,
        )
        self.add_item(self.url)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        url = str(self.url.value).strip()
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, sticker_url=url)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeStickerPresetSelect(discord.ui.DynamicItem[discord.ui.Select], template=_id_pattern("sticker")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        current = config.get("sticker_url") or ""
        options = [
            discord.SelectOption(label=name, value=name, default=(url == current))
            for name, url in STICKER_PRESETS.items()
        ]
        options.append(discord.SelectOption(label="Custom URL…", value="__custom__",
                                             description="Paste your own direct GIF/PNG link"))
        super().__init__(discord.ui.Select(
            placeholder="Step 6 — pick a sticker (or paste your own)", options=options,
            custom_id=_encode("sticker", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        if self.item.values[0] == "__custom__":
            config = await _get_config_for_modal(self.guild_id, self.clone_id)
            try:
                await interaction.response.send_modal(
                    WelcomeStickerModal(self.guild_id, self.clone_id, self.invoker_id, config.get("sticker_url"))
                )
            except discord.HTTPException as e:
                if e.code != 40060:  # "Interaction has already been acknowledged"
                    raise
                # A rapid double-select/double-click sends Discord two
                # SEPARATE interaction events for the same click. Each
                # arrives as its own interaction object, so discord.py's
                # local "already responded" guard (InteractionResponded)
                # doesn't catch this — only Discord's API does, once the
                # second one's send_modal call actually reaches it.
                # Previously this surfaced as an unhandled HTTPException
                # that discord.py just logged and swallowed, leaving that
                # second click doing nothing with no feedback. Nothing to
                # do here — the modal is already open from the first one.
                pass
            return
        await interaction.response.defer()
        url = STICKER_PRESETS[self.item.values[0]]
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, sticker_url=url)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeEditMessageButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("edit")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict = None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        super().__init__(discord.ui.Button(
            label="✏️ Edit Message", style=discord.ButtonStyle.secondary,
            custom_id=_encode("edit", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        # NOTE: this is the path EVERY real click actually takes — Discord
        # reconstructs dynamic items from custom_id on each interaction, it
        # does not reuse whatever Python object build_wizard_view created at
        # render time. So there is deliberately no config-passing here; see
        # callback() for how the current message is actually obtained fast.
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id)

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        # Debug logging for the "preview shows the wrong person" reports —
        # logs exactly who clicked vs. who the wizard was opened by, plus
        # whether the modal is about to be pre-filled from the warm cache
        # or a cold DB fetch, so a mismatch (if there is one) shows up
        # here instead of needing to be reproduced live.
        logger.info(
            "[welcome edit] clicked by user_id=%s (%s) in guild_id=%s — wizard invoker_id=%s%s",
            interaction.user.id, interaction.user, self.guild_id, self.invoker_id,
            "" if interaction.user.id == self.invoker_id else "  <-- MISMATCH",
        )
        # send_modal() must be the interaction's first and only response, so
        # unlike every other button here we can't defer() before doing async
        # work — whatever we do has to fit inside Discord's hard 3s window.
        # _message_cache (module-level, populated by every build_wizard_view
        # call — i.e. every prior wizard interaction) covers the overwhelming
        # majority of real clicks with zero I/O. Only a true cold click, on a
        # wizard message nobody has touched since the bot last restarted,
        # falls through to the bounded DB fetch below.
        key = (self.guild_id, self.clone_id)
        if key in _message_cache:
            current = _message_cache[key]
            logger.info("[welcome edit] using cached message_template for guild_id=%s", self.guild_id)
        else:
            config = await _get_config_for_modal(self.guild_id, self.clone_id)
            current = config.get("message_template")
            logger.info("[welcome edit] cache miss, fetched from DB for guild_id=%s", self.guild_id)
        await interaction.response.send_modal(
            WelcomeMessageModal(self.guild_id, self.clone_id, self.invoker_id, current)
        )


class WelcomeToggleButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("toggle")):
    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        enabled = bool(config.get("enabled"))
        super().__init__(discord.ui.Button(
            label="Disable" if enabled else "Enable",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            custom_id=_encode("toggle", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        new_state = not config.get("enabled")
        dm_mode = config.get("delivery_mode") == "dm"
        if new_state and not dm_mode and not config.get("channel_id"):
            await interaction.response.send_message("Pick a channel (Step 1) before enabling.", ephemeral=True)
            return
        # Guard against a duplicate INTERACTION_CREATE dispatch — Discord
        # occasionally redelivers the same interaction during a gateway
        # resume, which previously crashed this callback with "Interaction
        # has already been acknowledged" on defer().
        if interaction.response.is_done():
            return
        try:
            await interaction.response.defer()
        except discord.HTTPException:
            return
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, enabled=new_state)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeModeToggleButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("mode")):
    """Switches a guild between the wolf card (use_template=True, the
    default) and the flat/animated card (use_template=False). This is the
    ONLY place use_template is ever set directly to True — going template
    -> flat happens implicitly too, via set_welcome_config's "customizing"
    check whenever a color is picked (see database.py), but coming back
    from flat -> template needs an explicit action since there's no
    field-edit that would imply "go back to the wolf card" on its own."""

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        use_template = config.get("use_template", True)
        label = "🎬 Switch to animated card" if use_template else "🐺 Switch to wolf card"
        super().__init__(discord.ui.Button(
            label=label, style=discord.ButtonStyle.secondary,
            custom_id=_encode("mode", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        new_use_template = not config.get("use_template", True)
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, use_template=new_use_template)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeDmFallbackButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("dmfb")):
    """Phase 6a: only shown while delivery is "DM the member". On: a member whose DMs are closed gets the card in the
    Step 1 channel instead of nothing. Off (default): nothing is posted, exactly as before. Free for every server."""

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        on = bool(config.get("dm_fallback_to_channel"))
        super().__init__(discord.ui.Button(
            label=f"📬 DMs closed: post in channel ({'on' if on else 'off'})",
            style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
            custom_id=_encode("dmfb", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer()
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        turning_on = not config.get("dm_fallback_to_channel")
        if turning_on and not config.get("channel_id"):
            await interaction.followup.send(
                "Pick a welcome channel in **Step 1** first, so I know where to post when someone's DMs are closed.",
                ephemeral=True)
            return
        await db.set_welcome_dm_fallback(self.guild_id, self.clone_id, turning_on)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeDmTextModal(discord.ui.Modal, title="DM welcome text"):
    """Phase 6b: the text sent only in DMs. Same variables as the normal message. Empty = use the normal message."""

    def __init__(self, guild_id: int, clone_id, invoker_id, current: str):
        super().__init__()
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        self.template = discord.ui.TextInput(
            label="DM text ({member} {guild} {count})",
            placeholder="Leave empty to use the normal welcome message",
            style=discord.TextStyle.paragraph, default=current or "", max_length=300, required=False,
        )
        self.add_item(self.template)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await db.set_welcome_dm_text(self.guild_id, self.clone_id, str(self.template.value or ""))
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeDmTextButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("dmtext")):
    """Phase 6b: only shown while delivery is "DM the member". Opens the DM text box. Free for every server."""

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        custom = bool((config.get("dm_message_template") or "").strip())
        super().__init__(discord.ui.Button(
            label="✉️ DM text" + (" (custom)" if custom else ""), style=discord.ButtonStyle.secondary,
            custom_id=_encode("dmtext", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        # send_modal must be the first response (3 s window): use the bounded cold-path fetch for the current text.
        config = await _get_config_for_modal(self.guild_id, self.clone_id)
        await interaction.response.send_modal(
            WelcomeDmTextModal(self.guild_id, self.clone_id, self.invoker_id, config.get("dm_message_template")))


class WelcomePreviewButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("preview")):
    def __init__(self, guild_id: int, clone_id, invoker_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        super().__init__(discord.ui.Button(
            label="👁️ Preview", style=discord.ButtonStyle.primary,
            custom_id=_encode("preview", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id)

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
            async with aiohttp.ClientSession() as session:
                async with session.get(str(interaction.user.display_avatar.replace(size=256).url), timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    avatar_bytes = await resp.read()
                sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
                from discord_bot.cogs.welcome import _custom_bg_bytes_for_render
                custom_bg_bytes = await _custom_bg_bytes_for_render(session, config, interaction.client)
            # Off-loaded to a thread: this is synchronous PIL work (can take
            # real time, especially compositing an animated GIF sticker) and
            # would otherwise block the bot's single event loop entirely —
            # freezing every other interaction bot-wide, not just this one —
            # for however long it takes to render.
            card_bytes, image_format = await asyncio.to_thread(
                render_welcome_card,
                avatar_bytes, interaction.user.display_name, f"Member #{(interaction.guild or interaction.client.get_guild(self.guild_id)).member_count}",
                background_color=config.get("background_color", "#2b2d31"),
                accent_color=config.get("accent_color", "#5865F2"),
                sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
                avatar_shape=await avatar_shape_for_render(config),
                use_template=config.get("use_template", True),
                theme=config.get("card_theme", "wolf"),
                custom_background_bytes=custom_bg_bytes,
                ultra_options=await options_for_render(config),   # studio-only keys dropped unless Premium/Plus
            )
            ext = "gif" if image_format == "GIF" else "png"
            file = discord.File(fp=io.BytesIO(card_bytes), filename=f"preview.{ext}")
            template = config.get("message_template") or "Welcome {member} to {guild}! You are member #{count}."
            text = discord.ui.TextDisplay("\n".join(["### Welcome preview", _apply_template(template, interaction.user), "-# Preview only — visible to you"]))
            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(file))
            preview_view = discord.ui.LayoutView()
            preview_view.add_item(discord.ui.Container(text, gallery, accent_colour=discord.Color.blurple()))
            await interaction.followup.send(view=preview_view, file=file, ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"Couldn't render a preview: {e}", ephemeral=True)


class WelcomeUltraPackButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("ultra")):
    """The wizard's "Customize Card" button. Opens the Customize Card
    wizard (discord_bot/cogs/_views_card_customize.py) as an ephemeral
    message: card look, avatar shape, custom png/jpg background, preview.
    The custom-background step is part of the one-time ultra pack, so when
    the server hasn't bought it the wizard shows an "Unlock background"
    button that starts the same payment flow as `/welcome buyultra`
    (including its free bot-owner bypass). The ✅ on this button's label
    just reflects whether the pack is already owned."""

    def __init__(self, guild_id: int, clone_id, invoker_id, config: dict):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        unlocked = bool(config.get("ultra_pack_unlocked"))
        label = "🖼️ Customize Card ✅" if unlocked else "🖼️ Customize Card"
        style = discord.ButtonStyle.secondary if unlocked else discord.ButtonStyle.success
        super().__init__(discord.ui.Button(
            label=label, style=style,
            custom_id=_encode("ultra", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id, {})

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        # Opens the Customize Card wizard (look, avatar shape, custom
        # background, preview). Buying is now a step INSIDE that wizard
        # (its "Unlock background" button) rather than what this button
        # does directly. Ephemeral: only the admin who tapped sees it.
        await interaction.response.defer(ephemeral=True, thinking=True)
        from discord_bot.cogs._views_card_customize import open_customize_wizard
        await open_customize_wizard(interaction, self.guild_id, self.clone_id)


class _GoodbyeTextModal(discord.ui.Modal, title="Edit goodbye message"):
    def __init__(self, panel: "GoodbyePanelView"):
        super().__init__()
        from discord_bot.cogs import welcome_extras as we
        self.panel = panel
        self.template = discord.ui.TextInput(
            label="Message ({name} {member} {guild} {count})",
            style=discord.TextStyle.paragraph, max_length=we.GOODBYE_MAX, required=True,
            default=panel.extras.get("goodbye_message") or we.DEFAULT_GOODBYE)
        self.add_item(self.template)

    async def on_submit(self, interaction: discord.Interaction):
        text = str(self.template.value).strip()
        if not text:
            await interaction.response.send_message("The goodbye message can't be empty.", ephemeral=True)
            return
        await interaction.response.defer()
        await self.panel.save(interaction, goodbye_message=text)


class GoodbyePanelView(discord.ui.View):
    """Goodbye settings, opened from the welcome wizard's 👋 Goodbye button, so
    welcome and goodbye are set up in the same place. Writes the same
    discord_welcome_extras row (and the same audit trail) as the Server Owners
    Panel's Goodbye & roles screen — one setting, two doors, never out of sync.
    Ephemeral to whoever opened it; every change re-renders this message and
    refreshes the posted wizard so its status line stays current."""

    def __init__(self, guild_id: int, clone_id, opener_id: int, extras: dict, dm: bool = False, bot=None):
        super().__init__(timeout=600)
        self.guild_id, self.clone_id, self.opener_id, self.extras = guild_id, clone_id, opener_id, extras or {}
        self.dm, self.bot = dm, bot
        on = bool(self.extras.get("goodbye_enabled"))
        guild = bot.get_guild(guild_id) if (dm and bot is not None) else None
        if dm and guild is not None:
            # Discord's ChannelSelect only lists channels of the guild the
            # interaction happened in — in a DM there is none, so it renders
            # empty and the pick just "fails". Use a plain Select of the
            # server's text channels instead.
            options = []
            for ch in guild.text_channels:
                if ch.permissions_for(guild.me).send_messages:
                    options.append(discord.SelectOption(label=f"#{ch.name}"[:100], value=str(ch.id)))
                if len(options) >= 25:
                    break
            if options:
                sel = discord.ui.Select(placeholder="Goodbye channel", options=options,
                                        min_values=1, max_values=1, row=0)
                sel.callback = self._pick
                self.add_item(sel)
            mk = discord.ui.Button(label="Create #goodbye", emoji="➕", style=discord.ButtonStyle.secondary, row=2)
            mk.callback = self._create_channel
            self.add_item(mk)
        else:
            sel = discord.ui.ChannelSelect(
                placeholder="Goodbye channel", channel_types=[discord.ChannelType.text],
                min_values=1, max_values=1, row=0)
            sel.callback = self._pick
            self.add_item(sel)
        for label, style, cb, emoji in (
            ("Turn goodbye off" if on else "Turn goodbye on",
             discord.ButtonStyle.danger if on else discord.ButtonStyle.success, self._toggle, None),
            ("Edit message", discord.ButtonStyle.primary, self._edit, "✏️"),
            ("Test goodbye", discord.ButtonStyle.primary, self._test, "🧪"),
            ("Customize 💎", discord.ButtonStyle.secondary, self._customize, "🎨"),
        ):
            b = discord.ui.Button(label=label, style=style, emoji=emoji, row=1)
            b.callback = cb
            self.add_item(b)

    @staticmethod
    def text(extras: dict) -> str:
        from discord_bot.cogs import welcome_extras as we
        return "\n".join([
            "### 👋 Goodbye message",
            f"Status: {'on' if extras.get('goodbye_enabled') else 'off'}",
            f"Channel: {'<#%s>' % extras['goodbye_channel_id'] if extras.get('goodbye_channel_id') else '*not set*'}",
            f"Message: `{(extras.get('goodbye_message') or we.DEFAULT_GOODBYE)[:120]}`",
            "-# Placeholders: {name} {member} {guild} {count} {count_ordinal} {date}. Bots leaving never post a goodbye.",
        ])

    async def _allowed(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opener_id:
            await interaction.response.send_message("Only the person who opened this can use it.", ephemeral=True)
            return False
        return True

    async def save(self, interaction: discord.Interaction, **fields):
        from modules import server_panel as sp
        await sp.set_welcome_extras(self.guild_id, self.clone_id, interaction.user.id, **fields)
        extras = await db.get_welcome_extras(self.guild_id, self.clone_id)
        view = GoodbyePanelView(self.guild_id, self.clone_id, self.opener_id, extras, dm=self.dm, bot=self.bot)
        await interaction.edit_original_response(embed=discord.Embed(
            description=self.text(extras), color=discord.Color.blurple()), view=view)
        try:
            await refresh_posted_wizard(interaction.client, self.guild_id, self.clone_id)
        except Exception:
            logger.warning("swallowed exception in GoodbyePanelView.save", exc_info=True)
            pass

    async def _pick(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        guild = interaction.client.get_guild(self.guild_id)
        picked = interaction.data["values"][0] if interaction.data.get("values") else None
        ch = guild.get_channel(int(picked)) if guild and picked else None
        problem = perm_check.channel_problem(ch, guild.me, ("view_channel", "send_messages", "embed_links")) if ch else None
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        await interaction.response.defer()
        await self.save(interaction, goodbye_channel_id=int(picked))

    async def _create_channel(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        guild = interaction.client.get_guild(self.guild_id)
        if guild is None:
            await interaction.response.send_message("I'm not in that server anymore.", ephemeral=True)
            return
        if not guild.me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "I need the **Manage Channels** permission to create the channel — grant it, or pick an existing one.",
                ephemeral=True)
            return
        await interaction.response.defer()
        channel = discord.utils.find(lambda c: _plain_name(c.name) == "goodbye", guild.text_channels)
        if channel is None:
            try:
                channel = await guild.create_text_channel(
                    "goodbye", reason=f"Auto-created by PRIME-BOT goodbye setup (requested by {interaction.user})",
                    overwrites={
                        guild.default_role: discord.PermissionOverwrite(
                            view_channel=True, send_messages=False, read_message_history=True),
                        guild.me: discord.PermissionOverwrite(
                            view_channel=True, send_messages=True, embed_links=True, read_message_history=True),
                    })
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send("Couldn't create the channel — pick an existing one instead.", ephemeral=True)
                return
        await self.save(interaction, goodbye_channel_id=channel.id)

    async def _toggle(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        turning_on = not self.extras.get("goodbye_enabled")
        if turning_on and not self.extras.get("goodbye_channel_id"):
            await interaction.response.send_message("Pick a goodbye channel first.", ephemeral=True)
            return
        await interaction.response.defer()
        await self.save(interaction, goodbye_enabled=turning_on)

    async def _edit(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        await interaction.response.send_modal(_GoodbyeTextModal(self))

    async def _customize(self, interaction: discord.Interaction):
        """Premium goodbye styling. Free servers get the Premium pitch instead of the editor."""
        if not await self._allowed(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        from discord_bot.cogs import _views_goodbye_style as gstyle
        if await gstyle.gate_or_pitch(interaction, self.guild_id, self.clone_id):
            await gstyle.open_style_editor(interaction, self.guild_id, self.clone_id, interaction.user.id)

    async def _test(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        from discord_bot.cogs import welcome_extras as we
        await interaction.response.defer(ephemeral=True)
        guild = interaction.client.get_guild(self.guild_id)
        member = (guild.get_member(interaction.user.id) if guild else None) or interaction.user
        ok, msg = await we.send_test_goodbye(interaction.client, guild, member)
        await interaction.followup.send(("✅ " if ok else "⚠️ ") + msg, ephemeral=True)


class WelcomeGoodbyeButton(discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("goodbye")):
    """👋 Goodbye — opens the goodbye settings (channel, on/off, message, test)
    right inside the welcome wizard. Before this, goodbye could only be found
    in the Server Owners Panel, so anyone setting up welcome never saw it."""

    def __init__(self, guild_id: int, clone_id, invoker_id, goodbye: dict | None = None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.invoker_id = invoker_id
        on = bool(goodbye and goodbye.get("goodbye_enabled") and goodbye.get("goodbye_channel_id"))
        super().__init__(discord.ui.Button(
            label="👋 Goodbye ✅" if on else "👋 Goodbye",
            style=discord.ButtonStyle.secondary if on else discord.ButtonStyle.primary,
            custom_id=_encode("goodbye", guild_id, clone_id, invoker_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id, invoker_id = _decode(match)
        return cls(guild_id, clone_id, invoker_id)

    async def callback(self, interaction: discord.Interaction):
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return
        await interaction.response.defer(ephemeral=True)
        extras = await db.get_welcome_extras(self.guild_id, self.clone_id)
        view = GoodbyePanelView(self.guild_id, self.clone_id, interaction.user.id, extras,
                                dm=interaction.guild is None, bot=interaction.client)
        await interaction.followup.send(
            embed=discord.Embed(description=GoodbyePanelView.text(extras), color=discord.Color.blurple()),
            view=view, ephemeral=True)


# -- card finish: border, border colour, no avatar, no text --------------------------------------------------
# Four buttons under the look / shape menus. They are stored in ultra_card_json (keys border, border_color,
# show_avatar, show_text) next to the Customize Card options, so one setting drives both the wolf / theme cards and
# the custom-background cards. Free for every server.

async def _card_opts(guild_id: int, clone_id) -> dict:
    from modules.welcome_card import parse_ultra_options
    config = await db.get_welcome_config(guild_id, clone_id=clone_id)
    return parse_ultra_options(config.get("ultra_card_json"))


async def _save_card_opts(guild_id: int, clone_id, **changes) -> None:
    """Merge into the stored JSON (only the keys that changed are added), so nothing else about the look is touched."""
    config = await db.get_welcome_config(guild_id, clone_id=clone_id)
    raw = config.get("ultra_card_json")
    try:
        cur = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except Exception:
        cur = {}
    if not isinstance(cur, dict):
        cur = {}
    cur.update(changes)
    await db.set_welcome_config(guild_id, clone_id=clone_id, ultra_card_json=json.dumps(cur))


_BORDER_LABELS = {"none": "None", "thin": "Thin", "medium": "Medium", "thick": "Thick", "double": "Double"}


def _border_color_label(value: str) -> str:
    return "Default" if value == "default" else (value.title() if not value.startswith("#") else value)


class _FinishButton:
    """Shared plumbing for the four card-finish buttons."""
    FIELD = ""

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if not await _check_access(interaction, self.invoker_id, self.guild_id):
            return False
        if interaction.response.is_done():
            return False
        return True


class WelcomeBorderButton(_FinishButton, discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("wborder")):
    FIELD = "wborder"

    def __init__(self, guild_id: int, clone_id, invoker_id, border: str = "none"):
        self.guild_id, self.clone_id, self.invoker_id = guild_id, clone_id, invoker_id
        super().__init__(discord.ui.Button(
            label=f"Border: {_BORDER_LABELS.get(border, 'None')}",
            style=discord.ButtonStyle.primary if border != "none" else discord.ButtonStyle.secondary,
            emoji="\N{FRAME WITH PICTURE}", custom_id=_encode("wborder", guild_id, clone_id, invoker_id)))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(*_decode(match))

    async def callback(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        from modules.welcome_card import BORDER_STYLES
        cur = (await _card_opts(self.guild_id, self.clone_id))["border"]
        nxt = BORDER_STYLES[(BORDER_STYLES.index(cur) + 1) % len(BORDER_STYLES)]
        await _save_card_opts(self.guild_id, self.clone_id, border=nxt)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeBorderColorModal(discord.ui.Modal, title="Border colour"):
    def __init__(self, guild_id: int, clone_id, invoker_id, current: str = "default"):
        super().__init__()
        self.guild_id, self.clone_id, self.invoker_id = guild_id, clone_id, invoker_id
        self.color = discord.ui.TextInput(
            label="default, a colour name, or #RRGGBB", default=current, min_length=1, max_length=9, required=True,
            placeholder="default  ·  gold  ·  #FF8800")
        self.add_item(self.color)

    async def on_submit(self, interaction: discord.Interaction):
        from modules.welcome_card import ULTRA_TEXT_COLORS, parse_ultra_options
        value = self.color.value.strip()
        parsed = parse_ultra_options({"border_color": value})["border_color"]
        if parsed == "default" and value.lower() != "default":
            names = ", ".join(ULTRA_TEXT_COLORS)
            await interaction.response.send_message(
                f"I couldn't read **{discord.utils.escape_markdown(value)}**. Use `default`, a name ({names}), "
                "or a hex colour like `#FF8800`.", ephemeral=True)
            return
        await interaction.response.defer()
        await _save_card_opts(self.guild_id, self.clone_id, border_color=parsed)
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeBorderColorButton(_FinishButton, discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("wbcolor")):
    FIELD = "wbcolor"

    def __init__(self, guild_id: int, clone_id, invoker_id, color: str = "default"):
        self.guild_id, self.clone_id, self.invoker_id = guild_id, clone_id, invoker_id
        super().__init__(discord.ui.Button(
            label=f"Border colour: {_border_color_label(color)}", style=discord.ButtonStyle.secondary,
            emoji="\N{ARTIST PALETTE}", custom_id=_encode("wbcolor", guild_id, clone_id, invoker_id)))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(*_decode(match))

    async def callback(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        cur = (await _card_opts(self.guild_id, self.clone_id))["border_color"]
        await interaction.response.send_modal(WelcomeBorderColorModal(self.guild_id, self.clone_id, self.invoker_id, cur))


class _FlagButton(_FinishButton):
    KEY = ""
    LABEL = ""
    EMOJI = ""

    def __init__(self, guild_id: int, clone_id, invoker_id, on: bool = True):
        self.guild_id, self.clone_id, self.invoker_id = guild_id, clone_id, invoker_id
        super().__init__(discord.ui.Button(
            label=f"{self.LABEL}: {'On' if on else 'Off'}",
            style=discord.ButtonStyle.success if on else discord.ButtonStyle.danger,
            emoji=self.EMOJI, custom_id=_encode(self.FIELD, guild_id, clone_id, invoker_id)))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(*_decode(match))

    async def callback(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        cur = (await _card_opts(self.guild_id, self.clone_id))[self.KEY]
        await _save_card_opts(self.guild_id, self.clone_id, **{self.KEY: not cur})
        await _rerender(interaction, self.guild_id, self.clone_id, self.invoker_id)


class WelcomeShowAvatarButton(_FlagButton, discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("wavatar")):
    FIELD, KEY, LABEL, EMOJI = "wavatar", "show_avatar", "Avatar", "\N{BUST IN SILHOUETTE}"


class WelcomeShowTextButton(_FlagButton, discord.ui.DynamicItem[discord.ui.Button], template=_id_pattern("wtext")):
    FIELD, KEY, LABEL, EMOJI = "wtext", "show_text", "Text", "\N{MEMO}"


def _finish_row(guild_id: int, clone_id, invoker_id, config: dict):
    """The card-finish row, built from the saved options (a bad / empty value just shows the defaults)."""
    from modules.welcome_card import parse_ultra_options
    o = parse_ultra_options(config.get("ultra_card_json"))
    row = discord.ui.ActionRow()
    row.add_item(WelcomeBorderButton(guild_id, clone_id, invoker_id, o["border"]))
    row.add_item(WelcomeBorderColorButton(guild_id, clone_id, invoker_id, o["border_color"]))
    row.add_item(WelcomeShowAvatarButton(guild_id, clone_id, invoker_id, o["show_avatar"]))
    row.add_item(WelcomeShowTextButton(guild_id, clone_id, invoker_id, o["show_text"]))
    return row


# Registered once in discord_bot/bot.py's setup_hook via
# bot.add_dynamic_items(*DYNAMIC_ITEMS) — same mechanism as
# _views_join_dm.py's DYNAMIC_ITEMS, so these keep working after a
# restart regardless of which process originally sent the message.
DYNAMIC_ITEMS = (
    WelcomeChannelSelect, WelcomeCreateChannelButton, WelcomeDeliverySelect, WelcomeThemeSelect, WelcomeCardLookSelect,
    WelcomeCardStyleSelect, WelcomeAvatarShapeSelect, WelcomeStickerPresetSelect,
    WelcomeEditMessageButton, WelcomeToggleButton, WelcomePreviewButton, WelcomeModeToggleButton,
    WelcomeUltraPackButton, WelcomeGoodbyeButton, WelcomeDmFallbackButton, WelcomeDmTextButton,
    WelcomeBorderButton, WelcomeBorderColorButton, WelcomeShowAvatarButton, WelcomeShowTextButton,
)

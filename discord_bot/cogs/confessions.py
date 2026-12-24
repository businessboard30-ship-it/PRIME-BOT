# path: discord_bot/cogs/confessions.py

"""
Confessions: anonymous posts in a channel, optionally shared with other servers.

ONE slash command, /confess. It opens a small hub (confess, send to the network, staff setup). Everything else is buttons
on persistent Components V2 messages, so nothing times out and nothing needs another command:

  * a panel in the confession channel (Confess, Send to network, Pull one, Pull from network, Alerts role toggle);
    posted panels are edited in place when the buttons change, never reposted
  * under every confession: Reply (anonymous, in a thread), Report, Delete (the author or staff)
  * a setup panel (channel, on/off, auto-create channel and roles, network, premium extras). No approval: it posts at once
  * moderation by confession NUMBER (old pending review items can still be decided), which never
    reveals who wrote it: remove, ban, unban

Entry points to the setup (all open the same panel): /confess hub, the join DM (page 1 and More features), the server
panel, and a one-time reminder in the mod-log channel (like the anime reminder).

The network: a server can send confessions to every server that agreed to receive them (links, invites and mentions are
stripped from those) and a person gets FREE_NETWORK_DAILY network confessions per UTC day. A Premium server's members
have no daily limit. Three different reporters hide a post everywhere until staff look.

Pictures: a confession can carry 1 picture (💎 Premium: up to 5), local confessions only. Each picture is cleaned of its
camera data, kept in the bot's storage channel and fetched back whenever the confession needs it (posting after approval,
a throwback spawn). Removing a confession deletes its stored pictures.
Spawns: like the anime feed, an admin picks an interval and the bot re-posts a random old confession from that server's
archive (the one that has waited longest), pictures included.

Free: everything above. 💎 Premium (used only while the server has Premium, settings are kept if it lapses): up to 5
pictures, custom title and colour, a role ping per confession, an auto-opened thread, and no daily network limit.
Rules live in modules/confession.py, storage in modules/confession_store.py.
"""

from __future__ import annotations

from modules import quiet_rebuild
import asyncio
import io
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from discord_bot import perm_check
from discord_bot.cogs._dm_support import GuildOnlyCog
from discord_bot.cogs.birthdays import _Fixed, _admin, _clone, _is_premium, _premium_gate
from modules import confession as cf
from modules import confession_images as ci
from modules import confession_store as store

from modules import guild_activity as _rest

logger = logging.getLogger(__name__)

PREMIUM_TTL = 120.0
CHANNEL_NAME = "confessions"
REVIEW_NAME = "confession-review"
MOD_ROLE_NAME = "Confession Mods"
ALERT_ROLE_NAME = "Confession Alerts"
NUDGE_MIN_AGE = timedelta(hours=24)
NUDGE_PER_PASS = 5
SPAWN_PASS_MINUTES = 5
SPAWN_PER_PASS = 20
SPAWN_NOW_COOLDOWN = 60
NUDGE_PASS_HOURS = 6
_NONE = discord.AllowedMentions.none()
PANEL_FIELDS = frozenset({"network_in", "network_out", "images_on", "title", "color", "alert_role_id", "enabled", "channel_id"})
PANEL_PASS_MINUTES = 15
_POST_PERMS = ("view_channel", "send_messages", "read_message_history")


# ── small helpers ────────────────────────────────────────────────────────

def _cog(interaction: discord.Interaction) -> Optional["ConfessionCog"]:
    return interaction.client.get_cog("ConfessionCog")


def _is_staff(member, cfg: dict) -> bool:
    p = getattr(member, "guild_permissions", None)
    if p is None:
        return False
    if p.administrator or p.manage_guild or p.manage_messages:
        return True
    rid = cfg.get("mod_role_id")
    return bool(rid and any(r.id == rid for r in getattr(member, "roles", [])))


def _look(cfg: dict, premium: bool):
    title = cf.clean_title(cfg.get("title")) if premium and cfg.get("title") else cf.DEFAULT_TITLE
    color = int(cfg["color"]) if premium and cfg.get("color") is not None else cf.DEFAULT_COLOR
    return title, discord.Color(color)


def _flag(on: bool) -> str:
    return "✅ on" if on else "off"


def _ok_channel(channel, guild: discord.Guild) -> Optional[str]:
    if not isinstance(channel, discord.TextChannel):
        return "That isn't a text channel."
    return perm_check.channel_problem(channel, guild.me, _POST_PERMS)


async def _say(interaction: discord.Interaction, text: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


# ── message builders ─────────────────────────────────────────────────────

def _gallery(names) -> Optional[discord.ui.MediaGallery]:
    names = list(names or ())
    if not names:
        return None
    return discord.ui.MediaGallery(*[discord.MediaGalleryItem(f"attachment://{n}") for n in names])


def post_view(cfg: dict, premium: bool, conf_id: int, number: int, content: str, network: bool,
              image_names=(), spawn: bool = False, pull: Optional[str] = None) -> discord.ui.LayoutView:
    title, color = _look(cfg, premium)
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=color)
    if pull:
        text = cf.pull_text(number, content, title, pull == "network")
    elif spawn:
        text = cf.spawn_text(number, content, title)
    else:
        text = cf.post_text(number, content, title, network)
    box.add_item(discord.ui.TextDisplay(text))
    gallery = _gallery(image_names)
    if gallery is not None:
        box.add_item(gallery)
    box.add_item(discord.ui.Separator())
    box.add_item(discord.ui.ActionRow(ReplyButton(conf_id), ReportButton(conf_id), DeleteButton(conf_id)))
    view.add_item(box)
    return view


def removed_view(number: int, why: str) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.dark_grey())
    box.add_item(discord.ui.TextDisplay(cf.removed_text(number, why)))
    view.add_item(box)
    return view


def review_view(conf: dict, note: Optional[str] = None, image_names=()) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.orange() if not note else discord.Color.dark_grey())
    box.add_item(discord.ui.TextDisplay(
        f"## 📝 Confession #{conf['number']} {'is waiting for review' if not note else note}\n{conf['content']}"
        + ("\n-# 🌐 Will also be sent to the confession network." if conf.get("network") and not note else "")))
    gallery = _gallery(image_names) if not note else None
    if gallery is not None:
        box.add_item(gallery)
    if not note:
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.ActionRow(ApproveButton(conf["id"]), RejectButton(conf["id"])))
    view.add_item(box)
    return view


def panel_view(cfg: dict, premium: bool) -> discord.ui.LayoutView:
    title, color = _look(cfg, premium)
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=color)
    lines = [f"## 💬 {title}s",
             "Share something anonymously. Nobody in the server sees who wrote it, and staff can't see it either.",
             "-# The bot keeps a private record only so staff can block abuse. Be kind: no threats, doxxing or hate."]
    lines.insert(2, "🎲 Tap **Pull one** to read a random confession from this server's archive"
                    + (", or **Pull from network** for one from another server." if cfg.get("network_in") else "."))
    if cfg.get("network_out"):
        lines.insert(2, "🌐 You can also send one to the **confession network** (other servers will see it).")
    if cfg.get("images_on", True):
        lines.insert(2, f"🖼️ You can attach {'up to 5 pictures' if premium else 'a picture'} to a confession.")
    box.add_item(discord.ui.TextDisplay("\n".join(lines)))
    box.add_item(discord.ui.Separator())
    row: List[discord.ui.Item] = [SubmitButton()]
    if cfg.get("network_out"):
        row.append(NetworkSubmitButton())
    row.append(PullButton())
    if cfg.get("network_in"):
        row.append(PullNetworkButton())
    if cfg.get("alert_role_id"):
        row.append(AlertsButton())
    box.add_item(discord.ui.ActionRow(*row))
    view.add_item(box)
    return view


def hub_view(cfg: dict, premium: bool, can_setup: bool) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    ready = bool(cfg.get("enabled") and cfg.get("channel_id"))
    box = discord.ui.Container(accent_colour=discord.Color.green() if ready else discord.Color.dark_grey())
    if ready:
        text = ("## 💬 Confessions\nSend an anonymous confession to this server's confession channel."
                + ("\n🌐 You can also send one to the **confession network**." if cfg.get("network_out") else ""))
    else:
        text = ("## 💬 Confessions\nConfessions aren't turned on in this server yet."
                + ("\nTap **Set up** to get going." if can_setup else " Ask a server admin to set them up."))
    box.add_item(discord.ui.TextDisplay(text))
    row: List[discord.ui.Item] = []
    if ready:
        row.append(SubmitButton())
        if cfg.get("network_out"):
            row.append(NetworkSubmitButton())
    if can_setup:
        row.append(OpenSetupButton())
    if row:
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.ActionRow(*row))
    view.add_item(box)
    return view


def _setup_text(guild: discord.Guild, cfg: dict, premium: bool) -> str:
    ch = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
    mod = guild.get_role(cfg["mod_role_id"]) if cfg.get("mod_role_id") else None
    alert = guild.get_role(cfg["alert_role_id"]) if cfg.get("alert_role_id") else None
    on = bool(cfg.get("enabled") and ch)
    lines = [
        "## 💬 Confession setup",
        "Members confess anonymously in a channel and it posts straight away, no approval needed. "
        "Tap **Create channel** to let me make everything for you.",
        "",
        f"**Status:** {'✅ On' if on else '⏸️ Off (pick or create a channel, then turn on)'}",
        f"**Channel:** {ch.mention if ch else 'not set'}",
        f"**Roles:** {mod.mention if mod else 'no mod role'} · {alert.mention if alert else 'no alerts role'}",
        f"**🌐 Network:** receive {_flag(bool(cfg.get('network_in')))} · send {_flag(bool(cfg.get('network_out')))}"
        f" ({cf.FREE_NETWORK_DAILY} a day per person{', no limit with Premium' if not premium else ', no limit: Premium'})",
        f"**🖼️ Pictures:** {_flag(bool(cfg.get('images_on', True)))} ({ci.image_limit(premium)} per confession"
        f"{'' if premium else ', 5 with Premium'}; not on the network)",
        f"**🎲 Spawns:** {'✅ ' + cf.interval_label(cfg.get('spawn_interval_minutes')) if cfg.get('spawn_on') else 'off'}"
        " (an old confession is re-posted)",
        "",
    ]
    if premium:
        title, _ = _look(cfg, True)
        lines += ["**💎 Premium extras (active)**",
                  f"🎨 Look: “{title}”",
                  f"🧵 Threads: {_flag(bool(cfg.get('threads_on')))}",
                  f"🔔 Role ping: {_flag(bool(cfg.get('ping_on')))}"]
    else:
        lines += ["**💎 Premium extras**", cf.PREMIUM_PERKS + "\nTap a 💎 button to unlock them."]
    return "\n".join(lines)


def setup_view(guild: discord.Guild, cfg: dict, premium: bool, note: Optional[str] = None) -> discord.ui.LayoutView:
    ch = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
    on = bool(cfg.get("enabled") and ch)
    pm = "" if premium else " 💎"
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.green() if on else discord.Color.dark_grey())
    box.add_item(discord.ui.TextDisplay(_setup_text(guild, cfg, premium) + (f"\n-# {note}" if note else "")))
    box.add_item(discord.ui.Separator())
    box.add_item(discord.ui.ActionRow(ChannelSelect()))
    box.add_item(discord.ui.ActionRow(
        ToggleButton(bool(cfg.get("enabled"))), CreateChannelButton(), CreateRolesButton(), PostPanelButton()))
    box.add_item(discord.ui.ActionRow(
        NetInButton(bool(cfg.get("network_in"))),
        NetOutButton(bool(cfg.get("network_out"))), ImagesButton(bool(cfg.get("images_on", True))),
        SpawnButton(bool(cfg.get("spawn_on")))))
    box.add_item(discord.ui.ActionRow(
        LookButton(premium), ThreadsButton(premium), PingButton(premium), ModerateButton()))
    view.add_item(box)
    return view


def moderate_view() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.red())
    box.add_item(discord.ui.TextDisplay(
        "## 🛡️ Confession moderation\nWork by the confession **number** (the #12 on the post). "
        "You never see who wrote it.\n"
        "• **Remove** takes the confession down everywhere it was posted.\n"
        "• **Ban author** stops that person confessing in this server.\n"
        "• **Unban author** lets them confess again."))
    box.add_item(discord.ui.ActionRow(ModRemoveButton(), ModBanButton(), ModUnbanButton()))
    view.add_item(box)
    return view


def spawn_view(cfg: dict, note: Optional[str] = None) -> discord.ui.LayoutView:
    on = bool(cfg.get("spawn_on"))
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.green() if on else discord.Color.dark_grey())
    box.add_item(discord.ui.TextDisplay(
        "## 🎲 Confession spawns\n"
        "Like the anime feed, I re-post an old confession from this server on a timer. I pick the one that has waited "
        "longest, so the whole archive gets its turn before anything repeats. Pictures come along.\n\n"
        f"**Status:** {'✅ on, ' + cf.interval_label(cfg.get('spawn_interval_minutes')) if on else 'off'}"
        + (f"\n-# {note}" if note else "")))
    box.add_item(discord.ui.ActionRow(IntervalSelect(cfg.get("spawn_interval_minutes"))))
    box.add_item(discord.ui.ActionRow(SpawnToggleButton(on), SpawnNowButton()))
    view.add_item(box)
    return view


def nudge_view(bot_name: str, guild_id: int) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.from_rgb(179, 136, 255))
    box.add_item(discord.ui.TextDisplay(
        "## 💬 Anonymous confessions aren't set up yet\n"
        f"{bot_name} can run a confession channel where members post anonymously, with anonymous replies, "
        "pulling random confessions and an optional network that shares confessions between servers.\n"
        "Tap **Set up confessions** and let me create the channel and roles for you in one tap.\n"
        "-# Only people with **Manage Server** can use the button. This reminder is sent once and never again."))
    box.add_item(discord.ui.Separator())
    box.add_item(discord.ui.ActionRow(NudgeButton(guild_id)))
    view.add_item(box)
    return view


async def open_setup(interaction: discord.Interaction, guild: discord.Guild, clone_id) -> None:
    """Sends the setup panel as an ephemeral follow-up. The caller already checked Manage Server and deferred."""
    cfg = await store.get_config(guild.id, clone_id)
    premium = await _is_premium(guild.id, clone_id)
    await interaction.followup.send(view=setup_view(guild, cfg, premium), ephemeral=True)


# ── persistent items ─────────────────────────────────────────────────────

class _WithId:
    """from_custom_id for items whose custom_id ends in a number."""

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match):
        return cls(int(match.group(1)))


async def _redraw(interaction: discord.Interaction, note: Optional[str] = None, **fields) -> None:
    """Saves settings and re-renders the setup panel from the fresh row."""
    guild, clone_id = interaction.guild, _clone(interaction)
    cfg = await store.set_config(guild.id, clone_id, **fields) if fields else await store.get_config(guild.id, clone_id)
    premium = await _is_premium(guild.id, clone_id)
    view = setup_view(guild, cfg, premium, note=note)
    if interaction.response.is_done():
        await interaction.edit_original_response(view=view)
    else:
        await interaction.response.edit_message(view=view)
    if PANEL_FIELDS & set(fields) and cfg.get("enabled") and cfg.get("channel_id"):
        cog = _cog(interaction)
        if cog is not None:
            cog._spawn(cog.refresh_panel(guild, cfg))                  # the posted panel follows the settings


# -- public: confess, network, alerts ---------------------------------------------------------------

class SubmitButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:submit$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Confess", emoji="💬", style=discord.ButtonStyle.primary,
                                           custom_id="conf:submit"))

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await _say(interaction, "Use this inside a server.")
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        limit = 0
        if cfg.get("images_on", True):
            cog = _cog(interaction)
            limit = ci.image_limit(await cog.premium(interaction.guild.id)) if cog else ci.FREE_IMAGES
        await interaction.response.send_modal(ConfessModal(network=False, image_limit=limit))


class NetworkSubmitButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:network$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Send to network", emoji="🌐", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:network"))

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await _say(interaction, "Use this inside a server.")
        await interaction.response.send_modal(ConfessModal(network=True))


class PullButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:pull$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Pull one", emoji="🎲", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:pull"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions aren't available right now.")
        await cog.pull(interaction, "server")


class PullNetworkButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:pullnet$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Pull from network", emoji="🌐", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:pullnet"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions aren't available right now.")
        await cog.pull(interaction, "network")


class AlertsButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:alerts$"):
    """Gives or takes the Confession Alerts role, so people can choose to be pinged."""

    def __init__(self):
        super().__init__(discord.ui.Button(label="Alerts", emoji="🔔", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:alerts"))

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            return await _say(interaction, "Use this inside a server.")
        cfg = await store.get_config(guild.id, _clone(interaction))
        role = guild.get_role(cfg["alert_role_id"]) if cfg.get("alert_role_id") else None
        if role is None:
            return await _say(interaction, "The alerts role isn't set up.")
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="Confession alerts off")
                await _say(interaction, "🔕 You won't be pinged for new confessions.")
            else:
                await interaction.user.add_roles(role, reason="Confession alerts on")
                await _say(interaction, "🔔 You'll be pinged for new confessions.")
        except (discord.Forbidden, discord.HTTPException):
            await _say(interaction, "I couldn't change that role. Ask an admin to move my role above it.")


class OpenSetupButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:opensetup$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Set up", emoji="⚙️", style=discord.ButtonStyle.success,
                                           custom_id="conf:opensetup"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        await open_setup(interaction, interaction.guild, _clone(interaction))


class NudgeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:nudge:(\d+)$"):
    """The button on the one-time reminder in the mod-log channel."""

    def __init__(self, guild_id: int):
        self.guild_id = int(guild_id)
        super().__init__(discord.ui.Button(label="Set up confessions", emoji="💬", style=discord.ButtonStyle.primary,
                                           custom_id=f"conf:nudge:{self.guild_id}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match):
        return cls(int(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or guild.id != self.guild_id:
            return await _say(interaction, "Use this button in the server it was sent to.")
        if not await _admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await open_setup(interaction, guild, _clone(interaction))
        except Exception:
            logger.exception("[confessions] couldn't open the setup from the reminder in guild %s", self.guild_id)
            await interaction.followup.send("😿 Something went wrong. Try `/confess` in a moment.", ephemeral=True)


# -- per confession: reply, report, delete ----------------------------------------------------------

class ReplyButton(_WithId, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:reply:(\d+)$"):
    def __init__(self, conf_id: int):
        self.conf_id = int(conf_id)
        super().__init__(discord.ui.Button(label="Reply", emoji="↩️", style=discord.ButtonStyle.secondary,
                                           custom_id=f"conf:reply:{self.conf_id}"))

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await _say(interaction, "Use this inside a server.")
        await interaction.response.send_modal(ReplyModal(self.conf_id, interaction.message))


class ReportButton(_WithId, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:report:(\d+)$"):
    def __init__(self, conf_id: int):
        self.conf_id = int(conf_id)
        super().__init__(discord.ui.Button(label="Report", emoji="🚩", style=discord.ButtonStyle.secondary,
                                           custom_id=f"conf:report:{self.conf_id}"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.report(interaction, self.conf_id)


class DeleteButton(_WithId, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:del:(\d+)$"):
    def __init__(self, conf_id: int):
        self.conf_id = int(conf_id)
        super().__init__(discord.ui.Button(label="Delete", emoji="🗑️", style=discord.ButtonStyle.secondary,
                                           custom_id=f"conf:del:{self.conf_id}"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.delete(interaction, self.conf_id)


# -- review queue ------------------------------------------------------------------------------------

class ApproveButton(_WithId, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:approve:(\d+)$"):
    def __init__(self, conf_id: int):
        self.conf_id = int(conf_id)
        super().__init__(discord.ui.Button(label="Approve", emoji="✅", style=discord.ButtonStyle.success,
                                           custom_id=f"conf:approve:{self.conf_id}"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.decide(interaction, self.conf_id, approve=True)


class RejectButton(_WithId, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:reject:(\d+)$"):
    def __init__(self, conf_id: int):
        self.conf_id = int(conf_id)
        super().__init__(discord.ui.Button(label="Reject", emoji="❌", style=discord.ButtonStyle.danger,
                                           custom_id=f"conf:reject:{self.conf_id}"))

    async def callback(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.decide(interaction, self.conf_id, approve=False)


# -- setup panel -------------------------------------------------------------------------------------

class ChannelSelect(_Fixed, discord.ui.DynamicItem[discord.ui.ChannelSelect], template=r"^conf:s:channel$"):
    def __init__(self):
        super().__init__(discord.ui.ChannelSelect(custom_id="conf:s:channel", channel_types=[discord.ChannelType.text],
                                                  placeholder="Confession channel"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        channel = interaction.guild.get_channel(self.item.values[0].id)
        problem = _ok_channel(channel, interaction.guild)
        if problem:
            return await _say(interaction, problem)
        await _redraw(interaction, channel_id=channel.id)


class ReviewChannelSelect(_Fixed, discord.ui.DynamicItem[discord.ui.ChannelSelect], template=r"^conf:s:review$"):
    def __init__(self):
        super().__init__(discord.ui.ChannelSelect(custom_id="conf:s:review", channel_types=[discord.ChannelType.text],
                                                  placeholder="Review channel (staff only)"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        channel = interaction.guild.get_channel(self.item.values[0].id)
        problem = _ok_channel(channel, interaction.guild)
        if problem:
            return await _say(interaction, problem)
        await _redraw(interaction, review_channel_id=channel.id)      # old setup panels only: used for report alerts


class ToggleButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:toggle$"):
    def __init__(self, enabled: bool = False):
        super().__init__(discord.ui.Button(
            label="Turn off" if enabled else "Turn on",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success, custom_id="conf:s:toggle"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        turning_on = not cfg.get("enabled")
        if turning_on:
            channel = interaction.guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
            if channel is None:
                return await _say(interaction, "Pick a channel first, or tap **Create channel**.")
            problem = _ok_channel(channel, interaction.guild)
            if problem:
                return await _say(interaction, problem)
        await _redraw(interaction, enabled=turning_on)
        cog = _cog(interaction)
        if turning_on and cog is not None:
            await cog.ensure_panel(interaction.guild, _clone(interaction))


class CreateChannelButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:create$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Create channel", emoji="➕", style=discord.ButtonStyle.primary,
                                           custom_id="conf:s:create"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        guild, clone_id = interaction.guild, _clone(interaction)
        cfg = await store.get_config(guild.id, clone_id)
        fields, notes, err = await create_channels(guild, cfg, interaction.user)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        cfg = await store.set_config(guild.id, clone_id, enabled=True, **fields)
        cog = _cog(interaction)
        if cog is not None:
            await cog.ensure_panel(guild, clone_id)
        premium = await _is_premium(guild.id, clone_id)
        await interaction.followup.send(view=setup_view(guild, cfg, premium, note=" ".join(notes)), ephemeral=True)


class CreateRolesButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:roles$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Create roles", emoji="🎭", style=discord.ButtonStyle.primary,
                                           custom_id="conf:s:roles"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        guild, clone_id = interaction.guild, _clone(interaction)
        cfg = await store.get_config(guild.id, clone_id)
        fields, notes, err = await create_roles(guild, cfg, interaction.user)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        cfg = await store.set_config(guild.id, clone_id, **fields)
        cog = _cog(interaction)
        if cog is not None and cfg.get("enabled"):
            await cog.ensure_panel(guild, clone_id, refresh=True)
        premium = await _is_premium(guild.id, clone_id)
        await interaction.followup.send(view=setup_view(guild, cfg, premium, note=" ".join(notes)), ephemeral=True)


class PostPanelButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:panel$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Repost panel", emoji="📌", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:s:panel"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cog = _cog(interaction)
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        if cog is None or not cfg.get("channel_id"):
            return await _say(interaction, "Pick a confession channel first.")
        await interaction.response.defer(ephemeral=True)
        ok = await cog.ensure_panel(interaction.guild, _clone(interaction), refresh=True)
        await interaction.followup.send("📌 Panel posted." if ok else
                                        "I couldn't post in the confession channel. Check my permissions there.",
                                        ephemeral=True)


class ApprovalButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:approval$"):
    def __init__(self, on: bool = False):
        super().__init__(discord.ui.Button(label="Approval: on" if on else "Approval: off", emoji="📝",
                                           style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary,
                                           custom_id="conf:s:approval"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        await _say(interaction, "Confessions no longer need approval: they post straight away.")


class NetInButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:netin$"):
    def __init__(self, on: bool = False):
        super().__init__(discord.ui.Button(label="Receive: on" if on else "Receive: off", emoji="📥",
                                           style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary,
                                           custom_id="conf:s:netin"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        await _redraw(interaction, note=None if cfg.get("network_in") else
                      "Confessions from other servers will appear in your channel (links and invites removed).",
                      network_in=not cfg.get("network_in"))


class NetOutButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:netout$"):
    def __init__(self, on: bool = False):
        super().__init__(discord.ui.Button(label="Send: on" if on else "Send: off", emoji="📤",
                                           style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary,
                                           custom_id="conf:s:netout"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        turning_on = not cfg.get("network_out")
        await _redraw(interaction, note=f"Members get {cf.FREE_NETWORK_DAILY} network confessions a day each." if turning_on else None,
                      network_out=turning_on)


class ImagesButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:images$"):
    def __init__(self, on: bool = True):
        super().__init__(discord.ui.Button(label="Pictures: on" if on else "Pictures: off", emoji="🖼️",
                                           style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary,
                                           custom_id="conf:s:images"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        turning_on = not cfg.get("images_on", True)
        await _redraw(interaction, note="Members can attach pictures to their confessions." if turning_on else None,
                      images_on=turning_on)


class SpawnButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:spawn$"):
    """Opens the spawn settings (on/off, how often, spawn one now) as their own small panel."""

    def __init__(self, on: bool = False):
        super().__init__(discord.ui.Button(label="Spawns: on" if on else "Spawns: off", emoji="🎲",
                                           style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary,
                                           custom_id="conf:s:spawn"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        await interaction.response.send_message(view=spawn_view(cfg), ephemeral=True)


async def _redraw_spawn(interaction: discord.Interaction, note: Optional[str] = None, **fields) -> None:
    cfg = await store.set_config(interaction.guild.id, _clone(interaction), **fields) if fields \
        else await store.get_config(interaction.guild.id, _clone(interaction))
    await interaction.response.edit_message(view=spawn_view(cfg, note=note))


class IntervalSelect(_Fixed, discord.ui.DynamicItem[discord.ui.Select], template=r"^conf:s:interval$"):
    def __init__(self, current=None):
        cur = cf.clean_interval(current)
        super().__init__(discord.ui.Select(
            custom_id="conf:s:interval", placeholder="How often",
            options=[discord.SelectOption(label=cf.interval_label(m).capitalize(), value=str(m), default=(m == cur))
                     for m in cf.SPAWN_INTERVALS]))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        await _redraw_spawn(interaction, spawn_interval_minutes=cf.clean_interval(self.item.values[0]))


class SpawnToggleButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:spawnon$"):
    def __init__(self, on: bool = False):
        super().__init__(discord.ui.Button(label="Turn off" if on else "Turn on",
                                           style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success,
                                           custom_id="conf:s:spawnon"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        turning_on = not cfg.get("spawn_on")
        if turning_on and not (cfg.get("enabled") and cfg.get("channel_id")):
            return await _say(interaction, "Turn confessions on first (pick or create a channel).")
        # turning on starts the clock: the first spawn comes one interval later, not at once (same as the anime feed)
        await _redraw_spawn(interaction, spawn_on=turning_on,
                            last_spawn_at=datetime.now(timezone.utc) if turning_on else cfg.get("last_spawn_at"))


class SpawnNowButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:spawnnow$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Spawn one now", emoji="✨", style=discord.ButtonStyle.primary,
                                           custom_id="conf:s:spawnnow"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await cog.spawn_now(interaction.guild), ephemeral=True)


class LookButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:look$"):
    def __init__(self, premium: bool = False):
        super().__init__(discord.ui.Button(label="Look" + ("" if premium else " 💎"), emoji="🎨",
                                           style=discord.ButtonStyle.primary, custom_id="conf:s:look"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        if not await _premium_gate(interaction, interaction.guild, _clone(interaction)):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        await interaction.response.send_modal(LookModal(cfg))


class ThreadsButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:threads$"):
    def __init__(self, premium: bool = False):
        super().__init__(discord.ui.Button(label="Threads" + ("" if premium else " 💎"), emoji="🧵",
                                           style=discord.ButtonStyle.primary, custom_id="conf:s:threads"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        if not await _premium_gate(interaction, interaction.guild, _clone(interaction)):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        await _redraw(interaction, threads_on=not cfg.get("threads_on"))


class PingButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:ping$"):
    def __init__(self, premium: bool = False):
        super().__init__(discord.ui.Button(label="Ping" + ("" if premium else " 💎"), emoji="🔔",
                                           style=discord.ButtonStyle.primary, custom_id="conf:s:ping"))

    async def callback(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        if not await _premium_gate(interaction, interaction.guild, _clone(interaction)):
            return
        cfg = await store.get_config(interaction.guild.id, _clone(interaction))
        if not cfg.get("ping_on") and not cfg.get("alert_role_id"):
            return await _say(interaction, "Tap **Create roles** first so there's an alerts role to ping.")
        await _redraw(interaction, ping_on=not cfg.get("ping_on"))


class ModerateButton(_Fixed, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:s:moderate$"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Moderate", emoji="🛡️", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:s:moderate"))

    async def callback(self, interaction: discord.Interaction):
        cfg = await store.get_config(interaction.guild.id, _clone(interaction)) if interaction.guild else {}
        if interaction.guild is None or not _is_staff(interaction.user, cfg):
            return await _say(interaction, "You need **Manage Messages** (or the Confession Mods role) for this.")
        await interaction.response.send_message(view=moderate_view(), ephemeral=True)


class _ModButton(_Fixed):
    action = ""

    async def callback(self, interaction: discord.Interaction):
        cfg = await store.get_config(interaction.guild.id, _clone(interaction)) if interaction.guild else {}
        if interaction.guild is None or not _is_staff(interaction.user, cfg):
            return await _say(interaction, "You need **Manage Messages** (or the Confession Mods role) for this.")
        await interaction.response.send_modal(NumberModal(self.action))


class ModRemoveButton(_ModButton, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:m:remove$"):
    action = "remove"

    def __init__(self):
        super().__init__(discord.ui.Button(label="Remove", emoji="🗑️", style=discord.ButtonStyle.danger,
                                           custom_id="conf:m:remove"))


class ModBanButton(_ModButton, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:m:ban$"):
    action = "ban"

    def __init__(self):
        super().__init__(discord.ui.Button(label="Ban author", emoji="🚫", style=discord.ButtonStyle.danger,
                                           custom_id="conf:m:ban"))


class ModUnbanButton(_ModButton, discord.ui.DynamicItem[discord.ui.Button], template=r"^conf:m:unban$"):
    action = "unban"

    def __init__(self):
        super().__init__(discord.ui.Button(label="Unban author", emoji="♻️", style=discord.ButtonStyle.secondary,
                                           custom_id="conf:m:unban"))


DYNAMIC_ITEMS = (
    SubmitButton, NetworkSubmitButton, PullButton, PullNetworkButton, AlertsButton, OpenSetupButton, NudgeButton, ReplyButton, ReportButton,
    DeleteButton, ApproveButton, RejectButton, ChannelSelect, ReviewChannelSelect, ToggleButton, CreateChannelButton,
    CreateRolesButton, PostPanelButton, ApprovalButton, NetInButton, NetOutButton, LookButton, ThreadsButton,
    PingButton, ModerateButton, ModRemoveButton, ModBanButton, ModUnbanButton, ImagesButton, SpawnButton,
    IntervalSelect, SpawnToggleButton, SpawnNowButton,
)


# ── modals ───────────────────────────────────────────────────────────────

class ConfessModal(discord.ui.Modal):
    """The confession form. With pictures on (and not for the network) it also has an upload box that takes 1 picture,
    or up to 5 on a Premium server."""

    def __init__(self, network: bool, image_limit: int = 0):
        super().__init__(title="🌐 Network confession" if network else "💬 Anonymous confession")
        self.network = network
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, min_length=cf.MIN_LEN,
                                         max_length=cf.MAX_LEN, placeholder="Nobody will know it was you.")
        self.add_item(discord.ui.Label(text="Your confession", component=self.text))
        self.upload = None
        if image_limit > 0 and not network:
            self.upload = discord.ui.FileUpload(required=False, min_values=0, max_values=image_limit)
            self.add_item(discord.ui.Label(
                text="Picture (optional)" if image_limit == 1 else f"Pictures (optional, up to {image_limit})",
                description="PNG, JPG or WEBP. Hidden camera data is removed.", component=self.upload))

    async def on_submit(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        files = list(self.upload.values) if self.upload is not None else []
        await cog.submit(interaction, self.text.value, self.network, files)


class ReplyModal(discord.ui.Modal, title="↩️ Anonymous reply"):
    text = discord.ui.TextInput(label="Your reply", style=discord.TextStyle.paragraph, min_length=cf.MIN_LEN,
                                max_length=cf.REPLY_MAX)

    def __init__(self, conf_id: int, message: Optional[discord.Message]):
        super().__init__()
        self.conf_id = conf_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.reply(interaction, self.conf_id, self.message, self.text.value)


class LookModal(discord.ui.Modal, title="💎 Confession look"):
    title_in = discord.ui.TextInput(label=f"Title (max {cf.TITLE_MAX}, blank = default)", required=False,
                                    max_length=cf.TITLE_MAX, placeholder=cf.DEFAULT_TITLE)
    color_in = discord.ui.TextInput(label="Colour (hex, blank = default)", required=False, max_length=7,
                                    placeholder="#B388FF")

    def __init__(self, cfg: dict):
        super().__init__()
        self.title_in.default = cfg.get("title") or ""
        self.color_in.default = f"#{int(cfg['color']):06X}" if cfg.get("color") is not None else ""

    async def on_submit(self, interaction: discord.Interaction):
        if not await _admin(interaction):
            return
        raw_color = (self.color_in.value or "").strip()
        color = cf.parse_color(raw_color) if raw_color else None
        if raw_color and color is None:
            return await _say(interaction, "Use a hex colour like #B388FF, or leave it blank for the default.")
        title = cf.clean_title(self.title_in.value) or None
        await _redraw(interaction, title=title, color=color)
        cog = _cog(interaction)
        if cog is not None:
            await cog.ensure_panel(interaction.guild, _clone(interaction), refresh=True)


class NumberModal(discord.ui.Modal):
    number = discord.ui.TextInput(label="Confession number", max_length=10, placeholder="12")

    def __init__(self, action: str):
        super().__init__(title={"remove": "🗑️ Remove a confession", "ban": "🚫 Ban the author",
                                "unban": "♻️ Unban the author"}[action])
        self.action = action

    async def on_submit(self, interaction: discord.Interaction):
        cog = _cog(interaction)
        if cog is None:
            return await _say(interaction, "Confessions are unavailable right now.")
        await cog.moderate(interaction, self.action, self.number.value)


# ── channel + role creation ──────────────────────────────────────────────

def _find_channel(guild: discord.Guild, name: str) -> Optional[discord.TextChannel]:
    for ch in guild.text_channels:
        if ch.name.lower().strip("-_ ") == name:
            return ch
    return None


def _find_role(guild: discord.Guild, name: str) -> Optional[discord.Role]:
    for r in guild.roles:
        if r.name.lower() == name.lower() and not r.managed:
            return r
    return None


async def create_roles(guild: discord.Guild, cfg: dict, user):
    """Finds or creates the Confession Mods and Confession Alerts roles. Returns (config fields, notes, error)."""
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        return {}, [], "I need the **Manage Roles** permission to create the roles. Grant it, then tap **Create roles** again."
    fields: Dict = {}
    notes: List[str] = []
    try:
        mod = guild.get_role(cfg["mod_role_id"]) if cfg.get("mod_role_id") else None
        mod = mod or _find_role(guild, MOD_ROLE_NAME)
        if mod is None:
            mod = await guild.create_role(name=MOD_ROLE_NAME, reason=f"Confessions set up by {user}")
            notes.append(f"Created {mod.mention}.")
        fields["mod_role_id"] = mod.id
        alert = guild.get_role(cfg["alert_role_id"]) if cfg.get("alert_role_id") else None
        alert = alert or _find_role(guild, ALERT_ROLE_NAME)
        if alert is None:
            alert = await guild.create_role(name=ALERT_ROLE_NAME, mentionable=True,
                                            reason=f"Confessions set up by {user}")
            notes.append(f"Created {alert.mention}.")
        fields["alert_role_id"] = alert.id
    except discord.Forbidden:
        return {}, [], "Discord wouldn't let me create the roles. Check my **Manage Roles** permission."
    except discord.HTTPException:
        return {}, [], "Discord rejected the role creation. Try again in a moment."
    return fields, notes or ["Roles were already there, now linked."], None


async def create_channels(guild: discord.Guild, cfg: dict, user):
    """Finds or creates #confessions (everyone reads, only I post) and a staff-only #confession-review.
    Returns (config fields, notes, error)."""
    me = guild.me
    if me is None or not me.guild_permissions.manage_channels:
        return {}, [], "I need the **Manage Channels** permission to create the channels. Grant it, then tap **Create channel** again."
    bot_ow = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                         manage_messages=True, create_public_threads=True,
                                         send_messages_in_threads=True, manage_threads=True)
    fields: Dict = {}
    notes: List[str] = []
    try:
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        channel = channel or _find_channel(guild, CHANNEL_NAME)
        if channel is None:
            channel = await guild.create_text_channel(
                CHANNEL_NAME, topic="Anonymous confessions. Use the Confess button, nobody sees who you are.",
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(
                        view_channel=True, read_message_history=True, send_messages=False,
                        send_messages_in_threads=True, create_public_threads=False),
                    me: bot_ow},
                reason=f"Confessions set up by {user}")
            notes.append(f"Created {channel.mention}.")
        fields["channel_id"] = channel.id
        review = guild.get_channel(cfg["review_channel_id"]) if cfg.get("review_channel_id") else None
        review = review or _find_channel(guild, REVIEW_NAME.replace("-", ""))
        if review is None:
            overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), me: bot_ow}
            mod = guild.get_role(cfg["mod_role_id"]) if cfg.get("mod_role_id") else None
            if mod is not None:
                overwrites[mod] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
            review = await guild.create_text_channel(
                REVIEW_NAME, topic="Staff only: alerts when a confession is hidden after reports.", overwrites=overwrites,
                reason=f"Confessions set up by {user}")
            notes.append(f"Created {review.mention} (staff only).")
        fields["review_channel_id"] = review.id
    except discord.Forbidden:
        return {}, [], "Discord wouldn't let me create the channels. Check my **Manage Channels** permission."
    except discord.HTTPException:
        return {}, [], "Discord rejected the channel creation. Try again in a moment."
    return fields, notes or ["Channels were already there, now linked."], None


# ── the cog ──────────────────────────────────────────────────────────────

class ConfessionCog(GuildOnlyCog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last: Dict[tuple, float] = {}                    # (guild, user) -> monotonic time of last submit/reply
        self._premium_until: Dict[int, tuple] = {}
        self._tasks: set = set()
        self._spawn_now_at: Dict[int, float] = {}
        self._pull_at: Dict[tuple, float] = {}                 # (guild, user) / (guild, 0) -> monotonic time of last pull
        self._recent_pulls: Dict[int, list] = {}               # guild -> ids pulled lately

    @property
    def clone_id(self):
        return getattr(self.bot, "clone_id", None)

    async def cog_load(self):
        self.nudge_loop.start()
        self.spawn_loop.start()
        self.panel_loop.start()

    async def cog_unload(self):
        self.nudge_loop.cancel()
        self.spawn_loop.cancel()
        self.panel_loop.cancel()

    # -- the one command

    @app_commands.command(name="confess", description="Confess anonymously, or set up confessions for this server")
    @app_commands.guild_only()
    async def confess_cmd(self, interaction: discord.Interaction):
        cfg = await store.get_config(interaction.guild_id, self.clone_id)
        premium = await self.premium(interaction.guild_id)
        can_setup = bool(getattr(interaction.user, "guild_permissions", None)
                         and interaction.user.guild_permissions.manage_guild)
        await interaction.response.send_message(view=hub_view(cfg, premium, can_setup), ephemeral=True)

    # -- helpers

    async def premium(self, guild_id: int) -> bool:
        hit = self._premium_until.get(guild_id)
        now = time.monotonic()
        if hit and now < hit[0]:
            return hit[1]
        ok = await _is_premium(guild_id, self.clone_id)
        if len(self._premium_until) > 1000:
            self._premium_until.clear()
        self._premium_until[guild_id] = (now + PREMIUM_TTL, ok)
        return ok

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cooldown(self, guild_id: int, user_id: int) -> int:
        return cf.cooldown_left(self._last.get((guild_id, user_id)), time.monotonic())

    def _stamp(self, guild_id: int, user_id: int) -> None:
        if len(self._last) > 5000:
            self._last.clear()
        self._last[(guild_id, user_id)] = time.monotonic()

    async def ensure_panel(self, guild: discord.Guild, clone_id, refresh: bool = False) -> bool:
        """Posts the panel in the confession channel if there isn't one. refresh=True replaces it."""
        cfg = await store.get_config(guild.id, clone_id)
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        if _ok_channel(channel, guild):
            return False
        premium = await self.premium(guild.id)
        old_id = cfg.get("panel_message_id")
        if old_id:
            try:
                old = await channel.fetch_message(int(old_id))
                if not refresh:
                    return True
                await old.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        try:
            msg = await channel.send(view=panel_view(cfg, premium), allowed_mentions=_NONE)
        except (discord.Forbidden, discord.HTTPException):
            return False
        await store.set_config(guild.id, clone_id, panel_message_id=msg.id, panel_ver=cf.PANEL_VERSION)
        return True

    async def refresh_panel(self, guild: discord.Guild, cfg: Optional[dict] = None) -> bool:
        """Edits the posted panel in place so it shows the current buttons (no delete, no repost). If the panel message
        is gone it posts a fresh one. Returns whether the channel now has an up-to-date panel."""
        cfg = cfg or await store.get_config(guild.id, self.clone_id)
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        if not cfg.get("enabled") or channel is None or _ok_channel(channel, guild):
            return False
        premium = await self.premium(guild.id)
        old_id = cfg.get("panel_message_id")
        if old_id:
            try:
                msg = await channel.fetch_message(int(old_id))
                await msg.edit(view=panel_view(cfg, premium), allowed_mentions=_NONE)
                await store.set_config(guild.id, self.clone_id, panel_ver=cf.PANEL_VERSION)
                return True
            except discord.NotFound:
                pass
            except (discord.Forbidden, discord.HTTPException):
                return False
        if await self.ensure_panel(guild, self.clone_id):
            await store.set_config(guild.id, self.clone_id, panel_ver=cf.PANEL_VERSION)
            return True
        return False

    @tasks.loop(minutes=PANEL_PASS_MINUTES)
    async def panel_loop(self):
        try:
            await self.panel_pass()
        except Exception:
            logger.exception("[confessions] panel refresh pass failed")

    @panel_loop.before_loop
    async def _before_panel(self):
        await self.bot.wait_until_ready()

    async def panel_pass(self) -> int:
        """Brings every posted panel up to the current version (new buttons appear on panels that were posted before)."""
        done = 0
        for cfg in _rest.awake("confession_panel", await store.panels_to_refresh(self.clone_id, cf.PANEL_VERSION)):
            guild = self.bot.get_guild(cfg["guild_id"])
            if guild is None:
                continue
            try:
                if await self.refresh_panel(guild, cfg):
                    done += 1
                else:                                   # can't reach it now: stop retrying this version for this server
                    await store.set_config(guild.id, self.clone_id, panel_ver=cf.PANEL_VERSION)
            except Exception:
                logger.exception("[confessions] couldn't refresh the panel in guild %s", guild.id)
            await asyncio.sleep(1)
        return done

    # -- pulling a confession (a member asks for one: from this server's archive or from the network)

    async def pull(self, interaction: discord.Interaction, scope: str) -> None:
        guild, user = interaction.guild, interaction.user
        if guild is None:
            return await _say(interaction, "Use this inside a server.")
        await interaction.response.defer(ephemeral=True)
        cfg = await store.get_config(guild.id, self.clone_id)
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        if not cfg.get("enabled") or channel is None:
            return await interaction.followup.send("Confessions aren't turned on in this server.", ephemeral=True)
        if scope == "network" and not cfg.get("network_in"):
            return await interaction.followup.send(
                "This server doesn't receive confessions from other servers. An admin can turn on **Receive** in the setup.",
                ephemeral=True)
        if _ok_channel(channel, guild):
            return await interaction.followup.send("I can't post in the confession channel right now. Tell the staff.",
                                                   ephemeral=True)
        now = time.monotonic()
        if now - self._pull_at.get((guild.id, 0), -1e9) < cf.PULL_GUILD_COOLDOWN_SECONDS:
            return await interaction.followup.send("⏳ Someone just pulled one. Try again in a few seconds.", ephemeral=True)
        wait = cf.cooldown_left(self._pull_at.get((guild.id, user.id)), now, cf.PULL_COOLDOWN_SECONDS)
        if wait:
            return await interaction.followup.send(f"⏳ Try again in {wait}s.", ephemeral=True)
        recent = self._recent_pulls.setdefault(guild.id, [])
        conf = await store.pick_pull(guild.id, self.clone_id, scope, exclude_ids=recent)
        if conf is None and recent:                      # everything was pulled lately: start over
            recent.clear()
            conf = await store.pick_pull(guild.id, self.clone_id, scope)
        if conf is None:
            return await interaction.followup.send(
                ("No confessions have been sent to the network yet. Only ones sent with **Send to network** count, "
                 "not normal confessions in other servers."
                 + (" Be the first: tap **Send to network**." if cfg.get("network_out")
                    else " An admin can turn on **Send** in the setup so your members can start it.")) if scope == "network" else
                "There are no confessions in this server's archive yet. Be the first!", ephemeral=True)
        premium = await self.premium(guild.id)
        images = [] if scope == "network" else await self.load_images(conf)
        view = post_view(cfg, premium, conf["id"], conf["number"], conf["content"], scope == "network",
                         image_names=[n for n, _ in images], pull=scope)
        try:
            msg = await channel.send(view=view, files=self._discord_files(images), allowed_mentions=_NONE)
        except (discord.Forbidden, discord.HTTPException):
            return await interaction.followup.send("I couldn't post it. Try again later.", ephemeral=True)
        await store.add_post(conf["id"], guild.id, channel.id, msg.id, kind="pull")
        self._pull_at[(guild.id, 0)] = self._pull_at[(guild.id, user.id)] = now
        recent.append(conf["id"])
        del recent[:-cf.PULL_MEMORY]
        if len(self._pull_at) > 5000:
            self._pull_at.clear()
        try:                                             # the pulled confession is the answer: no private note beside it
            await interaction.delete_original_response()
        except (discord.NotFound, discord.HTTPException):
            pass

    # -- submitting

    async def submit(self, interaction: discord.Interaction, raw: str, network: bool, uploads=()) -> None:
        guild, user = interaction.guild, interaction.user
        if guild is None:
            return await _say(interaction, "Use this inside a server.")
        await interaction.response.defer(ephemeral=True)
        cfg = await store.get_config(guild.id, self.clone_id)
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        if not cfg.get("enabled") or channel is None:
            return await interaction.followup.send("Confessions aren't turned on in this server.", ephemeral=True)
        if network and not cfg.get("network_out"):
            return await interaction.followup.send("Network confessions are turned off in this server.", ephemeral=True)
        if await store.is_banned(guild.id, self.clone_id, user.id):
            return await interaction.followup.send("You can't send confessions in this server.", ephemeral=True)
        wait = self._cooldown(guild.id, user.id)
        if wait:
            return await interaction.followup.send(f"⏳ Slow down, try again in {wait}s.", ephemeral=True)
        text, err = cf.validate(raw)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        text = cf.scrub(text, network)
        premium = await self.premium(guild.id)

        if _ok_channel(channel, guild):
            return await interaction.followup.send(
                "I can't post in the confession channel right now. Tell the staff.", ephemeral=True)

        pictures: List[tuple] = []                  # (extension, cleaned bytes)
        if uploads and not network:
            allowed = ci.image_limit(premium) if cfg.get("images_on", True) else 0
            if allowed == 0:
                return await interaction.followup.send("Pictures are turned off in this server.", ephemeral=True)
            if len(uploads) > allowed:
                return await interaction.followup.send(
                    f"This server allows {allowed} picture{'s' if allowed != 1 else ''} per confession"
                    + ("" if premium else " (💎 Premium servers allow 5)") + ".", ephemeral=True)
            for att in uploads:
                problem = ci.check_upload(att.filename, att.content_type, att.size)
                if problem:
                    return await interaction.followup.send(problem, ephemeral=True)
            if await self._storage() is None:
                return await interaction.followup.send(
                    "I can't keep pictures right now (no storage channel). Send it without a picture, or try later.",
                    ephemeral=True)
            try:
                for att in uploads:
                    pictures.append(await asyncio.to_thread(ci.clean_image, await att.read()))
            except (ValueError, discord.HTTPException):
                return await interaction.followup.send("I couldn't read one of those pictures. Try another.", ephemeral=True)

        day = cf.utc_day()
        if network:
            limit = None if premium else cf.FREE_NETWORK_DAILY
            if not await store.claim_network_slot(user.id, day, limit):
                return await interaction.followup.send(
                    f"🌐 You've used your {cf.FREE_NETWORK_DAILY} network confessions for today (resets at midnight UTC). "
                    "Servers with 💎 Premium have no limit.", ephemeral=True)

        number = await store.next_number(guild.id, self.clone_id)
        conf_id = await store.add_confession(guild.id, self.clone_id, number, user.id, text, network,
                                             "posted")
        conf = await store.get_confession(conf_id)
        files: List[tuple] = []                     # (file name, bytes) of this confession's pictures
        if pictures:
            try:
                files = await self._store_images(conf, guild, pictures)
            except Exception:
                logger.exception("[confessions] couldn't store the pictures of confession %s", conf_id)
                await self.purge_images(conf_id)
                await store.set_status(conf_id, "failed")
                return await interaction.followup.send(
                    "I couldn't save your picture. Try again later, or send it without one.", ephemeral=True)
        posted = await self.publish(conf, cfg, premium, images=files)
        if not posted:
            await store.set_status(conf_id, "failed")
            await self.purge_images(conf_id)
            if network:
                await store.release_network_slot(user.id, day)
            return await interaction.followup.send("I couldn't post that. Try again later.", ephemeral=True)
        self._stamp(guild.id, user.id)
        await interaction.followup.send(
            f"✅ Posted anonymously as **#{number}** in {channel.mention}." + (
                "\n🌐 It's also going out to the confession network." if network else ""), ephemeral=True)

    # -- pictures: kept in the storage channel, fetched back when a confession needs them

    async def _storage(self):
        from discord_bot.cogs._views_bot_profile import _storage_channel
        return await _storage_channel(self.bot)

    @staticmethod
    def _discord_files(files) -> List[discord.File]:
        """Fresh File objects every time (a File can only be sent once)."""
        return [discord.File(io.BytesIO(data), filename=name) for name, data in files]

    async def _store_images(self, conf: dict, guild: discord.Guild, pictures: List[tuple]) -> List[tuple]:
        """Saves cleaned pictures to the storage channel and remembers where. The caption names the server and the
        confession number, never the writer. Returns [(file name, bytes)]."""
        channel = await self._storage()
        if channel is None:
            raise RuntimeError("no storage channel")
        out: List[tuple] = []
        for i, (data, ext) in enumerate(pictures):
            name = ci.file_name(conf["id"], i, ext)
            msg = await channel.send(
                content=f"💬 Confession picture · {guild.name} (`{guild.id}`) · confession #{conf['number']} · "
                        f"{i + 1}/{len(pictures)}"[:1900],
                file=discord.File(io.BytesIO(data), filename=name), allowed_mentions=_NONE)
            await store.add_image(conf["id"], guild.id, self.clone_id, i, ext, channel.id, msg.id)
            out.append((name, data))
        return out

    async def load_images(self, conf: dict) -> List[tuple]:
        """Fetches a confession's pictures back from the storage channel. A picture that can't be read is skipped (the
        confession still posts), so a deleted storage message never blocks a spawn or an approval."""
        from modules import image_host
        out: List[tuple] = []
        for row in await store.images_of(conf["id"]):
            try:
                channel, _why = await image_host.open_channel(self.bot, int(row["channel_id"]))
                if channel is None:
                    continue
                msg = await channel.fetch_message(int(row["message_id"]))
                if not msg.attachments:
                    continue
                out.append((ci.file_name(conf["id"], int(row["idx"]), row["ext"]), await msg.attachments[0].read()))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logger.info("[confessions] a stored picture of confession %s couldn't be read", conf["id"])
        return out

    async def purge_images(self, confession_id: int) -> None:
        """Forgets a confession's pictures and deletes the stored copies (removed, rejected or failed confessions)."""
        from modules import image_host
        for row in await store.forget_images(confession_id):
            try:
                channel, _why = await image_host.open_channel(self.bot, int(row["channel_id"]))
                if channel is not None:
                    await channel.get_partial_message(int(row["message_id"])).delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

    async def publish(self, conf: dict, cfg: dict, premium: bool, images=None) -> bool:
        """Posts to the origin server (returns whether that worked) and, for a network confession, fans out to the
        other servers in the background. `images` are the pictures when the caller already has them; otherwise they are
        fetched from the storage channel (the approval path)."""
        guild = self.bot.get_guild(conf["guild_id"])
        channel = guild.get_channel(cfg["channel_id"]) if guild and cfg.get("channel_id") else None
        if images is None:
            images = await self.load_images(conf)
        if channel is None or not await self._post_to(channel, cfg, premium, conf, network_label=False, images=images):
            return False
        if conf.get("network"):
            self._spawn(self._fan_out(conf))
        return True

    async def _post_to(self, channel, cfg: dict, premium: bool, conf: dict, network_label: bool, images=()) -> bool:
        guild = channel.guild
        view = post_view(cfg, premium, conf["id"], conf["number"], conf["content"], network_label,
                         image_names=[n for n, _ in images])
        ping = bool(premium and cfg.get("ping_on") and cfg.get("alert_role_id"))
        mentions = _NONE
        if ping:
            role = guild.get_role(cfg["alert_role_id"])
            if role is not None:
                view.add_item(discord.ui.TextDisplay(role.mention))
                mentions = discord.AllowedMentions(roles=[role])
        try:
            msg = await channel.send(view=view, files=self._discord_files(images), allowed_mentions=mentions)
        except (discord.Forbidden, discord.HTTPException):
            logger.info("[confessions] couldn't post in guild %s", guild.id)
            return False
        await store.add_post(conf["id"], guild.id, channel.id, msg.id)
        if premium and cfg.get("threads_on"):
            try:
                await msg.create_thread(name=f"Confession #{conf['number']}", auto_archive_duration=1440)
            except (discord.Forbidden, discord.HTTPException):
                pass
        return True

    async def _fan_out(self, conf: dict) -> None:
        try:
            targets = await store.network_targets(self.clone_id)
            sem = asyncio.Semaphore(4)

            async def one(tcfg: dict):
                if tcfg["guild_id"] == conf["guild_id"]:
                    return
                guild = self.bot.get_guild(tcfg["guild_id"])
                channel = guild.get_channel(tcfg["channel_id"]) if guild else None
                if channel is None or _ok_channel(channel, guild):
                    return
                async with sem:
                    await self._post_to(channel, tcfg, await self.premium(guild.id), conf, network_label=True)
                    await asyncio.sleep(0.5)

            await asyncio.gather(*(one(t) for t in targets), return_exceptions=True)
        except Exception:
            logger.exception("[confessions] network fan-out failed for confession %s", conf.get("id"))

    # -- review

    async def decide(self, interaction: discord.Interaction, conf_id: int, approve: bool) -> None:
        guild = interaction.guild
        conf = await store.get_confession(conf_id)
        if guild is None or conf is None or conf["guild_id"] != guild.id:
            return await _say(interaction, "That confession isn't from this server.")
        cfg = await store.get_config(guild.id, self.clone_id)
        if not _is_staff(interaction.user, cfg):
            return await _say(interaction, "You need **Manage Messages** (or the Confession Mods role) to review.")
        if not await store.claim_pending(conf_id, "posted" if approve else "rejected"):
            return await _say(interaction, "Someone already decided this one.")
        await interaction.response.edit_message(
            view=review_view(conf, note=f"was {'approved ✅' if approve else 'rejected ❌'}"), attachments=[])
        if not approve:
            await self.purge_images(conf_id)
        if approve:
            posted = await self.publish(conf, cfg, await self.premium(guild.id))
            if not posted:
                await store.set_status(conf_id, "failed")
                await interaction.followup.send("I approved it but couldn't post it. Check my permissions in the "
                                                "confession channel.", ephemeral=True)

    # -- reply / report / delete

    async def reply(self, interaction: discord.Interaction, conf_id: int, message: Optional[discord.Message],
                    raw: str) -> None:
        guild, user = interaction.guild, interaction.user
        if guild is None or message is None:
            return await _say(interaction, "I couldn't find that confession.")
        await interaction.response.defer(ephemeral=True)
        if await store.is_banned(guild.id, self.clone_id, user.id):
            return await interaction.followup.send("You can't send confessions in this server.", ephemeral=True)
        wait = self._cooldown(guild.id, user.id)
        if wait:
            return await interaction.followup.send(f"⏳ Slow down, try again in {wait}s.", ephemeral=True)
        conf = await store.get_confession(conf_id)
        if conf is None or conf["status"] != "posted":
            return await interaction.followup.send("That confession is gone.", ephemeral=True)
        text, err = cf.validate(raw, cf.REPLY_MAX)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        text = cf.scrub(text, bool(conf.get("network")))
        thread = guild.get_thread(message.id) or message.thread
        try:
            if thread is None:
                thread = await message.create_thread(name=f"Confession #{conf['number']}", auto_archive_duration=1440)
            await thread.send(cf.reply_text(text), allowed_mentions=_NONE)
        except (discord.Forbidden, discord.HTTPException):
            return await interaction.followup.send(
                "I couldn't post the reply. I need **Create Public Threads** and **Send Messages in Threads** here.",
                ephemeral=True)
        self._stamp(guild.id, user.id)
        await interaction.followup.send(f"✅ Replied anonymously in {thread.mention}.", ephemeral=True)

    async def report(self, interaction: discord.Interaction, conf_id: int) -> None:
        conf = await store.get_confession(conf_id)
        if conf is None or conf["status"] != "posted":
            return await _say(interaction, "That confession is already gone.")
        count = await store.add_report(conf_id, interaction.user.id)
        if count is None:
            return await _say(interaction, "You already reported this one.")
        await _say(interaction, "🚩 Thanks, reported.")
        if count >= cf.REPORTS_TO_HIDE and await self._claim_hide(conf_id):
            await self.take_down(conf, "Hidden after several reports. Staff will review it.")
            cfg = await store.get_config(conf["guild_id"], self.clone_id)
            guild = self.bot.get_guild(conf["guild_id"])
            rv = guild.get_channel(cfg["review_channel_id"]) if guild and cfg.get("review_channel_id") else None
            if rv is not None and not _ok_channel(rv, guild):
                try:
                    await rv.send(f"🚩 Confession **#{conf['number']}** was hidden after {count} reports. "
                                  "Use **Moderate → Ban author** if it was abuse.", allowed_mentions=_NONE)
                except (discord.Forbidden, discord.HTTPException):
                    pass

    async def _claim_hide(self, conf_id: int) -> bool:
        """Posted -> hidden, for exactly one caller."""
        conf = await store.get_confession(conf_id)
        if conf is None or conf["status"] != "posted":
            return False
        await store.set_status(conf_id, "hidden")
        return True

    async def delete(self, interaction: discord.Interaction, conf_id: int) -> None:
        guild = interaction.guild
        conf = await store.get_confession(conf_id)
        if guild is None or conf is None:
            return await _say(interaction, "That confession is already gone.")
        cfg = await store.get_config(guild.id, self.clone_id)
        staff = _is_staff(interaction.user, cfg)
        if interaction.user.id == conf["author_id"] or (staff and guild.id == conf["guild_id"]):
            await interaction.response.defer(ephemeral=True)
            await self.take_down(conf, "Removed by its author." if interaction.user.id == conf["author_id"]
                                 else "Removed by the server staff.")
            await store.set_status(conf_id, "removed")
            return await interaction.followup.send("🗑️ Removed.", ephemeral=True)
        if staff and interaction.message is not None:
            try:
                await interaction.response.edit_message(view=removed_view(conf["number"], "Removed by this server's staff."),
                                                        attachments=[])
            except (discord.Forbidden, discord.HTTPException):
                await _say(interaction, "I couldn't edit that message.")
            return
        await _say(interaction, "Only the person who wrote it, or the staff, can delete this.")

    async def take_down(self, conf: dict, why: str) -> None:
        """Replaces every posted copy of a confession with a short 'removed' note."""
        for post in await store.posts_of(conf["id"]):
            channel = self.bot.get_channel(post["channel_id"])
            if channel is None:
                continue
            try:
                msg = await channel.fetch_message(post["message_id"])
                await msg.edit(view=removed_view(conf["number"], why), attachments=[])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue
        await self.purge_images(conf["id"])

    # -- staff moderation by number

    async def moderate(self, interaction: discord.Interaction, action: str, raw: str) -> None:
        guild = interaction.guild
        cfg = await store.get_config(guild.id, self.clone_id) if guild else {}
        if guild is None or not _is_staff(interaction.user, cfg):
            return await _say(interaction, "You need **Manage Messages** (or the Confession Mods role) for this.")
        number = cf.parse_number(raw)
        conf = await store.find_by_number(guild.id, self.clone_id, number) if number else None
        if conf is None:
            return await _say(interaction, "I can't find a confession with that number in this server.")
        await interaction.response.defer(ephemeral=True)
        if action == "remove":
            await self.take_down(conf, "Removed by the server staff.")
            await store.set_status(conf["id"], "removed")
            return await interaction.followup.send(f"🗑️ Confession #{conf['number']} was removed everywhere.", ephemeral=True)
        if action == "ban":
            await store.ban(guild.id, self.clone_id, conf["author_id"])
            return await interaction.followup.send(
                f"🚫 The author of #{conf['number']} can't confess here any more. You can't see who it was, and nobody can.",
                ephemeral=True)
        await store.unban(guild.id, self.clone_id, conf["author_id"])
        await interaction.followup.send(f"♻️ The author of #{conf['number']} can confess here again.", ephemeral=True)

    # -- throwback spawns (like the anime feed: an admin picks the interval, the bot re-posts an old confession)

    async def _spawn_one(self, guild: discord.Guild, cfg: dict) -> Optional[int]:
        """Re-posts the confession that has waited longest. Returns its number, or None when there is nothing to post."""
        channel = guild.get_channel(cfg["channel_id"]) if cfg.get("channel_id") else None
        if channel is None or _ok_channel(channel, guild):
            return None
        conf = await store.pick_spawn(guild.id, self.clone_id)
        if conf is None:
            return None
        try:
            premium = await self.premium(guild.id)
            images = await self.load_images(conf)
            view = post_view(cfg, premium, conf["id"], conf["number"], conf["content"], False,
                             image_names=[n for n, _ in images], spawn=True)
            msg = await channel.send(view=view, files=self._discord_files(images), allowed_mentions=_NONE)
        except Exception as e:
            # pick_spawn already claimed it (stamped spawned_at); give it back so it isn't skipped for a whole cycle
            await store.release_spawn(conf["id"], conf.get("prev_spawned_at"))
            if not isinstance(e, (discord.Forbidden, discord.HTTPException)):
                raise
            logger.info("[confessions] couldn't spawn in guild %s", guild.id)
            return None
        await store.add_post(conf["id"], guild.id, channel.id, msg.id, kind="spawn")
        return int(conf["number"])

    async def spawn_now(self, guild: discord.Guild) -> str:
        """The 'Spawn one now' button. Returns the sentence to show the admin."""
        now = time.monotonic()
        if now - self._spawn_now_at.get(guild.id, -1e9) < SPAWN_NOW_COOLDOWN:
            return "⏳ Give it a minute between manual spawns."
        cfg = await store.get_config(guild.id, self.clone_id)
        if not (cfg.get("enabled") and cfg.get("channel_id")):
            return "Turn confessions on first."
        self._spawn_now_at[guild.id] = now
        number = await self._spawn_one(guild, cfg)
        if number is None:
            return ("There's nothing to spawn yet. Spawns re-post confessions that are at least an hour old, "
                    "and I need to be able to post in the confession channel.")
        await store.set_config(guild.id, self.clone_id, last_spawn_at=datetime.now(timezone.utc))
        return f"✨ Spawned confession **#{number}**."

    @tasks.loop(minutes=SPAWN_PASS_MINUTES)
    async def spawn_loop(self):
        try:
            await self.spawn_pass()
        except Exception:
            logger.exception("[confessions] spawn pass failed")

    @spawn_loop.before_loop
    async def _before_spawn(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(300)

    async def spawn_pass(self) -> int:
        from modules import guild_activity
        spawned = 0
        for cfg in _rest.awake("confession_spawn", await store.due_spawns(self.clone_id)):
            if spawned >= SPAWN_PER_PASS:
                break
            guild = self.bot.get_guild(cfg["guild_id"])
            if guild is None or guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue
            try:
                number = await self._spawn_one(guild, cfg)
            except Exception:
                logger.exception("[confessions] spawn failed in guild %s", guild.id)
                number = None
            # the clock restarts either way, so an empty archive or a broken channel is retried one interval later
            await store.set_config(guild.id, self.clone_id, last_spawn_at=datetime.now(timezone.utc))
            if number is not None:
                spawned += 1
            await asyncio.sleep(1)
        return spawned

    # -- the one-time setup reminder

    @tasks.loop(hours=NUDGE_PASS_HOURS)
    async def nudge_loop(self):
        try:
            await self.nudge_pass()
        except Exception:
            logger.exception("[confessions] reminder pass failed")

    @nudge_loop.before_loop
    async def _before_nudge(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(900)          # after the anime reminders had their turn, never both at once

    async def nudge_pass(self) -> int:
        from database import db
        from modules import guild_activity
        clone_id = self.clone_id
        done = await store.nudged_guild_ids(clone_id)
        sent = 0
        for guild in _rest.awake("confession_nudge", quiet_rebuild.fresh(self.bot.guilds)):
            if sent >= NUDGE_PER_PASS:
                break
            joined = getattr(guild.me, "joined_at", None)
            if guild.id in done or (joined and datetime.now(timezone.utc) - joined < NUDGE_MIN_AGE):
                continue
            if guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue
            try:
                am = await db.get_automod_config(guild.id, clone_id)
            except Exception:
                continue
            cid = (am or {}).get("log_channel_id")
            channel = guild.get_channel(int(cid)) if cid else None
            if not isinstance(channel, discord.TextChannel):
                continue
            p = channel.permissions_for(guild.me)
            if not (p.view_channel and p.send_messages):
                continue
            cfg = await store.get_config(guild.id, clone_id)
            if cfg.get("enabled") or cfg.get("channel_id"):
                continue
            if not await store.claim_nudge(guild.id, clone_id):
                continue
            try:
                name = self.bot.user.display_name if self.bot.user else "I"
                await channel.send(view=nudge_view(name, guild.id), allowed_mentions=_NONE)
                sent += 1
            except (discord.Forbidden, discord.HTTPException):
                await store.release_nudge(guild.id, clone_id)
            await asyncio.sleep(2)
        try:
            await store.prune_usage(cf.utc_day(datetime.now(timezone.utc) - timedelta(days=7)))
        except Exception:
            logger.debug("[confessions] usage prune failed", exc_info=True)
        if sent:
            logger.info("[confessions] sent %s setup reminder(s)", sent)
        return sent


async def setup(bot: commands.Bot):
    await bot.add_cog(ConfessionCog(bot))

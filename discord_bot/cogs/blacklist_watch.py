# path: discord_bot/cogs/blacklist_watch.py

"""
A blacklisted account (the owner's global blacklist, modules/admin_controls.py) that chats in a server:

  * the server's MOD-LOG channel gets ONE flag per account per day (per server) asking the admins to reconsider whether the
    account should stay. The flag carries a "Quarantine member" button (only when the server has a quarantine role set, and only
    for people who can manage roles) and a link to the support server. Nothing is done to the member automatically.
  * the blacklisted person gets ONE DM per day that says they are blocked and points to the support server to ask for help.

The bot itself already ignores them (slash commands are refused, AI chat stays silent). Nobody is pinged. When the owner typed a
reason for the blacklist entry, the mod-log flag shows it so the admins know why (blank and canned reasons are left out). The DM to
the blacklisted person never includes it.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Optional

import discord
from discord.ext import commands

from database import db

logger = logging.getLogger(__name__)

COOLDOWN_SECONDS = 24 * 3600
MAX_TRACKED = 5000
NO_PINGS = discord.AllowedMentions.none()


def support_url() -> str:
    try:
        import config
        return str(getattr(config, "DISCORD_SUPPORT_SERVER_INVITE", "") or "")
    except Exception:
        return ""


def _clone_part(clone_id) -> str:
    return "-" if clone_id is None else str(clone_id)


def _clone_from(part: str):
    return None if part == "-" else int(part)


def dm_text() -> str:
    link = support_url()
    return ("\N{NO ENTRY SIGN} Your account is blocked from using PRIME BOT, so it won't respond to you.\n"
            "If you think this is a mistake, or you'd like help, ask in our support server"
            + (f": {link}" if link else ".") + "\nPlease be polite there; the team will read your message.")


def reason_line(reason) -> str:
    """One safe line for the flag: the owner's typed reason on a single line, markdown and mentions neutralised. \"\" when none."""
    text = " ".join(str(reason or "").split())[:300]
    if not text:
        return ""
    return "**Reason:** " + discord.utils.escape_markdown(discord.utils.escape_mentions(text)) + "\n\n"


def flag_view(user, channel, guild_id: int, clone_id, can_quarantine: bool, reason: str = "", action_note: str = "") -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.red())
    where = f" in {channel.mention}" if channel is not None else ""
    box.add_item(discord.ui.TextDisplay(
        "## \N{NO ENTRY SIGN} Blacklisted account is chatting here\n"
        f"{user.mention} (`{user.id}`) just posted{where}. This account is on PRIME BOT's **global blacklist**, so the bot ignores them "
        "and refuses their commands.\n\n"
        + reason_line(reason) +
        "**Admins, please reconsider whether this account should stay in your server.** Look at what they posted, and decide "
        "whether to keep, quarantine, mute or remove them.\n\n"
        + (action_note + "\n" if action_note else "")
        + "-# Their messages are deleted automatically. This flag appears at most once a day per account."))
    row = discord.ui.ActionRow()
    if can_quarantine:
        row.add_item(BlacklistQuarantineButton(guild_id, clone_id, user.id))
    link = support_url()
    if link:
        row.add_item(discord.ui.Button(label="Support server", emoji="\N{SPEECH BALLOON}", style=discord.ButtonStyle.link, url=link))
    if row.children:
        box.add_item(discord.ui.Separator())
        box.add_item(row)
    view.add_item(box)
    return view


class BlacklistQuarantineButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^bw:q:(\d+):(-|\d+):(\d+)$"):
    """Admin-only, one tap: quarantines the flagged member with the server's own quarantine role (roles are saved and can be released)."""

    def __init__(self, guild_id: int, clone_id, user_id: int):
        self.guild_id, self.clone_id, self.user_id = int(guild_id), clone_id, int(user_id)
        super().__init__(discord.ui.Button(
            label="Quarantine member", emoji="\N{LOCK}", style=discord.ButtonStyle.danger,
            custom_id=f"bw:q:{self.guild_id}:{_clone_part(clone_id)}:{self.user_id}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)), int(match.group(3)))

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or guild.id != self.guild_id:
            return await interaction.response.send_message("Use this button in the server it came from.", ephemeral=True)
        perms = getattr(interaction.user, "guild_permissions", None)
        if not perms or not (perms.manage_roles or perms.manage_guild or perms.administrator):
            return await interaction.response.send_message("Only people who can manage roles can quarantine members.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        member = guild.get_member(self.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(self.user_id)
            except (discord.NotFound, discord.HTTPException):
                member = None
        from modules import server_panel_quarantine as q
        ok, message = await q.quarantine_member(guild, self.clone_id, interaction.user, member,
                                                "On the bot's global blacklist (flagged in the mod-log)")
        await interaction.followup.send(message, ephemeral=True, allowed_mentions=NO_PINGS)


DYNAMIC_ITEMS = (BlacklistQuarantineButton,)


class BlacklistWatchCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._flagged: dict = {}      # (guild_id, user_id) -> monotonic time of the last flag
        self._dmed: dict = {}         # user_id -> monotonic time of the last DM
        self._actioned: dict = {}     # (guild_id, user_id) -> monotonic time of the last quarantine/kick attempt

    @staticmethod
    def _due(book: dict, key, now: float) -> bool:
        """True (and remembered) when this key hasn't been handled in the last day. Bounded so it can't grow forever."""
        last = book.get(key)
        if last is not None and now - last < COOLDOWN_SECONDS:
            return False
        if len(book) >= MAX_TRACKED:
            for k in [k for k, t in book.items() if now - t >= COOLDOWN_SECONDS] or list(book)[: MAX_TRACKED // 10]:
                book.pop(k, None)
        book[key] = now
        return True

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot or message.webhook_id is not None:
            return
        try:
            import config
            from modules import admin_controls
            if admin_controls.is_support_server(message.guild.id):
                return          # the support server is where they are told to go to appeal: never flag or DM them there
            if message.author.id in config.DISCORD_CLONE_ADMIN_IDS or not await admin_controls.user_blocked(message.author.id):
                return
            now = time.monotonic()
            clone_id = getattr(self.bot, "clone_id", None)
            await self._delete(message)
            action_note = ""
            if self._due(self._actioned, (message.guild.id, message.author.id), now):
                action_note = await self._act(message, clone_id)
            if self._due(self._flagged, (message.guild.id, message.author.id), now):
                await self._flag(message, clone_id, action_note)
            if self._due(self._dmed, message.author.id, now):
                await self._dm(message.author)
        except Exception:
            logger.exception("[blacklist-watch] failed for user %s in guild %s", message.author.id, message.guild.id)

    async def _modlog_channel(self, guild: discord.Guild, clone_id) -> Optional[discord.TextChannel]:
        try:
            cfg = await db.get_automod_config(guild.id, clone_id)
        except Exception:
            return None
        cid = (cfg or {}).get("log_channel_id")
        channel = guild.get_channel(int(cid)) if cid else None
        if not isinstance(channel, discord.TextChannel):
            return None
        p = channel.permissions_for(guild.me)
        return channel if (p.view_channel and p.send_messages) else None

    async def _can_quarantine(self, guild: discord.Guild, clone_id) -> bool:
        try:
            from modules import server_panel_quarantine as q
            state = await q.quarantine_state(guild, clone_id)
            return state.get("role") is not None and not state.get("problem")
        except Exception:
            return False

    async def _delete(self, message: discord.Message) -> bool:
        try:
            await message.delete()
            return True
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return False

    async def _act(self, message: discord.Message, clone_id) -> str:
        """Quarantine the blacklisted member (kick when the server has no working quarantine role). Returns a one-line note for the flag."""
        guild = message.guild
        member = message.author if isinstance(message.author, discord.Member) else None
        if member is None:
            try:
                member = await guild.fetch_member(message.author.id)
            except (discord.NotFound, discord.HTTPException):
                return ""
        reason = "On the bot's global blacklist (auto-action)"
        if await self._can_quarantine(guild, clone_id):
            from modules import server_panel_quarantine as q
            ok, note = await q.quarantine_member(guild, clone_id, None, member, reason)
            if ok:
                return "\N{LOCK} **Quarantined automatically.** Release them from the quarantine panel if this was a mistake."
            if "already quarantined" in note:
                return ""
        me = getattr(guild, "me", None)
        can_kick = (me is not None and me.guild_permissions.kick_members and member.id != guild.owner_id
                    and not member.bot and member.top_role < me.top_role)
        if can_kick:
            try:
                await guild.kick(member, reason=reason)
                return "\N{WOMANS BOOTS} **Kicked automatically** (this server has no working quarantine role)."
            except (discord.Forbidden, discord.HTTPException):
                logger.info("[blacklist-watch] couldn't kick %s in guild %s", member.id, guild.id)
        return "\N{WARNING SIGN} I couldn't quarantine or kick them automatically (missing permissions or they outrank me)."

    async def _flag(self, message: discord.Message, clone_id, action_note: str = "") -> bool:
        channel = await self._modlog_channel(message.guild, clone_id)
        if channel is None:
            return False
        from modules import admin_controls
        reason = await admin_controls.user_blacklist_reason(message.author.id)
        view = flag_view(message.author, message.channel, message.guild.id, clone_id,
                         await self._can_quarantine(message.guild, clone_id), reason, action_note)
        try:
            await channel.send(view=view, allowed_mentions=NO_PINGS)
            return True
        except (discord.Forbidden, discord.HTTPException):
            logger.info("[blacklist-watch] couldn't post in the mod-log channel of guild %s", message.guild.id)
            return False

    async def _dm(self, user) -> bool:
        try:
            await user.send(dm_text())
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False


async def setup(bot):
    await bot.add_cog(BlacklistWatchCog(bot))

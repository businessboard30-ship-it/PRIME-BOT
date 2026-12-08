"""
Discord equivalent of the ban/kick/mute/warn subset of handlers/moderation.py.
Per the port spec: reuse the storage layer as-is, but use discord.py's native
Member.kick()/ban()/timeout() instead of trying to map Telegram-specific
concepts (restrict_chat_member permissions objects, ban+unban-as-kick) onto
Discord, which has real kick/timeout primitives Telegram doesn't.

modules/moderation_adapter.py (warns) and modules/moderation_extra.py
(action log) are already keyed by a generic chat_id — guild.id slots in
directly with zero changes needed there.
"""

import asyncio
import io
import logging
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands
from discord_bot.cogs._dm_support import GuildOnlyCog
from discord_bot import perm_check

from database import db
from modules import moderation_adapter as mod
from modules import moderation_extra as modx
from modules import ai_bulk as _ai_bulk
from modules import message_scan as _mscan
from discord_bot.cogs._views_scan import ScanActionView
from discord_bot.cogs._views_moderation import ModActionView, WarnActionView, ModLogsView, ConfirmActionView

logger = logging.getLogger(__name__)

WARN_LIMIT_BEFORE_TIMEOUT = 3
DEFAULT_TIMEOUT_MINUTES = 60  # used for auto-timeout on hitting the warn limit

# Keep each deleted-message transcript line well under Discord's 4096-char
# embed description limit even at 100 lines; anything longer than this per
# message gets truncated so one giant paste can't blow the whole embed.
CLEAR_LOG_CONTENT_TRUNCATE = 200


def _clone_id_of(interaction: discord.Interaction):
    return getattr(interaction.client, "clone_id", None)


async def _post_clear_log(interaction: discord.Interaction, channel: discord.abc.GuildChannel, deleted: list) -> None:
    """Posts a transcript of what /messages purge (or ai_purge) just deleted
    to the guild's configured mod-log channel, if one is set up and the
    "moderation" log category is enabled (discord_automod_config —
    shared with server_logs.py's ServerLogsCog, see that module's
    docstring). Best-effort only: never raises, since a logging failure
    shouldn't surface as if the purge itself failed.
    """
    try:
        config = await db.get_automod_config(interaction.guild_id, clone_id=_clone_id_of(interaction))
        if not config.get("log_channel_id") or not config.get("log_moderation_enabled"):
            return
        log_channel = interaction.guild.get_channel(int(config["log_channel_id"]))
        if log_channel is None or not deleted:
            return

        # Oldest first reads like a normal chat transcript.
        ordered = sorted(deleted, key=lambda m: m.created_at)
        lines = []
        for m in ordered:
            author = f"{m.author} ({m.author.id})" if m.author else "Unknown author"
            content = m.content.replace("\n", " ").strip() if m.content else ""
            if not content:
                if m.attachments:
                    content = f"[{len(m.attachments)} attachment(s)]"
                elif m.embeds:
                    content = "[embed]"
                else:
                    content = "[no text content]"
            elif len(content) > CLEAR_LOG_CONTENT_TRUNCATE:
                content = content[:CLEAR_LOG_CONTENT_TRUNCATE] + "…"
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M:%S}] {author}: {content}")

        transcript = "\n".join(lines)
        embed = discord.Embed(
            title="🧹 Messages purged",
            description=(
                f"**{len(deleted)}** message(s) deleted in {channel.mention} "
                f"by {interaction.user.mention}."
            ),
            color=discord.Color.orange(),
        )
        embed.set_footer(text=f"By {interaction.user}", icon_url=getattr(interaction.user.display_avatar, "url", None))

        # Discord embed field values cap at 1024 chars; a field-code-block
        # transcript fits comfortably up to that. Beyond it, fall back to a
        # .txt attachment rather than silently truncating the transcript.
        if len(transcript) <= 1000:
            embed.add_field(name="Deleted messages", value=f"```{transcript}```", inline=False)
            await log_channel.send(embed=embed)
        else:
            buf = io.BytesIO(transcript.encode("utf-8"))
            file = discord.File(buf, filename=f"purge-{channel.id}-{int(interaction.created_at.timestamp())}.txt")
            await log_channel.send(embed=embed, file=file)
    except (discord.Forbidden, discord.HTTPException) as e:
        logger.warning(f"[v0] Failed to post clear log for guild={interaction.guild_id}: {e}")
    except Exception as e:
        logger.warning(f"[v0] Unexpected error posting clear log for guild={interaction.guild_id}: {e}")


async def _scan_premium(guild_id, clone_id) -> bool:
    try:
        return bool(await db.is_guild_premium_active(guild_id, clone_id))
    except Exception:
        return False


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


async def _respond(interaction: discord.Interaction, content: str, view):
    """Shared result-sender for the do-work functions below.

    The manual /command flow reaches these with `interaction.response`
    still free (it's the fresh interaction handed to ConfirmActionView's
    on_confirm), so it edits the confirm message in place as before. The
    AI-confirmed flow (see ai_kick/ai_ban/ai_unwarn/ai_purge below) reaches
    these with `interaction.response` already consumed by AIConfirmView's
    own button-disable edit, so it must use a followup instead — calling
    response.edit_message a second time raises discord.InteractionResponded.
    """
    if interaction.response.is_done():
        # followup.send() rejects view=None outright (it only accepts an
        # actual View/LayoutView or the MISSING sentinel meaning "no view").
        # None here means "no buttons", so translate it to MISSING.
        await interaction.followup.send(
            content,
            view=view if view is not None else discord.utils.MISSING,
            ephemeral=True,
        )
    else:
        # edit_message() *does* accept view=None (it means "clear the
        # existing view/buttons"), so pass it through unchanged here.
        await interaction.response.edit_message(content=content, view=view)


class ModerationCog(GuildOnlyCog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # AI-executed commands with requires_confirmation=True in
    # ai_command_allowlist.py that ALSO show their own ConfirmActionView
    # here would otherwise get double-confirmed and crash on
    # discord.InteractionResponded (AIConfirmView already used up the
    # interaction's response before execute_ai_command ever reaches this
    # cog's callback). ai_command_guard.execute_ai_command looks this map
    # up and, when present, calls the named method directly instead of
    # going through the slash-command callback + its ConfirmActionView.
    AI_CONFIRMED_HANDLERS = {
        "kick": "ai_kick",
        "ban": "ai_ban",
        "unwarn": "ai_unwarn",
        "purge": "ai_purge",
        # The AI calls the grouped command by its qualified name
        # ("messages purge" -> "messages_purge"). Without this key it fell
        # through to the slash callback, which shows a 2nd confirm and
        # crashed with InteractionResponded.
        "messages_purge": "ai_purge",
        "unban": "ai_unban",
        "timeout": "ai_timeout",
        "untimeout": "ai_untimeout",
        "warn": "ai_warn",
        "messages_user_purge": "ai_userpurge",
    }

    # ── /kick ────────────────────────────────────────────────────────────
    async def _do_kick(self, confirm_interaction: discord.Interaction, member: discord.Member, reason: str):
        try:
            await member.kick(reason=reason)
        except discord.Forbidden:
            await _respond(
                confirm_interaction,
                "⚠️ " + (perm_check.member_problem(confirm_interaction.guild, member, "kick_members", "kick") or "I can't kick that member (check role hierarchy)."),
                None,
            )
            return
        await modx.log_action(confirm_interaction.guild_id, "kick", confirm_interaction.user.id, target_user_id=member.id, reason=reason)
        await _respond(confirm_interaction, f"👢 {member.mention} kicked.\nReason: {reason}", ModActionView(member.id))

    @app_commands.command(name="kick", description="Kick a member from this server")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to kick", reason="Reason (shown in the audit log)")
    async def kick(self, interaction: discord.Interaction, member: discord.Member, reason: str = "No reason given"):
        if not _require_perm(interaction, "kick_members"):
            await _deny(interaction, "Kick Members")
            return

        view = ConfirmActionView(interaction.user.id, lambda ci: self._do_kick(ci, member, reason), confirm_label="Kick")
        await interaction.response.send_message(
            f"⚠️ Kick {member.mention}? Reason: {reason}", view=view, ephemeral=True
        )

    async def ai_kick(self, confirm_interaction: discord.Interaction, member: discord.Member, reason: str = "No reason given"):
        """Entry point for execute_ai_command — confirm_interaction is the
        AIConfirmView button click, so the user has already confirmed and
        this must NOT show another ConfirmActionView. Re-checks permission
        since time has passed since the confirm prompt was shown."""
        if not _require_perm(confirm_interaction, "kick_members"):
            await _deny(confirm_interaction, "Kick Members")
            return
        await self._do_kick(confirm_interaction, member, reason)

    # ── /ban ─────────────────────────────────────────────────────────────
    @app_commands.command(name="ban", description="Ban a member from this server")
    @app_commands.guild_only()
    @app_commands.describe(
        user="Member to ban — pick them from the list, or paste their numeric Discord user ID "
             "(works even if they've left, or never joined at all)",
        reason="Reason (shown in the audit log)",
        delete_days="Days of message history to delete (0-7)",
    )
    async def ban(self, interaction: discord.Interaction, user: str, reason: str = "No reason given", delete_days: app_commands.Range[int, 0, 7] = 0):
        if not _require_perm(interaction, "ban_members"):
            await _deny(interaction, "Ban Members")
            return

        member, target_id, target_mention, error = await self._resolve_ban_target(interaction, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        view = ConfirmActionView(
            interaction.user.id,
            lambda ci: self._do_ban(ci, member, target_id, target_mention, reason, delete_days),
            confirm_label="Ban",
        )
        await interaction.response.send_message(
            f"⚠️ Ban {target_mention}? This also deletes {delete_days} day(s) of messages.\nReason: {reason}",
            view=view, ephemeral=True
        )

    async def _resolve_ban_target(self, interaction: discord.Interaction, user: str):
        """Shared by ban() and ai_ban(). `user` is raw text either way (a
        picked member's mention/name, or a hand-typed ID). Resolve to a
        real member first so hierarchy checks / a proper mention still
        apply when they're in the server; otherwise fall back to the raw
        ID directly — this is what lets you ban someone who already left,
        or who never joined in the first place (pre-emptive ban).
        Returns (member_or_None, target_id, target_mention, error_message).
        error_message is None on success."""
        digits = user.strip("<@!>")
        member = None
        if digits.isdigit():
            member = interaction.guild.get_member(int(digits))
            if member is None:
                try:
                    member = await interaction.guild.fetch_member(int(digits))
                except discord.NotFound:
                    member = None
        else:
            member = discord.utils.find(
                lambda m: user.lower() in (m.name.lower(), m.display_name.lower()),
                interaction.guild.members,
            )
            if member is None:
                return None, None, None, (
                    f"Couldn't find a member matching `{user}`. Pick them from the list, "
                    "or paste their numeric Discord user ID to ban by ID."
                )

        target_id = member.id if member else int(digits)
        target_mention = member.mention if member else f"`{target_id}` (not in this server)"
        return member, target_id, target_mention, None

    async def _do_ban(self, confirm_interaction: discord.Interaction, member, target_id: int, target_mention: str, reason: str, delete_days: int):
        try:
            if member is not None:
                await member.ban(reason=reason, delete_message_days=delete_days)
            else:
                # Ban-by-ID: no hierarchy to check since they're not a
                # member here, and no message history to purge.
                await confirm_interaction.guild.ban(discord.Object(id=target_id), reason=reason)
        except discord.Forbidden:
            hint = perm_check.member_problem(confirm_interaction.guild, member, "ban_members", "ban") if member else None
            await _respond(
                confirm_interaction,
                "⚠️ " + (hint or "I can't ban that member (check role hierarchy) or don't have permission to ban."),
                None,
            )
            return
        await modx.log_action(confirm_interaction.guild_id, "ban", confirm_interaction.user.id, target_user_id=target_id, reason=reason)
        await _respond(confirm_interaction, f"🔨 {target_mention} banned.\nReason: {reason}", ModActionView(target_id))

    async def ai_ban(self, confirm_interaction: discord.Interaction, user: str, reason: str = "No reason given", delete_days: int = 0):
        """Entry point for execute_ai_command — see ai_kick for why this
        must not show another ConfirmActionView."""
        if not _require_perm(confirm_interaction, "ban_members"):
            await _deny(confirm_interaction, "Ban Members")
            return
        member, target_id, target_mention, error = await self._resolve_ban_target(confirm_interaction, user)
        if error:
            await confirm_interaction.followup.send(error, ephemeral=True)
            return
        await self._do_ban(confirm_interaction, member, target_id, target_mention, reason, delete_days)

    # ── /unban ───────────────────────────────────────────────────────────
    @app_commands.command(name="unban", description="Unban a user by ID")
    @app_commands.guild_only()
    @app_commands.describe(user_id="The numeric Discord user ID to unban")
    async def unban(self, interaction: discord.Interaction, user_id: str):
        if not _require_perm(interaction, "ban_members"):
            await _deny(interaction, "Ban Members")
            return
        if not user_id.isdigit():
            await interaction.response.send_message("Usage: `/unban <user_id>` (numeric ID).", ephemeral=True)
            return
        try:
            await interaction.guild.unban(discord.Object(id=int(user_id)), reason=f"Unbanned by {interaction.user.id}")
        except discord.NotFound:
            await interaction.response.send_message("That user isn't banned here.", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.response.send_message("⚠️ " + perm_check.forbidden_hint(interaction.guild, "ban_members"), ephemeral=True)
            return
        await modx.log_action(interaction.guild_id, "unban", interaction.user.id, target_user_id=int(user_id), reason="")
        await interaction.response.send_message(f"✅ Unbanned user {user_id}.", view=ModActionView(int(user_id)))

    async def ai_unban(self, confirm_interaction: discord.Interaction, user_id: str):
        """Entry point for execute_ai_command — confirm_interaction's response
        is already used by AIConfirmView, so this replies via followup and
        never touches interaction.response.send_message directly."""
        if not _require_perm(confirm_interaction, "ban_members"):
            await _deny(confirm_interaction, "Ban Members")
            return
        if not user_id.isdigit():
            await confirm_interaction.followup.send("Usage: `/unban <user_id>` (numeric ID).", ephemeral=True)
            return
        try:
            await confirm_interaction.guild.unban(discord.Object(id=int(user_id)), reason=f"Unbanned by {confirm_interaction.user.id}")
        except discord.NotFound:
            await confirm_interaction.followup.send("That user isn't banned here.", ephemeral=True)
            return
        except discord.Forbidden:
            await confirm_interaction.followup.send("⚠️ " + perm_check.forbidden_hint(confirm_interaction.guild, "ban_members"), ephemeral=True)
            return
        await modx.log_action(confirm_interaction.guild_id, "unban", confirm_interaction.user.id, target_user_id=int(user_id), reason="")
        await confirm_interaction.followup.send(f"✅ Unbanned user {user_id}.", view=ModActionView(int(user_id)))

    # ── /timeout (mute) ──────────────────────────────────────────────────
    @app_commands.command(name="timeout", description="Timeout (mute) a member")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to timeout", minutes="Duration in minutes (max 40320 / 28 days)", reason="Reason")
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, 1, 40320], reason: str = "No reason given"):
        if not _require_perm(interaction, "moderate_members"):
            await _deny(interaction, "Timeout Members")
            return
        try:
            await member.timeout(timedelta(minutes=minutes), reason=reason)
        except discord.Forbidden:
            await interaction.response.send_message(
                "⚠️ " + (perm_check.member_problem(interaction.guild, member, "moderate_members", "time out") or "I can't time out that member (check role hierarchy)."), ephemeral=True
            )
            return
        await modx.log_action(interaction.guild_id, "timeout", interaction.user.id, target_user_id=member.id, reason=f"{minutes}min: {reason}")
        await interaction.response.send_message(f"🔇 {member.mention} timed out for {minutes} min.\nReason: {reason}", view=ModActionView(member.id))

    async def ai_timeout(self, confirm_interaction: discord.Interaction, member: discord.Member,
                          minutes: int, reason: str = "No reason given"):
        """Entry point for execute_ai_command — replies via followup since
        confirm_interaction's response was already consumed by AIConfirmView."""
        if not _require_perm(confirm_interaction, "moderate_members"):
            await _deny(confirm_interaction, "Timeout Members")
            return
        try:
            await member.timeout(timedelta(minutes=minutes), reason=reason)
        except discord.Forbidden:
            await confirm_interaction.followup.send(
                "⚠️ " + (perm_check.member_problem(confirm_interaction.guild, member, "moderate_members", "time out") or "I can't time out that member (check role hierarchy)."),
                ephemeral=True,
            )
            return
        await modx.log_action(confirm_interaction.guild_id, "timeout", confirm_interaction.user.id, target_user_id=member.id, reason=f"{minutes}min: {reason}")
        await confirm_interaction.followup.send(f"🔇 {member.mention} timed out for {minutes} min.\nReason: {reason}", view=ModActionView(member.id))

    # ── /untimeout (unmute) ──────────────────────────────────────────────
    @app_commands.command(name="untimeout", description="Remove an active timeout from a member")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to restore")
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member):
        if not _require_perm(interaction, "moderate_members"):
            await _deny(interaction, "Timeout Members")
            return
        try:
            await member.timeout(None, reason=f"Timeout removed by {interaction.user.id}")
        except discord.Forbidden:
            await interaction.response.send_message("⚠️ " + (perm_check.member_problem(interaction.guild, member, "moderate_members", "change the timeout of") or perm_check.forbidden_hint(interaction.guild, "moderate_members")), ephemeral=True)
            return
        await modx.log_action(interaction.guild_id, "untimeout", interaction.user.id, target_user_id=member.id, reason="")
        await interaction.response.send_message(f"🔊 {member.mention} timeout removed.", view=ModActionView(member.id))

    async def ai_untimeout(self, confirm_interaction: discord.Interaction, member: discord.Member):
        """Entry point for execute_ai_command — replies via followup since
        confirm_interaction's response was already consumed by AIConfirmView."""
        if not _require_perm(confirm_interaction, "moderate_members"):
            await _deny(confirm_interaction, "Timeout Members")
            return
        try:
            await member.timeout(None, reason=f"Timeout removed by {confirm_interaction.user.id}")
        except discord.Forbidden:
            await confirm_interaction.followup.send(
                "⚠️ " + (perm_check.member_problem(confirm_interaction.guild, member, "moderate_members", "change the timeout of") or perm_check.forbidden_hint(confirm_interaction.guild, "moderate_members")),
                ephemeral=True,
            )
            return
        await modx.log_action(confirm_interaction.guild_id, "untimeout", confirm_interaction.user.id, target_user_id=member.id, reason="")
        await confirm_interaction.followup.send(f"🔊 {member.mention} timeout removed.", view=ModActionView(member.id))

    # ── /warn ────────────────────────────────────────────────────────────
    @app_commands.command(name="warn", description="Warn a member")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to warn", reason="Reason")
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str = "No reason given"):
        if not _require_perm(interaction, "moderate_members"):
            await _deny(interaction, "Timeout Members")
            return
        count = await mod.add_warn(member.id, interaction.guild_id, interaction.user.id, reason)
        await modx.log_action(interaction.guild_id, "warn", interaction.user.id, target_user_id=member.id, reason=reason)

        if count >= WARN_LIMIT_BEFORE_TIMEOUT:
            try:
                await member.timeout(timedelta(minutes=DEFAULT_TIMEOUT_MINUTES), reason=f"Reached {count}/{WARN_LIMIT_BEFORE_TIMEOUT} warns")
                await interaction.response.send_message(
                    f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}) and timed out "
                    f"for {DEFAULT_TIMEOUT_MINUTES} min for reaching the warn limit.\nReason: {reason}",
                    view=WarnActionView(member)
                )
            except discord.Forbidden:
                await interaction.response.send_message(
                    f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}) but I couldn't time them out "
                    f"— {perm_check.member_problem(interaction.guild, member, 'moderate_members', 'time out') or 'check my role hierarchy'}\nReason: {reason}",
                    view=WarnActionView(member)
                )
            return

        await interaction.response.send_message(
            f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}).\nReason: {reason}",
            view=WarnActionView(member)
        )

    async def ai_warn(self, confirm_interaction: discord.Interaction, member: discord.Member,
                       reason: str = "No reason given"):
        """Entry point for execute_ai_command — replies via followup since
        confirm_interaction's response was already consumed by AIConfirmView."""
        if not _require_perm(confirm_interaction, "moderate_members"):
            await _deny(confirm_interaction, "Timeout Members")
            return
        count = await mod.add_warn(member.id, confirm_interaction.guild_id, confirm_interaction.user.id, reason)
        await modx.log_action(confirm_interaction.guild_id, "warn", confirm_interaction.user.id, target_user_id=member.id, reason=reason)

        if count >= WARN_LIMIT_BEFORE_TIMEOUT:
            try:
                await member.timeout(timedelta(minutes=DEFAULT_TIMEOUT_MINUTES), reason=f"Reached {count}/{WARN_LIMIT_BEFORE_TIMEOUT} warns")
                await confirm_interaction.followup.send(
                    f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}) and timed out "
                    f"for {DEFAULT_TIMEOUT_MINUTES} min for reaching the warn limit.\nReason: {reason}",
                    view=WarnActionView(member)
                )
            except discord.Forbidden:
                await confirm_interaction.followup.send(
                    f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}) but I couldn't time them out "
                    f"— {perm_check.member_problem(confirm_interaction.guild, member, 'moderate_members', 'time out') or 'check my role hierarchy'}\nReason: {reason}",
                    view=WarnActionView(member)
                )
            return

        await confirm_interaction.followup.send(
            f"⚠️ {member.mention} warned ({count}/{WARN_LIMIT_BEFORE_TIMEOUT}).\nReason: {reason}",
            view=WarnActionView(member)
        )

    # ── /unwarn ──────────────────────────────────────────────────────────
    @app_commands.command(name="unwarn", description="Clear all warns for a member")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to clear")
    async def unwarn(self, interaction: discord.Interaction, member: discord.Member):
        if not _require_perm(interaction, "moderate_members"):
            await _deny(interaction, "Timeout Members")
            return

        current = await mod.get_warn_count(member.id, interaction.guild_id)
        if current == 0:
            await interaction.response.send_message(f"{member.mention} has no warns to clear.", ephemeral=True)
            return

        view = ConfirmActionView(interaction.user.id, lambda ci: self._do_unwarn(ci, member), confirm_label="Clear warns")
        await interaction.response.send_message(
            f"⚠️ Clear all {current} warn(s) for {member.mention}? This can't be undone.", view=view, ephemeral=True
        )

    async def _do_unwarn(self, confirm_interaction: discord.Interaction, member: discord.Member):
        await mod.clear_warns(member.id, confirm_interaction.guild_id)
        await modx.log_action(confirm_interaction.guild_id, "unwarn", confirm_interaction.user.id, target_user_id=member.id, reason="")
        await _respond(confirm_interaction, f"✅ Cleared warns for {member.mention}.", WarnActionView(member))

    async def ai_unwarn(self, confirm_interaction: discord.Interaction, member: discord.Member):
        """Entry point for execute_ai_command — see ai_kick for why this
        must not show another ConfirmActionView. Unlike the manual /unwarn,
        the AI's confirm prompt was already shown before we knew the warn
        count, so the zero-warns case is handled here instead of upfront."""
        if not _require_perm(confirm_interaction, "moderate_members"):
            await _deny(confirm_interaction, "Timeout Members")
            return
        current = await mod.get_warn_count(member.id, confirm_interaction.guild_id)
        if current == 0:
            await confirm_interaction.followup.send(f"{member.mention} has no warns to clear.", ephemeral=True)
            return
        await self._do_unwarn(confirm_interaction, member)

    # ── /warns ───────────────────────────────────────────────────────────
    async def send_warns(self, interaction: discord.Interaction, target: discord.Member, ephemeral: bool = False):
        count = await mod.get_warn_count(target.id, interaction.guild_id)
        await interaction.response.send_message(
            f"{target.mention} has {count}/{WARN_LIMIT_BEFORE_TIMEOUT} warns.",
            ephemeral=ephemeral, view=WarnActionView(target)
        )

    @app_commands.command(name="warns", description="Check a member's warn count (defaults to yourself)")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to check (optional)")
    async def warns(self, interaction: discord.Interaction, member: discord.Member = None):
        await self.send_warns(interaction, member or interaction.user, ephemeral=(member is None))

    # ── /messages clear ─────────────────────────────────────────────────
    # A group (not a standalone top-level command) so this only costs one
    # slot against Discord's 100-command cap and future message-management
    # subcommands can nest under it the same way.
    messages_group = app_commands.guild_only()(
        app_commands.Group(name="messages", description="Message management")
    )

    @messages_group.command(name="purge", description="Bulk-delete recent messages in this channel")
    @app_commands.describe(amount="How many recent messages to delete (1-100). Discord can only bulk-delete messages younger than 14 days.")
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
        if not _require_perm(interaction, "manage_messages"):
            await _deny(interaction, "Manage Messages")
            return

        view = ConfirmActionView(interaction.user.id, lambda ci: self._do_clear(ci, interaction.channel, amount), confirm_label="Delete")
        await interaction.response.send_message(
            f"⚠️ Delete the last {amount} message(s) in {interaction.channel.mention}? This can't be undone.",
            view=view, ephemeral=True
        )

    async def _do_clear(self, confirm_interaction: discord.Interaction, channel, amount: int):
        try:
            deleted = await channel.purge(limit=amount)
        except discord.Forbidden:
            await _respond(confirm_interaction, "⚠️ I don't have permission to manage messages in this channel.", None)
            return
        except discord.HTTPException as e:
            await _respond(
                confirm_interaction,
                f"⚠️ Couldn't delete those messages: {e}. Discord only bulk-deletes messages younger than 14 days.",
                None,
            )
            return
        await modx.log_action(confirm_interaction.guild_id, "clear", confirm_interaction.user.id, target_user_id=channel.id, reason=f"{len(deleted)} message(s)")
        await _post_clear_log(confirm_interaction, channel, deleted)
        await _respond(confirm_interaction, f"🧹 Deleted {len(deleted)} message(s) in {channel.mention}.", None)

    async def ai_purge(self, confirm_interaction: discord.Interaction, amount: int):
        """Entry point for execute_ai_command — see ai_kick for why this
        must not show another ConfirmActionView. Uses confirm_interaction's
        own channel (the channel the AI chat happened in), matching what
        the AI's confirm prompt told the user it would delete from."""
        if not _require_perm(confirm_interaction, "manage_messages"):
            await _deny(confirm_interaction, "Manage Messages")
            return
        await self._do_clear(confirm_interaction, confirm_interaction.channel, amount)

    # ── /messages user-purge (AI-ONLY: hidden from Discord, see the note on the command) ───────────────────────────
    # Deletes ONE member's recent messages in ONE channel. Capped and age-limited (modules/ai_bulk.py): it only
    # looks at the last MAX_SCAN_MESSAGES messages from the last 13 days, so Discord can bulk-delete them in a
    # handful of calls instead of one call per message. Pinned messages are never touched.
    AI_CONFIRM_PROMPTS = {"messages_user_purge": "ai_userpurge_prompt"}
    AI_TOOL_PARAMS = {"user-purge": [
        {"name": "member", "type": "user", "required": True,
         "description": "The member whose messages to delete (@mention or ID)"},
        {"name": "channel", "type": "channel",
         "description": "Channel to clean (#mention, name, or 'this'). Defaults to the channel we're chatting in."},
        {"name": "amount", "type": "integer",
         "description": f"How many of their recent messages to delete (1-{_ai_bulk.MAX_USER_MESSAGES}, default 50)"},
    ]}

    def _user_purge_plan(self, interaction, member, channel, amount):
        """(error_or_None, (member, channel, amount)). Checked before the confirm button and again at click time."""
        if interaction.guild is None:
            return "This only works inside a server.", None
        if member is None:
            return "Which member's messages? Mention them (@name).", None
        channel = channel or getattr(interaction, "channel", None)
        if not isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.Thread)):
            return "I can only clean text, voice-text and thread channels.", None
        if not channel.permissions_for(interaction.user).manage_messages:
            return f"You need **Manage Messages** in {channel.mention}.", None
        me = channel.permissions_for(interaction.guild.me)
        if not (me.manage_messages and me.read_message_history):
            return f"I need **Manage Messages** and **Read Message History** in {channel.mention}.", None
        return None, (member, channel, _ai_bulk.clamp_messages(amount))

    async def ai_userpurge_prompt(self, interaction, member=None, channel=None, amount=None, **_ignored):
        err, plan = self._user_purge_plan(interaction, member, channel, amount)
        if err:
            return False, f"\u274c {err}"
        m, ch, n = plan
        return True, (f"\u26a0\ufe0f Delete up to **{n}** of {m.mention}'s recent messages in {ch.mention}? "
                      f"I only look at the last {_ai_bulk.MAX_SCAN_MESSAGES} messages from the past "
                      f"{_ai_bulk.BULK_AGE_DAYS} days, and never touch pinned ones. This can't be undone.")

    async def _finish_user_purge(self, interaction: discord.Interaction, member, channel, amount: int):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        busy = _ai_bulk.JOBS.try_start(guild.id)
        if busy:
            await interaction.followup.send(f"\u23f3 {busy}", ephemeral=True)
            return
        count = 0

        def check(m: discord.Message) -> bool:
            nonlocal count
            if m.author.id != member.id or m.pinned or count >= amount:
                return False
            count += 1
            return True

        try:
            cutoff = discord.utils.utcnow() - timedelta(days=_ai_bulk.BULK_AGE_DAYS)
            deleted = await asyncio.wait_for(
                channel.purge(limit=_ai_bulk.MAX_SCAN_MESSAGES, check=check, after=cutoff, oldest_first=False,
                              bulk=True, reason=f"Messages from {member} cleared by {interaction.user}"),
                timeout=120,
            )
        except discord.Forbidden:
            await interaction.followup.send("\u26a0\ufe0f I don't have permission to delete messages in that channel.", ephemeral=True)
            return
        except asyncio.TimeoutError:
            await interaction.followup.send("\u26a0\ufe0f Discord is slow to answer (probably rate-limiting me), so I stopped. Some messages may already be gone.", ephemeral=True)
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"\u26a0\ufe0f Couldn't delete those messages: {e}", ephemeral=True)
            return
        finally:
            _ai_bulk.JOBS.finish(guild.id)
        await modx.log_action(guild.id, "user_purge", interaction.user.id, target_user_id=member.id,
                              reason=f"{len(deleted)} message(s) in channel {channel.id}")
        await _post_clear_log(interaction, channel, deleted)
        await interaction.followup.send(
            f"\U0001f9f9 Deleted {len(deleted)} message(s) from {member.mention} in {channel.mention}." if deleted
            else f"Nothing to delete \u2014 no recent unpinned messages from {member.mention} in {channel.mention}.",
            ephemeral=True)

    async def ai_userpurge(self, interaction, member=None, channel=None, amount=None, **_ignored):
        err, plan = self._user_purge_plan(interaction, member, channel, amount)
        if err:
            await interaction.followup.send(f"\u274c {err}", ephemeral=True)
            return
        await self._finish_user_purge(interaction, *plan)

    # AI-ONLY: not a slash command people can see in Discord -- hidden before sync (AICommandSpec.ai_only in
    # modules/ai_command_allowlist.py, detach_ai_only_commands in modules/ai_command_guard.py); only the AI runs it.
    # WHY (owner's decision): typed by hand a per-member message clean-up is clunky and rarely used, and every slash command costs
    # a slot of Discord's 100-command cap the project is trying to free up. It is worth having only when someone
    # describes the job in plain words ("clear out that spammer's messages"). Keep the @command decorator -- the
    # AI builds its tool schema and permission checks from it -- and do NOT re-expose this to Discord without asking.
    @messages_group.command(name="user-purge", description="Delete one member's recent messages in a channel")
    @app_commands.describe(member="Whose messages to delete", channel="Channel to clean (default: this one)",
                           amount=f"How many of their recent messages (1-{_ai_bulk.MAX_USER_MESSAGES})")
    async def userpurge(self, interaction: discord.Interaction, member: discord.Member,
                        channel: discord.TextChannel = None,
                        amount: app_commands.Range[int, 1, _ai_bulk.MAX_USER_MESSAGES] = 50):
        err, plan = self._user_purge_plan(interaction, member, channel, amount)
        if err:
            await interaction.response.send_message(f"\u274c {err}", ephemeral=True)
            return
        m, ch, n = plan
        view = ConfirmActionView(interaction.user.id, lambda ci: self._finish_user_purge(ci, m, ch, n), confirm_label="Delete")
        await interaction.response.send_message(
            f"\u26a0\ufe0f Delete up to **{n}** of {m.mention}'s recent messages in {ch.mention}? This can't be undone.",
            view=view, ephemeral=True)

    # ── /messages user-scan (AI-ONLY, read-only) ────────────────────────────────────────────────────────────────
    # Looks at ONE member's last 100 messages in ONE channel for racist/hateful language and bad words (word list
    # + the server's banned words, then one AI pass). Deletes and punishes nothing -- it only reports to the asker.
    AI_TOOL_PARAMS["user-scan"] = [
        {"name": "member", "type": "user", "required": True, "description": "The member whose recent messages to check (@mention or ID)"},
        {"name": "channel", "type": "channel", "description": "Channel to check (#mention, name, or 'this'). Defaults to the channel we're chatting in."},
        {"name": "all_channels", "type": "boolean", "description": "PREMIUM servers only: check every channel the asker moderates instead of one."},
    ]

    async def _run_user_scan(self, interaction, member, channel, all_channels=False):
        if interaction.guild is None:
            return "\u274c This only works inside a server.", None
        if member is None:
            return "\u274c Which member? Mention them (@name).", None
        guild, clone = interaction.guild, getattr(interaction.client, "clone_id", None)
        premium = await _scan_premium(guild.id, clone)
        if all_channels and not premium:
            return ("\U0001f48e Scanning **every channel** is a Premium feature. Run it on one channel for free, "
                    "or use /premium to unlock all-channel scans and the Ban button."), None
        if all_channels:
            chans = [c for c in guild.text_channels
                     if c.permissions_for(interaction.user).manage_messages
                     and c.permissions_for(guild.me).view_channel and c.permissions_for(guild.me).read_message_history][:30]
            if not chans:
                return "\u274c No channels where you have Manage Messages and I can read history.", None
        else:
            channel = channel or getattr(interaction, "channel", None)
            if not isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.Thread)):
                return "\u274c I can only check text, voice-text and thread channels.", None
            if not channel.permissions_for(interaction.user).manage_messages:
                return f"\u274c You need **Manage Messages** in {channel.mention}.", None
            me = channel.permissions_for(guild.me)
            if not (me.view_channel and me.read_message_history):
                return f"\u274c I need **Read Message History** in {channel.mention}.", None
            chans = [channel]
        got = []
        for ch in chans:
            n = 0
            async for m in ch.history(limit=_ai_bulk.MAX_SCAN_MESSAGES):
                if m.author.id == member.id and (m.content or "").strip():
                    got.append({"id": m.id, "content": m.content, "url": m.jump_url, "channel_id": ch.id})
                    n += 1
                    if n >= _mscan.SCAN_COUNT:
                        break
        got.sort(key=lambda g: g["id"], reverse=True)
        got = got[:_mscan.SCAN_COUNT]
        where = f"{len(chans)} channels" if all_channels else chans[0].mention
        if not got:
            return f"Nothing to scan \u2014 no recent text messages from {member.mention} in {where}.", None
        cfg = await db.get_automod_config(guild.id, clone_id=clone) or {}
        flagged = _mscan.scan_words(got, cfg.get("banned_words", []))
        seen = {f["id"] for f in flagged}
        ai_hits, ai_ok = await _mscan.ai_review([g for g in got if g["id"] not in seen])
        flagged += ai_hits
        flagged.sort(key=lambda f: f["id"], reverse=True)
        report = _mscan.format_report(member.display_name, len(got), flagged, ai_ok)
        if not flagged:
            return report, None
        summary = ", ".join(sorted({f["reason"] for f in flagged}))
        try:  # Premium: keep the evidence in /modlogs
            if premium:
                ev = " | ".join(f"{f['url']} {(f.get('content') or '')[:60]!r}" for f in flagged[:3])
                await modx.log_action(guild.id, "scan", interaction.user.id, target_user_id=member.id,
                                      reason=f"AI scan flagged {len(flagged)}/{len(got)} ({summary}): {ev}"[:900])
        except Exception:
            logger.warning("scan evidence log failed", exc_info=True)
        return report, ScanActionView(self, interaction.user.id, member, guild, [(f["channel_id"], f["id"]) for f in flagged],
                                      summary, premium=premium)

    async def ai_userscan(self, interaction, member=None, channel=None, all_channels=False, **_ignored):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        text, view = await self._run_user_scan(interaction, member, channel, bool(all_channels))
        await interaction.followup.send(text, view=view, ephemeral=True) if view else await interaction.followup.send(text, ephemeral=True)

    @messages_group.command(name="user-scan", description="Check a member's last 100 messages for racism and bad words")
    @app_commands.describe(member="Whose messages to check", channel="Channel to check (default: this one)",
                           all_channels="\U0001f48e Premium: check every channel you moderate")
    async def userscan(self, interaction: discord.Interaction, member: discord.Member, channel: discord.TextChannel = None,
                       all_channels: bool = False):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        text, view = await self._run_user_scan(interaction, member, channel, bool(all_channels))
        await interaction.followup.send(text, view=view, ephemeral=True) if view else await interaction.followup.send(text, ephemeral=True)

    # ── /modlogs ─────────────────────────────────────────────────────────
    async def send_modlogs(self, interaction: discord.Interaction, limit: int = 10, page: int = 0, edit: bool = False):
        if not _require_perm(interaction, "moderate_members"):
            await _deny(interaction, "Timeout Members")
            return
        logs = await modx.get_logs(interaction.guild_id, limit=limit + 1, offset=page * limit)
        has_next = len(logs) > limit
        logs = logs[:limit]
        if not logs:
            embed = discord.Embed(
                description="No moderation actions logged yet." if page == 0 else "No more entries.",
                color=discord.Color.blurple(),
            )
            view = None
        else:
            embed = discord.Embed(title=f"Mod logs — page {page + 1}", color=discord.Color.blurple())
            for entry in logs:
                action = entry.get("action_type", "?")
                target = entry.get("target_user_id")
                reason = entry.get("reason") or "—"
                embed.add_field(name=f"{action} · target {target}", value=reason, inline=False)
            view = ModLogsView(limit, page=page, has_next=has_next)

        # Prev/Next/Refresh on the modlogs message itself edit in place;
        # everything else (the initial /modlogs call, or the "Mod Logs"
        # button on a *different* message like a ban confirmation) sends
        # a fresh ephemeral message instead of overwriting that message.
        if edit:
            await interaction.response.edit_message(embed=embed, view=view)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True, view=view)

    @app_commands.command(name="modlogs", description="Show recent moderation actions in this server")
    @app_commands.guild_only()
    @app_commands.describe(limit="How many actions per page (max 20)")
    async def modlogs(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 20] = 10):
        await self.send_modlogs(interaction, limit=limit, page=0, edit=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(ModerationCog(bot))

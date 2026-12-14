"""Component V2 warning-management panel.

The slash-command surface stays small: /warn opens this panel. The view is
ephemeral and short-lived; warning records themselves remain in the database.
"""
from __future__ import annotations

import discord

from modules import moderation_adapter as mod
from modules import moderation_extra as modx


ACCENT = discord.Color.orange()


async def _allowed(interaction: discord.Interaction) -> bool:
    from discord_bot.cogs.moderation import _require_warn_access
    return await _require_warn_access(interaction)


def build_warn_panel(guild: discord.Guild, clone_id=None, target_id: int | None = None) -> discord.ui.LayoutView:
    return WarnPanel(guild, clone_id, target_id)


class WarnPanel(discord.ui.LayoutView):
    def __init__(self, guild: discord.Guild, clone_id=None, target_id: int | None = None):
        super().__init__(timeout=600)
        self.guild_id = guild.id
        self.clone_id = clone_id
        self.target_id = target_id
        target = guild.get_member(target_id) if target_id else None
        count_text = "Choose a member below to manage their warnings."
        if target:
            count_text = f"**Selected member:** {target.mention}\nUse **View history** to see their current warning count and records."
        box = discord.ui.Container(accent_colour=ACCENT)
        box.add_item(discord.ui.TextDisplay(
            "## ⚠️ Warning Management\n"
            "Manage warnings from one place. Select a member, then choose an action.\n\n"
            + count_text
        ))
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.ActionRow(WarnMemberSelect()))
        box.add_item(discord.ui.ActionRow(
            WarnPanelButton("Issue warning", "📝", "issue", disabled=target is None),
            WarnPanelButton("View history", "📋", "history", disabled=target is None),
        ))
        box.add_item(discord.ui.ActionRow(
            WarnPanelButton("Remove latest", "↩️", "remove", disabled=target is None),
            WarnPanelButton("Clear all", "🗑️", "clear", disabled=target is None, danger=True),
        ))
        box.add_item(discord.ui.ActionRow(WarnPanelButton("Refresh", "🔄", "refresh"), WarnPanelButton("Close", "✖️", "close")))
        self.add_item(box)


class WarnMemberSelect(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(placeholder="Select a member…", min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        if not await _allowed(interaction):
            await interaction.response.send_message("Only the bot owner, server owner, or server administrators can manage warnings.", ephemeral=True)
            return
        selected = self.values[0]
        await interaction.response.edit_message(view=build_warn_panel(interaction.guild, getattr(interaction.client, "clone_id", None), selected.id))


class WarnPanelButton(discord.ui.Button):
    def __init__(self, label: str, emoji: str, action: str, *, disabled: bool = False, danger: bool = False):
        style = discord.ButtonStyle.danger if danger else discord.ButtonStyle.secondary
        super().__init__(label=label, emoji=emoji, style=style, disabled=disabled)
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        if not await _allowed(interaction):
            await interaction.response.send_message("Only the bot owner, server owner, or server administrators can manage warnings.", ephemeral=True)
            return
        panel = self.view
        target_id = getattr(panel, "target_id", None)
        if self.action == "close":
            closed = discord.ui.LayoutView(timeout=60)
            box = discord.ui.Container(accent_colour=ACCENT)
            box.add_item(discord.ui.TextDisplay("## Warning Management\nPanel closed. Run **/warn** to open it again."))
            closed.add_item(box)
            await interaction.response.edit_message(view=closed)
            return
        if self.action == "refresh":
            await interaction.response.edit_message(view=build_warn_panel(interaction.guild, getattr(interaction.client, "clone_id", None), target_id))
            return
        if not target_id:
            await interaction.response.send_message("Select a member first.", ephemeral=True)
            return
        member = interaction.guild.get_member(target_id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(target_id)
            except discord.NotFound:
                await interaction.response.send_message("That member is no longer in this server.", ephemeral=True)
                return
        if self.action == "issue":
            await interaction.response.send_modal(WarnReasonModal(interaction.guild_id, target_id))
        elif self.action == "history":
            records = await mod.list_warns(target_id, interaction.guild_id, limit=10)
            total = await mod.get_warn_count(target_id, interaction.guild_id)
            if not records:
                body = f"## 📋 Warning history\n{member.mention} has no warnings."
            else:
                lines = []
                for row in records:
                    stamp = int(row["created_at"].timestamp()) if row.get("created_at") else None
                    when = f"<t:{stamp}:R>" if stamp else "Date unavailable"
                    reason = (row.get("reason") or "No reason given").replace("\n", " ")[:220]
                    lines.append(f"**Case #{row['id']}** · {when}\nReason: {discord.utils.escape_markdown(reason)}\nModerator: <@{row['warned_by']}>")
                body = f"## 📋 Warning history · {total} total\n" + "\n\n".join(lines)
            view = discord.ui.LayoutView(timeout=180)
            box = discord.ui.Container(accent_colour=ACCENT)
            box.add_item(discord.ui.TextDisplay(body[:3900]))
            box.add_item(discord.ui.ActionRow(WarnBackButton(target_id, getattr(interaction.client, "clone_id", None))))
            view.add_item(box)
            await interaction.response.send_message(view=view, ephemeral=True)
        elif self.action in {"remove", "clear"}:
            label = "remove the most recent warning" if self.action == "remove" else "clear ALL warnings"
            view = WarnConfirmView(target_id, self.action, interaction.guild_id, getattr(interaction.client, "clone_id", None), interaction.user.id)
            await interaction.response.send_message(f"Are you sure you want to {label} for {member.mention}?", view=view, ephemeral=True)


class WarnBackButton(discord.ui.Button):
    def __init__(self, target_id: int, clone_id):
        super().__init__(label="Back to warning panel", emoji="↩️", style=discord.ButtonStyle.secondary)
        self.target_id, self.clone_id = target_id, clone_id

    async def callback(self, interaction: discord.Interaction):
        if not await _allowed(interaction):
            await interaction.response.send_message("You are not allowed to manage warnings.", ephemeral=True)
            return
        await interaction.response.edit_message(view=build_warn_panel(interaction.guild, self.clone_id, self.target_id))


class WarnReasonModal(discord.ui.Modal, title="Issue a warning"):
    reason = discord.ui.TextInput(label="Reason", placeholder="Explain why this member is being warned…", max_length=800, required=True)

    def __init__(self, guild_id: int, target_id: int):
        super().__init__(timeout=300)
        self.guild_id, self.target_id = guild_id, target_id

    async def on_submit(self, interaction: discord.Interaction):
        if not await _allowed(interaction):
            await interaction.response.send_message("You are not allowed to manage warnings.", ephemeral=True)
            return
        member = interaction.guild.get_member(self.target_id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(self.target_id)
            except discord.NotFound:
                await interaction.response.send_message("That member is no longer in this server.", ephemeral=True)
                return
        reason = str(self.reason.value).strip() or "No reason given"
        rec = await mod.add_warn_record(member.id, self.guild_id, interaction.user.id, reason)
        await modx.log_action(self.guild_id, "warn", interaction.user.id, target_user_id=member.id, reason=reason)
        from discord_bot.cogs.moderation import WARN_LIMIT_BEFORE_TIMEOUT, DEFAULT_TIMEOUT_MINUTES
        note = ""
        if rec["count"] >= WARN_LIMIT_BEFORE_TIMEOUT:
            try:
                await member.timeout(discord.utils.utcnow() + __import__("datetime").timedelta(minutes=DEFAULT_TIMEOUT_MINUTES),
                                     reason=f"Reached {rec['count']} warnings")
                note = f"\nThey also reached the {WARN_LIMIT_BEFORE_TIMEOUT}-warning threshold and were timed out for {DEFAULT_TIMEOUT_MINUTES} minutes."
            except discord.Forbidden:
                note = "\nThe warning was saved, but I could not apply the automatic timeout. Check my role position and permissions."
        result = discord.ui.LayoutView(timeout=600)
        box = discord.ui.Container(accent_colour=ACCENT)
        box.add_item(discord.ui.TextDisplay(
            f"## ⚠️ Warning issued\n{member.mention} received warning **#{rec['id']}**. "
            f"Total: **{rec['count']}**.\nReason: {reason}{note}"
        ))
        box.add_item(discord.ui.ActionRow(WarnBackButton(member.id, getattr(interaction.client, "clone_id", None))))
        result.add_item(box)
        await interaction.response.send_message(view=result, ephemeral=True)


class WarnConfirmView(discord.ui.View):
    def __init__(self, target_id: int, action: str, guild_id: int, clone_id, actor_id: int):
        super().__init__(timeout=60)
        self.target_id, self.action, self.guild_id, self.clone_id, self.actor_id = target_id, action, guild_id, clone_id, actor_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.actor_id or not await _allowed(interaction):
            await interaction.response.send_message("Only the administrator who opened this confirmation can use it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.action == "remove":
            row = await mod.remove_warn(self.target_id, self.guild_id)
            if row:
                action, reason = "unwarn", f"Removed warning #{row['id']}"
                result = f"Removed warning **#{row['id']}**. {row['remaining']} warning(s) remain."
            else:
                action, reason = "unwarn", "No warning available to remove"
                result = "There are no warnings to remove."
        else:
            removed = await mod.clear_warns_count(self.target_id, self.guild_id)
            action, reason = "unwarn", f"Cleared {removed} warning(s)"
            result = f"Cleared **{removed}** warning(s)."
        await modx.log_action(self.guild_id, action, interaction.user.id, target_user_id=self.target_id, reason=reason)
        member = interaction.guild.get_member(self.target_id)
        mention = member.mention if member else f"<@{self.target_id}>"
        await interaction.response.edit_message(content=f"✅ {result}\nMember: {mention}", view=None)
        await interaction.followup.send(view=build_warn_panel(interaction.guild, self.clone_id, self.target_id), ephemeral=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled. No warning changes were made.", view=None)

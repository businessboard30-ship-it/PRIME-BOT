# path: discord_bot/cogs/_views_scan.py
"""Punishment buttons shown under a /messages user-scan report when messages were flagged.

Only the person who ran the scan can press them, each button re-checks the Discord permission it needs at click
time, and kick asks for a second confirm. Nothing here bans.
"""
import logging

import discord

logger = logging.getLogger(__name__)
TIMEOUT_MINUTES = 60


class ScanActionView(discord.ui.View):
    def __init__(self, cog, invoker_id: int, member: discord.Member, channel, flagged_ids, summary: str):
        super().__init__(timeout=300)
        self.cog, self.invoker_id, self.member, self.channel = cog, invoker_id, member, channel
        self.flagged_ids, self.reason = list(flagged_ids), f"Flagged by AI message scan: {summary}"[:400]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message("Only the person who ran this scan can use these buttons.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

    def _has(self, interaction, perm: str) -> bool:
        from discord_bot.cogs.moderation import _require_perm
        return _require_perm(interaction, perm)

    @discord.ui.button(label="Delete flagged", emoji="\U0001f9f9", style=discord.ButtonStyle.secondary)
    async def delete_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        if not self._has(interaction, "manage_messages"):
            await interaction.followup.send("You need the **Manage Messages** permission to do that.", ephemeral=True)
            return
        done = 0
        for mid in self.flagged_ids:
            try:
                await self.channel.get_partial_message(mid).delete()
                done += 1
            except discord.NotFound:
                pass
            except discord.Forbidden:
                await interaction.followup.send("\u26a0\ufe0f I can't delete messages in that channel.", ephemeral=True)
                return
            except discord.HTTPException:
                logger.warning("scan delete failed for %s", mid)
        button.disabled = True
        await interaction.followup.send(f"\U0001f9f9 Deleted {done} flagged message(s) from {self.member.mention}.", ephemeral=True)
        try:
            await interaction.edit_original_response(view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Warn", emoji="\U0001f4db", style=discord.ButtonStyle.primary)
    async def warn_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await self.cog.ai_warn(interaction, self.member, self.reason)

    @discord.ui.button(label=f"Timeout {TIMEOUT_MINUTES}m", emoji="\U0001f910", style=discord.ButtonStyle.danger)
    async def timeout_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await self.cog.ai_timeout(interaction, self.member, TIMEOUT_MINUTES, self.reason)

    @discord.ui.button(label="Kick", emoji="\U0001f97e", style=discord.ButtonStyle.danger)
    async def kick_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._has(interaction, "kick_members"):
            await interaction.response.send_message("You need the **Kick Members** permission to do that.", ephemeral=True)
            return
        from discord_bot.cogs._views_moderation import ConfirmActionView
        view = ConfirmActionView(interaction.user.id, lambda ci: self.cog._do_kick(ci, self.member, self.reason), confirm_label="Kick")
        await interaction.response.send_message(f"\u26a0\ufe0f Kick {self.member.mention}?", view=view, ephemeral=True)

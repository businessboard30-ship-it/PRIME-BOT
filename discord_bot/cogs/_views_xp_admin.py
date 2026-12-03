# path: discord_bot/cogs/_views_xp_admin.py

"""
/xp: one Components V2 panel for admins to set a member's level, set their total XP, or reduce it, with the level-reward
roles kept in step. Opened by the /xp command and by the "Adjust XP" button on /leaderboard.

Everything happens inside the panel (member picker, action dropdown, one number box, role-sync toggle, preview, Apply), so the
command itself has no options. Needs Manage Server, checked when it opens and again on every click. Premium servers only: other servers get the Premium pay options instead. The math and the role
diff live in modules/xp_admin.py. Changes are written straight to discord_xp: no level-up card, no pings.
"""

import asyncio
import logging
from typing import Optional

import discord

from database import db
from modules import xp_admin as xa

logger = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()
DENIED = "You need the **Manage Server** permission to adjust XP."


def _can_adjust(interaction: discord.Interaction) -> bool:
    perms = getattr(interaction, "permissions", None)
    return bool(perms and (perms.manage_guild or perms.administrator))


async def _resolve_member(guild: discord.Guild, user) -> Optional[discord.Member]:
    if isinstance(user, discord.Member):
        return user
    member = guild.get_member(user.id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user.id)
    except discord.HTTPException:
        return None


async def open_xp_admin(interaction: discord.Interaction, clone_id, member: Optional[discord.Member] = None) -> None:
    """Sends the panel (ephemeral). Shared by the /xp command and the leaderboard's Adjust XP button."""
    if interaction.guild is None:
        return await _reply(interaction, "This only works inside a server.")
    if not _can_adjust(interaction):
        return await _reply(interaction, DENIED)
    if not await db.is_guild_premium_active(interaction.guild.id, clone_id):
        # Level admin is a Premium feature: show the pay options (anyone in the server can unlock Premium for it).
        from discord_bot.cogs._views_premium import send_premium_pitch
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        return await send_premium_pitch(interaction, interaction.guild.id, clone_id)
    view = XPAdminView(interaction.user.id, interaction.guild, clone_id, member)
    await view.refresh_stats()
    await _reply(interaction, view=view)


async def _reply(interaction: discord.Interaction, text: Optional[str] = None, view=None) -> None:
    kwargs = {"ephemeral": True}
    if view is not None:
        kwargs["view"] = view
    else:
        kwargs["content"] = text
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


class _MemberSelect(discord.ui.UserSelect):
    def __init__(self, panel: "XPAdminView"):
        super().__init__(placeholder="Pick a member", min_values=1, max_values=1,
                         default_values=[panel.member] if panel.member else [])
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        member = await _resolve_member(self.panel.guild, self.values[0])
        if member is None:
            return await interaction.response.send_message("I can't find that person in this server.", ephemeral=True)
        if member.bot:
            return await interaction.response.send_message("Bots don't earn XP.", ephemeral=True)
        self.panel.member = member
        await self.panel.refresh_stats()
        await interaction.response.edit_message(view=self.panel.render())


class _ActionSelect(discord.ui.Select):
    def __init__(self, panel: "XPAdminView"):
        super().__init__(placeholder="What do you want to do?", min_values=1, max_values=1, options=[
            discord.SelectOption(label="Set level", value="level", emoji="🎚️", default=panel.mode == "level",
                                 description="Put them at exactly this level"),
            discord.SelectOption(label="Set total XP", value="xp", emoji="🧮", default=panel.mode == "xp",
                                 description="Put their XP at exactly this number"),
            discord.SelectOption(label="Reduce XP", value="reduce", emoji="➖", default=panel.mode == "reduce",
                                 description="Take this much XP off"),
            discord.SelectOption(label="Add XP", value="add", emoji="➕", default=panel.mode == "add",
                                 description="Give them this much extra XP"),
            discord.SelectOption(label="Reset member to 0", value="reset", emoji="♻️", default=panel.mode == "reset",
                                 description="Back to level 0 with no XP"),
        ])
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        self.panel.mode = self.values[0]
        self.panel.amount = None                       # a number typed for another action no longer applies
        await interaction.response.edit_message(view=self.panel.render())


class _AmountModal(discord.ui.Modal):
    def __init__(self, panel: "XPAdminView"):
        super().__init__(title=xa.MODE_LABELS[panel.mode], timeout=300)
        self.panel = panel
        self.box = discord.ui.TextInput(label=xa.MODE_AMOUNT_LABELS[panel.mode], placeholder="Numbers only",
                                        required=True, max_length=10,
                                        default=str(panel.amount) if panel.amount is not None else None)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        if not _can_adjust(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        amount = xa.parse_amount(self.box.value)
        problem = xa.validate_amount(self.panel.mode, amount)
        if problem:
            return await interaction.response.send_message(f"❌ {problem}", ephemeral=True)
        self.panel.amount = amount
        await interaction.response.edit_message(view=self.panel.render())


class XPAdminView(discord.ui.LayoutView):
    def __init__(self, opener_id: int, guild: discord.Guild, clone_id, member: Optional[discord.Member] = None):
        super().__init__(timeout=600)
        self.opener_id = opener_id
        self.guild = guild
        self.clone_id = clone_id
        self.member = member
        self.mode = "level"
        self.amount: Optional[int] = None
        self.sync_roles = True
        self.cur_xp = 0
        self.cur_level = 0
        self.render()

    async def refresh_stats(self) -> None:
        if self.member is None:
            self.cur_xp = self.cur_level = 0
        else:
            row = await db.get_xp(self.guild.id, self.member.id, clone_id=self.clone_id)
            self.cur_xp = int(row["total_xp"])
            self.cur_level = xa.compute_level(self.cur_xp)
        self.render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opener_id:
            await interaction.response.send_message("This panel belongs to the admin who opened it. Use **/xp** for your own.",
                                                    ephemeral=True)
            return False
        if not _can_adjust(interaction):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return False
        return True

    # -- what Apply would do (recomputed from the database on Apply, never trusted from the screen) --
    def _ready(self) -> bool:
        return self.member is not None and xa.validate_amount(self.mode, self.amount) is None

    async def _role_diff(self, new_level: int):
        rows = await db.get_level_roles(self.guild.id, clone_id=self.clone_id)
        existing = {r.id for r in self.guild.roles}
        return xa.roles_to_change(rows, [r.id for r in self.member.roles], new_level, existing)

    def render(self) -> "XPAdminView":
        self.clear_items()
        box = discord.ui.Container(accent_colour=discord.Color.orange())
        box.add_item(discord.ui.TextDisplay("## ⚙️ XP settings\nAdjust one member below, or reset the whole server at the bottom."))
        if self.member is None:
            box.add_item(discord.ui.TextDisplay("Pick a member, choose what to do, then enter the number."))
        else:
            line = f"**{self.member.display_name}** is level **{self.cur_level}** with {self.cur_xp:,} XP."
            if self._ready():
                new_xp, new_level = xa.plan_change(self.cur_xp, self.mode, self.amount)
                line = (f"**{self.member.display_name}**\nNow: level **{self.cur_level}** · {self.cur_xp:,} XP\n"
                        f"After: level **{new_level}** · {new_xp:,} XP"
                        + ("\n-# Nothing would change." if new_xp == self.cur_xp else "")
                        + ("\nRoles: will be synced to the new level" if self.sync_roles else "\nRoles: left as they are"))
            box.add_item(discord.ui.TextDisplay(line))
            if self.amount is not None and not self._ready():
                box.add_item(discord.ui.TextDisplay(f"-# ❌ {xa.validate_amount(self.mode, self.amount)}"))
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.ActionRow(_MemberSelect(self)))
        box.add_item(discord.ui.ActionRow(_ActionSelect(self)))

        amount_btn = discord.ui.Button(
            disabled=self.mode in xa.NO_AMOUNT_MODES,
            label=(f"{xa.MODE_AMOUNT_LABELS[self.mode]}: {self.amount:,}" if self.amount is not None
                   else f"Enter: {xa.MODE_AMOUNT_LABELS[self.mode].lower()}"),
            emoji="🔢", style=discord.ButtonStyle.primary)
        amount_btn.callback = self._on_amount
        sync_btn = discord.ui.Button(label="Level roles: sync" if self.sync_roles else "Level roles: leave",
                                     emoji="🏷️", style=discord.ButtonStyle.success if self.sync_roles
                                     else discord.ButtonStyle.secondary)
        sync_btn.callback = self._on_sync
        apply_btn = discord.ui.Button(label="Apply", emoji="✅", style=discord.ButtonStyle.danger,
                                      disabled=not self._ready())
        apply_btn.callback = self._on_apply
        cancel_btn = discord.ui.Button(label="Close", style=discord.ButtonStyle.secondary)
        cancel_btn.callback = self._on_close
        box.add_item(discord.ui.ActionRow(amount_btn, sync_btn, apply_btn, cancel_btn))
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.TextDisplay("**Whole server**\n-# Sets everyone's XP and level to 0. Asks you to confirm first."))
        reset_all = discord.ui.Button(label="Reset everyone's XP", emoji="🧨", style=discord.ButtonStyle.danger)
        reset_all.callback = self._on_reset_all
        box.add_item(discord.ui.ActionRow(reset_all))
        self.add_item(box)
        return self

    async def _on_reset_all(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=ResetAllConfirmView(self))

    async def _on_amount(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_AmountModal(self))

    async def _on_sync(self, interaction: discord.Interaction):
        self.sync_roles = not self.sync_roles
        await interaction.response.edit_message(view=self.render())

    async def _on_close(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(view=_done_view("Closed. Nothing was changed.", discord.Color.dark_grey()))

    async def on_timeout(self) -> None:
        self.stop()

    async def _on_apply(self, interaction: discord.Interaction):
        if not self._ready():
            return await interaction.response.send_message("Pick a member and enter a valid number first.", ephemeral=True)
        await interaction.response.defer()
        member = self.member
        before = await db.get_xp(self.guild.id, member.id, clone_id=self.clone_id)      # fresh: they may have chatted since
        old_xp = int(before["total_xp"])
        new_xp, new_level = xa.plan_change(old_xp, self.mode, self.amount)
        old_level = xa.compute_level(old_xp)
        await db.set_xp(self.guild.id, member.id, new_xp, new_level, clone_id=self.clone_id)

        added = removed = failed = 0
        if self.sync_roles:
            fresh = await _resolve_member(self.guild, member) or member
            self.member = member = fresh
            add_ids, remove_ids = await self._role_diff(new_level)
            reason = f"/xp by {interaction.user} ({interaction.user.id}): level {old_level} -> {new_level}"
            for rid, adding in [(i, False) for i in remove_ids] + [(i, True) for i in add_ids]:
                role = self.guild.get_role(rid)
                if role is None:
                    continue
                try:
                    await (member.add_roles(role, reason=reason) if adding else member.remove_roles(role, reason=reason))
                    added += adding
                    removed += not adding
                except discord.HTTPException:           # Forbidden: the role is above mine. Count it and tell the admin.
                    failed += 1
        logger.info("[xp-admin] guild=%s clone=%s by=%s target=%s %s %s: xp %s->%s level %s->%s roles +%s -%s failed %s",
                    self.guild.id, self.clone_id, interaction.user.id, member.id, self.mode, self.amount,
                    old_xp, new_xp, old_level, new_level, added, removed, failed)
        await _post_mod_log(interaction, member, self.mode, self.amount, old_xp, old_level, new_xp, new_level)

        text = (f"✅ **{member.display_name}** is now level **{new_level}** with {new_xp:,} XP "
                f"(was level {old_level}, {old_xp:,} XP).")
        if self.sync_roles:
            text += f"\nLevel roles: {removed} removed, {added} added."
            if failed:
                text += (f"\n⚠️ I couldn't change {failed} role{'s' if failed != 1 else ''}: they sit above my highest role. "
                         "Move my role higher in Server Settings > Roles.")
        self.stop()
        await interaction.edit_original_response(view=_done_view(text, discord.Color.green()))


class ResetAllConfirmView(discord.ui.LayoutView):
    """Second step for the whole-server reset: nothing is written until the red button is pressed here."""

    def __init__(self, panel: "XPAdminView"):
        super().__init__(timeout=120)
        self.panel = panel
        self.strip_roles = False
        self._render()

    def _render(self) -> None:
        self.clear_items()
        guild = self.panel.guild
        box = discord.ui.Container(accent_colour=discord.Color.red())
        box.add_item(discord.ui.TextDisplay(
            f"## 🧨 Reset everyone's XP in {discord.utils.escape_markdown(getattr(guild, 'name', 'this server'))}?\n"
            "Every member goes back to **level 0 with 0 XP**. The leaderboard empties. **This can't be undone.**\n"
            "-# Paid XP boosts are not touched."))
        roles = discord.ui.Button(
            label="Also remove level reward roles: " + ("yes" if self.strip_roles else "no"), emoji="🏷️",
            style=discord.ButtonStyle.success if self.strip_roles else discord.ButtonStyle.secondary)
        roles.callback = self._toggle
        go = discord.ui.Button(label="Yes, reset everyone", emoji="🧨", style=discord.ButtonStyle.danger)
        go.callback = self._confirm
        back = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        back.callback = self._cancel
        box.add_item(discord.ui.ActionRow(roles, go, back))
        self.add_item(box)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.panel.opener_id:
            await interaction.response.send_message("This belongs to the admin who opened it.", ephemeral=True)
            return False
        if not _can_adjust(interaction):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return False
        return True

    async def _toggle(self, interaction: discord.Interaction):
        self.strip_roles = not self.strip_roles
        self._render()
        await interaction.response.edit_message(view=self)

    async def _cancel(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=self.panel.render())

    async def on_timeout(self) -> None:
        self.stop()

    async def _confirm(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild, clone_id = self.panel.guild, self.panel.clone_id
        count = await db.reset_guild_xp(guild.id, clone_id=clone_id)
        logger.info("[xp-admin] guild=%s clone=%s by=%s RESET EVERYONE: %s member(s), strip_roles=%s",
                    guild.id, clone_id, interaction.user.id, count, self.strip_roles)
        await _post_reset_all_log(interaction, count, self.strip_roles)
        text = f"✅ Reset XP for **{count:,}** member{'s' if count != 1 else ''}. Everyone is back at level 0."
        self.stop()
        if self.strip_roles:
            text += "\n🏷️ Removing level reward roles now; I'll message here when that's done."
        await interaction.edit_original_response(view=_done_view(text, discord.Color.green()))
        if self.strip_roles:
            asyncio.create_task(_strip_level_roles(interaction, guild, clone_id))


async def _strip_level_roles(interaction: discord.Interaction, guild: discord.Guild, clone_id) -> None:
    """Background: take every level-reward role off everyone, slowly so Discord's rate limits aren't hit. Never raises."""
    removed = failed = 0
    try:
        rows = await db.get_level_roles(guild.id, clone_id=clone_id)
        reward_ids = {r["role_id"] for r in rows} & {r.id for r in guild.roles}
        for member in list(guild.members):
            mine = [r for r in member.roles if r.id in reward_ids]
            if not mine or member.bot:
                continue
            try:
                await member.remove_roles(*mine, reason=f"XP reset by {interaction.user} ({interaction.user.id})")
                removed += len(mine)
            except discord.HTTPException:
                failed += len(mine)
            await asyncio.sleep(0.5)
        msg = f"🏷️ Level reward roles: {removed:,} removed" + (f", {failed:,} could not be removed (my role is below them)." if failed else ".")
    except Exception:
        logger.warning("[xp-admin] role strip after reset failed", exc_info=True)
        msg = "🏷️ I couldn't finish removing the level reward roles. Check my permissions."
    try:
        await interaction.followup.send(msg, ephemeral=True)
    except Exception:
        logger.debug("[xp-admin] could not send the role strip result", exc_info=True)


async def _post_reset_all_log(interaction, count: int, strip_roles: bool) -> None:
    """Best effort: one embed in the server's mod-log channel when it is set up and the moderation category is on."""
    try:
        config = await db.get_automod_config(interaction.guild.id, clone_id=getattr(interaction.client, "clone_id", None))
        if not config.get("log_channel_id") or not config.get("log_moderation_enabled"):
            return
        channel = interaction.guild.get_channel(int(config["log_channel_id"]))
        if channel is None:
            return
        embed = discord.Embed(title="🧨 XP reset for everyone", colour=discord.Color.red())
        embed.add_field(name="By", value=interaction.user.mention, inline=True)
        embed.add_field(name="Members reset", value=f"{count:,}", inline=True)
        embed.add_field(name="Level roles removed", value="yes" if strip_roles else "no", inline=True)
        await channel.send(embed=embed, allowed_mentions=NO_PINGS)
    except Exception:
        logger.warning("[xp-admin] could not post the reset log entry", exc_info=True)


def _done_view(text: str, colour: discord.Color) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=colour)
    box.add_item(discord.ui.TextDisplay(text))
    view.add_item(box)
    return view


async def _post_mod_log(interaction, member, mode, amount, old_xp, old_level, new_xp, new_level) -> None:
    """Best effort: one embed in the server's mod-log channel when it is set up and the moderation category is on."""
    try:
        config = await db.get_automod_config(interaction.guild.id, clone_id=getattr(interaction.client, "clone_id", None))
        if not config.get("log_channel_id") or not config.get("log_moderation_enabled"):
            return
        channel = interaction.guild.get_channel(int(config["log_channel_id"]))
        if channel is None:
            return
        embed = discord.Embed(title="⚖️ XP adjusted", colour=discord.Color.orange())
        embed.add_field(name="Member", value=f"{member.mention} ({member.id})", inline=True)
        embed.add_field(name="By", value=f"{interaction.user.mention}", inline=True)
        embed.add_field(name="Action", value=(f"{xa.MODE_LABELS[mode]}: {amount:,}" if amount is not None else xa.MODE_LABELS[mode]), inline=False)
        embed.add_field(name="Before", value=f"Level {old_level} · {old_xp:,} XP", inline=True)
        embed.add_field(name="After", value=f"Level {new_level} · {new_xp:,} XP", inline=True)
        await channel.send(embed=embed, allowed_mentions=NO_PINGS)
    except Exception:
        logger.warning("[xp-admin] could not post the mod-log entry", exc_info=True)

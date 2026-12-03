"""Owner gift panel (Premium): free level-ups and XP boosts for members.
Opened from the leaderboard ("🎁 Gift") and Server Panel > Leveling. Owner only."""
from __future__ import annotations

import logging

import discord

import config
from database import db
from modules import premium_gifts as pg

logger = logging.getLogger(__name__)

LEVEL_CHOICES = [1, 5, 10, 25, 50, 100]
BOOST_CHOICES = [(1.5, 1), (2.0, 1), (2.0, 7), (3.0, 7), (5.0, 7), (5.0, 14), (5.0, 30)]


async def open_gift_panel(interaction: discord.Interaction, clone_id=None):
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message("Use this in a server.", ephemeral=True)
    if not await db.is_guild_premium_active(guild.id, clone_id):
        # Not premium: whoever taps gets the pay options (anyone can unlock Premium for the server), owner or not.
        from discord_bot.cogs._views_premium import send_premium_pitch
        await interaction.response.defer(ephemeral=True)
        return await send_premium_pitch(interaction, guild.id, clone_id)
    if interaction.user.id != guild.owner_id:
        return await interaction.response.send_message(
            "🎁 Only the **server owner** can gift levels and boosts.", ephemeral=True)
    view = await GiftPanel.create(guild, clone_id)
    await interaction.response.send_message(view=view, ephemeral=True)


class GiftPanel(discord.ui.LayoutView):
    def __init__(self, guild, clone_id, used: dict, history: list):
        super().__init__(timeout=300)
        self.guild, self.clone_id = guild, clone_id
        self.recipient = None
        self.kind_value = None
        self._used, self._history = used, history
        self._build()

    @classmethod
    async def create(cls, guild, clone_id):
        used = await pg.usage(guild.id, clone_id)
        hist = await pg.recent(guild.id, clone_id, 5)
        return cls(guild, clone_id, used, hist)

    def _lines(self) -> str:
        u = self._used
        out = [
            "### 🎁 Gift levels & boosts",
            "Free for Premium servers — gifts can't be sold, traded or refunded.",
            f"-# This month: **{u['levels']}/{config.GIFT_GUILD_LEVELS_PER_30D}** levels · "
            f"**{u['boosts']}/{config.GIFT_GUILD_BOOSTS_PER_30D}** boosts (rolling 30 days)",
            f"-# Limits: up to {config.GIFT_MAX_LEVELS_PER_GIFT} levels or {config.GIFT_MAX_BOOST_MULTIPLIER:g}x for "
            f"{config.GIFT_MAX_BOOST_DAYS} days per gift · "
            f"{config.GIFT_RECIPIENT_COOLDOWN_DAYS} days" if config.GIFT_RECIPIENT_COOLDOWN_DAYS else "no per-member cooldown",
            f"**Member:** {self.recipient.mention if self.recipient else '*pick below*'}",
        ]
        if self._history:
            out.append("**Recent gifts**")
            for g in self._history:
                out.append(f"• <@{g['recipient_id']}> — {pg.label_for(g['kind'], g['amount'], g['duration_days'])} "
                           f"<t:{int(g['created_at'].timestamp())}:R>")
        return "\n".join(out)

    def _build(self):
        self.clear_items()
        box = discord.ui.Container(accent_colour=discord.Color.gold())
        box.add_item(discord.ui.TextDisplay(self._lines()))
        user_sel = discord.ui.UserSelect(placeholder="Pick a member", min_values=1, max_values=1)
        user_sel.callback = self._pick_user
        box.add_item(discord.ui.ActionRow(user_sel))
        opts = [discord.SelectOption(label=pg.label_for("levels", n), value=f"levels:{n}:0", emoji="⬆️")
                for n in LEVEL_CHOICES if n <= config.GIFT_MAX_LEVELS_PER_GIFT]
        opts += [discord.SelectOption(label=pg.label_for("boost", m, d), value=f"boost:{m}:{d}", emoji="⚡")
                 for m, d in BOOST_CHOICES
                 if m <= config.GIFT_MAX_BOOST_MULTIPLIER and d <= config.GIFT_MAX_BOOST_DAYS]
        gift_sel = discord.ui.Select(placeholder="Choose the gift", options=opts[:25])
        gift_sel.callback = self._pick_gift
        box.add_item(discord.ui.ActionRow(gift_sel))
        send = discord.ui.Button(label="Send gift", emoji="🎁", style=discord.ButtonStyle.success,
                                 disabled=not (self.recipient and self.kind_value))
        send.callback = self._send
        box.add_item(discord.ui.ActionRow(send))
        self.add_item(box)

    async def _guard(self, interaction) -> bool:
        if interaction.user.id != self.guild.owner_id:
            await interaction.response.send_message("Only the server owner can gift.", ephemeral=True)
            return False
        return True

    async def _pick_user(self, interaction):
        if not await self._guard(interaction):
            return
        self.recipient = interaction.data and interaction.guild.get_member(int(interaction.data["values"][0])) \
            or None
        if self.recipient is None:
            return await interaction.response.send_message("That member isn't in this server.", ephemeral=True)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _pick_gift(self, interaction):
        if not await self._guard(interaction):
            return
        self.kind_value = interaction.data["values"][0]
        self._build()
        await interaction.response.edit_message(view=self)

    async def _send(self, interaction):
        if not await self._guard(interaction):
            return
        kind, amount, days = self.kind_value.split(":")
        await interaction.response.defer(ephemeral=True)
        ok, msg = await pg.grant(self.guild, interaction.user.id, self.recipient, kind, float(amount), int(days),
                                 clone_id=self.clone_id, source="owner")
        if ok:
            self.kind_value = None
            self._used = await pg.usage(self.guild.id, self.clone_id)
            self._history = await pg.recent(self.guild.id, self.clone_id, 5)
            self._build()
            await interaction.edit_original_response(view=self)
        await interaction.followup.send(("✅ " if ok else "❌ ") + msg, ephemeral=True)

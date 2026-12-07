# path: discord_bot/cogs/_views_bot_builder.py

"""
The leaderboard's Settings button opens this hub (ephemeral, Components V2):

  ⚙️ Settings    [🛠️ Build your own bot]   [⚡ XP admin (admins)]

"Build your own bot" lets anyone pick up to 3 functions for a bot of their own (rules in modules/bot_builder.py). Phase 1 saves the
picks on an order; secure checkout and the secure token page come next, so the checkout button is shown but locked.
Custom ids carry the clone, so panels keep working after a restart.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

import discord

from database import db

from modules import bot_builder as bb
from modules import bot_builder_store as store
from modules import bot_builder_pitch as pitch

logger = logging.getLogger(__name__)

DB_WAIT_SECONDS = 8      # never let a slow database hold a click: Discord drops a button that isn't answered within 3 seconds


def dashboard_link_view(text: str, label: str = "Open the dashboard") -> discord.ui.LayoutView:
    """An ephemeral note with ONE link button to the web dashboard's My bots page (the whole order happens there, behind Discord sign-in)."""
    import config
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.green())
    box.add_item(discord.ui.TextDisplay(text))
    box.add_item(discord.ui.ActionRow(discord.ui.Button(
        label=label, emoji="🛠️", style=discord.ButtonStyle.link, url=f"{config.DASH_PAGES_URL.rstrip('/')}/#/bots"),
        discord.ui.Button(label="Details and FAQ", emoji="📖", style=discord.ButtonStyle.link, url=pitch.faq_url())))
    view.add_item(box)
    return view



def _clone_part(clone_id) -> str:
    return "-" if clone_id is None else str(clone_id)


def _clone_from(part: str):
    return None if part == "-" else int(part)


def hub_view(clone_id, guild_id: int, show_premium: bool = False) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.blurple())
    box.add_item(discord.ui.TextDisplay(
        "## 🛠️ Build Bot\n"
        "🛠️ **Build your own bot**: your own Discord bot made from PRIME BOT's modules.\n"
        "⚡ **XP admin**: reset or adjust XP (needs Manage Server)."))
    row = discord.ui.ActionRow(BuilderOpenButton(clone_id), XPAdminButton(clone_id))
    if show_premium:
        row.add_item(SettingsPremiumButton(guild_id, clone_id))
    box.add_item(row)
    view.add_item(box)
    return view


def builder_view(clone_id, picks, note: Optional[str] = None) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.green())
    box.add_item(discord.ui.TextDisplay(f"## 🛠️ Build your own bot\n{bb.terms_text()}"))
    box.add_item(discord.ui.Separator())
    box.add_item(discord.ui.TextDisplay(bb.summary_text(picks) + (f"\n{note}" if note else "")))
    box.add_item(discord.ui.ActionRow(BuilderFunctionSelect(clone_id, picks)))
    box.add_item(discord.ui.ActionRow(BuilderContinueButton(clone_id, disabled=not picks)))
    view.add_item(box)
    return view


async def open_settings_hub(interaction: discord.Interaction, clone_id) -> None:
    """The leaderboard Settings button: open the hub for whoever tapped it. Acknowledges FIRST, then looks things up."""
    await interaction.response.defer(ephemeral=True)
    is_premium = False
    if interaction.guild:
        try:
            is_premium = await asyncio.wait_for(db.is_guild_premium_active(interaction.guild.id, clone_id), DB_WAIT_SECONDS)
        except Exception:
            logger.warning('[settings] premium status lookup failed', exc_info=True)
    await interaction.followup.send(
        view=hub_view(clone_id, interaction.guild.id if interaction.guild else 0,
                      show_premium=bool(interaction.guild and not is_premium)),
        ephemeral=True,
    )


async def send_pitch(interaction: discord.Interaction, answered: bool = False) -> None:
    """The Build Bot pitch (heading, price, rules) with the dashboard and website buttons. answered=True when the click was already deferred."""
    view = dashboard_link_view(
        pitch.pitch_text() + "\n\nOpen the dashboard to pick your functions, add your bot token and pay. "
        "You sign in with Discord, so nothing secret goes through this chat.", label="Build my bot")
    if answered:
        await interaction.followup.send(view=view, ephemeral=True)
    else:
        await interaction.response.send_message(view=view, ephemeral=True)


class BuilderOpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^bb:open:(-|\d+)$"):
    def __init__(self, clone_id):
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Build Bot", emoji="🛠️", style=discord.ButtonStyle.success,
            custom_id=f"bb:open:{_clone_part(clone_id)}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(_clone_from(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        # No database work here, so it can never time out: the whole order (pick, bot token, payment) is on the web dashboard.
        await send_pitch(interaction)


class BuilderContinueButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^bb:go:(-|\d+)$"):
    def __init__(self, clone_id, disabled: bool = False):
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Continue", emoji="🔒", style=discord.ButtonStyle.primary, disabled=disabled,
            custom_id=f"bb:go:{_clone_part(clone_id)}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(_clone_from(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        # Old panels may still show this button: send them to the dashboard, which carries on from the saved picks.
        await interaction.response.send_message(view=dashboard_link_view(
            "Continue in the dashboard: add your bot token and pay. You sign in with Discord. **Never send your token in Discord.**"), ephemeral=True)


class XPAdminButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^bb:xp:(-|\d+)$"):
    def __init__(self, clone_id):
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="XP admin", emoji="⚡", style=discord.ButtonStyle.secondary,
            custom_id=f"bb:xp:{_clone_part(clone_id)}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(_clone_from(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_xp_admin import open_xp_admin     # checks Manage Server and Premium itself
        await open_xp_admin(interaction, self.clone_id)
 

class SettingsPremiumButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"^bb:premium:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Go Premium", emoji="💎", style=discord.ButtonStyle.primary,
            custom_id=f"bb:premium:{guild_id}:{_clone_part(clone_id)}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_premium import send_premium_pitch
        await interaction.response.defer(ephemeral=True)
        await send_premium_pitch(interaction, self.guild_id, self.clone_id)


class BuilderFunctionSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"^bb:fn:(-|\d+)$"):
    def __init__(self, clone_id, picks=()):
        self.clone_id = clone_id
        super().__init__(discord.ui.Select(
            placeholder=f"Pick up to {bb.MAX_FUNCTIONS} functions",
            min_values=1, max_values=bb.MAX_FUNCTIONS,
            custom_id=f"bb:fn:{_clone_part(clone_id)}",
            options=[discord.SelectOption(label=f.label, value=f.key, emoji=f.emoji, description=f.blurb[:100],
                                          default=(f.key in picks)) for f in bb.FUNCTIONS.values()]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(_clone_from(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()                       # acknowledge first; the save below may be slow
        guild_id = interaction.guild.id if interaction.guild else None
        try:
            order = await asyncio.wait_for(
                store.save_functions(interaction.user.id, self.item.values, guild_id, self.clone_id), DB_WAIT_SECONDS)
        except ValueError as e:
            return await interaction.followup.send(str(e), ephemeral=True)
        except Exception:
            logger.warning("[bot-builder] couldn't save the picks", exc_info=True)
            return await interaction.followup.send("I couldn't save that right now. Try again in a moment.", ephemeral=True)
        await interaction.edit_original_response(view=builder_view(self.clone_id, list(order["functions"]), "✅ Saved."))


DYNAMIC_ITEMS = (BuilderOpenButton, XPAdminButton, BuilderFunctionSelect, BuilderContinueButton, SettingsPremiumButton)

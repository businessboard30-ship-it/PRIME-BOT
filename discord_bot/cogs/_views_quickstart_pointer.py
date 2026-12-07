# path: discord_bot/cogs/_views_quickstart_pointer.py

"""
Compact quick-start message (replaces the long paged join DM as the default).

One short line pointing at the Server Owners Panel plus a few buttons:

* Open server panel  - opens the panel (same screen as /serversetup). Works
  where there is a server (the /start reply and the in-server copy). In a DM
  there is no server to open it in, so the DM gets a "Go to server" link
  button instead and this button only explains where to run /serversetup.
* Full setup guide   - swaps this same message into the old long guide
  (build_join_dm_view), so nothing from the old DM is lost.
* DM me the guide    - sends the full combined join DM (the same one sent on
  join) to the clicker's DMs. Server copy only; a DM already is a DM.

DynamicItem buttons, like the rest of the join DM: they survive restarts and
never time out. guild_id/clone_id live in the custom_id. Imports from
_views_join_dm and _views_server_panel are lazy to avoid circular imports.
"""

import re
import logging

import discord

logger = logging.getLogger(__name__)

TITLE = "🚀 Thanks for adding me!"


def _clone_part(clone_id) -> str:
    return "-" if clone_id is None else str(clone_id)


def _parse(match: "re.Match"):
    clone_part = match.group(2)
    return int(match.group(1)), (None if clone_part == "-" else int(clone_part))


def pointer_text(guild_name: str) -> str:
    return (f"## {TITLE}\n"
            f"Set up **{guild_name or 'your server'}** from one place: run `/serversetup` in your server.")


class OpenPanelButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_panel:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Open server panel", style=discord.ButtonStyle.primary, emoji="🛠️",
            custom_id=f"join_dm_panel:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _parse(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Open your server and run `/serversetup` there to open the panel.", ephemeral=True)
            return
        if interaction.guild.id != self.guild_id:
            await interaction.response.send_message(
                "This button belongs to a different server. Run `/serversetup` here instead.", ephemeral=True)
            return
        from discord_bot.cogs._views_server_panel import open_home
        await open_home(interaction)


class FullGuideButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_full:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Full setup guide", style=discord.ButtonStyle.secondary, emoji="📖",
            custom_id=f"join_dm_full:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _parse(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        # Defer first: the rebuild below reads the database.
        await interaction.response.defer()
        from discord_bot.cogs._views_join_dm import (
            FEATURE_TOGGLES, _enabled_feature_keys, _build_main_join_dm_parts, _fresh_ad_for_join_dm,
            _offer_state_from_message, build_join_dm_view,
        )
        guild = interaction.client.get_guild(self.guild_id)
        enabled = await _enabled_feature_keys(self.guild_id, self.clone_id)
        intro, title, notices = await _build_main_join_dm_parts(interaction.client, self.guild_id, self.clone_id)
        fresh_ad = await _fresh_ad_for_join_dm(interaction.client)
        view = build_join_dm_view(
            self.guild_id, clone_id=self.clone_id, feature_keys=list(FEATURE_TOGGLES.keys()), page=0,
            intro=intro, title=title, notices=notices, enabled_keys=enabled,
            guild_name=guild.name if guild else None,
            join_offer=_offer_state_from_message(interaction.message), fresh_ad=fresh_ad,
        )
        await interaction.edit_original_response(view=view)


class DmGuideButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_sendguide:(\d+):(-|\d+)$"):
    """Sends the full combined join DM to the clicker's own DMs."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="DM me the full guide", style=discord.ButtonStyle.secondary, emoji="📩",
            custom_id=f"join_dm_sendguide:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _parse(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or guild.id != self.guild_id:
            await interaction.response.send_message(
                "Run `/start` in your server and tap this button there.", ephemeral=True)
            return
        perms = getattr(interaction, "permissions", None)
        if not (getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False)
                or guild.owner_id == interaction.user.id):
            await interaction.response.send_message(
                "You need the **Manage Server** permission for this.", ephemeral=True)
            return
        # Defer first: building the guide reads the database.
        await interaction.response.defer(ephemeral=True)
        client = interaction.client
        try:
            content = await client._build_join_dm_content(guild, self.clone_id)
            view = await client._build_join_dm_view(guild, self.clone_id, content, dm=True, compact=False)
            await interaction.user.send(view=view)
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "I couldn't DM you. Open your DM settings for this server, or tap **Full setup guide** instead.",
                ephemeral=True)
            return
        except Exception:
            logger.exception("[join-dm] DM guide failed for guild %s", self.guild_id)
            await interaction.followup.send("Something went wrong sending the guide.", ephemeral=True)
            return
        await interaction.followup.send("📩 Sent. Check your DMs.", ephemeral=True)


class QuickstartPointerView(discord.ui.LayoutView):
    """The short quick-start message. `dm=True` swaps the panel button for a
    "Go to server" link (a DM has no server to open the panel in)."""

    def __init__(self, guild_id: int, clone_id=None, guild_name: str = None, jump_url: str = None,
                 dm: bool = False, join_offer: dict = None):
        super().__init__(timeout=None)
        container = discord.ui.Container(accent_colour=discord.Color.blurple())
        container.add_item(discord.ui.TextDisplay(pointer_text(guild_name)))

        if join_offer and join_offer.get("show_invite"):
            from discord_bot.cogs._views_join_dm import _JoinOfferInviteButton
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(
                f"One more thing about **{guild_name or 'your server'}**: I keep a private admin registry "
                "of servers I'm in (only my bot owner sees it) and it's more useful with an invite link on "
                "file. I'd need to create a fresh one. Only allow this if you're OK with that; everything "
                "else works the same either way."
            ))
            container.add_item(discord.ui.ActionRow(
                _JoinOfferInviteButton("allow", guild_id, clone_id),
                _JoinOfferInviteButton("decline", guild_id, clone_id),
            ))

        buttons: list = []
        if dm:
            if jump_url:
                buttons.append(discord.ui.Button(label="Go to server", style=discord.ButtonStyle.link, url=jump_url))
        else:
            buttons.append(OpenPanelButton(guild_id, clone_id))
        buttons.append(FullGuideButton(guild_id, clone_id))
        if not dm:
            buttons.append(DmGuideButton(guild_id, clone_id))
        try:
            # Same persistent "Go Premium" button the join DM and the follow-up nudge carry: opens the Premium pitch for THIS
            # server (works from a DM or a channel, re-checks Manage Server on click). Best-effort: an upsell button must
            # never be able to break the quick-start message itself.
            from discord_bot.cogs._views_join_dm import _FeatureToggleButton
            buttons.append(_FeatureToggleButton("go_premium", guild_id, clone_id))
            buttons.append(_FeatureToggleButton("build_bot", guild_id, clone_id))
        except Exception:
            logger.debug("quick-start: Go Premium / Build Bot buttons skipped", exc_info=True)
        container.add_item(discord.ui.ActionRow(*buttons))
        self.add_item(container)


def _labelled(item, label: str):
    """A DynamicItem keeps its custom_id (that is what routes the click), so a clearer label for this message is safe."""
    item.item.label = label
    return item


class NudgeView(discord.ui.LayoutView):
    """The one-time follow-up DM for a server that hasn't set anything up. Same short text as before, now with the buttons
    that matter: the important setups (welcome, verification, tickets, honeypot), Go Premium, and the fun features (movies,
    memes, anime, confessions, counting, birthdays, cats). Every button is an existing persistent
    one that re-checks Manage Server on its own, so nothing new is trusted here."""

    def __init__(self, guild_id: int, clone_id=None, guild_name: str = None, jump_url: str = None):
        super().__init__(timeout=None)
        from discord_bot.cogs._views_join_dm import (
            _AnimeButton, _BirthdayButton, _CatButton, _ConfessionButton, _CountingButton, _FeatureToggleButton,
            _HoneypotButton, _MemeButton, _MovieButton,
        )
        box = discord.ui.Container(accent_colour=discord.Color.blurple())
        box.add_item(discord.ui.TextDisplay(
            f"## 🚀 Quick start\nQuick nudge: **{guild_name or 'your server'}** isn't set up yet. Totally optional.\n\n"
            "Run `/serversetup` in your server to open the panel, or tap a button below."))
        top = [discord.ui.Button(label="Go to server", style=discord.ButtonStyle.link, url=jump_url)] if jump_url else []
        box.add_item(discord.ui.ActionRow(*top, FullGuideButton(guild_id, clone_id)))
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.TextDisplay("**Important**"))
        box.add_item(discord.ui.ActionRow(
            _FeatureToggleButton("welcome", guild_id, clone_id),
            _FeatureToggleButton("verification", guild_id, clone_id),
            _FeatureToggleButton("tickets", guild_id, clone_id),
            _HoneypotButton(guild_id, clone_id)))
        box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.TextDisplay("**💎 Premium & fun**"))
        box.add_item(discord.ui.ActionRow(
            _FeatureToggleButton("go_premium", guild_id, clone_id),
            _labelled(_MovieButton(guild_id, clone_id), "Movies 💎"),
            _labelled(_MemeButton(guild_id, clone_id), "Memes"),
            _labelled(_AnimeButton(guild_id, clone_id), "Anime"),
            _FeatureToggleButton("build_bot", guild_id, clone_id)))
        box.add_item(discord.ui.ActionRow(
            _labelled(_ConfessionButton(guild_id, clone_id), "Confessions"),
            _labelled(_CountingButton(guild_id, clone_id), "Counting"),
            _labelled(_BirthdayButton(guild_id, clone_id), "Birthdays"),
            _labelled(_CatButton(guild_id, clone_id), "Cats")))
        self.add_item(box)


DYNAMIC_ITEMS = (OpenPanelButton, FullGuideButton, DmGuideButton)

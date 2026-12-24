# path: discord_bot/cogs/quickstart.py

"""
Quick-start DM — sent to the server owner when the bot joins a new guild,
pointing them at a handful of ready-to-use setup commands.

Deliberately restrained so this never turns into spam:
  - Sent ONCE on join (best-effort — a closed-DM owner is skipped silently,
    same as bot.py's existing _alert_owners_of_join).
  - Exactly ONE follow-up, days later (QUICKSTART_FOLLOWUP_DAYS), and only
    if the guild genuinely hasn't configured anything yet (checked against
    welcome/automod/starboard/ticket config — see _guild_has_any_setup).
  - After that follow-up fires (or is skipped because they did set
    something up), discord_quickstart_dm.followup_sent_at /
    followup_skipped is set and this guild is never looked at again by the
    daily loop. No recurring nagging, ever.

This is separate from welcome.py's own nudge (which is specifically about
turning on welcome cards) — this one is a broader "here's what this bot can
do" pointer covering several unrelated features in one message.
"""

from modules import quiet_rebuild
import logging
import config

import discord
from discord import app_commands
from discord.ext import commands, tasks

from database import db
from discord_bot.cogs.setup_channels import scan_missing_channels, build_suggestions_embed, SetupSuggestView
from utils.guild_owner import resolve_guild_owner

from modules import guild_activity as _rest

logger = logging.getLogger(__name__)

QUICKSTART_FOLLOWUP_DAYS = 3

# Kept short on purpose — a DM with 10 bullet points reads as a wall of
# text and gets skimmed or ignored. These five cover the most broadly
# useful, lowest-effort-to-set-up features; everything else is still
# there and discoverable via /help.
QUICKSTART_ITEMS = [
    ("👋", "Welcome messages", "/welcome setup", "Greet new members automatically in a channel of your choice."),
    ("🛡️", "Auto-moderation", "/automod setup", "Filter spam, invite links, and mass-mention raids."),
    ("🎭", "Self-roles", "/role setup", "Bulk-create popular roles (Announcements, Giveaways, etc.) and post a self-assign panel in one wizard."),
    ("📈", "Leveling / XP", "/leveling setup", "Reward active members with levels and roles over time."),
    ("⬇️", "Media downloads", "/tools download", "Works right away, no setup — grab audio/video from a link."),
    ("📥", "Downloadhub", "/setup downloadhub", "Auto-creates a channel where members submit/upload music & video and play it in voice."),
    ("📊", "Server analytics", "/serveranalytics", "See member/activity stats and where to find more members."),
    ("💎", "Go Premium", "/start", f"Premium fonts, welcome cards, Music Pro and every future feature \u2014 ${config.PREMIUM_FEE_USD:g}/month for the whole server."),
]


class QuickstartCog(commands.Cog):
    # Exposed as a class attribute (not just the module-level name above)
    # because bot.py's _send_combined_owner_join_dm reads it off the cog
    # instance via self.get_cog("QuickstartCog").QUICKSTART_ITEMS — a bare
    # module-level global isn't reachable that way and raises AttributeError,
    # which bot.py's broad except Exception then swallows silently, dropping
    # the entire quickstart section (blurbs + "Turn on" buttons + pagination)
    # from the combined join DM with no visible error.
    QUICKSTART_ITEMS = QUICKSTART_ITEMS

    def __init__(self, bot):
        self.bot = bot
        self._followup_check.start()

    def cog_unload(self):
        self._followup_check.cancel()

    # ---- initial DM, fired from bot.py's on_guild_join -----------------

    async def send_initial_dm(self, guild: discord.Guild):
        """Deprecated standalone sender. The quickstart items are now a
        section inside bot.py's single combined on-join DM
        (_send_combined_owner_join_dm), which reads QUICKSTART_ITEMS and
        marks discord_quickstart_dm sent itself — so this no longer sends
        anything on its own. Kept only in case anything else still calls
        it directly."""
        return

    async def send_channel_suggestions_followup(self, guild: discord.Guild, owner: discord.abc.User = None):
        """The one on-join DM that still has to be separate from the
        combined embed, since it carries real buttons. Uses the live scan,
        not a canned list — a guild that already has e.g. a #welcome
        channel won't be asked again. Best-effort, never raises."""
        try:
            if owner is None:
                owner = await resolve_guild_owner(guild)
            if owner is None:
                return
            clone_id = getattr(self.bot, "clone_id", None)
            missing = await scan_missing_channels(guild, clone_id)
            if missing:
                suggest_embed = build_suggestions_embed(guild, missing)
                view = SetupSuggestView(guild.id, missing)
                await owner.send(
                    content="Want me to set up a few channels for you too? One tap each, or all at once:",
                    embed=suggest_embed, view=view,
                )
        except (discord.HTTPException, discord.Forbidden) as e:
            logger.info(f"[v0] Channel-suggestions follow-up skipped for guild {guild.id}: {e}")
        except Exception as e:
            logger.error(f"[v0] Channel-suggestions follow-up failed for guild {guild.id}: {e}")

    @app_commands.command(name="start", description="Show the bot's setup quickstart")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def start(self, interaction: discord.Interaction):
        """On-demand resend of the exact same combined join DM
        (bot.py's _send_combined_owner_join_dm) that landed when the bot
        first joined — for whoever dismissed it, never got it (DMs were
        closed at the time), or just wants the "Turn on: ..." buttons
        again without hunting for the original message. Built from
        _build_join_dm_content/_build_join_dm_view (bot.py) — the same
        two helpers the real on-join send and the reminder loop use — so
        this can never render a stale or different version of that DM.

        Deliberately skips the one-time listing/registry-invite offer
        (join_offer=None below): those are real-join-only asks, already
        answered or already shown once for this guild, and re-asking on
        every manual /start would defeat the whole point of them being
        one-time. Not gated to just the guild owner — anyone with Manage
        Server can pull this up, same as every other feature button in
        the DM already re-checks Manage Server per click regardless of
        who originally received it."""
        await interaction.response.defer(ephemeral=True)
        clone_id = getattr(self.bot, "clone_id", None)
        content = await self.bot._build_join_dm_content(interaction.guild, clone_id)
        view = await self.bot._build_join_dm_view(interaction.guild, clone_id, content)
        # Answer where it was asked: /start in a server replies in that server
        # (ephemeral, so only the person who ran it sees it) instead of DMing.
        await interaction.followup.send(view=view, ephemeral=True)

    def _build_embed(self, guild: discord.Guild, intro: str) -> discord.Embed:
        """One line pointing at the Server Owners Panel (/serversetup). The old
        8-field feature list lives in the 'Full setup guide' on /start."""
        return discord.Embed(
            title="🚀 Quick start",
            description=f"{intro}\n\nRun `/serversetup` in your server to open the panel. `/start` has the full guide.",
            color=discord.Color.blurple(),
        )

    # ---- one-time follow-up, only if nothing's been configured ---------

    @tasks.loop(hours=24)
    async def _followup_check(self):
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            guild_ids = await db.list_quickstart_followup_candidates(clone_id, days=QUICKSTART_FOLLOWUP_DAYS)
        except Exception as e:
            logger.error(f"[v0] Quickstart follow-up query failed: {e}")
            return

        for guild_id in _rest.awake("quickstart", [g for g in guild_ids if not quiet_rebuild.seen(g)]):
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                # Bot isn't in this guild anymore (or it hasn't been
                # cached yet) — leave it for a later cycle rather than
                # guessing; on_guild_remove elsewhere handles true departures.
                continue
            try:
                if await self._guild_has_any_setup(guild.id, clone_id):
                    await db.mark_quickstart_followup_skipped(guild.id, clone_id)
                    continue
                owner = await resolve_guild_owner(guild)
                if owner:
                    try:
                        from discord_bot.cogs._views_join_dm import _default_text_channel
                        from discord_bot.cogs._views_quickstart_pointer import NudgeView
                        channel = _default_text_channel(guild)
                        jump = channel.jump_url if channel is not None else f"https://discord.com/channels/{guild.id}"
                        await owner.send(view=NudgeView(guild.id, clone_id, guild_name=guild.name, jump_url=jump))
                    except (discord.HTTPException, discord.Forbidden):
                        raise
                    except Exception:
                        logger.exception("[quickstart] button nudge failed for guild %s; sending the plain one", guild_id)
                        await owner.send(embed=self._build_embed(
                            guild, intro=f"Quick nudge: **{guild.name}** isn't set up yet. Totally optional."))
            except (discord.HTTPException, discord.Forbidden) as e:
                logger.info(f"[v0] Quickstart follow-up skipped for guild {guild_id}: {e}")
            except Exception as e:
                logger.error(f"[v0] Quickstart follow-up failed for guild {guild_id}: {e}")
            finally:
                # Marked sent regardless of DM success — this is a single
                # best-effort attempt, never retried, so a closed-DM owner
                # doesn't cause the loop to keep circling back to them.
                await db.mark_quickstart_followup_sent(guild_id, clone_id)

    @_followup_check.before_loop
    async def _before_followup_check(self):
        await self.bot.wait_until_ready()

    async def _guild_has_any_setup(self, guild_id: int, clone_id) -> bool:
        """True if the guild has turned on ANY of the suggested features —
        used to skip the follow-up for guilds that already found their way
        to setup on their own (e.g. via /help) without needing the nudge."""
        try:
            welcome = await db.get_welcome_config(guild_id, clone_id)
            if welcome.get("enabled"):
                return True
        except Exception:
            logger.warning("swallowed exception in QuickstartCog._guild_has_any_setup", exc_info=True)
            pass
        try:
            automod = await db.get_automod_config(guild_id, clone_id)
            if automod.get("enabled"):
                return True
        except Exception:
            logger.warning("swallowed exception in QuickstartCog._guild_has_any_setup", exc_info=True)
            pass
        try:
            starboard = await db.get_starboard_config(guild_id, clone_id)
            if starboard.get("channel_id"):
                return True
        except Exception:
            logger.warning("swallowed exception in QuickstartCog._guild_has_any_setup", exc_info=True)
            pass
        try:
            ticket = await db.get_ticket_config(guild_id, clone_id)
            if ticket.get("panel_channel_id"):
                return True
        except Exception:
            logger.warning("swallowed exception in QuickstartCog._guild_has_any_setup", exc_info=True)
            pass
        try:
            downloadhub = await db.get_download_config(guild_id, clone_id)
            if downloadhub.get("channel_id"):
                return True
        except Exception:
            logger.warning("swallowed exception in QuickstartCog._guild_has_any_setup", exc_info=True)
            pass
        return False


async def setup(bot):
    await bot.add_cog(QuickstartCog(bot))

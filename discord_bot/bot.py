# FULL PATH: PRIME-BOT-main/discord_bot/bot.py

"""
Entry point for the Discord port. Run with:
    python -m discord_bot.bot                    # the main bot
    python -m discord_bot.bot --clone-id 3        # a specific registered clone

Reuses database.py/payments.py exactly as the Telegram bot does — this file
only wires up discord.py itself.

Normally you don't invoke `--clone-id` by hand: discord_bot/clone_manager.py
is the supervisor that spawns one of these processes per active row in
discord_cloned_bots and keeps it running. Running a clone manually with
this flag is mainly useful for local testing of a single clone.
"""

import argparse
import asyncio
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Optional

# Make the repo root importable no matter how this file is launched
# (python discord_bot/bot.py, python -m discord_bot.bot, Railway start cmd).
# Without this, `from config import ...` fails with ModuleNotFoundError when
# run as a script because only /app/discord_bot is put on sys.path.
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import DISCORD_BOT_TOKEN, DISCORD_DEV_GUILD_ID, DISCORD_CLONE_ADMIN_IDS
from modules import primary_bot


# ── optional send tracer ────────────────────────────────────────────────────
# Set the Railway variable TRACE_CHANNEL_ID=<channel id> to log WHICH code path
# is posting into that channel (one line per message: the bot-code call chain).
# Unset (the default) = this does nothing at all. Remove the variable when done.
def _install_send_tracer():
    raw = os.getenv("TRACE_CHANNEL_ID", "").strip()
    if not raw.isdigit():
        return
    import traceback
    from discord.http import HTTPClient
    target_id = int(raw)
    tlog = logging.getLogger("send_tracer")
    orig = HTTPClient.request

    async def traced(self, route, *args, **kwargs):
        try:
            if route.method == "POST" and route.path == "/channels/{channel_id}/messages" and route.channel_id == target_id:
                frames = [
                    f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}"
                    for f in traceback.extract_stack()
                    if "/discord_bot/" in f.filename or "/modules/" in f.filename
                ]
                tlog.warning("POST to %s from: %s", raw, " > ".join(frames[-6:]) or "(no bot frames)")
        except Exception:
            logger.debug("swallowed exception in _install_send_tracer.traced", exc_info=True)
            pass
        return await orig(self, route, *args, **kwargs)

    HTTPClient.request = traced


_install_send_tracer()
import database as db_module
from database import db
from discord_bot.cogs.ai_store import VerifyCreditsView, VerifyBoostView, AIStoreMenuView
from discord_bot.cogs._dm_support import GUILD_ONLY_MESSAGE
from discord_bot.cogs._perm_guard import global_interaction_check, TooManyPrivilegedMembers, ControlBlocked, GUARD_MESSAGE
from discord_bot.cogs._views_join_dm import build_join_dm_view, DYNAMIC_ITEMS
from discord_bot.cogs._views_style_wizard import STYLE_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_welcome import DYNAMIC_ITEMS as WELCOME_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_role_helper import DYNAMIC_ITEMS as ROLE_HELPER_DYNAMIC_ITEMS
from modules import channel_finder, data_purge, clone_transfer
from discord_bot.cogs._views_card_customize import DYNAMIC_ITEMS as CARD_CUSTOMIZE_DYNAMIC_ITEMS
from discord_bot.cogs.catch import DYNAMIC_ITEMS as CATCH_DYNAMIC_ITEMS
from discord_bot.cogs._views_cat_adopt import DYNAMIC_ITEMS as CAT_ADOPT_DYNAMIC_ITEMS
from discord_bot.cogs._views_invites import DYNAMIC_ITEMS as INVITES_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_help import HELP_DYNAMIC_ITEMS
from discord_bot.cogs.birthdays import DYNAMIC_ITEMS as BIRTHDAY_DYNAMIC_ITEMS
from discord_bot.cogs.counting import DYNAMIC_ITEMS as COUNTING_DYNAMIC_ITEMS
from discord_bot.cogs.confessions import DYNAMIC_ITEMS as CONFESSION_DYNAMIC_ITEMS
from discord_bot.cogs.memes import DYNAMIC_ITEMS as MEME_DYNAMIC_ITEMS
from discord_bot.cogs.movies import DYNAMIC_ITEMS as MOVIE_DYNAMIC_ITEMS
from discord_bot.cogs._views_automod_wizard import DYNAMIC_ITEMS as AUTOMOD_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_modlog_wizard import DYNAMIC_ITEMS as MODLOG_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_terms import DYNAMIC_ITEMS as TERMS_DYNAMIC_ITEMS
from discord_bot.cogs._views_automod_reminders import DYNAMIC_ITEMS as AUTOMOD_REMINDER_DYNAMIC_ITEMS
from discord_bot.cogs._views_ticket_wizard import DYNAMIC_ITEMS as TICKET_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_community_wizard import DYNAMIC_ITEMS as COMMUNITY_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_economy_wizard import DYNAMIC_ITEMS as ECONOMY_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_ads_wizard import DYNAMIC_ITEMS as ADS_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_ads_autobump import DYNAMIC_ITEMS as ADS_AUTOBUMP_DYNAMIC_ITEMS
from discord_bot.cogs._views_economy import EconomyCardView
from discord_bot.cogs._views_leveling_wizard import DYNAMIC_ITEMS as LEVELING_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_download_wizard import DYNAMIC_ITEMS as DOWNLOAD_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_registry_invite_consent import DYNAMIC_ITEMS as REGISTRY_INVITE_CONSENT_DYNAMIC_ITEMS
async def offer_auto_listing(*args, **kwargs): pass  # no-op stub — server listing removed, kept as a harmless call target
# offer_combined_join_dm itself is no longer called — that flow is now
# folded onto the combined join DM's last page (see _views_join_dm.py's
# join_offer handling, wired from _send_combined_owner_join_dm below).
# DYNAMIC_ITEMS import stays so any already-sent DM using the old
# combinedjoin: custom_ids (sent before this change shipped) still works.
from discord_bot.cogs._views_combined_join_offer import DYNAMIC_ITEMS as COMBINED_JOIN_OFFER_DYNAMIC_ITEMS
from discord_bot.cogs._views_report_channel_picker import DYNAMIC_ITEMS as REPORT_CHANNEL_PICKER_DYNAMIC_ITEMS
from discord_bot.cogs._views_giveaway_wizard import DYNAMIC_ITEMS as GIVEAWAY_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs.roast import ROAST_DYNAMIC_ITEMS
from discord_bot.cogs._views_roast_arena_consent import DYNAMIC_ITEMS as ROAST_ARENA_CONSENT_DYNAMIC_ITEMS
from discord_bot.cogs._views_roast_arena_challenge import DYNAMIC_ITEMS as ROAST_ARENA_CHALLENGE_DYNAMIC_ITEMS
from discord_bot.cogs._views_roast_arena_host_wizard import DYNAMIC_ITEMS as ROAST_ARENA_HOST_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_music_panel import DYNAMIC_ITEMS as MUSIC_PANEL_DYNAMIC_ITEMS
from payments_manual import MANUAL_PAYMENT_DYNAMIC_ITEMS
from discord_bot.cogs._views_verification import DYNAMIC_ITEMS as VERIFICATION_DYNAMIC_ITEMS
from discord_bot.cogs._views_custom_role import DYNAMIC_ITEMS as CUSTOM_ROLE_DYNAMIC_ITEMS
from discord_bot.cogs.honeypot import DYNAMIC_ITEMS as HONEYPOT_DYNAMIC_ITEMS
from discord_bot.cogs.antiraid import DYNAMIC_ITEMS as ANTIRAID_DYNAMIC_ITEMS
from discord_bot.cogs._views_scamshield_wizard import DYNAMIC_ITEMS as SCAMSHIELD_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_applications import DYNAMIC_ITEMS as APPLICATION_DYNAMIC_ITEMS
from discord_bot.cogs._views_premium import DYNAMIC_ITEMS as GUILD_PREMIUM_DYNAMIC_ITEMS
from discord_bot.cogs._views_leveling_boost import DYNAMIC_ITEMS as LEVELING_BOOST_DYNAMIC_ITEMS
from discord_bot.cogs._views_leveling_wallet import DYNAMIC_ITEMS as LEVELING_WALLET_DYNAMIC_ITEMS
from discord_bot.cogs._views_leveling_leaderboard import DYNAMIC_ITEMS as LEVELING_LEADERBOARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_bot_builder import DYNAMIC_ITEMS as BOT_BUILDER_DYNAMIC_ITEMS
from discord_bot.cogs.blacklist_watch import DYNAMIC_ITEMS as BLACKLIST_WATCH_DYNAMIC_ITEMS
from discord_bot.cogs._views_xp_wizard import DYNAMIC_ITEMS as XP_WIZARD_DYNAMIC_ITEMS
from discord_bot.cogs._views_card_hub import DYNAMIC_ITEMS as CARD_HUB_DYNAMIC_ITEMS
from discord_bot.cogs._views_pending_payments import DYNAMIC_ITEMS as PENDING_PAYMENTS_DYNAMIC_ITEMS
from discord_bot.cogs._views_gumroad_claim import DYNAMIC_ITEMS as GUMROAD_CLAIM_DYNAMIC_ITEMS
from utils.guild_owner import resolve_guild_owner
from discord_bot.cogs._views_payment_card import DYNAMIC_ITEMS as PAYMENT_CARD_DYNAMIC_ITEMS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
from modules import channel_resolve
channel_resolve.install()   # uncached channel options are fetched instead of failing
from modules import guild_activity as _rest

logger = logging.getLogger("discord_bot")
from modules.log_throttle import install as _install_log_throttle
_install_log_throttle()  # repeated identical WARNING/ERROR lines print once a minute
# Keep the latest WARNING+ records in memory for the owner panel's Log tail
# screen (modules/admin_ops.py). Idempotent; costs one deque append per record.
from modules.admin_ops import install_log_buffer
install_log_buffer()

# Server Members Intent is privileged — must also be turned ON in the
# Discord Developer Portal (Bot -> Privileged Gateway Intents) or on_ready
# will fail to connect. Required here for on_member_join (the paid-at-join
# gate) and for role-hierarchy checks that rely on member/role caches.
# Every clone needs this same intent enabled on its own application in the
# Developer Portal — it's a per-bot setting, not something this code can
# turn on for someone else's registered token.
intents = discord.Intents.default()
intents.members = True
# message_content IS enabled here (unlike before) — discord_bot/cogs/automod.py
# needs raw message text for the word/invite/mention filters. This is a
# privileged intent: it must also be turned ON in the Discord Developer
# Portal (Bot -> Privileged Gateway Intents) for the main bot AND for every
# clone owner's own application, same caveat as Server Members Intent above.
intents.message_content = True


class AnimeBotDiscord(commands.Bot):
    def __init__(self, clone_id: int = None):
        # Tree-wide *default* install/context scope: DM-and-guild-friendly.
        # Individual guild-dependent commands/groups override this back down
        # to guild-only with @app_commands.guild_only() (see
        # discord_bot/cogs/_dm_support.py) — most commands don't need to,
        # they just inherit this default. Enabling "User install" on the
        # Discord Developer Portal (Installation tab) is still a required
        # manual step for any of this to actually reach DMs — it can't be
        # toggled from code.
        super().__init__(
            command_prefix="!",
            intents=intents,
            # Clones used to request member chunks for every guild at startup,
            # a burst of gateway sends that trips discord.py's 120/60s send
            # limiter ("WebSocket ... is ratelimited, waiting ~60s", repeated
            # after every clone start). The main bot keeps the old behaviour.
            chunk_guilds_at_startup=(clone_id is None),
            allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
            allowed_contexts=app_commands.AppCommandContext(
                guild=True, dm_channel=True, private_channel=True
            ),
        )
        # None = this process is the main bot. Cogs read this off
        # self.bot.clone_id to scope premium groups (and anything else
        # clone-specific added later) to the right bot instance — a clone
        # running in the same guild as the main bot must never see or sell
        # into the main bot's premium groups, and vice versa.
        self.clone_id = clone_id

    async def close(self):
        """Shutting down (a redeploy sends SIGTERM): remove this copy from the instance list first, so the replacement isn't seen as a duplicate."""
        try:
            from modules import duplicate_instance
            await asyncio.wait_for(duplicate_instance.release(self, db), timeout=3)
        except Exception:
            pass
        await super().close()

    async def setup_hook(self):
        from modules import names as _names
        _names.set_bot(self)      # readable names for user ids in owner/admin lists (modules/names.py)
        # Database pool: database.py's get_pool() lazily creates the pool on
        # first use. But table creation (db.init()'s 94 CREATE TABLE IF NOT
        # EXISTS statements) is NOT automatic — it must be called explicitly.
        # Safe to run on every startup (idempotent), so we do it here before
        # any cog tries to query a table that might not exist yet.
        from database import db
        await db.init()
        logger.info("Database tables verified/created.")
        from modules import quiet_rebuild
        quiet_rebuild.install()
        await quiet_rebuild.load(self.clone_id)

        # Catch game roster: data/catch/species.json is the source of truth.
        # A broken roster file must not take the rest of the bot down, so a
        # failure is logged and the catch game simply has no species.
        try:
            from modules import catch_species
            changed = await catch_species.sync_to_db()
            logger.info("Catch species synced (%s rows written).", changed)
        except Exception:
            logger.exception("Catch species sync failed; catch game has no roster this boot.")

        # Persistent views MUST be registered before on_ready fires, so
        # buttons on messages sent before a restart keep working immediately
        # on reconnect. These views use fixed custom_ids — that's what makes
        # global registration correct across every guild.
        self.add_view(VerifyCreditsView())
        self.add_view(VerifyBoostView())
        self.add_view(AIStoreMenuView())
        # Economy cards (balance/shop/rob/trade/etc buttons) — one prototype
        # registered with every known button custom_id so any real card,
        # sent with any subset of those buttons, keeps working after a
        # restart. See _views_economy.py's module docstring for why this
        # is safe even though the sent cards themselves aren't identical
        # to this prototype.
        self.add_view(EconomyCardView(persistent=True))

        # Dynamic items (per-guild custom_id, e.g. the owner join DM's
        # Remind me later / Don't ask again buttons) — matched by regex
        # rather than registered per fixed custom_id, so one call here
        # covers every guild's buttons, past and future.
        self.add_dynamic_items(*DYNAMIC_ITEMS)
        try:                                                  # old anime buttons that match nothing get a private pointer, not "interaction failed"
            from discord_bot.cogs._views_anime_feed import stale_button_listener
            self.add_listener(stale_button_listener, "on_interaction")
        except Exception:
            logger.exception("Anime stale-button listener failed to register")
        if primary_bot.is_primary(getattr(self, "clone_id", None)):
            try:
                import gumroad_autocreate
                self._gumroad_autocreate_task = asyncio.create_task(gumroad_autocreate.run_forever())
            except Exception:
                logger.exception("Gumroad auto-provisioning failed to start")
            try:
                import paystack_autocreate
                self._paystack_autocreate_task = asyncio.create_task(paystack_autocreate.run_forever())
            except Exception:
                logger.exception("Paystack plan auto-provisioning failed to start")
        self.add_dynamic_items(*STYLE_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*WELCOME_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ROLE_HELPER_DYNAMIC_ITEMS)   # "Create this role for me" buttons: work after any restart
        # "Find by name" button on every wizard channel dropdown (fonts/brackets-proof).
        channel_finder.install()
        self.add_dynamic_items(*channel_finder.DYNAMIC_ITEMS)
        self.add_dynamic_items(*CARD_CUSTOMIZE_DYNAMIC_ITEMS)
        self.add_dynamic_items(*CATCH_DYNAMIC_ITEMS)
        self.add_dynamic_items(*CAT_ADOPT_DYNAMIC_ITEMS)
        self.add_dynamic_items(*INVITES_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*HELP_DYNAMIC_ITEMS)
        self.add_dynamic_items(*BIRTHDAY_DYNAMIC_ITEMS)
        self.add_dynamic_items(*COUNTING_DYNAMIC_ITEMS)
        self.add_dynamic_items(*CONFESSION_DYNAMIC_ITEMS)
        self.add_dynamic_items(*MEME_DYNAMIC_ITEMS)
        self.add_dynamic_items(*MOVIE_DYNAMIC_ITEMS)
        self.add_dynamic_items(*XP_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*CARD_HUB_DYNAMIC_ITEMS)       # card hub: persistent, state in the custom_id
        self.add_dynamic_items(*AUTOMOD_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*MODLOG_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*TERMS_DYNAMIC_ITEMS)
        self.add_dynamic_items(*AUTOMOD_REMINDER_DYNAMIC_ITEMS)
        self.add_dynamic_items(*TICKET_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*HONEYPOT_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ANTIRAID_DYNAMIC_ITEMS)
        self.add_dynamic_items(*SCAMSHIELD_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*APPLICATION_DYNAMIC_ITEMS)
        self.add_dynamic_items(*COMMUNITY_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ECONOMY_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ADS_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ADS_AUTOBUMP_DYNAMIC_ITEMS)
        self.add_dynamic_items(*LEVELING_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*DOWNLOAD_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*REGISTRY_INVITE_CONSENT_DYNAMIC_ITEMS)
        self.add_dynamic_items(*COMBINED_JOIN_OFFER_DYNAMIC_ITEMS)
        self.add_dynamic_items(*REPORT_CHANNEL_PICKER_DYNAMIC_ITEMS)
        self.add_dynamic_items(*GIVEAWAY_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*VERIFICATION_DYNAMIC_ITEMS)
        self.add_dynamic_items(*CUSTOM_ROLE_DYNAMIC_ITEMS)
        self.add_dynamic_items(*GUILD_PREMIUM_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ROAST_DYNAMIC_ITEMS)
        # Roast Arena disabled (see roast_arena load_extension comment
        # above) — its buttons won't be interacted with if the cog never
        # loads, but left registered here too so nothing errors if it's
        # ever turned back on mid-process.
        self.add_dynamic_items(*ROAST_ARENA_CONSENT_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ROAST_ARENA_CHALLENGE_DYNAMIC_ITEMS)
        self.add_dynamic_items(*ROAST_ARENA_HOST_WIZARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*MUSIC_PANEL_DYNAMIC_ITEMS)
        self.add_dynamic_items(*MANUAL_PAYMENT_DYNAMIC_ITEMS)
        self.add_dynamic_items(*LEVELING_BOOST_DYNAMIC_ITEMS)
        self.add_dynamic_items(*LEVELING_WALLET_DYNAMIC_ITEMS)
        self.add_dynamic_items(*LEVELING_LEADERBOARD_DYNAMIC_ITEMS)
        self.add_dynamic_items(*BOT_BUILDER_DYNAMIC_ITEMS)           # Settings hub + build-your-own-bot picker
        self.add_dynamic_items(*BLACKLIST_WATCH_DYNAMIC_ITEMS)       # "Quarantine member" on a blacklisted-account flag
        self.add_dynamic_items(*PENDING_PAYMENTS_DYNAMIC_ITEMS)
        self.add_dynamic_items(*GUMROAD_CLAIM_DYNAMIC_ITEMS)
        self.add_dynamic_items(*PAYMENT_CARD_DYNAMIC_ITEMS)

        # Keeps one database connection warm (idle ones are closed after 60s, and the next query then pays a 1-2s reconnect,
        # which showed up as slow automod fetches and expired slash commands). Persistent bot processes only.
        if getattr(self, "_db_keepalive_task", None) is None:
            self._db_keepalive_task = asyncio.create_task(db_module.pool_keepalive())
        await self.load_extension("discord_bot.cogs.guild_activity")
        await self.load_extension("discord_bot.cogs.owner_clone_jobs")
        await self.load_extension("discord_bot.cogs.catch")
        await self.load_extension("discord_bot.cogs.anime_feed")
        await self.load_extension("discord_bot.cogs.bot_builder_nudge")
        await self.load_extension("discord_bot.cogs.blacklist_watch")
        await self.load_extension("discord_bot.cogs.role_nudge")
        await self.load_extension("discord_bot.cogs.birthdays")
        await self.load_extension("discord_bot.cogs.counting")
        await self.load_extension("discord_bot.cogs.confessions")
        await self.load_extension("discord_bot.cogs.memes")
        await self.load_extension("discord_bot.cogs.movies")
        await self.load_extension("discord_bot.cogs.takeover_report")
        await self.load_extension("discord_bot.cogs.dbl_commands")
        await self.load_extension("discord_bot.cogs.clone_health")
        await self.load_extension("discord_bot.cogs.api_watch")        # DMs the owner if the API service is down
        await self.load_extension("discord_bot.cogs.log_channel")   # posts logs to LOG_CHANNEL_ID (off when unset)
        await self.load_extension("discord_bot.cogs.help")
        await self.load_extension("discord_bot.cogs.dashboard")
        # archive / archive_automation dropped: feature retired to free up
        # global slash-command slots (see CommandLimitReached in clone_admin
        # setup). Cogs left in place; re-add these two lines to restore.
        await self.load_extension("discord_bot.cogs.language")
        await self.load_extension("discord_bot.cogs.moderation")
        await self.load_extension("discord_bot.cogs.automod")
        await self.load_extension("discord_bot.cogs.server_logs")
        await self.load_extension("discord_bot.cogs.reaction_roles")
        await self.load_extension("discord_bot.cogs.role_setup")
        await self.load_extension("discord_bot.cogs.connect")
        await self.load_extension("discord_bot.cogs.botprofile")
        await self.load_extension("discord_bot.cogs.custom_role")
        await self.load_extension("discord_bot.cogs.guild_premium")
        await self.load_extension("discord_bot.cogs.leveling")
        await self.load_extension("discord_bot.cogs.music")
        await self.load_extension("discord_bot.cogs.voice_xp")
        await self.load_extension("discord_bot.cogs.starboard")
        await self.load_extension("discord_bot.cogs.suggestions")
        await self.load_extension("discord_bot.cogs.ticket")
        await self.load_extension("discord_bot.cogs.honeypot")
        await self.load_extension("discord_bot.cogs.antiraid")
        await self.load_extension("discord_bot.cogs.antinuke")
        await self.load_extension("discord_bot.cogs.word_router")
        await self.load_extension("discord_bot.cogs.applications")
        await self.load_extension("discord_bot.cogs.verification")
        await self.load_extension("discord_bot.cogs.giveaways")
        await self.load_extension("discord_bot.cogs.christmas")
        await self.load_extension("discord_bot.cogs.broadcast_watchdog")
        await self.load_extension("discord_bot.cogs.server_pages")
        await self.load_extension("discord_bot.cogs.referral_giveaway_post")
        await self.load_extension("discord_bot.cogs.schedule")
        # admin MUST load before welcome/bump/feedback/clone_admin/lookup: they
        # mount their owner commands under the /admin group in cog_load
        # (see cogs/_admin_mount.py) to save global slash-command slots.
        await self.load_extension("discord_bot.cogs.admin")
        # Owner-only DM form for the settings every bot shares (mounts /admin envsetup, so it loads after admin).
        await self.load_extension("discord_bot.cogs.owner_env")
        # After admin: Scam Shield mounts /admin scamchannel, which needs AdminCog to exist already.
        await self.load_extension("discord_bot.cogs.scam_shield")
        await self.load_extension("discord_bot.cogs.welcome")
        await self.load_extension("discord_bot.cogs.welcome_extras")
        await self.load_extension("discord_bot.cogs.join_gate")
        await self.load_extension("discord_bot.cogs.quarantine")
        await self.load_extension("discord_bot.cogs.invites")
        await self.load_extension("discord_bot.cogs.data_purge")
        await self.load_extension("discord_bot.cogs.quickstart")
        await self.load_extension("discord_bot.cogs.setup_channels")
        # AI-only server administration. This extension never calls add_cog: its commands go straight into the AI-only
        # registry and never touch the slash tree, so they use no Discord command slots (see the module docstring).
        await self.load_extension("discord_bot.cogs.ai_server_ops")
        # AI-only owner/Administrator warn / XP / level tools. Same rules as the "@Bot warn @user" mention commands
        # (modules/admin_cmds.py). Like ai_server_ops it never calls add_cog, so it uses no Discord command slots.
        await self.load_extension("discord_bot.cogs.ai_admin_ops")
        # Owner-only test harness (AI-only, test guilds only, off while config.TEST_GUILD_ID is 0). Loaded on every bot, but its
        # setup() registers nothing unless THIS bot is allowed (config.TEST_CLONE_IDS, else the main bot only).
        await self.load_extension("discord_bot.cogs.test_harness")
        await self.load_extension("discord_bot.cogs.bump_setup")
        await self.load_extension("discord_bot.cogs.analytics")
        await self.load_extension("discord_bot.cogs.cat")
        await self.load_extension("discord_bot.cogs.economy")
        # heist / heist_inventory dropped: feature retired to free up global
        # slash-command slots. Re-add these two lines to restore.
        await self.load_extension("discord_bot.cogs.cards")
        await self.load_extension("discord_bot.cogs.card_hub")
        await self.load_extension("discord_bot.cogs.automation")
        await self.load_extension("discord_bot.cogs.prefix_commands")
        await self.load_extension("discord_bot.cogs.discover")
        await self.load_extension("discord_bot.cogs.site_library")
        await self.load_extension("discord_bot.cogs.ai_tools")
        await self.load_extension("discord_bot.cogs.style")
        await self.load_extension("discord_bot.cogs.roast")
        # Roast Arena disabled — unused, and its poller was one of the
        # background egress contributors. Extension + dynamic items left
        # in place; just not loaded, so re-enabling is a one-line revert.
        # await self.load_extension("discord_bot.cogs.roast_arena")
        await self.load_extension("discord_bot.cogs.ship")
        await self.load_extension("discord_bot.cogs.ai_store")
        # GuildAtlas directory site: review buttons, health polling, AI knowledge. Stays off without its env vars.
        await self.load_extension("discord_bot.cogs.guildatlas")
        await self.load_extension("discord_bot.cogs.external_tools")
        await self.load_extension("discord_bot.cogs.crypto_alerts")
        await self.load_extension("discord_bot.cogs.ads_marketplace")
        await self.load_extension("discord_bot.cogs.bump")
        await self.load_extension("discord_bot.cogs.referrals")
        # botstore dropped: feature retired to free up global slash-command
        # slots. Re-add the line above (discord_bot.cogs.botstore) to restore.
        # bot_manager (/botmanager, stored pasted bot tokens) is no longer loaded: no command takes a token from users.
        await self.load_extension("discord_bot.cogs.submissions")
        await self.load_extension("discord_bot.cogs.media_connect")
        await self.load_extension("discord_bot.cogs.media_storage")
        await self.load_extension("discord_bot.cogs.image_search")
        await self.load_extension("discord_bot.cogs.link_buttons")
        await self.load_extension("discord_bot.cogs.autopost")
        await self.load_extension("discord_bot.cogs.feedback")
        # discover_players dropped: feature retired to free up global
        # slash-command slots. Re-add the line above to restore.
        # DISABLED: server listing dropped
        # await self.load_extension("discord_bot.cogs.server_listing")
        # await self.load_extension("discord_bot.cogs.listing_snapshots")
        # vote_bump_cleanup removed: it deleted #bump channels and wiped bump
        # config on every startup, which is incompatible with bump being live.
        await self.load_extension("discord_bot.cogs.report_notifications")
        await self.load_extension("discord_bot.cogs.topgg_stats")
        await self.load_extension("discord_bot.cogs.dthings_stats")
        await self.load_extension("discord_bot.cogs.voidbots_stats")
        await self.load_extension("discord_bot.cogs.rate_limit_alerts")
        await self.load_extension("discord_bot.cogs.payment_watch")
        await self.load_extension("discord_bot.cogs.bot_builder_jobs")
        # Loaded on clones too now, not just the main bot: a clone can host
        # its own "Build Bot" wizard / /registerclone for sub-clones. Each
        # sub-clone still gets its own independent bot token supplied by
        # whoever registers it — the hosting clone never hands out its own
        # token — and all clone-of-clone revenue/approval still belongs
        # solely to the main project owner (see payments_manual.py's
        # discord_clone carve-out in _resolve_approvers).
        await self.load_extension("discord_bot.cogs.clone_admin")
        await self.load_extension("discord_bot.cogs.clone_transfer")     # /admin clonedata transfer|status (owner)
        await self.load_extension("discord_bot.cogs.admin_panel")
        await self.load_extension("discord_bot.cogs.command_usage_tracker")   # counts command runs for the panel's Top commands screen
        await self.load_extension("discord_bot.cogs.lookup")
        await self.load_extension("discord_bot.cogs._cleanup_giftboost_mentions")
        await self.load_extension("discord_bot.cogs.data_retention")
        # Loaded last: if the 100-command cap is hit, only /mydata is skipped (it catches CommandLimitReached).
        await self.load_extension("discord_bot.cogs.my_data")
        # AI skills / agents / memory / scheduler (/aiskills /aiagents /aimemory /aijobs). Loaded after everything else and each one
        # on its own: Discord caps a bot at 100 global commands, so if the cap is hit only the LAST of these are skipped (logged),
        # nothing above is displaced and startup never fails because of them.
        for _ai_ext in ("ai_skills", "ai_agents", "ai_memory", "ai_jobs"):
            try:
                await self.load_extension(f"discord_bot.cogs.{_ai_ext}")
            except Exception as e:
                logger.warning("[ai] %s not loaded (%s) -- likely the 100-command cap; the rest of the bot is unaffected",
                               _ai_ext, e.__class__.__name__)

        self.join_dm_reminder_loop.start()
        self.payment_reminder_loop.start()
        self.status_rotation_loop.start()  # main bot and all clones
        self.guild_purge_loop.start()  # main bot and all clones: wipes data of servers gone 14+ days

        # AI-only commands (allowlist ai_only=True) must leave the tree BEFORE syncing so Discord never lists them.
        # They stay runnable by the AI. Why: modules/ai_command_allowlist.py, AICommandSpec.ai_only.
        from modules.ai_command_guard import detach_ai_only_commands
        logger.info(f"Detached {detach_ai_only_commands(self)} AI-only commands from the slash tree")

        # Slash command sync: to a single dev guild (near-instant propagation)
        # if DISCORD_DEV_GUILD_ID is set, otherwise global (works everywhere
        # this bot is installed, but can take up to ~1hr to show up).
        # DISCORD_DEV_GUILD_ID only applies to the main bot. It speeds up
        # command propagation to one dev/test guild during development, but
        # that guild var is a single shared env value — a clone process has
        # no guarantee (and usually no reason) to be a member of that guild,
        # so guild-scoped sync there raises 403 Missing Access and crashes
        # the clone on every startup. Clones always sync globally instead.
        if DISCORD_DEV_GUILD_ID and self.clone_id is None:
            guild = discord.Object(id=DISCORD_DEV_GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info(f"Synced {len(synced)} slash commands to dev guild {DISCORD_DEV_GUILD_ID}")
        else:
            synced = await self.tree.sync()
            logger.info(f"Synced {len(synced)} slash commands globally")

        if self.clone_id is not None:
            self._heartbeat_loop.start()
        if primary_bot.is_primary(self.clone_id):
            self._owner_snapshot_loop.start()   # only one bot publishes; the web shows that one

        # Catch-all for anything Phase 1's per-cog guild_only()/interaction_check
        # doesn't cover (e.g. a raw NoPrivateMessage from a command that has
        # @app_commands.guild_only() but no GuildOnlyCog.interaction_check
        # fallback) — friendly ephemeral reply instead of a raw traceback
        # surfaced to the user. Cog-level handling still runs first; this
        # only fires for what reaches the tree unhandled.
        self.tree.on_error = self._on_app_command_error

        # Global lockout: refuses to run ANY slash command in a guild that
        # has too many members holding manage-type permissions. See
        # discord_bot/cogs/_perm_guard.py — same self.tree.X = ... pattern
        # as on_error above, runs before every command in every guild.
        self.tree.interaction_check = global_interaction_check
        try:                                       # takeover phase 4: off unless the dashboard approvals are on
            from modules import clone_redirect
            clone_redirect.install(self)
            from modules import clone_quiet
            clone_quiet.install(self)
        except Exception:
            logger.exception("Clone redirect could not start")
        try:                                       # takeover: clones only; leaves a server only after verification + dashboard approval
            from modules import clone_departure
            clone_departure.install(self)
        except Exception:
            logger.exception("Clone departure could not start")

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        # This bot has no legacy prefix commands at all — everything is a
        # slash command via app_commands. command_prefix="!" is still set
        # (some internal machinery expects a Bot instance to have one), so
        # any ordinary message starting with "!" that a user sends (often
        # meant for a different bot, or a guess at a feature) triggers
        # CommandNotFound. Without this override, discord.py's default
        # behavior logs each one as "Ignoring exception in command None" —
        # not an actual failure, just noise on every stray "!" message.
        if isinstance(error, commands.CommandNotFound):
            return
        logger.error(f"Unhandled prefix command error: {error}", exc_info=error)

    async def _on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        orig = getattr(error, "original", None)
        if isinstance(error, app_commands.CommandInvokeError):
            # A command that crashed (blocks and permission failures aren't runs). Feeds the panel's Top commands screen.
            # An expired 3s window (10062) is lag, not a bug in the command: counted as a run but not as a crash.
            try:
                from modules import command_usage
                lag = isinstance(orig, discord.NotFound) and getattr(orig, "code", None) == 10062
                command_usage.record(getattr(interaction, "command", None), getattr(interaction, "guild_id", None),
                                     getattr(self, "clone_id", None), ok=lag)
                if not lag:
                    command_usage.record_error(getattr(interaction, "command", None), orig or error)
            except Exception:
                logger.debug("command usage record skipped", exc_info=True)
        if isinstance(orig, discord.NotFound) and getattr(orig, "code", None) == 10062:
            # "Unknown interaction": Discord's 3-second window closed before our first reply reached it (event loop or
            # network lag, a slow start). Nothing can be sent back and nothing is broken, so don't log it as an error.
            logger.warning("Expired interaction in /%s (the 3s window closed before we could answer; latency %.2fs)",
                           interaction.command.qualified_name if interaction.command else "?",
                           getattr(self, "latency", 0.0) or 0.0)
            return
        if isinstance(error, app_commands.NoPrivateMessage):
            if not interaction.response.is_done():
                await interaction.response.send_message(GUILD_ONLY_MESSAGE, ephemeral=True)
            return
        if isinstance(error, ControlBlocked):
            if not interaction.response.is_done():
                view = None
                try:
                    from modules import clone_redirect
                    guild_id = getattr(interaction, "guild_id", None)
                    if guild_id and clone_redirect.locked_for_guild(guild_id, interaction.user.id):
                        view = clone_redirect.choice_view(guild_id)
                except Exception:
                    logger.debug("Could not attach clone-lock choices to blocked command", exc_info=True)
                await interaction.response.send_message(error.message, ephemeral=True, view=view)
            return
        if isinstance(error, TooManyPrivilegedMembers):
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    GUARD_MESSAGE.format(limit=error.limit, count=error.count),
                    ephemeral=True,
                )
            return
        if isinstance(error, app_commands.CheckFailure):
            # Cog-level interaction_check already sent its own message in the
            # normal case; only fall back here if nothing was sent yet.
            if not interaction.response.is_done():
                await interaction.response.send_message(GUILD_ONLY_MESSAGE, ephemeral=True)
            return
        if isinstance(error, app_commands.TransformerError) and error.type == discord.AppCommandOptionType.channel:
            # Most common cause: user typed a channel name as plain text
            # (e.g. "general") instead of picking it from Discord's #channel
            # autocomplete dropdown, which is the only thing that actually
            # resolves to a real discord.TextChannel object.
            logger.error(
                f"TransformerError on channel option in /{interaction.command.qualified_name if interaction.command else '?'}: "
                f"{error!r} (value={getattr(error, 'value', None)!r})",
                exc_info=error,
            )
            picked = getattr(error, "value", None)
            if isinstance(picked, app_commands.AppCommandChannel):
                # A real dropdown pick that still failed to convert: the bot
                # can't see that channel (missing View Channel / wrong type),
                # so it isn't in the bot's cache. Typing was NOT the problem.
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        f"I can't access <#{picked.id}>. Give me **View Channel**, **Send Messages**, "
                        "**Embed Links** and **Attach Files** there (check the channel's permission "
                        "overrides and my role), then run the command again.",
                        ephemeral=True,
                    )
                return
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "That didn't look like a real channel selection. When filling in a channel field, "
                    "type `#` and pick the channel from the dropdown that appears — don't type the name "
                    "as plain text. Try the command again.",
                    ephemeral=True,
                )
            return
        if isinstance(error, app_commands.TransformerError) and error.type in (
            discord.AppCommandOptionType.user, discord.AppCommandOptionType.mentionable,
        ):
            # Most common cause: the selected person isn't currently a
            # member of this server (left between opening the picker and
            # submitting, or a User was picked where a Member is required
            # — e.g. moderation commands that need someone actually in
            # the guild to act on).
            logger.error(
                f"TransformerError on user/member option in /{interaction.command.qualified_name if interaction.command else '?'}: "
                f"{error!r} (value={getattr(error, 'value', None)!r})",
                exc_info=error,
            )
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "That person doesn't appear to be a member of this server right now — they may have left. "
                    "Try again with someone currently in the server.",
                    ephemeral=True,
                )
            return
        logger.error(f"Unhandled app command error in /{interaction.command.qualified_name if interaction.command else '?'}: {error}", exc_info=error)
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Something went wrong running that command. Try again shortly.", ephemeral=True
                )
            else:
                await interaction.followup.send(
                    "Something went wrong running that command. Try again shortly.", ephemeral=True
                )
        except discord.HTTPException:
            pass

    @staticmethod
    async def _best_effort_invite(guild: discord.Guild) -> Optional[str]:
        """Tries, in order: guild's vanity URL, or an existing invite the
        bot can read. Both are invites the server itself already made
        visible/available — nothing new gets created here.

        Deliberately does NOT create a fresh invite on its own anymore.
        Top.gg's review flagged that as a privacy issue: silently minting
        an invite the moment the bot joins, with no owner say-so, counts
        as creating access to that server without consent — even though
        it was only ever used for this bot owner's own /admin guilds
        registry, never shown to anyone else. See
        _offer_registry_invite_consent below for the opt-in replacement:
        the owner gets asked via DM, and a fresh invite is only created
        if they say yes.
        """
        try:
            if guild.me.guild_permissions.manage_guild:
                vanity = await guild.vanity_invite()
                if vanity:
                    return vanity.url
        except (discord.HTTPException, discord.Forbidden):
            pass

        try:
            if guild.me.guild_permissions.manage_guild:
                existing = await guild.invites()
                for invite in existing:       # only permanent links are stored
                    if invite.max_age == 0 and not invite.max_uses and not invite.temporary:
                        return invite.url
        except (discord.HTTPException, discord.Forbidden):
            pass

        return None

    async def _prewarm_automod_with_retry(self) -> None:
        """Warm the automod cache; if the database is congested the single bulk query can fail (or time out), which used to
        leave every guild on the slow per-guild miss path. Retry only the guilds still missing, with backoff."""
        ids = [g.id for g in self.guilds]
        for delay in (0, 5, 15, 30, 60):
            if delay:
                await asyncio.sleep(delay)
            missing = [g for g in ids if (g, self.clone_id) not in db._automod_config_cache]
            if not missing:
                return
            await db.prewarm_automod_cache(missing, self.clone_id)
        logger.warning("[automod-cache] prewarm gave up with %d guild(s) still uncached",
                       len([g for g in ids if (g, self.clone_id) not in db._automod_config_cache]))

    async def on_ready(self):
        label = "main bot" if self.clone_id is None else f"clone #{self.clone_id}"
        # Random per-process id + OS pid, logged once per connection. If
        # you ever see two DIFFERENT instance_ids/pids for the SAME
        # clone/main label in your logs around the same time, that's two
        # live processes both connected with the same token — the cause
        # of doubled welcome messages / log entries — and one needs to be
        # killed. A single instance will only ever show one id per label.
        from modules import duplicate_instance
        instance_id = duplicate_instance.INSTANCE_ID
        logger.info(f"Logged in as {self.user} (id={self.user.id}) — {label} — instance={instance_id} pid={os.getpid()}")
        logger.info(f"In {len(self.guilds)} guild(s)")
        await duplicate_instance.check(self, db, alert=False)     # just records this copy; the heartbeat does the alerting (no false alarm on a redeploy)
        # One bulk query warms the automod cache for every guild, instead of one slow pool connect per guild on its first
        # message. Background task: never delays startup.
        if getattr(self, "_automod_prewarm_task", None) is None:
            self._automod_prewarm_task = asyncio.create_task(self._prewarm_automod_with_retry())
        # One-time "what's new + Music" post in each server's main channel (never the mod-log). Claimed per server in the
        # DB before sending, so it can't repeat; fire-and-forget so it never delays startup.
        if getattr(self, "_music_announce_task", None) is None:
            try:
                from modules import music_announcement
                self._music_announce_task = asyncio.create_task(music_announcement.run(self))
            except Exception:
                logger.debug("[music-announcement] could not schedule", exc_info=True)
        if self.clone_id is not None:
            await db.touch_discord_clone_heartbeat(self.clone_id)
            # Publish the clone's public avatar for the About page showcase.
            try:
                from database import get_pool
                pool = await get_pool()
                async with pool.acquire() as conn:
                    await conn.execute("ALTER TABLE discord_cloned_bots ADD COLUMN IF NOT EXISTS avatar_url TEXT")
                    await conn.execute(
                        "UPDATE discord_cloned_bots SET avatar_url = $2 WHERE clone_id = $1",
                        self.clone_id, str(self.user.display_avatar.url),
                    )
            except Exception:
                logger.exception("Could not refresh public clone avatar for clone #%s", self.clone_id)
        # Each clone tells the owner (by DM, once per distinct list) which Railway variables it needs if it is hosted as
        # its own service. Fire-and-forget: it waits a little, never raises, and never delays startup.
        if self.clone_id is not None and getattr(self, "_hosting_dm_task", None) is None:
            try:
                from modules import clone_hosting
                self._hosting_dm_task = asyncio.create_task(clone_hosting.send_hosting_guide(self))
            except Exception:
                logger.debug("[clone-hosting] could not schedule the hosting guide", exc_info=True)
        # Catches up discord_guilds for any server joined while the bot was
        # offline, and backfills invite_url for guilds the bot was already
        # in before this column existed. Checked by ROW EXISTENCE
        # (guild.id not in existing_ids), not by invite_url being set —
        # a guild the bot already knows about can legitimately have a null
        # invite_url (e.g. no create-invite permission in any channel), and
        # keying off that would re-fire _handle_new_guild on every single
        # restart for that guild. Row existence only flips once, when the
        # guild is first ever seen.
        #
        # This "genuinely new" branch matters a lot more for clones than
        # the main bot: a clone's actual gateway connection doesn't start
        # until clone_manager.py's next poll (up to POLL_INTERVAL_SECONDS
        # after /registerclone), so by the time a freshly-registered clone
        # is invited to a server and actually comes online, the real
        # on_guild_join event already fired-and-was-missed entirely — this
        # first on_ready is the only place that join is ever observed.
        # Invite lookup is skipped for already-known guilds, so this stays
        # cheap on every restart after the first.
        from modules import quiet_rebuild
        if quiet_rebuild.active():
            # Every server we're in right now already knows us.
            await quiet_rebuild.remember(self.clone_id, [g.id for g in self.guilds])
            if getattr(self, "_panel_scan", None) is None:
                self._panel_scan = asyncio.create_task(quiet_rebuild.recover_panels(self))
        existing_rows = await db.list_discord_guilds(self.clone_id, include_left=True)
        existing_ids = {g["guild_id"] for g in existing_rows}
        # Removals that happened while we were offline never fire on_guild_remove; start their 14-day clock (and purge overdue ones).
        try:
            await data_purge.sweep_departed_guilds(existing_rows, {g.id for g in self.guilds}, self.clone_id)
        except Exception:
            logger.exception("[purge] startup sweep failed")
        for guild in self.guilds:
            if guild.id in existing_ids:
                await db.upsert_discord_guild(guild.id, guild.name, guild.member_count, self.clone_id,
                                               owner_id=guild.owner_id)
                # Backfill for every guild the bot was already in BEFORE the
                # auto-listing-offer feature shipped: those guilds will
                # never fire on_guild_join again, so _handle_new_guild
                # (where offer_auto_listing normally gets called) never
                # runs for them. Calling it here too, on every on_ready,
                # is safe and cheap either way — claim_auto_listing_offer_send
                # is a single INSERT ON CONFLICT DO NOTHING, so a guild
                # that's already been asked (pre- or post-deploy) just
                # no-ops on every subsequent restart. Skipped for guilds
                # that already have a listing — no point offering to
                # auto-list something an admin already listed manually.
                # DISABLED: server listing dropped
                # try:
                #     if not await db.get_server_listing(guild.id):
                #         await offer_auto_listing(self, guild)
                # except Exception:
                #     logger.exception(f"[startup] auto-listing offer backfill failed for guild {guild.id}")
            else:
                await self._handle_new_guild(guild)

    async def on_guild_join(self, guild: discord.Guild):
        logger.info(f"Joined guild: {guild.name} ({guild.id})")
        asyncio.create_task(db.prewarm_automod_cache([guild.id], self.clone_id))  # first message in a new server shouldn't pay a cold DB fetch
        await self._handle_new_guild(guild)

    async def _auto_migrate_after_join(self, guild_id: int):
        """Background: carry an old clone's data for this server over to this clone if it is the proposed replacement."""
        try:
            if getattr(self, "clone_id", None) is None:
                return
            from modules import clone_redirect
            await clone_redirect.refresh(self.clone_id)
            if clone_redirect.locked_for_guild(guild_id):
                logger.info("[join] migration deferred: clone #%s is locked for guild %s", self.clone_id, guild_id)
                return
            migrated_from = await clone_transfer.auto_migrate_on_join(guild_id, self.clone_id)
            if migrated_from:
                logger.info(f"[join] migrated guild {guild_id} data from clone(s) {migrated_from} to #{self.clone_id}")
        except Exception:
            logger.exception(f"[join] automatic migration failed for guild {guild_id}; reconciliation will retry")

    async def _handle_new_guild(self, guild: discord.Guild):
        """Everything that should happen the first time this bot process
        (main or clone) ever observes itself being in this guild — shared
        by the live on_guild_join event and on_ready's catch-up pass for
        joins that happened while this process wasn't connected yet.

        Both triggers can legitimately fire for the *same* join within
        seconds of each other: on_guild_join dispatches immediately, but
        this method does a handful of awaited DB/HTTP calls (invite
        lookup, upsert, the owner DM's several cog sections) before it
        finishes. If the gateway reconnects during that window — which
        the "WebSocket ... ratelimited" / RESUME cycles seen in prod logs
        show does happen, even seconds into a fresh connection — on_ready
        fires again and re-runs its catch-up scan. That scan decides
        "new vs already-known" by re-querying discord_guilds, and if the
        first call's upsert_discord_guild hasn't committed yet, the guild
        still looks brand new to the second call too. Net effect: this
        method runs twice for one join, and the owner gets the combined
        join DM twice.

        The guard used to be self._new_guild_seen, an in-memory Python
        set — that only protects against the same-process race described
        above. It does nothing when TWO SEPARATE PROCESSES are briefly
        connected on the same bot token at once (e.g. a Railway redeploy
        where the old container hasn't fully exited before the new one
        starts): each process has its own independent set, so each one
        thinks it's first and each sends its own join DM — exactly the
        "I got DMed twice" bug reported in prod. db.claim_new_guild_handling
        makes the claim atomic in Postgres instead, so whichever process's
        INSERT actually lands is the only one that proceeds, no matter how
        many processes are momentarily alive."""
        from modules import quiet_rebuild
        if quiet_rebuild.seen(guild.id):
            # Record it so it counts as known; no welcome, no owner DM.
            await db.upsert_discord_guild(guild.id, guild.name, guild.member_count, self.clone_id, owner_id=guild.owner_id)
            return
        if not await db.claim_new_guild_handling(guild.id, self.clone_id):
            logger.info(f"[join] duplicate _handle_new_guild suppressed for guild {guild.id} (DB claim lost)")
            return
        # If this guild previously had data under a NOW-INACTIVE clone
        # (e.g. we decommissioned that bot and handed the owner a new
        # clone link), silently carry that data over onto this clone_id
        # before anything else runs — see migrate_guild_data_if_orphaned's
        # docstring. Guild-triggered only, no owner action needed.
        # GATED (modules/clone_transfer.py): moves data only if the owner confirmed old -> new with /admin clonedata transfer AND the old
        # clone is not live. Otherwise it logs a "blocked" row (shown by /admin clonedata status) and moves nothing.
        invite_url = await self._best_effort_invite(guild)
        await db.upsert_discord_guild(guild.id, guild.name, guild.member_count, self.clone_id, invite_url,
                                       owner_id=guild.owner_id)
        # Automatic migration (modules/clone_transfer.py): runs in the background so the join flow is never blocked. Only the proposed
        # replacement migrates; the old clone wins any conflict, and nothing here ever makes a bot leave. Servers missed here are
        # picked up by the periodic reconciliation in modules/clone_quiet.py.
        task = asyncio.create_task(self._auto_migrate_after_join(guild.id))
        self._migration_tasks = getattr(self, "_migration_tasks", set())
        self._migration_tasks.add(task)                       # keep a reference so the task is not garbage collected mid-run
        task.add_done_callback(self._migration_tasks.discard)
        await self._alert_owners_of_join(guild)
        # A moved clone added to a new server shows "new bot or pay" instead of the normal welcome.
        from modules import clone_redirect
        try:
            if await clone_redirect.on_join(self, guild):
                return
        except Exception:
            logger.exception(f"[join] moved-clone card failed for guild {guild.id}")
        # Auto-listing offer + registry-invite consent used to fire as
        # their own separate owner DM(s) here (first as two separate
        # messages, then combined into one via offer_combined_join_dm) —
        # landing as a second/third "shot" right after the combined join
        # DM above. Now folded onto that same DM's last page instead (see
        # _views_join_dm.py's join_offer handling), so needs_invite_consent
        # just gets threaded straight into _send_combined_owner_join_dm.
        await self._send_combined_owner_join_dm(guild, needs_invite_consent=invite_url is None)
        # Terms & Privacy wizard first, so it is the first thing the server sees (never raises; nothing is blocked).
        from modules import terms_accept
        await terms_accept.post_on_join(self, guild)
        welcome_cog = self.get_cog("WelcomeCog")
        if welcome_cog:
            await welcome_cog.post_setup_wizard_on_join(guild)

    async def _build_join_dm_content(self, guild: discord.Guild, clone_id) -> dict:
        """Gathers everything the combined join DM's view is built from —
        title, intro, the feature-button key order, and every cog's
        notice section (automod/ship/welcome) — without touching Discord
        at all. Split out of _send_combined_owner_join_dm so /start (see
        quickstart.py) can build the exact same content on demand,
        instead of copy-pasting this section-by-section gathering and
        risking the two drifting apart the way the old
        hardcoded-feature-key-list bug already did once (see the comment
        below on feature_keys). Returns a dict rather than a tuple so a
        future field can be added without every call site's unpacking
        needing to change.

        Deliberately excludes record_quickstart_sent (that's a one-time,
        real-join-only side effect, not content) and the listing/invite
        join_offer (also real-join-only — see is_initial_send below) —
        both stay the caller's responsibility."""
        title = "🚀 Thanks for adding me!"
        intro = f"Here's everything worth knowing about **{guild.name}** in one message:"
        intro += "\n\n🔁 **Need this again?** Run `/start` anytime in your server and I'll DM you this setup guide again."

        feature_keys = []
        quickstart_cog = self.get_cog("QuickstartCog")
        if quickstart_cog:
            # See the historical note this replaced: a hardcoded list here
            # used to duplicate FEATURE_TOGGLES' own key order and could
            # silently drift from it. Reading FEATURE_TOGGLES.keys()
            # directly removes that second list entirely.
            from discord_bot.cogs._views_join_dm import FEATURE_TOGGLES
            feature_keys = list(FEATURE_TOGGLES.keys())

        notices = []
        automod_cog = self.get_cog("AutomodCog")
        if automod_cog:
            try:
                for notice_title, body in await automod_cog.build_join_notice_fields(guild, clone_id=clone_id):
                    notices.append((notice_title, body))
            except Exception:
                logger.exception(f"[join-dm] automod section failed for guild {guild.id}")

        ship_cog = self.get_cog("ShipCog")
        if ship_cog:
            try:
                field = await ship_cog.build_join_notice_field(guild)
                if field:
                    notices.append((field[0], field[1]))
            except Exception:
                logger.exception(f"[join-dm] ship section failed for guild {guild.id}")

        welcome_cog = self.get_cog("WelcomeCog")
        if welcome_cog:
            try:
                field = await welcome_cog.build_join_notice_field(guild, clone_id=clone_id)
                if field:
                    notices.append((field[0], field[1]))
            except Exception:
                logger.exception(f"[join-dm] ultra pack section failed for guild {guild.id}")

        return {
            "title": title, "intro": intro, "feature_keys": feature_keys, "notices": notices,
            "has_quickstart_cog": quickstart_cog is not None,
        }

    async def _build_join_dm_view(self, guild: discord.Guild, clone_id, content: dict,
                                   join_offer: dict = None, dm: bool = False,
                                   compact: bool = False) -> discord.ui.LayoutView:
        """Turns _build_join_dm_content's output into an actual
        JoinDMLayoutView — split out for the same reason as that method:
        one shared place both the real on-join send and the on-demand
        /start resend build from, so they can never render differently
        for the same guild state."""
        if compact:
            # Opt-in only (compact=True): one short line + panel button, with the long guide one
            # tap away ("Full setup guide"). The default is the FULL guide, which opens by itself
            # on join, on the backup send and on /start.
            from discord_bot.cogs._views_quickstart_pointer import QuickstartPointerView
            jump_url = None
            if dm:
                from discord_bot.cogs._views_join_dm import _default_text_channel
                channel = _default_text_channel(guild)
                jump_url = channel.jump_url if channel is not None else f"https://discord.com/channels/{guild.id}"
            return QuickstartPointerView(
                guild.id, clone_id, guild_name=guild.name, jump_url=jump_url, dm=dm, join_offer=join_offer,
            )
        from discord_bot.cogs._views_join_dm import _enabled_feature_keys, _fresh_ad_for_join_dm
        enabled = await _enabled_feature_keys(guild.id, clone_id)
        # Freshest approved sponsored ad only, rendered on the last page
        # only — see JoinDMLayoutView's is_last_page handling.
        fresh_ad = await _fresh_ad_for_join_dm(self)
        return build_join_dm_view(
            guild.id, clone_id=clone_id, feature_keys=content["feature_keys"],
            intro=content["intro"], title=content["title"], notices=content["notices"],
            enabled_keys=enabled, guild_name=guild.name, join_offer=join_offer, fresh_ad=fresh_ad,
        )

    async def _send_combined_owner_join_dm(self, guild: discord.Guild, *, is_initial_send: bool = True,
                                            needs_invite_consent: bool = False):
        """Single consolidated DM to the server owner covering everything
        that used to be several separate on-join DMs (quickstart tips,
        automod's log-channel/word-filter notices, ship's onboarding
        blurb). Best-effort throughout: any individual section that fails
        to build is just skipped, never blocks the others.

        Carries "Remind me later" / "Don't ask again" buttons
        (_views_join_dm.OwnerJoinDMView) — skips sending entirely if the
        owner already hit "Don't ask again" on a previous send (including
        re-sends from join_dm_reminder_loop below).

        The quickstart cog's interactive "want me to create these
        channels?" follow-up still has to be its own message (it carries
        buttons a plain embed field can't hold), so it's sent right after
        as a second, unavoidable message — everything else is now one."""
        clone_id = getattr(self, "clone_id", None)
        if await db.is_join_dm_dismissed(guild.id, clone_id):
            return

        try:
            owner = await resolve_guild_owner(guild)
        except (discord.HTTPException, discord.Forbidden):
            owner = None
        if owner is None or owner.bot:
            return

        # Components V2 rebuild: the message is now one JoinDMLayoutView
        # (see _views_join_dm.py) where every feature's text and its
        # "Turn on" button live in the same Section component — there's
        # no longer a separate embed-fields list and a separate button
        # list that can drift out of sync (that mismatch is exactly what
        # produced the owner-reported bug of buttons floating apart from
        # their text). _build_join_dm_content/_build_join_dm_view above
        # do all the actual gathering/layout now.
        content = await self._build_join_dm_content(guild, clone_id)
        record_quickstart_sent = content["has_quickstart_cog"]

        # The one-time listing/registry-invite asks (see _views_join_dm.py's
        # join_offer rendering) — only ever computed on the actual join,
        # never on join_dm_reminder_loop's resends, so the owner isn't
        # re-asked "want me to list this?" every time the reminder fires.
        # claim_auto_listing_offer_send is the same atomic one-shot claim
        # _views_auto_listing_offer.py always used, so this is still only
        # ever True the very first time this runs for a guild no matter
        # how many processes/resends race it.
        show_listing = False
        if is_initial_send:
            try:
                show_listing = await db.claim_auto_listing_offer_send(guild.id, clone_id)
            except Exception:
                logger.exception(f"[join-dm] listing-offer claim failed for guild {guild.id}")
        show_invite = is_initial_send and bool(needs_invite_consent)
        # (The one-time "list your server on Disguild" reminder is not sent any more: the directory isn't ready, and the
        # join DM's Scam Shield button took that slot. db.claim_disguild_list_reminder is kept for when it comes back, and
        # it is NOT claimed here, so no server burns its one-time reminder for a button that is never drawn.)
        owner_join_offer = ({"show_listing": show_listing, "show_invite": show_invite}
                            if (show_listing or show_invite) else None)
        # Registry-invite consent stays owner-DM-only (same as the old
        # standalone _views_registry_invite_consent.py never had a channel
        # fallback) — the in-server backup copy below only ever offers the
        # listing half.
        backup_join_offer = {"show_listing": show_listing, "show_invite": False} if show_listing else None

        dm_sent = False
        try:
            view = await self._build_join_dm_view(guild, clone_id, content, join_offer=owner_join_offer, dm=True)
            await owner.send(view=view)
            dm_sent = True
            # Only recorded as "sent" once the DM actually goes out — this
            # used to fire right after building the quickstart section's
            # embed fields, before owner.send was even attempted, so an
            # owner with closed DMs (Forbidden below) was silently marked
            # as notified and never got a retry or a follow-up. Still
            # gated on record_quickstart_sent so behavior matches before:
            # only recorded when QuickstartCog was loaded and its section
            # built successfully.
            if record_quickstart_sent:
                await db.mark_quickstart_dm_sent(guild.id, clone_id)
        except (discord.HTTPException, discord.Forbidden, discord.NotFound):
            logger.info(f"[join-dm] Could not DM combined join notice to owner of guild {guild.id}")
        except Exception:
            logger.exception(f"[join-dm] Unexpected failure sending combined join DM for guild {guild.id}")

        # Backup copy posted in-server too — the DM above is the primary
        # copy, but a closed-DMs owner (the exact case caught above) would
        # otherwise never see any of this. Best-effort and independent of
        # whether the DM succeeded: even when the DM lands fine, an owner
        # who reads the server before their DMs still gets it, and every
        # feature button below already re-checks Manage Server permission
        # per-click, so it's safe for any staff member to see and use, not
        # just the owner.
        #
        # Gated on is_initial_send so this only ever posts once, on the
        # actual join — join_dm_reminder_loop calls this same function
        # again (with is_initial_send=False) for owners who haven't
        # dismissed the DM, and without this gate every hourly reminder
        # resend would also dump a fresh backup copy into the server,
        # which is redundant once the first one is already sitting there.
        if is_initial_send:
            try:
                from discord_bot.cogs._views_join_dm import _default_text_channel
                channel = _default_text_channel(guild)
                if channel is not None:
                    backup_view = await self._build_join_dm_view(guild, clone_id, content, join_offer=backup_join_offer)
                    await channel.send(view=backup_view)
            except (discord.HTTPException, discord.Forbidden, discord.NotFound):
                logger.info(f"[join-dm] Could not post backup join notice in guild {guild.id}")
            except Exception:
                logger.exception(f"[join-dm] Unexpected failure posting backup join notice for guild {guild.id}")

        # No automatic second message here anymore. Channel-creation used
        # to always get its own follow-up DM, sent unconditionally right
        # after this one — meaning the owner was offered channel setup
        # twice, in two disconnected messages, before touching either.
        # Now the "📁 Create suggested channels" field/button above is the
        # only entry point: tapping it swaps this same message into the
        # picker in place (see _enable_channels in _views_join_dm.py), so
        # there's a single live channel-creation UI, never two out of sync.

    @tasks.loop(hours=1)
    async def join_dm_reminder_loop(self):
        """Resends _send_combined_owner_join_dm once for any guild whose
        owner hit "Remind me later" and whose remind_at has come due.
        _send_combined_owner_join_dm itself re-checks the dismissed flag,
        so a "Don't ask again" click in the meantime still short-circuits
        this. remind_at is cleared either way so a guild is never
        re-queued after this pass."""
        clone_id = getattr(self, "clone_id", None)
        try:
            guild_ids = await db.list_due_join_dm_reminders(clone_id)
        except Exception:
            logger.exception("[join-dm] reminder loop: failed to list due reminders")
            return
        for guild_id in _rest.awake("join_dm", guild_ids):
            guild = self.get_guild(guild_id)
            try:
                if guild is not None:
                    await self._send_combined_owner_join_dm(guild, is_initial_send=False)
            except Exception:
                logger.exception(f"[join-dm] reminder loop: resend failed for guild {guild_id}")
            finally:
                await db.clear_join_dm_remind_at(guild_id, clone_id)

    @join_dm_reminder_loop.before_loop
    async def _before_join_dm_reminder_loop(self):
        await self.wait_until_ready()

    @tasks.loop(hours=1)
    async def payment_reminder_loop(self):
        """Auto-DMs a fresh Gumroad payment link, once, to anyone whose ad
        (submitted via /ad submit or the join DM's Advertise button) has
        sat pending for a while with no payment — the "old ones" that
        never got their checkout link followed up on.

        Runs in every bot process (main + every clone) because
        ad_submissions has no clone/guild attribution to know which bot
        actually shares a server with the submitter (DMs need that);
        claim_ad_payment_reminder's atomic UPDATE ensures only the one
        process that successfully claims a given ad actually sends for
        it, so this is safe to run everywhere without double-DMing.
        """
        from modules.ads_marketplace import (
            get_pending_ads_awaiting_payment_reminder, claim_ad_payment_reminder,
            unclaim_ad_payment_reminder,
        )
        from gumroad_payments import build_link, new_reference

        try:
            ads = await get_pending_ads_awaiting_payment_reminder()
        except Exception:
            logger.exception("[ad-payment-reminder] failed to list due ads")
            return

        for ad in ads:
            if not await claim_ad_payment_reminder(ad["id"]):
                continue  # another process already won this one
            try:
                user = self.get_user(ad["user_id"]) or await self.fetch_user(ad["user_id"])
                budget = float(ad["budget_usd"])
                reference = f"gum_ad_placement_{ad['user_id']}_{secrets.token_hex(4)}_ad{ad['id']}"
                link = build_link("ad_placement", ad["user_id"], reference)
                if not link:
                    continue
                await db.log_payment(
                    ad["user_id"], budget, reference, status="pending",
                    payment_type="ad_placement", chat_id=None, provider="gumroad",
                    clone_id=self.clone_id,
                )
                view = discord.ui.View(timeout=None)
                view.add_item(discord.ui.Button(label="💳 Pay on Gumroad", url=link, style=discord.ButtonStyle.link))
                await user.send(
                    f"👋 Following up on your ad **#{ad['id']} — {ad['ad_title']}** ({ad['company_name']}) — "
                    f"it's still pending because we never saw a payment come through. Pay **${budget:.2f}** "
                    f"below to get it approved and placed (combined join DM + every clone's bump channel).",
                    view=view,
                )
            except (discord.Forbidden, discord.NotFound):
                # This process doesn't share a server with them (or their DMs
                # are closed) — unclaim so a different clone process, or this
                # same one after the submitter opens DMs, gets a shot next hour.
                await unclaim_ad_payment_reminder(ad["id"])
            except Exception:
                logger.exception(f"[ad-payment-reminder] failed to DM ad {ad['id']}")
                await unclaim_ad_payment_reminder(ad["id"])

    @payment_reminder_loop.before_loop
    async def _before_payment_reminder_loop(self):
        await self.wait_until_ready()

    async def _owner_ids_for_alert(self) -> list:
        """Who gets DM'd when this bot is added to a new server.

        Main bot: every configured clone admin (DISCORD_CLONE_ADMIN_IDS) —
        there's no single "owner" for the main bot, it's run by the whole
        admin team.
        Clone: just the one Discord user who registered this clone via
        /registerclone (discord_cloned_bots.owner_id) — clones are
        single-owner by design.
        """
        if self.clone_id is None:
            return list(DISCORD_CLONE_ADMIN_IDS)
        clone = await db.get_discord_clone(self.clone_id)
        if clone and clone.get("owner_id"):
            return [clone["owner_id"]]
        return []

    async def _alert_owners_of_join(self, guild: discord.Guild):
        """Send main-bot join alerts by DM; clone join alerts go to that clone's private support channel."""
        clone_id = getattr(self, "clone_id", None)
        try:
            owner = await resolve_guild_owner(guild)
        except (discord.HTTPException, discord.Forbidden):
            owner = None

        embed = discord.Embed(
            title="🔔 Bot added to a new server",
            description=f"**{guild.name}**",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Server ID", value=str(guild.id), inline=True)
        embed.add_field(name="Members", value=str(guild.member_count or "?"), inline=True)
        if owner:
            embed.add_field(name="Server Owner", value=f"{owner} ({owner.id})", inline=False)
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        if clone_id is not None:
            # Clones are not members of the support server. The main bot provisions
            # one private channel + webhook per clone; this clone posts only to its
            # own webhook and never DMs the clone owner about a server join.
            try:
                from modules import clone_join_feed_store
                _channel_id, webhook_url = await clone_join_feed_store.get(clone_id)
                if not webhook_url:
                    logger.warning("[join-alert] no support channel is provisioned for clone #%s; alert not DM'd", clone_id)
                    return
                webhook = discord.Webhook.from_url(webhook_url, client=self)
                await webhook.send(
                    embed=embed,
                    username=f"Clone #{clone_id} join alerts",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            except Exception:
                logger.exception("[join-alert] could not post to the private support channel for clone #%s", clone_id)
                return

        owner_ids = await self._owner_ids_for_alert()
        for user_id in owner_ids:
            try:
                user = self.get_user(user_id) or await self.fetch_user(user_id)
                await user.send(embed=embed)
            except (discord.HTTPException, discord.Forbidden, discord.NotFound):
                logger.warning("Could not DM join alert to owner %s", user_id)

    async def on_guild_remove(self, guild: discord.Guild):
        logger.info(f"Left guild: {guild.name} ({guild.id})")
        await db.mark_discord_guild_left(guild.id, self.clone_id)
        # So a genuine future re-join is treated as new again and gets its
        # join DM, instead of being permanently blocked by the claim row
        # from this membership (see db.claim_new_guild_handling).
        await db.clear_new_guild_claim(guild.id, self.clone_id)
        # Data is NOT deleted now: the server keeps everything for data_purge.GUILD_PURGE_GRACE_DAYS (14 days) so an
        # accidental kick can be undone by re-adding the bot (that clears left_at). guild_purge_loop wipes it after that.
        # Payments and moderation/security records are always kept (see modules/data_purge.py).
        if data_purge.guild_purge_enabled():
            logger.info(f"[purge] guild {guild.id} data will be deleted in {data_purge.GUILD_PURGE_GRACE_DAYS} days "
                        "unless the bot is re-added")

    @tasks.loop(hours=1)
    async def guild_purge_loop(self):
        """Deletes the data of servers the bot has been gone from for 14+ days (main bot and every clone)."""
        if not data_purge.guild_purge_enabled() or not self.guilds:
            return
        try:
            rows = await db.list_discord_guilds(self.clone_id, include_left=True)
            await data_purge.sweep_departed_guilds(rows, {g.id for g in self.guilds}, self.clone_id)
        except Exception:
            logger.exception("[purge] hourly sweep failed")

    @guild_purge_loop.before_loop
    async def _before_guild_purge_loop(self):
        await self.wait_until_ready()

    @tasks.loop(seconds=60)
    async def _owner_snapshot_loop(self):
        """Primary bot only: publishes live health / masked logs / masked config for the web owner area."""
        try:
            from modules import admin_snapshot
            await admin_snapshot.publish(self, db)
        except Exception:
            logger.warning("[snapshot] loop tick failed", exc_info=True)

    @_owner_snapshot_loop.before_loop
    async def _before_owner_snapshot(self):
        await self.wait_until_ready()

    @tasks.loop(minutes=5)
    async def _heartbeat_loop(self):
        """Lets /myclones show "last seen" rather than just "registered" —
        clone_manager.py only knows whether the *process* is alive, not
        whether the bot ever actually completed login, so this is the
        stronger liveness signal. Also the duplicate-instance check (a bot logged in twice)."""
        if self.clone_id is not None:
            await db.touch_discord_clone_heartbeat(self.clone_id)
        from modules import duplicate_instance
        await duplicate_instance.check(self, db)


    # ── rotating status ("the text under the bot's name that keeps changing") ──
    # Bots can't use custom-status text, but they can show "Playing / Watching /
    # Listening to ..." and change it on a timer. Discord rate-limits presence
    # updates (about 5 per 20s), so keep the interval at 20s or more. Runs on the
    # main bot AND every clone (each clone process has its own gateway connection,
    # so the rate limit is per bot, not shared).
    _status_index = 0

    def _status_messages(self):
        members = sum((g.member_count or 0) for g in self.guilds)
        return [
            discord.Activity(type=discord.ActivityType.watching, name=f"{members:,} members"),
            discord.Activity(type=discord.ActivityType.playing, name="/help for commands"),
            discord.Activity(type=discord.ActivityType.listening, name="your anime requests"),
            discord.Activity(type=discord.ActivityType.playing, name="/aichat to chat with me"),
            discord.Activity(type=discord.ActivityType.playing, name="Leveling • /levelrole setup"),
            discord.Activity(type=discord.ActivityType.watching, name="Honeypot LIVE • /honeypot"),
            discord.Activity(type=discord.ActivityType.playing, name="Welcome setup • /welcome setup"),
        ]

    @tasks.loop(seconds=30)
    async def status_rotation_loop(self):
        try:
            # Owner-panel status editor (modules/admin_safety.py). No custom
            # entries (or any DB problem) = exactly the built-in rotation below.
            from modules.admin_safety import load_status_rotation, render_status_text
            custom, presence = await load_status_rotation()
            presence_status = {
                "idle": discord.Status.idle, "dnd": discord.Status.dnd,
            }.get(presence, discord.Status.online)
            if custom:
                kind, text = custom[self._status_index % len(custom)]
                servers = len(self.guilds)
                members = sum((g.member_count or 0) for g in self.guilds)
                activity = discord.Activity(
                    type=getattr(discord.ActivityType, kind, discord.ActivityType.playing),
                    name=render_status_text(text, servers, members) or "online")
            else:
                messages = self._status_messages()
                activity = messages[self._status_index % len(messages)]
            self._status_index += 1
            await self.change_presence(status=presence_status, activity=activity)
        except Exception:
            logger.debug("[status] rotation skipped", exc_info=True)

    @status_rotation_loop.before_loop
    async def _before_status_rotation_loop(self):
        await self.wait_until_ready()


async def _resolve_token(clone_id: int = None) -> str:
    """Returns the bot token to log in with. clone_id=None means the main
    bot (token from env). Otherwise looks up and decrypts the clone's
    stored token — raises if the clone doesn't exist or isn't active, so a
    stale/removed clone_manager entry fails loudly instead of silently
    logging in as the main bot with the wrong identity."""
    if clone_id is None:
        if not DISCORD_BOT_TOKEN:
            raise RuntimeError(
                "DISCORD_BOT_TOKEN is not set. Set it in your environment "
                "(Railway Variables tab, or a local .env) before running the Discord bot."
            )
        return DISCORD_BOT_TOKEN

    from utils.crypto import secret_manager  # local import: only needed in clone mode

    clone = await db.get_discord_clone(clone_id)
    if not clone:
        raise RuntimeError(f"No discord_cloned_bots row with clone_id={clone_id}.")
    if clone["status"] != "active":
        raise RuntimeError(f"Clone #{clone_id} is not active (status={clone['status']}).")

    token = secret_manager.decrypt(clone["bot_token_encrypted"])
    if not token:
        raise RuntimeError(f"Could not decrypt stored token for clone #{clone_id} — check ENCRYPTION_KEY.")
    return token


async def main():
    parser = argparse.ArgumentParser(description="Run the Discord bot (main or a specific clone).")
    parser.add_argument(
        "--clone-id", type=int, default=None,
        help="Run as this registered clone instead of the main bot (see discord_cloned_bots).",
    )
    args = parser.parse_args()

    if args.clone_id is None and primary_bot.is_welcome_token(DISCORD_BOT_TOKEN):
        # Welcome Bot's token set on the bot service: run as clone #1 so its settings and premium are kept.
        args.clone_id = primary_bot.WELCOME_CLONE_ID
        sys.argv += ["--clone-id", str(args.clone_id)]   # some modules read the command line
        token = DISCORD_BOT_TOKEN
        logger.info("[startup] Welcome Bot token found: running as clone #1")
    else:
        token = await _resolve_token(args.clone_id)

    # Retry login with real backoff instead of letting the process crash and
    # relying on Railway's restart policy — that restarts almost instantly
    # (~1.5s between attempts, per production logs), which is a tight loop
    # hammering Discord's login endpoint. That's what trips Cloudflare's
    # abuse-protection "error 1015" IP-level ban in front of discord.com —
    # a ban that then makes EVERY subsequent attempt fail too, including
    # ones that would've otherwise succeeded, until it expires. Backing off
    # for real here is what lets that ban actually clear instead of being
    # continuously re-triggered.
    delay = 30
    max_delay = 600  # 10 minutes
    attempt = 0
    while True:
        attempt += 1
        bot = AnimeBotDiscord(clone_id=args.clone_id)
        try:
            async with bot:
                if args.clone_id is not None:   # clones only: the main bot's shutdown path is untouched
                    # The supervisor parks fully-locked clones with SIGTERM: close the gateway and DB pool cleanly.
                    try:
                        import signal
                        asyncio.get_running_loop().add_signal_handler(
                            signal.SIGTERM, lambda b=bot: asyncio.ensure_future(b.close()))
                    except (NotImplementedError, RuntimeError):
                        pass
                await bot.start(token)
            return  # bot.start() only returns on a clean shutdown
        except discord.HTTPException as e:
            if e.status == 429:
                logger.error(
                    "[startup] Login rate-limited (attempt %d) — likely a Cloudflare "
                    "block from too-frequent restarts, not a normal Discord rate limit. "
                    "Backing off %ds before retrying.", attempt, delay,
                )
            else:
                logger.exception("[startup] Login failed with HTTP %s (attempt %d) — backing off %ds.",
                                  e.status, attempt, delay)
        except Exception:
            logger.exception("[startup] bot.start() failed (attempt %d) — backing off %ds.", attempt, delay)

        await asyncio.sleep(delay)
        delay = min(delay * 2, max_delay)


if __name__ == "__main__":
    asyncio.run(main())

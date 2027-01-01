# path: discord_bot/cogs/guild_activity.py

"""Feeds modules.guild_activity: stamps servers on messages, commands and voice, saves the stamps every 10 minutes.

Also (main bot only) keeps a private #bot-sleep-log channel in the support server, created on demand, where it posts
what went to sleep or woke up (loops from modules.sleep_events, servers that turned dormant or active again) and a
daily summary."""

from modules import primary_bot
import json
import logging
import time

import discord
from discord.ext import commands, tasks

from database import db
from modules import guild_activity as ga
from modules import sleep_events as se

logger = logging.getLogger(__name__)

CHANNEL_NAME = "bot-sleep-log"
CHANNEL_KEY = "sleep_log_channel_id"
NO_MENTIONS = discord.AllowedMentions.none()
RELAY_PREFIX = "sleep_events:"


class GuildActivityCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._key = ga.setting_key(getattr(bot, "clone_id", None))
        self._loaded = False
        self._dormant_prev = None       # None until the first pass: that one is silent
        self._sleep_prev = None         # same, for servers whose nonessential jobs are asleep
        self._stage_prev: dict = {}     # guild id -> deepest sleep stage already logged
        self._rest_prev = None          # guild id -> rest hours already logged; None until the silent first pass
        ga.tracker.on_wake(self._on_wake)
        self._channel_id = 0
        self._digest_started = False
        self._flush.start()
        if self._is_main():
            self._post_loop.start()
            self._digest_loop.start()
        elif se.enabled():
            self._relay_loop.start()

    def _is_main(self) -> bool:
        return primary_bot.is_primary(getattr(self.bot, "clone_id", None)) and se.enabled()

    async def cog_load(self):
        try:        # before any job asks: a restart must not treat resting servers as new
            ga.tracker.load(await db.get_global_setting(self._key))
            self._loaded = True
        except Exception:
            logger.warning("[guild-activity] early load failed, the save loop will retry", exc_info=True)

    def cog_unload(self):
        ga.tracker.remove_wake_hook(self._on_wake)
        self._flush.cancel()
        self._post_loop.cancel()
        self._digest_loop.cancel()
        self._relay_loop.cancel()

    # Meaningful activity = a person did something: a message, a command/button/modal, joining voice, joining the server,
    # reacting. Bots, webhooks and plain gateway noise (presence, typing, edits, leaves) never count, so they can neither
    # wake a sleeping server nor keep an idle one awake. Touching is cheap (a dict write at most every 5 minutes).
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is not None and not message.author.bot:
            ga.tracker.touch(message.guild.id, "message")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        ga.tracker.touch(interaction.guild_id, "interaction")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if after.channel is not None and not member.bot:
            ga.tracker.touch(member.guild.id, "voice")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not member.bot:
            ga.tracker.touch(member.guild.id, "member join")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.guild_id and not (payload.member and payload.member.bot) \
                and payload.user_id != getattr(self.bot.user, "id", None):
            ga.tracker.touch(payload.guild_id, "reaction")

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        ga.tracker.touch(guild.id, "bot added")

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        ga.tracker.forget(guild.id)

    def _on_wake(self, guild_id: int, reason: str, quiet) -> None:
        g = self.bot.get_guild(guild_id)
        hours = (quiet or 0) / 3600
        se.emit("guild_wake", str(guild_id), f"☀️ **{g.name if g else guild_id}** woke up ({reason}) after {hours:.0f}h quiet: "
                                              "its paused background jobs are back.")

    @tasks.loop(minutes=10)
    async def _flush(self):
        try:
            if not self._loaded:
                ga.tracker.load(await db.get_global_setting(self._key))
                self._loaded = True
            ids = [g.id for g in self.bot.guilds]
            ga.tracker.seed(ids)
            for g in self.bot.guilds:      # people sitting in voice send no events, but the server is in use
                if any(not m.bot for ch in getattr(g, "voice_channels", ()) if ch != getattr(g, "afk_channel", None)
                       for m in ch.members):
                    ga.tracker.touch(g.id, "voice")
            ga.tracker.forget_missing(ids)
            self._report_dormancy()
            self._report_sleep()
            self._report_rest()
            if ga.tracker.dirty:
                ga.tracker.dirty = False
                await db.set_global_setting(self._key, ga.tracker.dump())
        except Exception:
            ga.tracker.dirty = True
            logger.warning("[guild-activity] save failed, will retry", exc_info=True)

    def _report_dormancy(self) -> None:
        now_dormant = {g.id for g in self.bot.guilds if ga.tracker.is_dormant(g.id, member_count=getattr(g, "member_count", None))}
        prev, self._dormant_prev = self._dormant_prev, now_dormant
        if prev is None:
            return
        for gid in now_dormant - prev:
            g = self.bot.get_guild(gid)
            se.emit("dormant", str(gid), f"🌙 **{g.name if g else gid}** went dormant: no activity for {ga.dormant_days_for(getattr(g, 'member_count', None))} days, "
                                          "so cat spawns and Ship are paused there.")
        for gid in prev - now_dormant:
            g = self.bot.get_guild(gid)
            se.emit("active", str(gid), f"☀️ **{g.name if g else gid}** is active again: cat spawns and Ship are back on.")

    def _report_sleep(self) -> None:
        """Logs servers entering sleep (wake is logged the moment it happens, in _on_wake). The first pass after a start is
        silent apart from one summary line: the sleep state is rebuilt from the saved activity stamps, not announced again."""
        now_sleeping = {g.id for g in self.bot.guilds
                        if ga.tracker.is_sleeping(g.id, getattr(g, "member_count", None))}
        prev, self._sleep_prev = self._sleep_prev, now_sleeping
        stages = {gid: ga.tracker.sleep_stage(gid, getattr(self.bot.get_guild(gid), "member_count", None)) for gid in now_sleeping}
        old_stages, self._stage_prev = self._stage_prev, stages
        if prev is not None:
            for gid, st in stages.items():
                if gid in prev and st > old_stages.get(gid, st):
                    logger.info("[guild-sleep] guild=%s sleeps deeper: stage %d (%s), rarely-needed checks now every %.0fh",
                                gid, st, {2: "weeks", 3: "months"}.get(st, "days"), ga.tracker.recheck_seconds(st) / 3600)
        if prev is None:
            logger.info("[guild-sleep] %d of %d servers are asleep (restored from saved activity, nothing was reset)",
                        len(now_sleeping), len(self.bot.guilds))
            return
        for gid in now_sleeping - prev:
            g = self.bot.get_guild(gid)
            quiet = ga.tracker.quiet_seconds(gid) or 0
            logger.info("[guild-sleep] guild=%s ASLEEP: no activity for %.1f days (limit %dd); nonessential jobs paused, "
                        "moderation/verification/welcome/gateway unaffected", gid, quiet / 86400, ga.sleep_days())
            se.emit("guild_sleep", str(gid), f"😴 **{g.name if g else gid}** fell asleep: no activity for {quiet / 86400:.1f} days. "
                                              "Promos, reminders and slow feed polls pause there; moderation, verification and welcome stay on.")

    def _report_rest(self) -> None:
        """One entry each time a server moves to a longer rest (2h, 17h, 34h); never repeated while it stays there. The
        first pass after a start only records where each server is, so a redeploy doesn't announce them all again."""
        now = {g.id: ga.tracker.rest_hours(g.id) for g in self.bot.guilds}
        prev, self._rest_prev = self._rest_prev, now
        if prev is None:
            return
        for gid, hours in now.items():
            if hours > prev.get(gid, 0):
                g = self.bot.get_guild(gid)
                quiet = (ga.tracker.quiet_seconds(gid) or 0) / 3600
                logger.info("[guild-rest] guild=%s REST %dh: quiet for %.0fh", gid, hours, quiet)
                se.emit("guild_rest", f"{gid}:{hours}", f"💤 **{g.name if g else gid}** (`{gid}`) is now on **{hours}h rest**: "
                                                        f"quiet for {quiet:.0f}h.")

    async def _log_channel(self):
        """The private log channel in the support server: saved id, then by name, else created. None when not possible."""
        from config import DISCORD_SUPPORT_SERVER_ID
        guild = self.bot.get_guild(DISCORD_SUPPORT_SERVER_ID) if DISCORD_SUPPORT_SERVER_ID else None
        if guild is None:
            return None
        saved = self._channel_id or int(await db.get_global_setting(CHANNEL_KEY) or 0)
        ch = guild.get_channel(saved) if saved else None
        if ch is None:
            ch = discord.utils.get(guild.text_channels, name=CHANNEL_NAME)
        created = False
        if ch is None:
            me = guild.me
            if me is None or not me.guild_permissions.manage_channels:
                logger.warning("[sleep-log] no Manage Channels permission in the support server, cannot create #%s", CHANNEL_NAME)
                return None
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True),
            }
            ch = await guild.create_text_channel(
                CHANNEL_NAME, overwrites=overwrites, reason="Bot sleep log (what was put to sleep or woke up)",
                topic="What the bot put to sleep to save resources, and what woke up again: idle loops, dormant servers, daily summary.")
            created = True
        if ch.id != saved:
            await db.set_global_setting(CHANNEL_KEY, str(ch.id))
        self._channel_id = ch.id
        if created:
            await ch.send(embed=discord.Embed(
                title="💤 Bot sleep log",
                description=("The bot posts here when it puts something to sleep to save resources, and when it wakes up again.\n\n"
                             "😴 a background job found nothing to do and now checks less often\n"
                             "☀️ it found work and is back at full speed\n"
                             "🌙 a server was silent for a long time, so optional fun features (cat spawns, Ship) pause there\n"
                             "📊 a summary once a day\n\n"
                             "Important jobs (giveaways, scheduled messages, anti-raid, verification) wake instantly when there is work; "
                             "sleeping only means checking the database less often."),
                color=0x5865F2), allowed_mentions=NO_MENTIONS)
        return ch

    @tasks.loop(minutes=2)
    async def _relay_loop(self):
        """Clones: hand their events to the main bot (it is the one in the support server) as one small row."""
        try:
            if not se.pending():
                return
            name = getattr(self.bot.user, "name", None) or f"clone {getattr(self.bot, 'clone_id', '?')}"
            lines = [f"[{name}] {text}" for _kind, text in se.drain(30)]
            if lines:
                key = f"{RELAY_PREFIX}{getattr(self.bot, 'clone_id', 'x')}:{int(time.time() * 1000)}"
                await db.set_global_setting(key, json.dumps(lines))
        except Exception:
            logger.warning("[sleep-log] relay to the main bot failed", exc_info=True)

    async def _collect_relayed(self) -> list:
        """Main bot: takes (atomically deletes) the rows clones left behind. Bounded per pass."""
        rows = await db.fetch("DELETE FROM bot_global_settings WHERE key IN (SELECT key FROM bot_global_settings "
                              "WHERE key LIKE $1 ORDER BY key LIMIT 20) RETURNING key, value", RELAY_PREFIX + "%")
        lines = []
        for r in sorted(rows, key=lambda r: r["key"].rsplit(":", 1)[-1]):
            try:
                lines.extend(str(x) for x in json.loads(r["value"]))
            except Exception:
                logger.debug("swallowed exception in GuildActivityCog._collect_relayed", exc_info=True)
                continue
        return lines

    @tasks.loop(minutes=2)
    async def _post_loop(self):
        try:
            waiting = bool(await db.fetchval("SELECT 1 FROM bot_global_settings WHERE key LIKE $1 LIMIT 1", RELAY_PREFIX + "%"))
            if not se.pending() and not waiting:
                return
            ch = await self._log_channel()
            if ch is None:
                return          # events wait (bounded) until the channel can exist
            lines = [text for _kind, text in se.drain(15)]
            if waiting:
                lines.extend(await self._collect_relayed())
            lines = lines[:25]
            if lines:
                await ch.send(embed=discord.Embed(description="\n".join(lines)[:3900], color=0x2B2D31),
                              allowed_mentions=NO_MENTIONS)
        except Exception:
            logger.warning("[sleep-log] post failed", exc_info=True)

    @tasks.loop(hours=24)
    async def _digest_loop(self):
        try:
            if not self._digest_started:
                self._digest_started = True      # the first tick is startup, not a day
                return
            ch = await self._log_channel()
            if ch is None:
                return
            c = se.reset_digest()
            dormant = len(self._dormant_prev or ())
            total = len(self.bot.guilds)
            await ch.send(embed=discord.Embed(
                title="📊 Daily sleep summary",
                description=(f"Jobs that went to sleep: **{c['sleep']}**, woke up: **{c['wake']}** "
                             f"(repeat notices held back: {c['suppressed']})\n"
                             f"Servers that went dormant: **{c['dormant']}**, came back: **{c['active']}**\n"
                             f"Servers that fell asleep: **{c['guild_sleep']}**, woke up: **{c['guild_wake']}**\n"
                             f"Dormant right now: **{dormant}** of **{total}** servers, asleep: **{len(self._sleep_prev or ())}**"),
                color=0x57F287), allowed_mentions=NO_MENTIONS)
        except Exception:
            logger.warning("[sleep-log] digest failed", exc_info=True)

    @_relay_loop.before_loop
    async def _before_relay(self):
        await self.bot.wait_until_ready()

    @_post_loop.before_loop
    async def _before_post(self):
        await self.bot.wait_until_ready()

    @_digest_loop.before_loop
    async def _before_digest(self):
        await self.bot.wait_until_ready()

    @_flush.before_loop
    async def _before_flush(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildActivityCog(bot))

# path: discord_bot/cogs/bot_builder_nudge.py

"""One Build Bot reminder per server, posted in the mod-log channel (never a DM) with a Build Bot button. No commands.
The reminder is claimed in the database BEFORE it is sent (modules/bot_builder_pitch.py), so a restart can never post it twice."""

from modules import quiet_rebuild
import asyncio
import logging

import discord
from discord.ext import commands, tasks

from database import db
from modules import bot_builder_pitch as pitch
from modules import guild_activity

from modules import guild_activity as _rest

logger = logging.getLogger(__name__)


def reminder_view() -> discord.ui.LayoutView:
    from discord_bot.cogs._views_bot_builder import BuilderOpenButton
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.green())
    box.add_item(discord.ui.TextDisplay(pitch.reminder_text()))
    box.add_item(discord.ui.Separator())
    box.add_item(discord.ui.ActionRow(
        BuilderOpenButton(None),
        discord.ui.Button(label="Details and FAQ", emoji="📖", style=discord.ButtonStyle.link, url=pitch.faq_url())))
    view.add_item(box)
    return view


class BotBuilderNudgeCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.nudge_loop.start()

    async def cog_unload(self):
        self.nudge_loop.cancel()

    @tasks.loop(hours=pitch.PASS_HOURS)
    async def nudge_loop(self):
        try:
            await self.nudge_pass()
        except Exception:
            logger.exception("[build-bot-nudge] pass failed")

    @nudge_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(600)

    async def nudge_pass(self) -> int:
        clone_id = getattr(self.bot, "clone_id", None)
        done = await pitch.nudged_guild_ids(clone_id)
        sent = 0
        for guild in _rest.awake("build_nudge", quiet_rebuild.fresh(self.bot.guilds)):
            if sent >= pitch.MAX_PER_PASS:
                break
            if guild.id in done or not pitch.old_enough(getattr(guild.me, "joined_at", None)):
                continue
            if guild_activity.is_sleeping(guild.id, getattr(guild, "member_count", None)):
                continue
            channel = await self._modlog_channel(guild, clone_id)
            if channel is None:
                continue
            if not await pitch.claim(guild.id, clone_id):
                continue
            try:
                await channel.send(view=reminder_view(), allowed_mentions=discord.AllowedMentions.none())
                sent += 1
            except (discord.Forbidden, discord.HTTPException):
                await pitch.release(guild.id, clone_id)
                logger.info("[build-bot-nudge] couldn't post in the mod-log channel of guild %s", guild.id)
            await asyncio.sleep(2)
        if sent:
            logger.info("[build-bot-nudge] sent %s reminder(s)", sent)
        return sent

    async def _modlog_channel(self, guild: discord.Guild, clone_id):
        try:
            cfg = await db.get_automod_config(guild.id, clone_id)
        except Exception:
            return None
        cid = (cfg or {}).get("log_channel_id")
        channel = guild.get_channel(int(cid)) if cid else None
        if not isinstance(channel, discord.TextChannel):
            return None
        p = channel.permissions_for(guild.me)
        return channel if (p.view_channel and p.send_messages) else None


async def setup(bot):
    await bot.add_cog(BotBuilderNudgeCog(bot))

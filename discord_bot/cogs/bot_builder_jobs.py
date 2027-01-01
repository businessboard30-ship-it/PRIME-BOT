"""Runs modules/bot_builder_jobs every 5 minutes on the main bot: activates paid orders, sends reminders, expires and drops."""
from modules import primary_bot
import logging

from discord.ext import commands, tasks

import config

logger = logging.getLogger(__name__)


class BotBuilderJobsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Main bot only: clones and built bots share code and must not run these jobs.
        if primary_bot.is_primary(getattr(bot, "clone_id", None)) and not config.BUILT_BOT:
            self._loop.start()

    def cog_unload(self):
        self._loop.cancel()

    @tasks.loop(minutes=5)
    async def _loop(self):
        try:
            from discord_bot.dm_send import dm_user
            from gumroad_payments import _alert_owner
            from modules import bot_builder_db as bdb
            from modules import bot_builder_delivery as delivery
            from modules import bot_builder_jobs as jobs
            from modules.bot_builder_jobs_store import PgStore
            from modules import owner_env

            await owner_env.refresh_live(force=True)      # settings saved with /admin envsetup apply without a restart

            async def notify(order, kind):
                text = delivery.owner_message(order, kind)
                if text and config.DISCORD_BOT_TOKEN:
                    await dm_user(int(order["owner_user_id"]), text, config.DISCORD_BOT_TOKEN)

            async def alert_staff(order, kind):
                await _alert_owner(f"🛠️ Build-your-own-bot order #{order['id']}: {kind.replace('_', ' ')}. Last error: {order.get('last_error') or 'none'}")

            async def with_admin(fn, order):
                conn = await bdb.connect_admin()
                try:
                    await fn(conn, int(order["id"]))
                finally:
                    await conn.close()

            steps = jobs.Steps(activate=delivery.activate, notify=notify, alert_staff=alert_staff,
                               disable_db=lambda o: with_admin(bdb.disable, o), drop_db=lambda o: with_admin(bdb.drop, o))
            done = await jobs.run_once(steps, PgStore())
            if done:
                logger.info("[bot-builder] sweep: %s", done)
        except Exception:
            logger.exception("[bot-builder] sweep failed")

    @_loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(BotBuilderJobsCog(bot))

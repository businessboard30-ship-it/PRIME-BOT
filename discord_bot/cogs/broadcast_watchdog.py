"""Tells the owner by DM when a queued /admin broadcast has stopped moving (cron sender not running,
wrong CRON_SECRET, paused scheduler...). The sender itself can't report that, because it IS what's broken."""
import logging

import discord
from discord.ext import commands, tasks

import config
from database import db

logger = logging.getLogger(__name__)

STUCK_MINUTES = 15


def stuck_text(b: dict) -> str:
    total = b.get("total_recipients") or 0
    done = (b.get("sent_count") or 0) + (b.get("failed_count") or 0)
    return (f"🚨 **Broadcast #{b.get('id')} looks stuck.** It was queued over {STUCK_MINUTES} minutes ago and nothing has "
            f"been sent since ({done}/{total} attempted).\n"
            "Usual causes: the broadcast cron job isn't running or is paused, its `CRON_SECRET` doesn't match, or the "
            "scheduler's URL changed. If it has a file attached, that link also expires after about 24 hours, so re-run it "
            "once the sender is fixed.\n"
            f"-# `/admin broadcast status id:{b.get('id')}` shows the details.")


class BroadcastWatchdog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._alerted: set = set()
        if getattr(bot, "clone_id", None) is None:      # the main bot owns the queue
            self._loop.start()

    def cog_unload(self):
        self._loop.cancel()

    @tasks.loop(minutes=5)
    async def _loop(self):
        try:
            stuck = await db.get_stuck_owner_broadcasts(STUCK_MINUTES)
        except Exception:
            logger.warning("broadcast watchdog query failed", exc_info=True)
            return
        for b in stuck:
            if b["id"] in self._alerted:
                continue
            self._alerted.add(b["id"])
            for owner_id in config.DISCORD_OWNER_BROADCAST_IDS:
                try:
                    user = self.bot.get_user(int(owner_id)) or await self.bot.fetch_user(int(owner_id))
                    await user.send(stuck_text(b))
                except (discord.HTTPException, AttributeError):
                    logger.warning("couldn't DM the owner about stuck broadcast %s", b["id"], exc_info=True)

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(BroadcastWatchdog(bot))

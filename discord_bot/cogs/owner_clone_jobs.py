# path: discord_bot/cogs/owner_clone_jobs.py
"""Runs the owner dashboard's jobs for THIS clone bot (leave a server, report its permissions there), using the
clone's own connection. The main bot does nothing here: the dashboard handles it over REST. See modules/owner_clone_jobs.py."""
import logging

from discord.ext import commands, tasks

from modules import admin_inspect as ai
from modules import owner_clone_jobs as jobs

logger = logging.getLogger(__name__)


class OwnerCloneJobs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._loop.start()

    def cog_unload(self):
        self._loop.cancel()

    @tasks.loop(seconds=30)          # egress: keep below jobs.WAIT_SECONDS
    async def _loop(self):
        clone_id = getattr(self.bot, "clone_id", None)
        if clone_id is None:
            return
        try:
            for _ in range(5):                      # a few per tick, then yield
                job = await jobs.claim(clone_id)
                if not job:
                    return
                await jobs.finish(job["id"], *await self._run(job))
        except Exception:
            logger.exception("owner clone jobs tick failed")

    @_loop.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    async def _run(self, job: dict):
        guild = self.bot.get_guild(int(job["guild_id"]))
        if guild is None:
            return False, {"ok": False, "message": "This clone is not in that server."}
        try:
            if job["kind"] == "permissions":
                bits = guild.me.guild_permissions.value
                names = ai.permission_names(bits)
                return True, {"ok": True, "administrator": bool(bits & ai.ADMINISTRATOR), "permissions": names,
                              "missing": [n for n in ai.RECOMMENDED if n not in names]}
            if job["kind"] == "leave":
                await guild.leave()
                return True, {"ok": True, "message": "The clone left the server."}
        except Exception:
            logger.exception("owner clone job %s failed", job.get("kind"))
            return False, {"ok": False, "message": "Discord refused (a bot that owns the server can't leave it)."}
        return False, {"ok": False, "message": "Unknown job."}


async def setup(bot: commands.Bot):
    await bot.add_cog(OwnerCloneJobs(bot))

# path: discord_bot/cogs/api_watch.py
"""Main bot only: pings the API service's /health every minute and DMs the owner when it is down (and when it is back).
The API cannot report its own outage, so the bot, which runs as a separate service, watches it. Nothing here pings anyone
but the owner, and a restart of the bot never counts as an outage."""
from __future__ import annotations

from modules import primary_bot
import logging
import time

import aiohttp
from discord.ext import commands, tasks

import config
from modules.api_watch import Watch

logger = logging.getLogger(__name__)


class ApiWatchCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.watch = Watch()
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    async def _check(self):
        base = str(getattr(config, "PUBLIC_BASE_URL", "") or "").rstrip("/")
        if not base:
            return True, ""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as s:
                async with s.get(base + "/health") as r:
                    return r.status == 200, f"{base}/health answered HTTP {r.status}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{base}/health could not be reached ({type(exc).__name__})"

    @tasks.loop(seconds=60)
    async def tick(self):
        ok, detail = await self._check()
        text = self.watch.step(ok, time.time(), detail)
        if not text:
            return
        await self._dm_owners(text)

    async def _dm_owners(self, text: str):
        """DM through the bot's OWN live login (no DISCORD_BOT_TOKEN env var needed)."""
        for owner_id in config.DISCORD_OWNER_BROADCAST_IDS:
            try:
                user = await self.bot.fetch_user(int(owner_id))
                await user.send(text[:1900])
            except Exception as exc:  # noqa: BLE001
                logger.warning("[api-watch] could not DM owner %s: %s: %s", owner_id, type(exc).__name__, exc)

    @tick.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()
        if getattr(config, "API_WATCH_BOOT_DM", True):          # proof the DM path works; set False in config.py to silence
            ok, detail = await self._check()
            await self._dm_owners(f"👀 **API watchdog is on.** First check: {'✅ API is up' if ok else '🚨 API is DOWN'}"
                                  f"{'' if ok else chr(10) + detail}\nChecking {getattr(config, 'PUBLIC_BASE_URL', '')}/health every minute.")

    @tick.error
    async def _err(self, exc):
        logger.warning("[api-watch] tick failed: %s", exc)


async def setup(bot: commands.Bot):
    if not primary_bot.is_primary(getattr(bot, "clone_id", None)):
        return                                        # main bot only
    await bot.add_cog(ApiWatchCog(bot))
    logger.info("[api-watch] ✅ ApiWatchCog loaded")

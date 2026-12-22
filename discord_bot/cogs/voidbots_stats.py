# path: discord_bot/cogs/voidbots_stats.py

"""
Keeps the Void Bots (voidbots.net) listing's server and shard count in sync.

    POST https://api.voidbots.net/bot/stats/{bot id}
    Authorization: <token>                     (the raw token, no "Bearer")
    {"server_count": n, "shard_count": n}      (as the official `voidbots` npm package sends it)

The token is VOIDBOTS_TOKEN, saved on the owner dashboard (Environment variables -> Bot lists) or set on Railway.
It is read live, so saving it needs no restart. Only the process whose application id equals VOIDBOTS_BOT_ID posts,
so a clone can never overwrite the listing with its own guild count.

A post goes out when the token changes, when the server count changes (at most every MIN_GAP), and otherwise every
VOIDBOTS_POST_INTERVAL_MINUTES. Failures are logged without the token and retried after MIN_GAP, or later if the
site asks for it with Retry-After.
"""

import logging
import time

import aiohttp
from discord.ext import commands, tasks

import config

logger = logging.getLogger(__name__)

VOIDBOTS_API = "https://api.voidbots.net"
REQUEST_TIMEOUT_SECONDS = 10
MIN_GAP_SECONDS = 300


class VoidBotsStatsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._token = ""          # token used for the last attempt
        self._payload = None      # last payload the site accepted
        self._last_try = 0.0
        self._not_before = 0.0    # set from Retry-After
        self._loop.start()

    def cog_unload(self):
        self._loop.cancel()

    def _is_listed_bot(self) -> bool:
        listed = str(config.VOIDBOTS_BOT_ID or "").strip()
        me = getattr(self.bot, "application_id", None) or getattr(getattr(self.bot, "user", None), "id", None)
        return bool(listed) and me is not None and str(me) == listed

    def _payload_now(self) -> dict:
        return {"server_count": len(self.bot.guilds), "shard_count": int(self.bot.shard_count or 1)}

    def _due(self, token: str, payload: dict, now: float) -> bool:
        if token != self._token:
            return True
        if now < self._not_before or now - self._last_try < MIN_GAP_SECONDS:
            return False
        return payload != self._payload or now - self._last_try >= config.VOIDBOTS_POST_INTERVAL_MINUTES * 60

    async def _post(self, token: str, payload: dict):
        """Returns (status, retry_after_seconds). Never raises."""
        url = f"{VOIDBOTS_API}/bot/stats/{str(config.VOIDBOTS_BOT_ID).strip()}"
        try:
            timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, json=payload, headers={"Authorization": token},
                                        allow_redirects=False) as r:
                    try:
                        retry = float(r.headers.get("Retry-After") or 0)
                    except ValueError:
                        retry = 0.0
                    return r.status, retry
        except Exception as e:
            logger.warning("[voidbots] request failed: %s", type(e).__name__)
            return 0, 0.0

    async def tick(self) -> None:
        token = (config.VOIDBOTS_TOKEN or "").strip()
        if not token or not self._is_listed_bot():
            return
        payload, now = self._payload_now(), time.monotonic()
        if not self._due(token, payload, now):
            return
        self._token, self._last_try = token, now
        status, retry = await self._post(token, payload)
        self._not_before = now + retry
        if 200 <= status < 300:
            self._payload = payload
            logger.info("[voidbots] posted %s", payload)
        else:
            self._payload = None
            logger.warning("[voidbots] post failed: HTTP %s (check the Void Bots token on the dashboard)", status)

    @tasks.loop(minutes=1)
    async def _loop(self):
        try:
            await self.tick()
        except Exception:
            logger.exception("[voidbots] stats loop iteration failed")

    @_loop.before_loop
    async def _before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(VoidBotsStatsCog(bot))

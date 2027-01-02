"""Keeps Welcome Bot's commands page on discordbotlist.com up to date. Token: DBL_TOKEN (owner dashboard)."""
import hashlib
import json
import logging
import os

import aiohttp
from discord.ext import commands, tasks

from modules import owner_env, primary_bot

logger = logging.getLogger(__name__)
URL = f"https://discordbotlist.com/api/v1/bots/{primary_bot.WELCOME_BOT_APP_ID}/commands"


def build_payload(tree) -> list:
    """The global commands as sent to Discord, without the bot owner's /admin group."""
    return [c.to_dict(tree) for c in tree.get_commands() if c.name != "admin"]


async def post(token: str, payload: list) -> int:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sess:
        async with sess.post(URL, json=payload, headers={"Authorization": f"Bot {token}"},
                             allow_redirects=False) as r:
            return r.status


class DblCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._sent = None   # what was last accepted, so nothing is resent unchanged

    async def cog_load(self):
        self.sync_loop.start()

    async def cog_unload(self):
        self.sync_loop.cancel()

    async def sync_once(self) -> str:
        """Never raises: a listing site must not affect the bot."""
        try:
            if not self.bot.user or self.bot.user.id != primary_bot.WELCOME_BOT_APP_ID:
                return "not welcome bot"
            await owner_env.refresh_live()
            token = (os.getenv("DBL_TOKEN") or "").strip()
            if not token:
                return "no token"
            payload = build_payload(self.bot.tree)
            if not payload:
                return "empty"     # an empty list would clear the page
            mark = hashlib.sha256((token + json.dumps(payload, sort_keys=True)).encode()).hexdigest()
            if mark == self._sent:
                return "unchanged"
            status = await post(token, payload)
            if status != 200:
                logger.warning("[dbl] command list rejected (HTTP %s)", status)
                return "rejected"
            self._sent = mark
            logger.info("[dbl] sent %d top-level commands", len(payload))
            return "sent"
        except Exception as exc:
            logger.warning("[dbl] could not send commands: %s", type(exc).__name__)
            return "failed"

    @tasks.loop(minutes=15)
    async def sync_loop(self):
        await self.sync_once()

    @sync_loop.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()   # after setup_hook has synced with Discord


async def setup(bot):
    await bot.add_cog(DblCommands(bot))

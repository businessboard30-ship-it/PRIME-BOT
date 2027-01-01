"""Once, from the main bot or Welcome Bot: copy its server settings to Welcome Bot and DM the owner the result."""
import asyncio
import io
import json
import logging

import discord
from discord.ext import commands

from config import DISCORD_CLONE_ADMIN_IDS
from database import get_pool
from modules.takeover_copy import copy_once
from scripts.main_to_welcome_dry_run import report, summary

logger = logging.getLogger(__name__)
_DDL = "CREATE TABLE IF NOT EXISTS takeover_report_sent (version INTEGER PRIMARY KEY)"
VERSION = 1   # raise to send the report again


async def send_once(bot) -> str:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(_DDL)
        if await conn.fetchval("SELECT 1 FROM takeover_report_sent WHERE version = $1", VERSION):
            return "already sent"
        copied = await copy_once(conn, 1)
        async with conn.transaction(readonly=True):
            data = await report(conn, 1)
    body = json.dumps(data, indent=2, default=str).encode()
    sent = False
    for owner_id in DISCORD_CLONE_ADMIN_IDS:
        try:
            user = await bot.fetch_user(int(owner_id))
            await user.send(f"**Welcome Bot takeover.** Settings rows copied: {copied['rows']}. Failed: {len(copied['failed'])}. "
                            "Nothing was deleted or overwritten.\n" + summary(data)[:1500],
                            file=discord.File(io.BytesIO(body), "takeover_report.json"))
            sent = True
        except discord.HTTPException:
            logger.warning("[takeover report] could not DM %s", owner_id)
    if sent:
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO takeover_report_sent (version) VALUES ($1) ON CONFLICT DO NOTHING", VERSION)
    return "sent" if sent else "dm failed"


class TakeoverReport(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._task = None

    async def cog_load(self):
        if getattr(self.bot, "clone_id", None) in (None, 1):
            self._task = asyncio.create_task(self._run())

    async def cog_unload(self):
        if self._task:
            self._task.cancel()

    async def _run(self):
        await self.bot.wait_until_ready()
        try:
            logger.info("[takeover report] %s", await send_once(self.bot))
        except Exception:
            logger.exception("[takeover report] failed")


async def setup(bot):
    await bot.add_cog(TakeoverReport(bot))

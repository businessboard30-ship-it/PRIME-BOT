"""Owner panel: Top commands screen (most used commands, crashes, rising and unused commands, busiest servers, daily trend).
Read-only; gated like Health. Counts come from modules/command_usage.py."""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands

from discord_bot.cogs._views_admin_panel import PanelView, _btn, audit
from modules import command_usage

logger = logging.getLogger(__name__)
SECTION = "health"

_LABELS = {"today": "Today (UTC)", "7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days"}
_BUTTONS = (("today", "Today"), ("7d", "7 days"), ("30d", "30 days"), ("90d", "90 days"))


class CommandUsageView(PanelView):
    title = "📊 Top commands"

    def __init__(self, cog, owner_id, section=SECTION, range_key: str = "7d"):
        self.range_key = range_key if range_key in _LABELS else "7d"
        self.stats: Optional[dict] = None
        self.failed = False
        self.loaded = False
        super().__init__(cog, owner_id, section)

    async def load(self) -> None:
        try:
            self.stats, self.failed = await command_usage.collect(command_usage.RANGES[self.range_key]), False
        except Exception:
            logger.warning("[admin-panel] command usage lookup failed", exc_info=True)
            self.stats, self.failed = None, True
        self.loaded = True
        self._build()

    def _name(self, gid: int) -> str:
        bot = getattr(self.cog, "bot", None)
        guild = bot.get_guild(gid) if bot is not None else None
        return guild.name if guild is not None else ""

    def _registered(self):
        """Names of every command the bot has, or None if the bot isn't reachable (tests, startup)."""
        bot = getattr(self.cog, "bot", None)
        tree = getattr(bot, "tree", None)
        if tree is None:
            return None
        try:
            names = [c.qualified_name for c in tree.walk_commands() if isinstance(c, app_commands.Command)]
            names += [c.name for c in tree.get_commands(type=discord.AppCommandType.user)]
            names += [c.name for c in tree.get_commands(type=discord.AppCommandType.message)]
            return names
        except Exception:
            logger.debug("[admin-panel] couldn't list registered commands", exc_info=True)
            return None

    def body(self):
        if not self.loaded:
            return ["Loading…"]
        if self.failed or self.stats is None:
            return ["⚠️ Couldn't read the command numbers (database error). Try Refresh; the Log tail has details."]
        text = "\n".join(command_usage.render(self.stats, self._name, _LABELS[self.range_key], self._registered()))
        return [text[:3800]]

    def controls(self):
        S, P = discord.ButtonStyle.secondary, discord.ButtonStyle.primary
        btns = [_btn(label, P if key == self.range_key else S, self._pick(key)) for key, label in _BUTTONS]
        return btns + [_btn("Refresh", S, self._refresh, "🔄"), _btn("Back to Health", S, self._back, "⬅️")]

    def _pick(self, key: str):
        async def cb(i: discord.Interaction):
            await i.response.defer()
            self.range_key = key
            await self.load()
            audit(i, "cmdusage.range", range=key)
            await i.edit_original_response(view=self)
        return cb

    async def _refresh(self, i: discord.Interaction):
        await i.response.defer()
        await self.load()
        audit(i, "cmdusage.refresh")
        await i.edit_original_response(view=self)

    async def _back(self, i: discord.Interaction):
        from discord_bot.cogs._views_admin_panel_inspect import HealthView
        view = HealthView(self.cog, self.owner_id)
        await view.load()
        await self.go(i, view)

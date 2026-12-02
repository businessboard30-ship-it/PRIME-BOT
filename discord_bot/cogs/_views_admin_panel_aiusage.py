"""Owner panel: AI usage screen (chats and images, today and overall, busiest servers). Read-only; gated like Health."""
from __future__ import annotations

import logging
from typing import Optional

import discord

from discord_bot.cogs import _views_admin_panel as main
from discord_bot.cogs._views_admin_panel import PanelView, _btn, audit
from modules import ai_usage_stats

logger = logging.getLogger(__name__)
SECTION = "health"


class AIUsageView(PanelView):
    title = "🤖 AI usage"

    def __init__(self, cog, owner_id, section=SECTION):
        self.stats: Optional[dict] = None
        self.failed = False
        self.loaded = False
        super().__init__(cog, owner_id, section)

    async def load(self) -> None:
        try:
            self.stats, self.failed = await ai_usage_stats.collect(), False
        except Exception:
            logger.warning("[admin-panel] AI usage lookup failed", exc_info=True)
            self.stats, self.failed = None, True
        self.loaded = True
        self._build()

    def _name(self, gid: int) -> str:
        bot = getattr(self.cog, "bot", None)
        guild = bot.get_guild(gid) if bot is not None else None
        return guild.name if guild is not None else ""

    def body(self):
        if not self.loaded:
            return ["Loading…"]
        if self.failed or self.stats is None:
            return ["⚠️ Couldn't read the usage numbers (database error). Try Refresh; the Log tail has details."]
        text = "\n".join(ai_usage_stats.render(self.stats, self._name))
        return [text[:3800]]

    def controls(self):
        S = discord.ButtonStyle.secondary
        return [_btn("Refresh", S, self._refresh, "🔄"), _btn("Back to Health", S, self._back, "⬅️")]

    async def _refresh(self, i: discord.Interaction):
        await i.response.defer()
        await self.load()
        audit(i, "aiusage.refresh")
        await i.edit_original_response(view=self)

    async def _back(self, i: discord.Interaction):
        from discord_bot.cogs._views_admin_panel_inspect import HealthView
        view = HealthView(self.cog, self.owner_id)
        await view.load()
        await self.go(i, view)

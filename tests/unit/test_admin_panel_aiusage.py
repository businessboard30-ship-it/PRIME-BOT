import asyncio

from discord_bot.cogs import _views_admin_panel_aiusage as v
from modules import ai_usage_stats as st

STATS = {"chat_today": 12, "chat_total": 3456, "users_today": 5, "users_total": 400, "dm_today": 2, "dm_total": 90,
         "img_today": 1, "img_total": 77, "top_today": [(111, 9), (222, 3)], "top_all": [(222, 2000), (111, 1000)]}


def test_render_shows_today_overall_and_top_servers():
    text = "\n".join(st.render(STATS, lambda g: {111: "Alpha"}.get(g, "")))
    assert "12 AI chats from 5 people" in text and "3,456 AI chats" in text and "77 AI images" in text
    assert "**Alpha** `111` — 9" in text and "`222` — 3" in text      # unknown server shows just the id


def test_render_with_no_data():
    empty = {**STATS, "top_today": [], "top_all": []}
    assert "none yet" in "\n".join(st.render(empty, lambda g: ""))


class _Cog:
    bot = None


def test_view_loads_and_survives_db_failure(monkeypatch):
    async def ok(): return STATS
    monkeypatch.setattr(v.ai_usage_stats, "collect", ok)
    view = v.AIUsageView(_Cog(), 1)
    asyncio.run(view.load())
    assert "3,456" in "\n".join(view.body())

    async def boom(): raise RuntimeError("db")
    monkeypatch.setattr(v.ai_usage_stats, "collect", boom)
    view = v.AIUsageView(_Cog(), 1)
    asyncio.run(view.load())
    assert "Couldn't read" in "\n".join(view.body())

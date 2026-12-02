"""Owner-panel AI usage numbers: AI chats and AI images, today (UTC) and overall, plus the servers using the most.
Reads ai_chat_usage (every AI chat, /aichat and reply-chat; guild_id NULL = DM) and ai_image_usage. Read-only."""
from typing import Dict, List

_TOP = 8


async def _pool():
    from database import get_pool
    return await get_pool()


async def collect() -> Dict:
    pool = await _pool()
    async with pool.acquire() as c:
        chats = await c.fetchrow(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE created_at::date = CURRENT_DATE) AS today, "
            "COUNT(DISTINCT user_id) AS users_total, "
            "COUNT(DISTINCT user_id) FILTER (WHERE created_at::date = CURRENT_DATE) AS users_today, "
            "COUNT(*) FILTER (WHERE guild_id IS NULL) AS dm_total, "
            "COUNT(*) FILTER (WHERE guild_id IS NULL AND created_at::date = CURRENT_DATE) AS dm_today "
            "FROM ai_chat_usage")
        images = await c.fetchrow(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE created_at::date = CURRENT_DATE) AS today FROM ai_image_usage")
        top_today = await c.fetch(
            "SELECT guild_id, COUNT(*) AS n FROM ai_chat_usage WHERE guild_id IS NOT NULL AND created_at::date = CURRENT_DATE "
            "GROUP BY guild_id ORDER BY n DESC LIMIT $1", _TOP)
        top_all = await c.fetch(
            "SELECT guild_id, COUNT(*) AS n FROM ai_chat_usage WHERE guild_id IS NOT NULL "
            "GROUP BY guild_id ORDER BY n DESC LIMIT $1", _TOP)
    return {
        "chat_today": int(chats["today"]), "chat_total": int(chats["total"]),
        "users_today": int(chats["users_today"]), "users_total": int(chats["users_total"]),
        "dm_today": int(chats["dm_today"]), "dm_total": int(chats["dm_total"]),
        "img_today": int(images["today"]), "img_total": int(images["total"]),
        "top_today": [(int(r["guild_id"]), int(r["n"])) for r in top_today],
        "top_all": [(int(r["guild_id"]), int(r["n"])) for r in top_all],
    }


def render(stats: Dict, name_of) -> List[str]:
    """Panel text. name_of(guild_id) -> server name or ''."""
    def top(rows):
        if not rows:
            return ["-# none yet"]
        out = []
        for n, (gid, count) in enumerate(rows, 1):
            name = (name_of(gid) or "").strip()
            out.append(f"{n}. **{name[:40]}** `{gid}` — {count:,}" if name else f"{n}. `{gid}` — {count:,}")
        return out
    return [
        f"**Today (UTC):** {stats['chat_today']:,} AI chats from {stats['users_today']:,} people "
        f"({stats['dm_today']:,} in DMs) · {stats['img_today']:,} AI images",
        f"**Overall:** {stats['chat_total']:,} AI chats from {stats['users_total']:,} people "
        f"({stats['dm_total']:,} in DMs) · {stats['img_total']:,} AI images",
        "", "**Servers using AI most today**", *top(stats["top_today"]),
        "", "**Servers using AI most overall**", *top(stats["top_all"]),
        "-# Counts AI chats (/aichat and reply-chat) and AI images. Names show only for servers this bot can see.",
    ]

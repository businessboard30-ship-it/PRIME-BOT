"""Server Pages: database access (see modules/server_pages.py for the rules and docs/SERVER_PAGES_PLAN.md for the plan).

Tables come from database/migrations/099_server_pages.sql. Every read/write is scoped by (guild_id, clone_id) so the main bot and
clones never touch each other's pages; only slugs are global, because the URL space is shared."""
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from modules import server_pages as sp

logger = logging.getLogger(__name__)

# Columns an admin flow may change (anything else is ignored), each paired with its cleaner.
_EDITABLE = {"published", "theme", "accent", "title", "tagline", "about", "invite_code", "links", "animation",
             "socials", "terms", "extra_title", "extra_body"}


async def _pool():
    from database import get_pool
    return await get_pool()


def _row(r) -> Optional[Dict]:
    if r is None:
        return None
    d = dict(r)
    if isinstance(d.get("animation"), str):
        try:
            d["animation"] = json.loads(d["animation"])
        except ValueError:
            d["animation"] = {}
    if isinstance(d.get("socials"), str):
        try:
            d["socials"] = json.loads(d["socials"])
        except ValueError:
            d["socials"] = {}
    if isinstance(d.get("links"), str):
        try:
            d["links"] = json.loads(d["links"])
        except ValueError:
            d["links"] = []
    return d


async def get_by_guild(guild_id: int, clone_id: Optional[int]) -> Optional[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            "SELECT * FROM server_pages WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2", guild_id, clone_id))


async def get_by_slug(slug: str) -> Optional[Dict]:
    if not sp.valid_slug(slug):
        return None
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow("SELECT * FROM server_pages WHERE slug = $1", slug))


async def ensure_page(guild_id: int, clone_id: Optional[int], name: str, icon_url: Optional[str] = None,
                      member_count: Optional[int] = None) -> Dict:
    """The server's page, creating an UNPUBLISHED draft (with a free slug) when it has none. Also refreshes the name / icon /
    size snapshot and marks the bot present. Safe to call repeatedly and concurrently."""
    import asyncpg
    pool = await _pool()
    icon = icon_url if (icon_url or "").startswith("https://cdn.discordapp.com/") else None
    async with pool.acquire() as c:
        existing = await c.fetchrow("SELECT slug FROM server_pages WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
                                    guild_id, clone_id)
        if existing is None:
            for slug in sp.slug_candidates(sp.slugify(name), guild_id):
                try:
                    await c.execute(
                        "INSERT INTO server_pages (guild_id, clone_id, slug, guild_name, icon_url, member_count, synced_at, theme) "
                        "VALUES ($1, $2, $3, $4, $5, $6, NOW(), $7) ON CONFLICT DO NOTHING",
                        guild_id, clone_id, slug, sp.clean_text(name, 100), icon, member_count, sp.NEW_PAGE_THEME)
                except asyncpg.UniqueViolationError:
                    continue                                   # slug taken by another server: try the next candidate
                if await c.fetchval("SELECT 1 FROM server_pages WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
                                    guild_id, clone_id):
                    break
        await c.execute(
            "UPDATE server_pages SET guild_name = $3, icon_url = $4, member_count = $5, synced_at = NOW(), bot_present = TRUE "
            "WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2", guild_id, clone_id, sp.clean_text(name, 100), icon, member_count)
        row = _row(await c.fetchrow("SELECT * FROM server_pages WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
                                    guild_id, clone_id))
    if row is None:
        raise RuntimeError(f"could not create a server page for guild {guild_id}")
    return row


async def mark_bot_absent(guild_id: int, clone_id: Optional[int]) -> None:
    """The bot left: the page stops being public at once. The data itself is wiped by data_purge after its grace window."""
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute("UPDATE server_pages SET bot_present = FALSE WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
                        guild_id, clone_id)


async def update_page(guild_id: int, clone_id: Optional[int], *, premium: bool = False, **fields) -> Optional[Dict]:
    """Applies admin edits after cleaning them. Unknown keys are ignored. Returns the page, or None if there is none."""
    clean: Dict = {}
    for key, value in fields.items():
        if key not in _EDITABLE:
            continue
        if key == "published":
            clean[key] = bool(value)
        elif key == "theme":
            clean[key] = sp.usable_theme(value, premium)
        elif key == "accent":
            clean[key] = sp.normalize_accent(value)                       # None clears it back to the theme's accent
        elif key == "title":
            clean[key] = sp.clean_text(value, sp.MAX_TITLE) or None
        elif key == "tagline":
            clean[key] = sp.clean_text(value, sp.MAX_TAGLINE) or None
        elif key == "about":
            clean[key] = sp.clean_text(value, sp.MAX_ABOUT, multiline=True) or None
        elif key == "invite_code":
            clean[key] = value if sp.valid_invite_code(value) else None
        elif key == "links":
            clean[key] = json.dumps(sp.clean_links(value, sp.PREMIUM_MAX_LINKS if premium else sp.MAX_LINKS))
        elif key == "animation":
            clean[key] = json.dumps(sp.clean_animation(value))
        elif key == "socials":
            clean[key] = json.dumps(sp.clean_socials(value))
        elif key == "terms":
            clean[key] = sp.clean_text(value, sp.MAX_TERMS, multiline=True) or None
        elif key == "extra_title":
            clean[key] = sp.clean_text(value, sp.MAX_EXTRA_TITLE) or None
        elif key == "extra_body":
            clean[key] = sp.clean_text(value, sp.MAX_EXTRA_BODY, multiline=True) or None
    if not clean:
        return await get_by_guild(guild_id, clone_id)
    sets = ", ".join(f"{k} = ${i}" + ("::jsonb" if k in ("links", "animation", "socials") else "") for i, k in enumerate(clean, start=3))
    pool = await _pool()
    async with pool.acquire() as c:
        row = await c.fetchrow(
            f"UPDATE server_pages SET {sets}, updated_at = NOW() WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 RETURNING *",
            guild_id, clone_id, *clean.values())
    return _row(row)


async def list_posts(guild_id: int, clone_id: Optional[int], limit: int = 10) -> List[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch(
            "SELECT id, title, body, pinned, created_at FROM server_page_posts WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 "
            "AND (expires_at IS NULL OR expires_at > NOW()) ORDER BY pinned DESC, created_at DESC LIMIT $3",
            guild_id, clone_id, max(1, min(int(limit), 50)))
    return [dict(r) for r in rows]


async def add_post(guild_id: int, clone_id: Optional[int], author_id: int, title: str, body: str, pinned: bool = False,
                   premium: bool = False) -> str:
    """'ok', 'empty' or 'limit' (at most MAX_POSTS_PER_DAY per server per day, more with premium)."""
    title = sp.clean_text(title, sp.MAX_POST_TITLE)
    body = sp.clean_text(body, sp.MAX_POST_BODY, multiline=True)
    if not title or not body:
        return "empty"
    pool = await _pool()
    async with pool.acquire() as c:
        recent = await c.fetchval(
            "SELECT COUNT(*) FROM server_page_posts WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 "
            "AND created_at > NOW() - INTERVAL '1 day'", guild_id, clone_id)
        if (recent or 0) >= (sp.PREMIUM_MAX_POSTS_PER_DAY if premium else sp.MAX_POSTS_PER_DAY):
            return "limit"
        await c.execute(
            "INSERT INTO server_page_posts (guild_id, clone_id, title, body, pinned, author_id) VALUES ($1, $2, $3, $4, $5, $6)",
            guild_id, clone_id, title, body, bool(pinned), author_id)
    return "ok"


async def delete_post(guild_id: int, clone_id: Optional[int], post_id: int) -> None:
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute("DELETE FROM server_page_posts WHERE id = $3 AND guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
                        guild_id, clone_id, post_id)


# ── custom URL ───────────────────────────────────────────────────────────

async def get_redirect(slug: str) -> Optional[Dict]:
    """{guild_id, clone_id} of the server that used to have this address, while the 90-day redirect is still running."""
    if not sp.valid_slug(slug):
        return None
    pool = await _pool()
    async with pool.acquire() as c:
        row = await c.fetchrow("SELECT guild_id, clone_id FROM server_page_redirects WHERE old_slug = $1 AND expires_at > NOW()", slug)
    return dict(row) if row else None


async def set_slug(guild_id: int, clone_id: Optional[int], raw: str, premium: bool) -> Tuple[str, object]:
    """Changes the page address. Returns (status, detail): ('ok', new_slug), ('same', slug), ('taken', None), ('missing', None),
    ('cooldown', timedelta left) or ('invalid', slug_problem code). The old address keeps redirecting for REDIRECT_DAYS."""
    import asyncpg
    slug = sp.normalize_custom_slug(raw)
    problem = sp.slug_problem(slug, premium)
    if problem:
        return "invalid", problem
    pool = await _pool()
    try:
        async with pool.acquire() as c:
            async with c.transaction():
                cur = await c.fetchrow("SELECT slug, slug_changed_at FROM server_pages WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 FOR UPDATE",
                                       guild_id, clone_id)
                if cur is None:
                    return "missing", None
                if cur["slug"] == slug:
                    return "same", slug
                left = sp.slug_cooldown_left(cur["slug_changed_at"], premium)
                if left > timedelta(0):
                    return "cooldown", left
                if await c.fetchval("SELECT 1 FROM server_pages WHERE slug = $1", slug):
                    return "taken", None
                holder = await c.fetchrow("SELECT guild_id, clone_id FROM server_page_redirects WHERE old_slug = $1 AND expires_at > NOW()", slug)
                if holder and not (holder["guild_id"] == guild_id and holder["clone_id"] == clone_id):
                    return "taken", None                      # someone else's old address is still reserved for them
                await c.execute("DELETE FROM server_page_redirects WHERE old_slug = $1", slug)
                await c.execute(
                    "INSERT INTO server_page_redirects (old_slug, guild_id, clone_id, expires_at) VALUES ($1, $2, $3, NOW() + $4 * INTERVAL '1 day') "
                    "ON CONFLICT (old_slug) DO UPDATE SET guild_id = EXCLUDED.guild_id, clone_id = EXCLUDED.clone_id, expires_at = EXCLUDED.expires_at",
                    cur["slug"], guild_id, clone_id, sp.REDIRECT_DAYS)
                await c.execute("UPDATE server_pages SET slug = $3, slug_changed_at = NOW(), updated_at = NOW() "
                                "WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2", guild_id, clone_id, slug)
    except asyncpg.UniqueViolationError:
        return "taken", None
    return "ok", slug

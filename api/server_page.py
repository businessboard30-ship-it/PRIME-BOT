"""GET /api/server_page?slug=<slug>  Public JSON for a published server page (read by server-pages/ on Cloudflare Pages).

Only pages that are published, whose bot is still in the server, and that are not taken down are served. Everything else answers
the same 404 as a page that doesn't exist, so the API never reveals which unpublished pages exist. The body is
modules.server_pages.public_payload(): a whitelist, no IDs, no member lists."""
import asyncio
import json
import logging
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from modules import server_pages as sp
from modules import server_pages_store as store

logger = logging.getLogger(__name__)
NOT_FOUND = {"status": "error", "message": "This page doesn't exist or isn't published."}


async def lookup(slug: str):
    """(http_status, payload). Pure of HTTP details so it is easy to test."""
    page = await store.get_by_slug(slug)
    if page is None:
        return await _moved(slug)
    if not sp.is_public(page):
        return 404, NOT_FOUND
    premium = await _premium(page)
    posts = await store.list_posts(page["guild_id"], page.get("clone_id"), sp.PREMIUM_POSTS_SHOWN if premium else sp.FREE_POSTS_SHOWN)
    return 200, {"status": "ok", "page": sp.public_payload(page, posts, premium)}


async def _premium(page) -> bool:
    try:
        from modules.server_panel import premium_status
        return bool((await premium_status(page["guild_id"], page.get("clone_id")))["active"])
    except Exception:
        logger.warning("[server_page] premium check failed", exc_info=True)
        return False                                              # fail closed: the free page still works


async def _moved(slug: str):
    """An old address (custom URL changed within the last 90 days) -> where the page lives now, if that page is public."""
    try:
        old = await store.get_redirect(slug)
        target = await store.get_by_guild(old["guild_id"], old.get("clone_id")) if old else None
    except Exception:
        logger.warning("[server_page] redirect lookup failed", exc_info=True)
        return 404, NOT_FOUND
    if target is None or not sp.is_public(target):
        return 404, NOT_FOUND
    return 200, {"status": "moved", "slug": target["slug"]}


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict, cache: str = "no-store"):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("Access-Control-Allow-Origin", "*")          # public data, GET only
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()

    def do_GET(self):
        slug = (parse_qs(urlparse(self.path).query).get("slug", [""])[0] or "").strip().lower()
        if not sp.valid_slug(slug):
            return self._send(404, NOT_FOUND)
        try:
            code, payload = asyncio.run(lookup(slug))
        except Exception:
            logger.exception("[server_page] lookup failed for %s", slug)
            return self._send(500, {"status": "error", "message": "Something went wrong. Try again in a minute."})
        self._send(code, payload, cache="public, max-age=60" if code == 200 else "no-store")

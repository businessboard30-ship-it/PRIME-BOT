# path: api/public_leaderboard.py

"""
Public, read-only global XP leaderboard for the marketing site (website/leaderboard/).
No sign-in. It reuses the signed-in leaderboard's page builder (api.dash_member.board_page): same query,
same page size and bounds, same cache and same visibility rules, so there is exactly one XP ranking.

GET /api/public_leaderboard?page=0
  -> {"ok": true, "entries": [{"rank", "xp", "level", "name", "avatar", "hidden"}], "page", "page_size", "total", "pages"}

Privacy: only players who are signed-in members and have NOT opted out show a name and avatar; everyone else is
"Hidden player" with no avatar. No user id, database id or session data is ever returned, the endpoint takes no id,
and nothing here is viewer-specific (no "you" marker, no cookies, no Authorization header), so the shared cache
can't leak one visitor's data to another. Per-IP rate limit; errors are generic.
"""
import asyncio
import json
import logging
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

RATE_LIMIT = 60          # requests per IP per window
RATE_WINDOW = 60.0       # seconds
BROWSER_CACHE = 30       # seconds; same as the server-side page cache, and nothing in the body is per-viewer
AVATAR_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")

_hits: dict = {}
_initialized = False


def client_ip(headers, peer: str = "") -> str:
    """Behind the host's proxy the LAST X-Forwarded-For hop is the one the proxy itself added (earlier hops are client-supplied)."""
    fwd = str(headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
    return (fwd or peer or "unknown")[:64]


def rate_limited(ip: str, now: float | None = None) -> bool:
    """True when this IP is over the limit; otherwise records the hit."""
    now = time.monotonic() if now is None else now
    hits = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
    if len(hits) >= RATE_LIMIT:
        _hits[ip] = hits
        return True
    hits.append(now)
    _hits[ip] = hits
    if len(_hits) > 5000:
        for k in [k for k, v in _hits.items() if not v or now - v[-1] >= RATE_WINDOW]:
            _hits.pop(k, None)
        if len(_hits) > 5000:
            _hits.clear()
    return False


def safe_avatar(url):
    """Only a Discord CDN https URL is ever passed on; anything else is dropped (the page shows initials instead)."""
    if not isinstance(url, str):
        return None
    p = urlparse(url)
    return url if p.scheme == "https" and p.hostname in AVATAR_HOSTS and len(url) <= 300 else None


def public_view(hit: dict, page: int) -> dict:
    """The public shape of a cached page. Builds new dicts from an allow-list, so a new private field can't slip through."""
    from api import dash_member as m
    entries = []
    for e in hit["entries"]:
        hidden = bool(e["hidden"])
        entries.append({"rank": int(e["rank"]), "xp": int(e["xp"]), "level": int(e["level"]), "hidden": hidden,
                        "name": "Hidden player" if hidden else str(e["name"])[:80],
                        "avatar": None if hidden else safe_avatar(e["avatar"])})
    total = int(hit["total"])
    return {"ok": True, "entries": entries, "page": page, "page_size": m.BOARD_PAGE, "total": total, "pages": m.board_pages(total)}


async def build(query: dict) -> tuple[int, dict]:
    global _initialized
    from api import dash_member as m
    page = m.board_page_number((query.get("page") or [None])[0])
    if page is None:
        return 400, {"ok": False, "message": "That page isn't available."}
    if not _initialized:
        from init_system import initialize_system
        await initialize_system()
        _initialized = True
    from api import dash
    return 200, public_view(await m.board_page(page, dash.db), page)


class handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")

    def _send(self, status, body, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", cache)
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if rate_limited(client_ip(self.headers, (self.client_address or ("",))[0])):
            return self._send(429, {"ok": False, "message": "Too many requests. Try again in a minute."})
        try:
            status, body = asyncio.run(build(parse_qs(urlparse(self.path).query)))
        except Exception:
            logger.exception("public_leaderboard error")
            return self._send(500, {"ok": False, "message": "The leaderboard is unavailable right now."})
        self._send(status, body, cache=f"public, max-age={BROWSER_CACHE}" if status == 200 else "no-store")

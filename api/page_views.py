# path: api/page_views.py

"""
Per-page view counter for the website (the small "views" box on every page, articles included).
One running total per page path (site_page_views). No per-visitor log, no cookies, no ids.

POST /api/page_views  body {"path": "/blog/x/"} -> counts one view, returns {"status": "ok", "count": N}
                       (the page sends it once per browser tab session per page)
GET  /api/page_views?path=/blog/x/ -> {"status": "ok", "count": N}, read only
Crawlers/bots are not counted; one IP can't pump the numbers (per-IP limit). Only plain site paths are accepted and the
number of distinct pages is capped, so nobody can fill the table. Errors are generic.
"""
import asyncio
import json
import logging
import re
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import config
from api.site_visits import BOT_WORDS, client_ip, is_bot  # same bot list and proxy-hop logic as the site-wide counter

logger = logging.getLogger(__name__)

RATE_LIMIT = 60          # counted views per IP per window (a reader opening many articles is fine)
RATE_WINDOW = 600.0
READ_CACHE = 30.0
_PATH_RE = re.compile(r"^/[a-z0-9._~/\-]{0,119}$")

_hits: dict = {}
_cache: dict = {}        # path -> (fetched_at, count)


def normalize_path(raw) -> str | None:
    """'/Blog/My-Post/?x=1#top' -> '/blog/my-post'. None when it isn't a plain site path."""
    p = str(raw or "").strip().lower()
    p = p.split("#", 1)[0].split("?", 1)[0]
    if p.endswith("/index.html"):
        p = p[: -len("index.html")]
    if not p.startswith("/"):
        return None
    p = p.rstrip("/") or "/"
    return p if _PATH_RE.match(p) and "//" not in p and ".." not in p else None


def rate_limited(ip: str, now: float | None = None) -> bool:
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


async def _db():
    from api import dash
    return dash.db


async def build(method: str, path_raw, ip: str, ua: str) -> tuple[int, dict]:
    path = normalize_path(path_raw)
    if path is None:
        return 400, {"status": "error"}
    db = await _db()
    now = time.monotonic()
    if method == "POST":
        if is_bot(ua) or rate_limited(ip):
            count = await db.get_page_view_count(path)        # not counted, but the page still gets the number
        else:
            count = await db.record_page_view(path)
            _cache[path] = (now, count)
        return 200, {"status": "ok", "count": int(count)}
    hit = _cache.get(path)
    if hit is None or now - hit[0] > READ_CACHE:
        if len(_cache) > 1000:
            _cache.clear()
        _cache[path] = hit = (now, await db.get_page_view_count(path))
    return 200, {"status": "ok", "count": int(hit[1])}


class handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", config.WEBSITE_URL)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")

    def _send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _path_arg(self, method):
        if method == "GET":
            return (parse_qs(urlparse(self.path).query).get("path") or [""])[0]
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 2048)
            return (json.loads(self.rfile.read(n) or b"{}") or {}).get("path", "")
        except Exception:
            return ""

    def _dispatch(self, method):
        try:
            ip = client_ip(self.headers, (self.client_address or ("",))[0])
            status, body = asyncio.run(build(method, self._path_arg(method), ip, self.headers.get("User-Agent")))
        except Exception:
            logger.exception("page_views error")
            return self._send(500, {"status": "error"})
        self._send(status, body)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

# path: api/site_visits.py

"""
Website visit counter. A single running total (site_visit_counter), no per-visitor log, no cookies, no ids.

POST /api/site_visits -> counts one visit, returns {"status": "ok", "count": N}   (the page sends it once per browser tab session)
GET  /api/site_visits -> {"status": "ok", "count": N}, read only (cached briefly)
Crawlers/bots are not counted; one IP can't pump the number (per-IP limit). Errors are generic.
"""
import asyncio
import json
import logging
import time
from http.server import BaseHTTPRequestHandler

import config

logger = logging.getLogger(__name__)

RATE_LIMIT = 10          # counted visits per IP per window
RATE_WINDOW = 600.0
READ_CACHE = 30.0
BOT_WORDS = ("bot", "crawl", "spider", "slurp", "headless", "preview", "monitor", "curl", "wget", "python-requests", "lighthouse")

_hits: dict = {}
_cache = {"at": 0.0, "count": None}
_initialized = False


def client_ip(headers, peer: str = "") -> str:
    fwd = str(headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
    return (fwd or peer or "unknown")[:64]


def is_bot(ua) -> bool:
    ua = str(ua or "").lower()
    return not ua or any(w in ua for w in BOT_WORDS)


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
    global _initialized
    if not _initialized:
        from init_system import initialize_system
        await initialize_system()
        _initialized = True
    from api import dash
    return dash.db


async def build(method: str, ip: str, ua: str) -> tuple[int, dict]:
    db = await _db()
    if method == "POST":
        if is_bot(ua) or rate_limited(ip):
            count = await db.get_site_visit_count()          # not counted, but the page still gets the number
        else:
            count = await db.record_site_visit()
            _cache.update(at=time.monotonic(), count=count)
        return 200, {"status": "ok", "count": int(count)}
    now = time.monotonic()
    if _cache["count"] is None or now - _cache["at"] > READ_CACHE:
        _cache.update(at=now, count=await db.get_site_visit_count())
    return 200, {"status": "ok", "count": int(_cache["count"])}


class handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", config.WEBSITE_URL)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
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

    def _dispatch(self, method):
        try:
            status, body = asyncio.run(build(method, client_ip(self.headers, (self.client_address or ("",))[0]), self.headers.get("User-Agent")))
        except Exception:
            logger.exception("site_visits error")
            return self._send(500, {"status": "error"})
        self._send(status, body)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

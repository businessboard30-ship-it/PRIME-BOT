# path: api/music_stats.py

"""
Anonymous page-view and tap counters for the website's /music page (website/assets/music.js).

Privacy: only daily aggregate counts are stored (day + page/track + event -> count). No IP address, cookie,
user agent or per-visitor hash is ever written. The caller's IP is used in memory only, for a rate limit.

POST /api/music_stats  {"event": "view"}                          -> counts one page view
POST /api/music_stats  {"event": "play|download|soundcloud", "track": "<id>"}  -> counts one tap on that track
GET  /api/music_stats  -> {"status": "ok", "views": 12, "tracks": {"<id>": {"plays": 3, "downloads": 1, "soundcloud": 0}}}

Track ids are checked against the real library (modules.site_music) so nobody can fill the table with junk ids.
"""
import asyncio
import json
import logging
import time
from http.server import BaseHTTPRequestHandler

logger = logging.getLogger(__name__)

PAGE_KEY = "_page"
PAGE_EVENTS = {"view"}
TRACK_EVENTS = {"play", "download", "soundcloud"}
RATE_LIMIT = 60          # events per IP per window
RATE_WINDOW = 60.0       # seconds
SUMMARY_CACHE_SECONDS = 60
MAX_BODY = 2048

_hits: dict = {}
_summary_cache = {"at": 0.0, "body": None}
_ready = False


def rate_limited(ip: str, now: float | None = None) -> bool:
    """In-memory only. True when this IP has sent too many events in the current window."""
    now = time.monotonic() if now is None else now
    if len(_hits) > 5000:
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > RATE_WINDOW]:
            _hits.pop(k, None)
    recent = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
    if len(recent) >= RATE_LIMIT:
        _hits[ip] = recent
        return True
    recent.append(now)
    _hits[ip] = recent
    return False


def parse_event(data) -> tuple[str, str] | None:
    """Return (event, key) for a well-formed request body, else None. key is PAGE_KEY for page events."""
    if not isinstance(data, dict):
        return None
    event = str(data.get("event") or "").strip().lower()
    if event in PAGE_EVENTS:
        return event, PAGE_KEY
    if event in TRACK_EVENTS:
        track = str(data.get("track") or "").strip()
        if 0 < len(track) <= 80:
            return event, track
    return None


async def _pool():
    global _ready
    from database import get_pool
    pool = await get_pool()
    if not _ready:
        async with pool.acquire() as c:
            await c.execute("""
            CREATE TABLE IF NOT EXISTS music_stats (
              day DATE NOT NULL DEFAULT CURRENT_DATE,
              item TEXT NOT NULL,
              event TEXT NOT NULL,
              count BIGINT NOT NULL DEFAULT 0,
              PRIMARY KEY (day, item, event)
            );
            """)
        _ready = True
    return pool


async def _known_track_ids() -> set:
    from modules.site_music import get_tracks
    return {t["id"] for t in await get_tracks()}


async def record(event: str, key: str) -> bool:
    """Count one event. Track events for ids that are not in the library are ignored (returns False)."""
    if key != PAGE_KEY and key not in await _known_track_ids():
        return False
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute(
            """INSERT INTO music_stats (day, item, event, count) VALUES (CURRENT_DATE, $1, $2, 1)
               ON CONFLICT (day, item, event) DO UPDATE SET count = music_stats.count + 1""",
            key, event)
    _summary_cache["body"] = None
    return True


def build_summary(rows) -> dict:
    views, tracks = 0, {}
    for r in rows:
        item, event, n = r["item"], r["event"], int(r["n"] or 0)
        if item == PAGE_KEY:
            if event == "view":
                views += n
        elif event in TRACK_EVENTS:
            key = "plays" if event == "play" else ("downloads" if event == "download" else "soundcloud")
            tracks.setdefault(item, {"plays": 0, "downloads": 0, "soundcloud": 0})[key] += n
    return {"status": "ok", "views": views, "tracks": tracks}


async def summary() -> dict:
    now = time.monotonic()
    if _summary_cache["body"] is not None and now - _summary_cache["at"] < SUMMARY_CACHE_SECONDS:
        return _summary_cache["body"]
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT item, event, SUM(count) AS n FROM music_stats GROUP BY item, event")
    body = build_summary(rows)
    _summary_cache.update(at=now, body=body)
    return body


class handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _ip(self) -> str:
        fwd = self.headers.get("X-Forwarded-For", "")
        return (fwd.split(",")[0].strip() or self.client_address[0]) if fwd else self.client_address[0]

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        try:
            self._send(200, asyncio.run(summary()))
        except Exception:
            logger.exception("music_stats GET error")
            self._send(500, {"status": "error"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                return self._send(400, {"status": "error"})
            parsed = parse_event(json.loads(self.rfile.read(length) or b"{}"))
            if parsed is None:
                return self._send(400, {"status": "error"})
            if rate_limited(self._ip()):
                return self._send(429, {"status": "error"})
            counted = asyncio.run(record(*parsed))
            self._send(200, {"status": "ok", "counted": counted})
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"status": "error"})
        except Exception:
            logger.exception("music_stats POST error")
            self._send(500, {"status": "error"})

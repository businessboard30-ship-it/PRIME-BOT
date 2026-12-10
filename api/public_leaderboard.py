# path: api/public_leaderboard.py

"""
Website global XP leaderboard, behind sign-in AND Terms acceptance. Both are enforced HERE, on the API; the page's popups are only the UI.
It reuses the signed-in leaderboard's page builder (api.dash_member.board_page): same query, page size and bounds, cache and
visibility rules, so there is exactly one XP ranking.

Auth: the browser sends `Authorization: Bearer <session id>` (a session made by /api/dash?action=login&return=site; no cookies).
Acceptance is stored server-side per user and Terms version (leaderboard_terms_acceptances), never only in the browser.

GET  /api/public_leaderboard?action=status          -> {"ok", "signed_in", "accepted", "terms_version", "user"?}   (always 200)
POST /api/public_leaderboard {"action":"accept","version":V,"agree":true} -> {"ok", "accepted": true}  (401 not signed in, 409 old version, 422 not agreed)
POST /api/public_leaderboard {"action":"logout"}    -> {"ok": true}
GET  /api/public_leaderboard?page=0                 -> 401 code=signin_required | 403 code=terms_required | 200 {"ok", "entries", "page", "page_size", "total", "pages"}
  entries: [{"rank", "xp", "level", "name", "avatar", "hidden"}]

Privacy: only players who are signed-in members and have NOT opted out show a name and avatar; everyone else is "Hidden player" with
no avatar. A player who has not accepted the current Terms is shown as "Hidden player" too. No user id or database id is ever returned and nothing in a board page is viewer-specific. Because a page is only for
signed-in people, responses are "private, no-store": no CDN or shared cache may keep one for anyone else. Per-IP rate limit; errors are generic.
"""
import asyncio
import json
import logging
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import config

logger = logging.getLogger(__name__)

RATE_LIMIT = 60          # requests per IP per window
RATE_WINDOW = 60.0       # seconds
MAX_BODY = 2048
SESSION_KINDS = ("site", "dash")   # a website session, or a dashboard session the person already holds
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


def public_view(hit: dict, page: int, accepted=frozenset()) -> dict:
    """The public shape of a cached page. Builds new dicts from an allow-list, so a new private field can't slip through.
    A player shows a name and picture only if the existing rules allow it (signed-in member, not opted out) AND they have accepted
    the current Terms (`accepted` = their ids). Accepting never makes anyone visible who the privacy setting hides."""
    from api import dash_member as m
    entries = []
    for e in hit["entries"]:
        hidden = bool(e["hidden"]) or str(e.get("_uid")) not in accepted
        entries.append({"rank": int(e["rank"]), "xp": int(e["xp"]), "level": int(e["level"]), "hidden": hidden,
                        "name": "Hidden player" if hidden else str(e["name"])[:80],
                        "avatar": None if hidden else safe_avatar(e["avatar"])})
    total = int(hit["total"])
    return {"ok": True, "entries": entries, "page": page, "page_size": m.BOARD_PAGE, "total": total, "pages": m.board_pages(total)}


async def _db():
    global _initialized
    if not _initialized:
        from init_system import initialize_system
        await initialize_system()
        _initialized = True
    from api import dash
    return dash.db


def _bearer(headers) -> str:
    h = str(headers.get("Authorization") or "")
    return h[7:].strip()[:200] if h.lower().startswith("bearer ") else ""


async def _viewer(headers, db):
    """The signed-in user's id and display info from the SESSION (never from the client), or None."""
    sid = _bearer(headers)
    if not sid:
        return None
    sess = await db.get_login_session(sid, ttl_minutes=config.DASH_SESSION_MINUTES)
    if not isinstance(sess, dict) or sess.get("kind") not in SESSION_KINDS:
        return None
    user = sess.get("user") or {}
    try:
        uid = str(int(user["id"]))
    except (KeyError, TypeError, ValueError):
        return None
    return {"id": uid, "name": str(user.get("username") or "Discord user")[:80], "avatar": safe_avatar(user.get("avatar_url")), "sid": sid}


def _signin_required():
    return 401, {"ok": False, "code": "signin_required", "message": "Sign in with Discord to view the leaderboard."}


def _terms_required():
    return 403, {"ok": False, "code": "terms_required", "terms_version": config.LEADERBOARD_TERMS_VERSION,
                 "message": "You must accept the Terms and Conditions to view the leaderboard."}


async def _accepted_ids(db, hit) -> set:
    ok = await db.accepted_leaderboard_terms_users([e["_uid"] for e in hit["entries"]], config.LEADERBOARD_TERMS_VERSION)
    return {str(i) for i in ok}


async def build(method: str, query: dict, headers, body: dict | None = None) -> tuple[int, dict]:
    body = body or {}
    db = await _db()
    version = config.LEADERBOARD_TERMS_VERSION
    action = body.get("action") if method == "POST" else (query.get("action") or [None])[0]

    if method == "POST" and action == "logout":
        sid = _bearer(headers)
        if sid:
            await db.delete_login_session(sid)
        return 200, {"ok": True}

    me = await _viewer(headers, db)

    if method == "GET" and action == "status":
        if not me:
            return 200, {"ok": True, "signed_in": False, "accepted": False, "terms_version": version}
        accepted = await db.has_accepted_leaderboard_terms(me["id"], version)
        return 200, {"ok": True, "signed_in": True, "accepted": bool(accepted), "terms_version": version,
                     "user": {"name": me["name"], "avatar": me["avatar"]}}

    if method == "POST" and action == "accept":
        if not me:
            return _signin_required()
        if body.get("version") != version:
            return 409, {"ok": False, "code": "terms_changed", "terms_version": version,
                         "message": "The Terms were updated. Review and accept the current version."}
        if body.get("agree") is not True:
            return 422, {"ok": False, "code": "agree_required", "message": "You must accept the Terms and Conditions to view the leaderboard."}
        await db.record_leaderboard_terms_acceptance(me["id"], version)
        return 200, {"ok": True, "accepted": True, "terms_version": version}

    if method != "GET" or action not in (None, ""):
        return 404, {"ok": False, "message": "Unknown action."}

    # The ranking itself: both checks first, before the page number is even looked at and before any ranking query runs.
    if not me:
        return _signin_required()
    if not await db.has_accepted_leaderboard_terms(me["id"], version):
        return _terms_required()
    from api import dash_member as m
    page = m.board_page_number((query.get("page") or [None])[0])
    if page is None:
        return 400, {"ok": False, "message": "That page isn't available."}
    hit = await m.board_page(page, db)
    return 200, public_view(hit, page, await _accepted_ids(db, hit))


class handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", config.WEBSITE_URL)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Vary", "Origin, Authorization")

    def _send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "private, no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def _dispatch(self, method):
        if rate_limited(client_ip(self.headers, (self.client_address or ("",))[0])):
            return self._send(429, {"ok": False, "message": "Too many requests. Try again in a minute."})
        body = {}
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n > MAX_BODY:
                    raise ValueError
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except Exception:
                return self._send(400, {"ok": False, "message": "Invalid request."})
        try:
            status, out = asyncio.run(build(method, parse_qs(urlparse(self.path).query), self.headers, body))
        except Exception:
            logger.exception("public_leaderboard error")
            return self._send(500, {"ok": False, "message": "The leaderboard is unavailable right now."})
        self._send(status, out)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

# path: api/bot_builder_secure.py

"""
POST /api/bot_builder_secure  {"t": "<signed link>", "token": "<bot token>", "github": "<username>", "db_mode": "managed|own"}

Called by bot-builder-pages/ (Cloudflare Pages). Checks the signed link, asks Discord whether the token is real, keeps only the
application id and bot name, DISCARDS the token, then starts the Gumroad checkout and returns its link. The request body is never
logged and the token is never written anywhere.
"""
import asyncio
import json
import logging
from http.server import BaseHTTPRequestHandler

import config
from utils.bot_builder_link import parse_link

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 4 * 1024
_initialized = False


async def process(body: dict):
    """(status, payload). Separate from the HTTP handler so it can be tested without a server."""
    from modules import bot_builder_checkout as checkout
    from modules import bot_builder_secure as secure

    link = parse_link(config.VERIFY_SIGNING_SECRET, str(body.get("t") or ""))
    if link is None:
        return 400, {"ok": False, "message": "This link is invalid or expired. Open it again from the Settings button in Discord."}
    github = secure.clean_github(str(body.get("github") or ""))
    if not github:
        return 400, {"ok": False, "message": "That doesn't look like a GitHub username."}
    db_mode = secure.clean_db_mode(str(body.get("db_mode") or "managed"))
    if not db_mode:
        return 400, {"ok": False, "message": "Pick managed or your own database."}
    order = await secure.count_attempt(link["build_id"], link["user_id"])
    if not order:
        return 409, {"ok": False, "message": "This order can't take a token any more (already paid, cancelled, or too many tries)."}
    info, error = await secure.check_token(str(body.get("token") or ""))
    if error:
        return 422, {"ok": False, "message": error}
    if not await secure.save_details(order["id"], link["user_id"], info["application_id"], info["bot_name"], github, db_mode):
        return 409, {"ok": False, "message": "This order can't be changed any more."}
    started = await checkout.start_checkout(link["user_id"])
    if not started.get("ok"):
        return 503, {"ok": False, "message": started.get("error") or "Checkout isn't ready yet."}
    return 200, {"ok": True, "bot_name": info["bot_name"], "url": started["url"]}


class handler(BaseHTTPRequestHandler):

    def _cors(self):
        origin = (config.BOT_BUILDER_PAGES_URL or "").rstrip("/")
        self.send_header("Access-Control-Allow-Origin", origin or "null")      # never "*": only our page may call this from a browser
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")

    def _json(self, status: int, payload: dict):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self):
        if not config.BOT_BUILDER_PAGES_URL or not config.VERIFY_SIGNING_SECRET:
            self._json(503, {"ok": False, "message": "The secure page isn't configured yet."})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY_BYTES:
                raise ValueError("too large")
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self._json(400, {"ok": False, "message": "Invalid request."})
            return

        async def _run():
            global _initialized
            if not _initialized:
                from init_system import initialize_system
                await initialize_system()
                _initialized = True
            return await process(body)

        try:
            status, payload = asyncio.run(_run())
        except Exception:
            logger.error("[bot-builder] secure page request failed")          # never exc_info: the traceback could carry the request
            status, payload = 500, {"ok": False, "message": "Something went wrong. Please try again."}
        self._json(status, payload)

# path: api/keep_clone_checkout.py
"""
GET /api/keep_clone_checkout?g=<guild_id>&c=<clone_id>&s=<signature>

Starts the one-time "Keep this bot" Gumroad checkout for one server WITHOUT any Discord gateway, so payment works
while the clone process is parked. Redirects to Gumroad. Nothing is unlocked here: the Gumroad ping
(api/gumroad_webhook.py -> gumroad_payments.process_gumroad_ping, which re-verifies the sale) runs the keep_clone unlock = clone_redirect.mark_paid, which the supervisor then sees.
"""
import asyncio
import html
import logging
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

logger = logging.getLogger(__name__)
_initialized = False


def _page(msg: str) -> str:
    return f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><body style='font-family:sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem'><p>{html.escape(msg)}</p></body>"


async def _handle(query: dict) -> tuple:
    global _initialized
    if not _initialized:
        from init_system import initialize_system
        await initialize_system()
        _initialized = True
    from modules import keep_clone_link
    await keep_clone_link.ensure_secret()
    try:
        guild_id = int(query.get("g", [""])[0])
        clone_id = int(query.get("c", [""])[0])
    except ValueError:
        return 400, _page("This payment link is not valid.")
    if not keep_clone_link.verify(guild_id, clone_id, query.get("s", [None])[0]):
        return 403, _page("This payment link is not valid.")

    from database import db, get_pool
    import gumroad_autocreate as _auto
    import gumroad_payments as gp
    from modules import clone_redirect

    pool = await get_pool()
    async with pool.acquire() as conn:
        serves = await conn.fetchval(
            "SELECT 1 FROM discord_guilds WHERE guild_id = $1 AND clone_id = $2 AND left_at IS NULL", guild_id, clone_id)
        await clone_redirect._table(conn)
        already = await conn.fetchval(
            "SELECT paid FROM clone_moved_guilds WHERE guild_id = $1 AND clone_id = $2", guild_id, clone_id)
    if not serves:
        return 404, _page("This server isn't using that bot.")
    if already:
        return 200, _page("This server is already unlocked. Nothing to pay.")

    # Gumroad only: same product, price check, sale verification and unlock handler as the in-Discord checkout
    # (gumroad_payments.process_gumroad_ping), which runs on this API service.
    await _auto.load_runtime()
    reference = gp.new_reference("keep_clone", 0)
    link = gp.build_link("keep_clone", 0, reference)
    if not link:
        logger.error("[keep-clone-web] no Gumroad product link for keep_clone")
        return 503, _page("Checkout isn't set up yet. Please try again later.")
    await db.log_payment(0, gp.expected_price_usd("keep_clone") or 0.0, reference, status="pending",
                         payment_type="keep_clone", chat_id=guild_id, provider=gp.PROVIDER, clone_id=clone_id)
    return 302, link


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            status, body = asyncio.run(_handle(parse_qs(urlparse(self.path).query)))
        except Exception:
            logger.exception("keep_clone_checkout error")
            status, body = 500, _page("Something went wrong. Please try again.")
        self.send_response(status)
        if status == 302:
            self.send_header("Location", body)
            self.end_headers()
            return
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

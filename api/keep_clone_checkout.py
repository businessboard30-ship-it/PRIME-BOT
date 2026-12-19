# path: api/keep_clone_checkout.py
"""
GET /api/keep_clone_checkout?g=<guild_id>&c=<clone_id>&s=<signature>

Starts the one-time "Keep this bot" Paystack checkout for one server WITHOUT any Discord gateway, so payment works
while the clone process is parked. Redirects to Paystack. Nothing is unlocked here: the verified Paystack webhook
(api/paystack_webhook.py, keep_clone branch) calls clone_redirect.mark_paid, which the supervisor then sees.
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
    try:
        guild_id = int(query.get("g", [""])[0])
        clone_id = int(query.get("c", [""])[0])
    except ValueError:
        return 400, _page("This payment link is not valid.")
    if not keep_clone_link.verify(guild_id, clone_id, query.get("s", [None])[0]):
        return 403, _page("This payment link is not valid.")

    import config
    import utils.currency as fx
    from database import db
    from payments import resolve_gateway
    from modules import clone_redirect

    from database import get_pool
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

    gateway, api_key, provider = await resolve_gateway(clone_id, platform="discord")
    if provider != "paystack":
        return 200, _page("Online checkout isn't available for this bot yet. Please use the Keep This Bot button in Discord.")
    price = config.KEEP_CLONE_FEE_USD
    minor, currency = fx.usd_to_minor_units(price, "GHS")
    result = await asyncio.to_thread(
        gateway.initialize_payment, f"guild_{guild_id}@animebot.com", minor, 0, f"keep_clone_{guild_id}_{clone_id}",
        payment_type="keep_clone", extra_metadata={"guild_id": guild_id, "provider": "discord", "clone_id": clone_id},
        api_key=api_key, currency=currency)
    if not result or result.get("status") != "success":
        logger.error("[keep-clone-web] initialize_payment failed guild=%s clone=%s result=%r", guild_id, clone_id, result)
        return 502, _page("Couldn't start the payment right now. Please try again shortly.")
    await db.log_payment(0, price, result["reference"], status="pending", payment_type="keep_clone",
                         chat_id=guild_id, provider=provider, clone_id=clone_id)
    return 302, result["authorization_url"]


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

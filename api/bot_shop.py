# path: api/bot_shop.py
"""
Built bots sell their functions through this endpoint. Auth is the bot's own signed LICENSE_KEY (the same key it already runs on), so only a real,
unexpired built bot can use it, and only for itself. The owner's payment key never leaves the server: we create the checkout with it and, when
the buyer comes back, ask the provider whether it was paid (modules/owner_checkout.py).

POST /api/bot_shop {"action": catalog | checkout | confirm | entitlements, "license": "...", ...}
GET  /api/bot_shop?action=return&s=<sale>&b=<build>   (the page the buyer lands on after paying)
"""
import asyncio
import html
import json
import logging
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import config

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 4 * 1024
PER_MINUTE = 40
_hits: dict = {}
_initialized = False


def _limited(build_id: int) -> bool:
    now = time.time()
    recent = [t for t in _hits.get(build_id, []) if now - t < 60]
    if len(recent) >= PER_MINUTE:
        return True
    _hits[build_id] = recent + [now]
    return False


def _int(v):
    s = str(v if v is not None else "").strip()
    return int(s) if s.isdigit() and len(s) <= 20 else None


async def _auth(body: dict):
    """(order row, None) or (None, (status, payload))."""
    from modules import bot_builder_license as lic
    from modules import bot_builder as bb
    from modules import built_license
    from database import get_pool
    _, public = await lic.ensure_keys()
    ok, why, claims = built_license.verify(str(body.get("license") or ""), public_key=public)
    if not ok or not claims.get("b"):
        return None, (401, {"ok": False, "message": "This bot's licence isn't valid."})
    build_id = int(claims["b"])
    if _limited(build_id):
        return None, (429, {"ok": False, "message": "Too many requests. Try again in a minute."})
    pool = await get_pool()
    async with pool.acquire() as c:
        row = await c.fetchrow("SELECT id, status, functions, expires_at FROM bot_builds WHERE id = $1", build_id)
    if not row or not bb.is_live(row["status"], row["expires_at"], datetime.now(timezone.utc)):
        return None, (403, {"ok": False, "message": "This bot isn't active."})
    return dict(row), None


def _base() -> str:
    return config.PUBLIC_BASE_URL.rstrip("/")


async def _settle(sale: dict):
    """Asks the provider about a pending sale and marks it paid at most once. Returns (paid, reason)."""
    from modules import owner_checkout as oc
    if sale["status"] == oc.PAID:
        return True, "already counted"
    got = await oc.account_creds(sale["build_id"], sale["provider"])
    if not got or str(sale["provider_ref"]).startswith("new-"):
        return False, "not started"
    creds, mode = got
    paid, amount, cur, prov_sale = await oc.confirm(sale["provider"], creds, mode, sale["provider_ref"])
    ok, why = oc.decide(sale, sale["provider_ref"], paid, amount, cur, prov_sale)
    if ok:
        await oc.mark_paid(sale["id"])
        return True, "ok"
    return False, why


async def process(body: dict):
    """(status, payload). Separate from the HTTP handler so it can be tested without a server."""
    from modules import bot_builder as bb
    from modules import owner_checkout as oc
    from modules import owner_payments as op
    order, bad = await _auth(body)
    if bad:
        return bad
    bid, action = int(order["id"]), str(body.get("action") or "")
    live = [k for k in (order["functions"] or []) if k in bb.FUNCTIONS]
    if action == "catalog":
        prices = await op.list_prices(bid)
        accounts = [a["provider"] for a in await op.list_accounts(bid) if (op.provider(a["provider"]) or {}).get("status") == "ready"]
        items = [{"key": k, "label": bb.FUNCTIONS[k].label, "emoji": bb.FUNCTIONS[k].emoji, "price_minor": prices[k]["price_minor"], "currency": prices[k]["currency"]}
                 for k in live if k in prices and prices[k]["active"]]
        return 200, {"ok": True, "items": items, "providers": [{"key": p, "label": op.provider(p)["label"]} for p in accounts]}
    if action == "entitlements":
        gid = _int(body.get("guild_id"))
        if gid is None:
            return 400, {"ok": False, "message": "Missing server."}
        return 200, {"ok": True, "functions": await oc.entitled_functions(bid, gid)}
    if action == "checkout":
        fn, gid, buyer = str(body.get("function") or ""), _int(body.get("guild_id")), _int(body.get("buyer_id"))
        prov = op.provider(body.get("provider"))
        if fn not in live or gid is None or buyer is None or not prov or prov["status"] != "ready":
            return 400, {"ok": False, "message": "That can't be bought."}
        prices = await op.list_prices(bid)
        p = prices.get(fn)
        if not p or not p["active"]:
            return 409, {"ok": False, "message": "That function isn't on sale."}
        if fn in await oc.entitled_functions(bid, gid):
            return 409, {"ok": False, "message": "This server already has that function."}
        got = await oc.account_creds(bid, prov["key"])
        if not got:
            return 409, {"ok": False, "message": f"{prov['label']} isn't connected for this bot."}
        creds, mode = got
        sale = await oc.new_sale(bid, fn, buyer, gid, prov["key"], p["price_minor"], p["currency"])
        ret = f"{_base()}/api/bot_shop?action=return&b={bid}&s={sale}" + ("&ref={CHECKOUT_SESSION_ID}" if prov["key"] == "stripe" else "")
        ref, url, error = await oc.create(prov["key"], creds, mode, sale_id=sale, title=f"{bb.FUNCTIONS[fn].label} for your Discord server", minor=p["price_minor"],
                                          currency=p["currency"], return_url=ret, cancel_url=f"{_base()}/api/bot_shop?action=return&b={bid}&s={sale}&cancel=1",
                                          email=str(body.get("email") or "").strip()[:200] or None)
        if error or not await oc.set_ref(sale, ref):
            await oc.drop_sale(sale)
            return 502, {"ok": False, "message": error or "Couldn't start the payment."}
        return 200, {"ok": True, "sale": sale, "url": url}
    if action == "confirm":
        sid = _int(body.get("sale"))
        sale = await oc.get_sale(sid) if sid is not None else None
        if not sale or int(sale["build_id"]) != bid:
            return 404, {"ok": False, "message": "That payment wasn't found."}
        paid, why = await _settle(sale)
        return 200, {"ok": True, "paid": paid, "function": sale["function_key"]}
    return 400, {"ok": False, "message": "Unknown request."}


async def process_return(q: dict):
    """The buyer's landing page: settle the sale the SERVER has on record (the query only names it) and show a plain result."""
    from modules import owner_checkout as oc
    bid, sid = _int(q.get("b")), _int(q.get("s"))
    sale = await oc.get_sale(sid) if sid is not None else None
    if not sale or bid is None or int(sale["build_id"]) != bid:
        return "That payment link isn't valid.", False
    if q.get("cancel"):
        return "The payment was cancelled. Nothing was charged. Go back to Discord and run /shop to try again.", False
    paid, why = await _settle(sale)
    if paid:
        return "Payment received. Go back to Discord: the function is now unlocked for your server.", True
    return "We haven't seen the payment yet. Go back to Discord and press I've paid in a minute.", False


def _page(message: str, ok: bool) -> bytes:
    colour = "#1a7f37" if ok else "#555"
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Payment</title>"
            f"<body style='font-family:system-ui;max-width:32rem;margin:15vh auto;padding:0 1rem;color:{colour}'><h1>{'\u2705' if ok else '\u23f3'}</h1><p>{html.escape(message)}</p></body>").encode()


async def _boot():
    global _initialized
    if not _initialized:
        from init_system import initialize_system
        await initialize_system()
        _initialized = True


class handler(BaseHTTPRequestHandler):
    def _send(self, status, ctype, data: bytes):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY_BYTES:
                raise ValueError("too large")
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send(400, "application/json", b'{"ok":false,"message":"Invalid request."}')

        async def _run():
            await _boot()
            return await process(body)
        try:
            status, payload = asyncio.run(_run())
        except Exception:
            logger.error("[bot-shop] request failed")          # never exc_info: the traceback could carry the request
            status, payload = 500, {"ok": False, "message": "Something went wrong. Please try again."}
        self._send(status, "application/json", json.dumps(payload).encode())

    def do_GET(self):
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if q.get("action") != "return":
            return self._send(404, "text/plain", b"Not found")

        async def _run():
            await _boot()
            return await process_return(q)
        try:
            message, ok = asyncio.run(_run())
        except Exception:
            logger.error("[bot-shop] return page failed")
            message, ok = "Something went wrong. Go back to Discord and press I've paid in a minute.", False
        self._send(200, "text/html; charset=utf-8", _page(message, ok))

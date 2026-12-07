# path: api/dash_owner_payments.py
"""Payments (#/bots): a built bot's owner connects their own payment account(s), prices their functions and sees their sales.

ROUTES[action] = handler(uid, q, db); WRITES[action] = handler(uid, body, db). The owner is always the SESSION user and every build is looked up
scoped to them. Credentials are encrypted at rest and NEVER returned: a connected account shows a provider and a short hint only.
"""
import logging
import time

from modules import bot_builder as bb
from modules import bot_builder_store as store
from modules import owner_payments as op

logger = logging.getLogger(__name__)
WRITES_PER_HOUR = 20
_writes: dict = {}


def _err(status: int, message: str, code: str = None) -> dict:
    out = {"_status": status, "message": message}
    if code:
        out["code"] = code
    return out


def _throttled(uid) -> bool:
    now = time.time()
    recent = [t for t in _writes.get(int(uid), []) if now - t < 3600]
    if len(recent) >= WRITES_PER_HOUR:
        return True
    _writes[int(uid)] = recent + [now]
    return False


async def _own_live(uid, body):
    try:
        build_id = int((body or {}).get("id"))
    except (TypeError, ValueError):
        return None, _err(400, "Missing bot.")
    order = await store.get_order(int(uid), build_id)
    if not order:
        return None, _err(404, "That bot wasn't found.")
    if order.get("status") not in (bb.PAID, bb.PROVISIONING, bb.ACTIVE):
        return None, _err(409, "You can set up payments after your bot is paid for.")
    return order, None


def _money(minor: int, cur: str) -> str:
    return f"{minor / 100:,.2f} {cur}"


async def payments_get(uid, q, db):
    orders = [o for o in await store.list_orders(int(uid)) if o.get("status") in (bb.PAID, bb.PROVISIONING, bb.ACTIVE)]
    bots = []
    for o in orders:
        bid = int(o["id"])
        prices = await op.list_prices(bid)
        bots.append({
            "id": bid, "bot_name": o.get("bot_name"),
            "accounts": await op.list_accounts(bid),
            "functions": [{"key": k, "label": bb.FUNCTIONS[k].label, "emoji": bb.FUNCTIONS[k].emoji,
                           "price": (prices[k]["price_minor"] / 100 if k in prices else None),
                           "currency": prices[k]["currency"] if k in prices else "USD",
                           "active": prices[k]["active"] if k in prices else False}
                          for k in (o.get("functions") or []) if k in bb.FUNCTIONS],
            "sales": await op.sales_summary(bid),
        })
    return {"providers": op.public_registry(), "currencies": list(op.CURRENCIES), "bots": bots,
            "note": "Buyers pay you directly. We never hold your money."}


async def payments_connect(uid, body, db):
    order, bad = await _own_live(uid, body)
    if bad:
        return bad
    prov = op.provider((body or {}).get("provider"))
    if not prov:
        return _err(400, "Pick a payment provider.")
    if prov["status"] != "ready":
        return _err(409, f"{prov['label']} isn't available yet.")
    if _throttled(uid):
        return _err(429, "Too many changes this hour. Try again later.")
    creds, error = op.clean_credentials(prov, (body or {}).get("credentials"))
    if error:
        return _err(422, error)
    mode = op.clean_mode(prov, (body or {}).get("mode"))
    error = await op.verify(prov, creds, mode)
    if error:
        return _err(422, error)
    try:
        await op.save_account(int(order["id"]), int(uid), prov, creds, mode)
    except Exception:
        logger.warning("payments_connect couldn't save for build %s", order["id"])
        return _err(503, "Couldn't save that right now. Try again in a minute.")
    return {"ok": True, "provider": prov["key"], "hint": op.hint_for(prov, creds), "mode": mode}


async def payments_disconnect(uid, body, db):
    order, bad = await _own_live(uid, body)
    if bad:
        return bad
    prov = op.provider((body or {}).get("provider"))
    if not prov:
        return _err(400, "Pick a payment provider.")
    if _throttled(uid):
        return _err(429, "Too many changes this hour. Try again later.")
    await op.remove_account(int(order["id"]), int(uid), prov["key"])
    return {"ok": True}


async def payments_set_price(uid, body, db):
    order, bad = await _own_live(uid, body)
    if bad:
        return bad
    key = str((body or {}).get("function") or "")
    if not op.valid_function(order, key):
        return _err(400, "That function isn't part of this bot.")
    minor, cur, error = op.clean_price((body or {}).get("price"), (body or {}).get("currency"))
    if error:
        return _err(422, error)
    if _throttled(uid):
        return _err(429, "Too many changes this hour. Try again later.")
    await op.save_price(int(order["id"]), key, minor, cur, bool((body or {}).get("active", True)))
    return {"ok": True, "price": minor / 100, "currency": cur}


ROUTES = {"payments_get": payments_get}
WRITES = {"payments_connect": payments_connect, "payments_disconnect": payments_disconnect, "payments_set_price": payments_set_price}

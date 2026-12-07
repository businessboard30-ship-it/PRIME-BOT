# path: api/dash_builds.py
"""My bots (#/bots): the signed-in owner's own Build-your-own-bot orders.

ROUTES[action] = handler(uid, q, db); WRITES[action] = handler(uid, body, db). The owner is always the SESSION user: no route takes a user id
from the browser, and every order lookup is scoped to that user. Nothing secret is ever listed: no licence key, no database URL, no payment
reference. The one secret these routes can return (a new database URL) is returned once in that reply and never stored or logged.
"""
import logging
import time
from datetime import datetime, timezone

from modules import bot_builder as bb
from modules import bot_builder_store as store

logger = logging.getLogger(__name__)
ROTATE_PER_HOUR = 3
_rotations: dict = {}


def _view(o: dict) -> dict:
    now = datetime.now(timezone.utc)
    exp = o.get("expires_at")
    days_left = max(0, (exp - now).days) if exp else None
    status = o.get("status")
    live = bb.is_live(status, exp, now)
    return {
        "id": int(o["id"]), "status": status, "bot_name": o.get("bot_name"),
        "functions": [{"key": k, "label": bb.FUNCTIONS[k].label, "emoji": bb.FUNCTIONS[k].emoji} for k in (o.get("functions") or []) if k in bb.FUNCTIONS],
        "paid_at": o["paid_at"].isoformat() if o.get("paid_at") else None,
        "activate_by": o["activate_by"].isoformat() if o.get("activate_by") else None,
        "expires_at": exp.isoformat() if exp else None, "days_left": days_left,
        "repo_url": o.get("repo_url") if status in (bb.ACTIVE, bb.EXPIRED) else None,
        "db_mode": o.get("db_mode") or "managed", "github_username": o.get("github_username"),
        "can_rotate_db": bool(live and status == bb.ACTIVE and (o.get("db_mode") or "managed") == "managed"),
        "can_change_github": status in (bb.PAID, bb.PROVISIONING, bb.ACTIVE),
    }


def _err(status: int, message: str, code: str = None) -> dict:
    out = {"_status": status, "message": message}
    if code:
        out["code"] = code
    return out


async def builds_list(uid, q, db):
    orders = await store.list_orders(int(uid))
    return {"builds": [_view(o) for o in orders if o.get("status") != bb.CANCELLED],
            "functions": [{"key": f.key, "label": f.label, "emoji": f.emoji, "blurb": f.blurb} for f in bb.FUNCTIONS.values()],
            "rules": {"price_usd": bb.PRICE_USD, "max_functions": bb.MAX_FUNCTIONS, "years": bb.LICENSE_YEARS, "ready_hours": bb.ACTIVATION_HOURS, "delivery_days": bb.MAX_DELIVERY_DAYS},
            "env": ["DISCORD_TOKEN", "LICENSE_KEY", "DATABASE_URL"]}


async def _own(uid, body):
    try:
        build_id = int((body or {}).get("id"))
    except (TypeError, ValueError):
        return None, _err(400, "Missing order.")
    order = await store.get_order(int(uid), build_id)
    return (order, None) if order else (None, _err(404, "That order wasn't found."))


async def build_rotate_db(uid, body, db):
    """New password for a managed database (for a lost DATABASE_URL). The running bot disconnects until its DATABASE_URL is updated."""
    order, bad = await _own(uid, body)
    if bad:
        return bad
    if (body or {}).get("confirm") is not True:
        return _err(400, "Please confirm: the running bot loses its database until you update DATABASE_URL.", "confirm_required")
    if not _view(order)["can_rotate_db"]:
        return _err(409, "Only a running bot with a database managed by us can get a new database URL.")
    now = time.time()
    recent = [t for t in _rotations.get(order["id"], []) if now - t < 3600]
    if len(recent) >= ROTATE_PER_HOUR:
        return _err(429, "Too many new passwords this hour. Try again later.")
    from modules import bot_builder_db as bdb
    try:
        host, port = bdb.public_endpoint()
        conn = await bdb.connect_admin()
        try:
            password = await bdb.rotate_password(conn, int(order["id"]))
        finally:
            await conn.close()
    except Exception:
        logger.warning("build_rotate_db failed for order %s", order["id"])
        return _err(503, "Couldn't reach the database right now. Try again in a few minutes.")
    _rotations[order["id"]] = recent + [now]
    return {"ok": True, "database_url": bdb.database_url(host, port, int(order["id"]), password)}


async def build_set_github(uid, body, db):
    order, bad = await _own(uid, body)
    if bad:
        return bad
    from modules import bot_builder_delivery as dl
    name = str((body or {}).get("github") or "").strip()
    if not dl.valid_github_username(name):
        return _err(400, "That doesn't look like a GitHub username.")
    if order.get("status") not in (bb.PAID, bb.PROVISIONING, bb.ACTIVE):
        return _err(409, "You can change this after payment.")
    invited = False
    if order.get("status") == bb.ACTIVE and order.get("repo_url"):
        import aiohttp
        try:
            cfg = dl._settings()
            full = order["repo_url"].split("github.com/", 1)[-1].strip("/")
            async with aiohttp.ClientSession() as session:
                await dl.invite(session, cfg["token"], full, name)
            invited = True
        except Exception:
            logger.warning("build_set_github invite failed for order %s", order["id"])
            return _err(502, "Couldn't send the GitHub invite. Check the username and try again.")
    if not await store.set_github(int(uid), int(order["id"]), name):
        return _err(409, "That order can't be changed right now.")
    return {"ok": True, "github_username": name, "invited": invited}


async def build_save_functions(uid, body, db):
    """Step 1 of the web order: the owner's picks (up to the maximum), saved on their open order."""
    keys = (body or {}).get("functions")
    if not isinstance(keys, list):
        return _err(400, "Pick at least one function.")
    try:
        order = await store.save_functions(int(uid), [str(k) for k in keys])
    except ValueError as e:
        return _err(400, str(e))
    return {"ok": True, "build": _view(order)}


async def build_start(uid, body, db):
    """Step 2: bot token, GitHub username and database choice, then the checkout link. The token goes to Discord once to be checked and is
    DISCARDED: it is never stored, logged, returned or put in an order. Only the application id and bot name are kept."""
    from modules import bot_builder_checkout as checkout
    from modules import bot_builder_secure as secure
    order = await store.get_open_order(int(uid))
    if not order or not order.get("functions"):
        return _err(400, "Pick at least one function first.")
    github = secure.clean_github(str((body or {}).get("github") or ""))
    if not github:
        return _err(400, "That doesn't look like a GitHub username.")
    db_mode = secure.clean_db_mode(str((body or {}).get("db_mode") or "managed"))
    if not db_mode:
        return _err(400, "Pick managed or your own database.")
    if not await secure.count_attempt(order["id"], int(uid)):
        return _err(409, "This order can't take a token any more (already paid, cancelled, or too many tries).")
    info, error = await secure.check_token(str((body or {}).get("token") or ""))
    if error:
        return _err(422, error)
    if not await secure.save_details(order["id"], int(uid), info["application_id"], info["bot_name"], github, db_mode):
        return _err(409, "This order can't be changed any more.")
    started = await checkout.start_checkout(int(uid))
    if not started.get("ok"):
        return _err(503, started.get("error") or "Checkout isn't ready yet.")
    return {"ok": True, "bot_name": info["bot_name"], "url": started["url"]}


ROUTES = {"builds_list": builds_list}
WRITES = {"build_rotate_db": build_rotate_db, "build_set_github": build_set_github,
          "build_save_functions": build_save_functions, "build_start": build_start}

# path: gumroad_autocreate.py

"""Auto-provisioning of the Gumroad products (Premium Yearly/Lifetime, plus the card/Developer memberships).

On boot (main bot only) and then every few hours until both exist, this:
  1. loads any product links already saved in bot_global_settings,
  2. otherwise looks for a product with the expected name in the seller's
     Gumroad account (GET /v2/products) and adopts it,
  3. otherwise tries to create it (POST /v2/products),
  4. if Gumroad refuses creation (its public API may not allow it), DMs the
     owner ONCE per product with the exact name/price to create by hand. As
     soon as that product exists the next pass adopts it automatically — no
     env vars or code edits needed.

Links/ids are stored under `gumroad_auto:<payment_type>` so the API service and
the bot worker (separate processes) both see them via load_runtime().
Env vars (GUMROAD_PREMIUM_YEARLY_LINK etc.) still win when set.
"""

import asyncio
import json
import logging
import time
from typing import Dict, Optional

import aiohttp

import config
from database import db

logger = logging.getLogger(__name__)

API = "https://api.gumroad.com/v2/products"
SETTING_KEY = "gumroad_auto:{ptype}"
NOTIFIED_KEY = "gumroad_auto_notified:{ptype}"
REFRESH_SECONDS = 60
RETRY_SECONDS = 6 * 3600
PRICE_CHECK_SECONDS = 3600
_lifetime_synced = None   # last price Gumroad accepted for the lifetime product
_ultra_synced = None      # same, for the Customize Card (custom welcome background) product
_yearly_synced = None     # same, for Premium Yearly
_plus_yearly_synced = None

def _bot_builder_price():
    from modules import bot_builder as bb
    return float(bb.PRICE_USD)


def _bot_builder_description():
    from modules import bot_builder as bb
    return (f"Your own Discord bot made from up to {bb.MAX_FUNCTIONS} functions (Leveling, Welcome, Tickets, AutoMod, Confessions, Music). "
            f"One-time payment, covers {bb.LICENSE_YEARS} years. You get a private GitHub repo within {bb.ACTIVATION_HOURS} hours to deploy "
            "on your own host. Always buy through the link the bot gives you, it carries your order.")


def _plan_price(product):
    from modules import user_subs
    return user_subs.price_usd(product)


# Product names are neutral on purpose (no bot name). `legacy` names are still ADOPTED if they already exist.
# kind "membership" = recurring; Gumroad's API cannot create those, so the bot adopts one by name or DMs the owner
# the exact name/price/period to create by hand (once).
PRODUCTS = {
    "keep_clone": {
        "name": "Server Keep Pass", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.KEEP_CLONE_FEE_USD),
        "description": "Keep the previous app in one server after a move. One-time payment.",
    },
    "premium_yearly": {
        "name": "Bot Premium Yearly", "legacy": ["Server Premium - Yearly", "PRIME-BOT Premium - Yearly", "PRIME BOT PREMIUM YEARLY", "PRIME-BOT PREMIUM YEARLY"], "kind": "one_time",
        "price": lambda: float(config.PREMIUM_YEARLY_FEE_USD),
        "description": "Premium for one whole Discord server, 365 days. One-time payment, every current and future premium feature included.",
    },
    "premium_ten_year": {
        "name": "Server Premium - 10 Year", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.PREMIUM_TEN_YEAR_FEE_USD),
        "description": "Premium for one whole Discord server for 10 years (3650 days). One-time payment; includes all current and future Premium features during the paid period.",
    },
    "premium_lifetime": {
        "name": "Server Premium - Lifetime", "legacy": ["PRIME-BOT Premium - Lifetime"], "kind": "one_time",
        "price": lambda: float(config.PREMIUM_LIFETIME_FEE_USD),
        "description": "Premium for one whole Discord server, forever. One-time payment, every current and future premium feature included.",
    },
    "premium_plus": {
        "name": "Server Premium Plus - Monthly", "legacy": [], "kind": "membership", "period": "monthly",
        "price": lambda: float(config.PREMIUM_PLUS_FEE_USD),
        "description": "Premium Plus for one whole Discord server: everything in Premium plus much higher AI chat and "
                       "AI scam-check limits. Renews monthly, cancel any time.",
    },
    "premium_plus_yearly": {
        "name": "Server Premium Plus - Yearly", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.PREMIUM_PLUS_YEARLY_FEE_USD),
        "description": "Premium Plus for one whole Discord server, 365 days. One-time payment: everything in Premium "
                       "plus much higher AI chat and AI scam-check limits.",
    },
    "level_pass": {
        "name": "Level Pass", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.LEVEL_PASS_FEE_USD),
        "description": "One payment, no subscription: design your own level-up card (colours, font, background, logo) "
                       f"for {config.LEVEL_PASS_CARD_DAYS} days, plus a 2x XP boost for {config.XP_BOOST_DURATION_DAYS} days.",
    },
    "card_plan": {
        "name": "Custom Level-Up Card - Monthly", "legacy": [], "kind": "membership", "period": "monthly",
        "price": lambda: _plan_price("card_plan"),
        "description": "Design your own level-up card: colours, layout, background and logo. Renews monthly, cancel any time.",
    },
    "dev_monthly": {
        "name": "Developer Mode - Monthly", "legacy": [], "kind": "membership", "period": "monthly",
        "price": lambda: _plan_price("dev_monthly"),
        "description": "Developer tools with a weekly AI chat allowance. Renews monthly, cancel any time.",
    },
    "dev_yearly": {
        "name": "Developer Mode - Yearly", "legacy": [], "kind": "membership", "period": "yearly",
        "price": lambda: _plan_price("dev_yearly"),
        "description": "Developer tools with a weekly AI chat allowance. Renews yearly, cancel any time.",
    },
    "anime_plus": {
        "name": "Anime Feed Upgrade - Monthly", "legacy": [], "kind": "membership", "period": "monthly",
        "price": lambda: _plan_price("anime_plus"),
        "description": "Follow up to 50 anime, DM alerts and quiet hours, in any server. Renews monthly, cancel any time.",
    },
    "bot_builder": {
        "name": "Build Your Own Bot", "legacy": [], "kind": "one_time",
        "price": _bot_builder_price,
        "description": _bot_builder_description(),
    },
    "disguild_boost_7d": {
        "name": "Disguild Boost - 7 days", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.DISGUILD_BOOST_7D_FEE_USD),
        "description": "Boost one approved listing to the top of its category on Disguild for 7 days. One-time payment, no subscription.",
    },
    "disguild_boost_30d": {
        "name": "Disguild Boost - 30 days", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.DISGUILD_BOOST_30D_FEE_USD),
        "description": "Boost one approved listing to the top of its category on Disguild for 30 days. One-time payment, no subscription.",
    },
    "disguild_donate": {
        "name": "Disguild Donation", "legacy": [], "kind": "one_time",
        "price": lambda: float(config.DISGUILD_DONATE_FEE_USD),
        "description": "A voluntary donation to support Disguild. It does not unlock anything.",
    },
}

# payment_type -> the Cloudflare Pages variable the site needs for it (Disguild Phase 7/33).
DISGUILD_ENV = {
    "disguild_boost_7d": "GUMROAD_BOOST_7D_URL",
    "disguild_boost_30d": "GUMROAD_BOOST_30D_URL",
    "disguild_donate": "GUMROAD_DONATE_URL",
}
DISGUILD_SENT_KEY = "gumroad_auto_disguild_links_sent"

# payment_type -> {"id": str, "url": str}; filled by load_runtime()/ensure_products()
RUNTIME: Dict[str, dict] = {}
_last_load = 0.0


def _cents(ptype: str) -> int:
    return int(round(float(PRODUCTS[ptype]["price"]()) * 100))


def link_for(payment_type: str) -> str:
    return config.GUMROAD_PRODUCT_LINKS.get(payment_type) or RUNTIME.get(payment_type, {}).get("url") or ""


def id_for(payment_type: str) -> str:
    return config.GUMROAD_PRODUCT_IDS.get(payment_type) or RUNTIME.get(payment_type, {}).get("id") or ""


async def load_runtime(force: bool = False) -> None:
    """Cheap, cached read of the saved product links (safe to call per request)."""
    global _last_load
    if not force and time.monotonic() - _last_load < REFRESH_SECONDS:
        return
    _last_load = time.monotonic()
    for ptype in PRODUCTS:
        try:
            raw = await db.get_global_setting(SETTING_KEY.format(ptype=ptype))
            if raw:
                RUNTIME[ptype] = json.loads(raw)
            else:
                RUNTIME.pop(ptype, None)
        except Exception:
            logger.exception("[gumroad-auto] couldn't load saved product for %s", ptype)


async def _save(ptype: str, product_id: str, url: str) -> None:
    RUNTIME[ptype] = {"id": product_id, "url": url}
    await db.set_global_setting(SETTING_KEY.format(ptype=ptype), json.dumps(RUNTIME[ptype]))


async def _list_products(session: aiohttp.ClientSession, token: str) -> Optional[list]:
    async with session.get(API, params={"access_token": token}) as r:
        data = await r.json(content_type=None)
    if not (data or {}).get("success"):
        logger.warning("[gumroad-auto] product list failed: %s", str(data)[:200])
        return None
    return data.get("products") or []


async def _enable(session: aiohttp.ClientSession, token: str, product_id: str) -> bool:
    """Gumroad's product create makes a DRAFT; publish it so the link can actually be bought. Best effort."""
    if not product_id:
        return False
    try:
        async with session.put(f"{API}/{product_id}/enable", data={"access_token": token}) as r:
            data = await r.json(content_type=None)
        ok = bool((data or {}).get("success"))
        if not ok:
            logger.warning("[gumroad-auto] couldn't publish product %s: %s", product_id, str(data)[:160])
        return ok
    except Exception:
        logger.exception("[gumroad-auto] publish call failed for %s", product_id)
        return False


async def _notify_owner_once(ptype: str, reason: str) -> None:
    key = NOTIFIED_KEY.format(ptype=ptype)
    try:
        if await db.get_global_setting(key):
            return
        spec = PRODUCTS[ptype]
        price = spec["price"]()
        from gumroad_payments import _alert_owner
        what = ("a **Membership** (recurring, billed %s)" % spec.get("period", "monthly")) if spec["kind"] == "membership" else "a one-time **Digital product**"
        await _alert_owner(
            "\U0001F6E0\ufe0f **Gumroad product needed** (%s)\n"
            "Create %s on gumroad.com/products/new:\n"
            "\u2022 Name: `%s`\n\u2022 Price: **$%s**\n\u2022 Description: %s\n"
            "Keep that exact name — the bot finds it automatically within a few hours (or on next restart). "
            "No env vars or code changes needed." % (reason, what, spec["name"], f"{price:g}", spec["description"])
        )
        await db.set_global_setting(key, "1")
    except Exception:
        logger.exception("[gumroad-auto] owner notice failed for %s", ptype)


async def _drop_deleted_disguild() -> None:
    """If a saved Disguild product was deleted (or edited away) in Gumroad, forget it so the next step recreates it."""
    saved = [p for p in DISGUILD_ENV if RUNTIME.get(p, {}).get("id") and not config.GUMROAD_PRODUCT_LINKS.get(p)]
    token = config.GUMROAD_ACCESS_TOKEN
    if not saved or not token:
        return
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            existing = await _list_products(s, token)
        if existing is None:
            return                                     # can't tell: keep what we have
        alive = {p.get("id") for p in existing if not p.get("deleted")}
        for ptype in saved:
            if RUNTIME[ptype]["id"] not in alive:
                logger.info("[gumroad-auto] %s was deleted in Gumroad; will recreate", ptype)
                RUNTIME.pop(ptype, None)
                await db.set_global_setting(SETTING_KEY.format(ptype=ptype), "")
                await db.set_global_setting(NOTIFIED_KEY.format(ptype=ptype), "")
    except Exception:
        logger.exception("[gumroad-auto] deleted-product check failed")


async def _send_disguild_links_once() -> None:
    """When all three Disguild products have links, DM the owner the details to give the site developer (once per link set)."""
    try:
        links = {p: link_for(p) for p in DISGUILD_ENV}
        if not all(links.values()):
            return
        sig = json.dumps(links, sort_keys=True)
        if await db.get_global_setting(DISGUILD_SENT_KEY) == sig:
            return
        from gumroad_payments import _alert_owner
        lines = [f"\u2022 `{DISGUILD_ENV[p]}` = {links[p]}  ({PRODUCTS[p]['name']}, ${PRODUCTS[p]['price']():g})" for p in DISGUILD_ENV]
        await _alert_owner(
            "\u2705 **Disguild Gumroad products are ready.** Send these three lines to the site developer "
            "(product links are public, not secrets):\n" + "\n".join(lines) +
            "\nIf a product shows as a draft in Gumroad, publish it. For the donation, you can turn on 'Pay what you want' in its settings."
        )
        await db.set_global_setting(DISGUILD_SENT_KEY, sig)
    except Exception:
        logger.exception("[gumroad-auto] couldn't send Disguild links")


async def _sync_saved_yearly_product(session: aiohttp.ClientSession, token: str) -> None:
    """Best-effort in-place rename/price sync for the already-linked yearly product."""
    saved = RUNTIME.get("premium_yearly") or {}
    product_id = str(saved.get("id") or "")
    # Explicitly configured external product IDs/links are owner-managed; don't mutate them.
    if not product_id or config.GUMROAD_PRODUCT_IDS.get("premium_yearly") or config.GUMROAD_PRODUCT_LINKS.get("premium_yearly"):
        return
    try:
        async with session.put(f"{API}/{product_id}", data={
            "access_token": token,
            "name": PRODUCTS["premium_yearly"]["name"],
            "price": _cents("premium_yearly"),
        }) as response:
            data = await response.json(content_type=None)
        if (data or {}).get("success"):
            logger.info("[gumroad-auto] yearly product %s synced to %s ($%g)", product_id, PRODUCTS["premium_yearly"]["name"], PRODUCTS["premium_yearly"]["price"]())
        else:
            logger.warning("[gumroad-auto] yearly product sync failed for %s: %s", product_id, str(data)[:240])
    except Exception:
        logger.exception("[gumroad-auto] yearly product sync request failed for %s", product_id)


async def _push_price(ptype: str, cents: int, label: str) -> bool:
    """Set one existing Gumroad product's price. True once Gumroad accepted it; the owner is told once per price if not."""
    token = config.GUMROAD_ACCESS_TOKEN
    await load_runtime(force=True)
    product_id = id_for(ptype)
    # A hand-set link with no ID may point at a different product than the saved one: never guess.
    manual = config.GUMROAD_PRODUCT_LINKS.get(ptype) and not config.GUMROAD_PRODUCT_IDS.get(ptype)
    if manual:
        reason = "a product link is set by hand without its ID"
    elif not product_id:
        return False                             # not created yet; the next check picks it up
    else:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                async with s.put(f"{API}/{product_id}", data={"access_token": token, "price": cents}) as r:
                    data = await r.json(content_type=None)
            if (data or {}).get("success"):
                logger.info("[gumroad-auto] %s price set to %s cents", label, cents)
                return True
            reason = f"Gumroad said: {str(data)[:120]}"
        except Exception as exc:
            logger.exception("[gumroad-auto] %s price update failed", label)
            reason = type(exc).__name__
    # the lifetime key keeps its old name so an alert already sent isn't repeated
    suffix = "" if ptype == "premium_lifetime" else f":{ptype}"
    key = f"gumroad_auto_price_notified{suffix}:{cents}"
    if not await db.get_global_setting(key):
        from gumroad_payments import _alert_owner
        await _alert_owner(f"\u26a0\ufe0f Couldn't set the {label} price on Gumroad to **${cents / 100:g}** ({reason}). "
                           "Please change it by hand.")
        await db.set_global_setting(key, "1")
    return False


async def sync_lifetime_price() -> None:
    """Keep Gumroad's lifetime price equal to ours (the Christmas offer starting and ending)."""
    global _lifetime_synced
    cents = _cents("premium_lifetime")
    if config.GUMROAD_ACCESS_TOKEN and cents != _lifetime_synced and await _push_price("premium_lifetime", cents, "Lifetime"):
        _lifetime_synced = cents


async def sync_ultra_price() -> None:
    """Keep Gumroad's Customize Card price equal to config.ULTRA_PACK_FEE_USD."""
    global _ultra_synced
    cents = int(round(float(config.ULTRA_PACK_FEE_USD) * 100))
    if config.GUMROAD_ACCESS_TOKEN and cents != _ultra_synced and await _push_price("ultra_welcome_pack", cents, "Customize Card"):
        _ultra_synced = cents


async def sync_yearly_price() -> None:
    """Keep Gumroad's Premium Yearly price equal to config.PREMIUM_YEARLY_FEE_USD."""
    global _yearly_synced
    cents = _cents("premium_yearly")
    if config.GUMROAD_ACCESS_TOKEN and cents != _yearly_synced and await _push_price("premium_yearly", cents, "Premium Yearly"):
        _yearly_synced = cents


async def sync_plus_yearly_price() -> None:
    global _plus_yearly_synced
    cents = _cents("premium_plus_yearly")
    if config.GUMROAD_ACCESS_TOKEN and cents != _plus_yearly_synced and await _push_price("premium_plus_yearly", cents, "Premium Plus Yearly"):
        _plus_yearly_synced = cents


async def ensure_products() -> bool:
    """One pass. Returns True when every plan has a usable link."""
    await load_runtime(force=True)
    token_for_sync = config.GUMROAD_ACCESS_TOKEN
    if token_for_sync:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sync_session:
            await _sync_saved_yearly_product(sync_session, token_for_sync)
    await _drop_deleted_disguild()
    missing = [p for p in PRODUCTS if not link_for(p)]
    if not missing:
        await _send_disguild_links_once()
        return True
    token = config.GUMROAD_ACCESS_TOKEN
    if not token:
        from modules import owner_env as _oe
        _oe.note_missing("GUMROAD_ACCESS_TOKEN", "Gumroad products")
        logger.warning("[gumroad-auto] GUMROAD_ACCESS_TOKEN not set; can't provision %s", missing)
        return False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            existing = await _list_products(s, token)
            for ptype in missing:
                spec = PRODUCTS[ptype]
                found = None
                names = {spec["name"].lower(), *[n.lower() for n in spec.get("legacy", [])]}
                for p in existing or []:
                    if (p.get("name") or "").strip().lower() in names and not p.get("deleted"):
                        found = p
                        break
                if found:
                    url = found.get("short_url") or ""
                    if url:
                        await _save(ptype, found.get("id", ""), url)
                        logger.info("[gumroad-auto] adopted existing product for %s: %s", ptype, url)
                        continue
                if found is None and existing is not None and spec["kind"] == "membership":
                    await _notify_owner_once(ptype, "Gumroad's API can't create recurring memberships")
                elif found is None and existing is not None:
                    async with s.post(API, data={
                        "access_token": token, "name": spec["name"],
                        "price": _cents(ptype), "description": spec["description"],
                    }) as r:
                        data = await r.json(content_type=None)
                    prod = (data or {}).get("product") if isinstance(data, dict) else None
                    if isinstance(data, dict) and data.get("success") and prod and prod.get("short_url"):
                        if not prod.get("published", True):
                            await _enable(s, token, prod.get("id", ""))
                        await _save(ptype, prod.get("id", ""), prod["short_url"])
                        logger.info("[gumroad-auto] created %s: %s", ptype, prod["short_url"])
                        continue
                    await _notify_owner_once(ptype, f"Gumroad API said: {str(data)[:120]}")
                elif existing is None:
                    await _notify_owner_once(ptype, "couldn't read the Gumroad product list (check GUMROAD_ACCESS_TOKEN)")
    except Exception:
        logger.exception("[gumroad-auto] provisioning pass failed")
    await _send_disguild_links_once()
    return all(link_for(p) for p in PRODUCTS)


async def run_forever() -> None:
    """Background task for the main bot: create missing products, then keep the lifetime price in step."""
    from modules import christmas_offer
    ready = False
    while True:
        try:
            if not ready:
                ready = await ensure_products()
            await sync_lifetime_price()
            await sync_ultra_price()
            await sync_yearly_price()
            await sync_plus_yearly_price()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[gumroad-auto] loop error")
        wait = PRICE_CHECK_SECONDS
        left = christmas_offer.ends_at().timestamp() - time.time()
        if left > 0:
            wait = min(wait, left + 5)           # restore the price right when the offer ends
        await asyncio.sleep(wait)

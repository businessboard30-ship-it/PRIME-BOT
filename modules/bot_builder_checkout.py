# path: modules/bot_builder_checkout.py

"""
Checkout for "Build your own bot" ($20 once), through GUMROAD ONLY. It rides the bot's existing Gumroad flow:

  * gumroad_autocreate.py creates (or adopts by name) the "Build Your Own Bot" product by itself.
  * start_checkout() gives the buyer that product's link with an order reference, and logs a pending payment_logs row.
  * api/gumroad_webhook.py -> gumroad_payments.process_gumroad_ping already checks the secret, the product, the price (>= $20),
    verifies the sale with Gumroad's API and claims the payment_logs row ONCE, then calls the "bot_builder" unlock handler
    (payments_manual._unlock_bot_builder) which calls mark_paid() below.

Rules kept here
  * The price comes only from modules/bot_builder.py, never from the buyer.
  * mark_paid is ONE locked, conditional update, so a repeated or concurrent ping pays an order at most once and never moves its dates.
  * A payment that cannot be matched, or arrives after the order was cancelled, is not applied (the caller alerts the owner).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Optional

from database import get_pool
from modules import bot_builder as bb
from modules import bot_builder_store as store

logger = logging.getLogger(__name__)

PAYMENT_TYPE = "bot_builder"          # the Gumroad payment type (gumroad_autocreate.PRODUCTS key)
PROVIDER = "gumroad"
TEST_PROVIDER = "test"                # owner-only test payment (BOT_BUILDER_TEST_PAYMENTS): no money, no Gumroad
APPLIED, DUPLICATE, IGNORED = "applied", "duplicate", "ignored"


def test_payment_allowed(owner_user_id: int) -> bool:
    """True only when the flag is on AND the account is a PRIME BOT owner. Nobody else can ever skip payment."""
    import config
    return bool(getattr(config, "BOT_BUILDER_TEST_PAYMENTS", False)) and int(owner_user_id) in set(getattr(config, "DASH_OWNER_IDS", set()))


async def _start_test_checkout(order: Dict, owner_user_id: int) -> Dict:
    """Marks the owner's open order paid at $0 through the SAME mark_paid path, so activation, the repo and the DMs behave as for a real sale."""
    import secrets
    import config
    reference = order["provider_ref"] if order.get("provider") == TEST_PROVIDER and order.get("provider_ref") else f"test_bot_builder_{owner_user_id}_{secrets.token_hex(6)}"
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE bot_builds SET status = $2, provider = $3, provider_ref = $4, charge_amount_minor = 0, charge_currency = 'USD', "
            "updated_at = NOW() WHERE id = $1 AND status = ANY($5::text[]) RETURNING id",
            order["id"], bb.AWAITING_PAYMENT, TEST_PROVIDER, reference, list(bb.OPEN_STATUSES))
    if not row:
        return {"ok": False, "error": "That order can't be paid any more."}
    result = await mark_paid(TEST_PROVIDER, reference, owner_user_id)
    if result not in (APPLIED, DUPLICATE):
        return {"ok": False, "error": "The test payment could not be applied."}
    logger.warning("[bot-builder] TEST payment applied to order %s (owner %s): no money was taken", order["id"], owner_user_id)
    return {"ok": True, "url": f"{(config.DASH_PAGES_URL or '').rstrip('/')}/#/bots", "reference": reference, "build_id": order["id"], "test": True}


async def start_checkout(owner_user_id: int) -> Dict:
    """Moves the owner's open order to awaiting_payment and returns {'ok': True, 'url', 'reference', 'build_id'} or {'ok': False, 'error'}.
    Asking again returns the SAME link and reference, so a payment made on an older tab still matches the order."""
    import gumroad_autocreate as auto
    import gumroad_payments as gp
    from database import db

    order = await store.get_open_order(owner_user_id)
    if not order or not order.get("functions"):
        return {"ok": False, "error": "Pick at least one function first."}
    _, error = bb.validate_functions(order["functions"])
    if error:
        return {"ok": False, "error": error}
    if test_payment_allowed(owner_user_id):
        return await _start_test_checkout(order, owner_user_id)
    await auto.load_runtime()
    if not auto.link_for(PAYMENT_TYPE):
        return {"ok": False, "error": "Checkout isn't ready yet, please try again in a few minutes."}

    reference = order["provider_ref"] if order.get("provider") == PROVIDER and order.get("provider_ref") else None
    fresh = reference is None
    reference = reference or gp.new_reference(PAYMENT_TYPE, owner_user_id)
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE bot_builds SET status = $2, provider = $3, provider_ref = $4, charge_amount_minor = $5, charge_currency = 'USD', "
            "updated_at = NOW() WHERE id = $1 AND status = ANY($6::text[]) RETURNING id",
            order["id"], bb.AWAITING_PAYMENT, PROVIDER, reference, bb.PRICE_USD * 100, list(bb.OPEN_STATUSES))
    if not row:
        return {"ok": False, "error": "That order can't be paid any more."}
    if fresh:
        await db.log_payment(owner_user_id, float(bb.PRICE_USD), reference, status="pending", payment_type=PAYMENT_TYPE,
                             chat_id=None, provider=PROVIDER, clone_id=None)
    link = gp.build_link(PAYMENT_TYPE, owner_user_id, reference)
    return {"ok": True, "url": link, "reference": reference, "build_id": order["id"]}


async def mark_paid(provider: str, reference: str, owner_user_id: int, now: Optional[datetime] = None) -> str:
    """Pays the buyer's matching open order exactly once. Returns APPLIED, DUPLICATE or IGNORED."""
    now = now or datetime.now(timezone.utc)
    ready_by, expires = bb.license_window(now)
    await store.ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM bot_builds WHERE provider = $1 AND provider_ref = $2 FOR UPDATE", provider, reference)
            if not row:
                logger.warning("[bot-builder] payment %s %s matches no order", provider, reference)
                return IGNORED
            order = dict(row)
            if order["owner_user_id"] != owner_user_id:
                logger.warning("[bot-builder] payment %s is for another buyer than order %s", reference, order["id"])
                return IGNORED
            if order["status"] not in bb.OPEN_STATUSES:
                # Already paid (repeated ping) is fine; paid after cancel/expiry is not applied and needs a human (refund).
                return DUPLICATE if order["status"] in (bb.PAID, bb.PROVISIONING, bb.ACTIVE) else IGNORED
            await conn.execute(
                "UPDATE bot_builds SET status = $2, paid_at = $3, activate_by = $4, expires_at = $5, updated_at = NOW() WHERE id = $1",
                order["id"], bb.PAID, now, ready_by, expires)
    return APPLIED

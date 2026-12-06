# path: modules/bot_builder_checkout.py

"""
Checkout for "Build your own bot" ($20 once). Paystack first; the paid-marking core is provider-agnostic so PayPal/Stripe reuse it.

Trust model
  * WE choose the amount and currency when the checkout starts and store them on the order (charge_amount_minor / charge_currency).
    Nothing the buyer sends can change them.
  * The caller (api/paystack_webhook.py) has already verified Paystack's HMAC signature. On top of that a payment only pays an order
    when reference, order id, buyer id, amount and currency ALL match what we stored, and the order is still open.
  * Paying is ONE conditional UPDATE (status must still be draft/awaiting_payment), so a repeated webhook, or two at once, can pay an
    order at most once. A repeat answers "duplicate". A payment that cannot be matched is never applied; it is reported for the owner.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
from datetime import datetime, timezone
from typing import Dict, Optional

from database import get_pool
from modules import bot_builder as bb
from modules import bot_builder_store as store

logger = logging.getLogger(__name__)

PAYMENT_TYPE = "bot_builder"          # metadata.type on the gateway transaction
APPLIED, DUPLICATE, IGNORED = "applied", "duplicate", "ignored"


def charge_currency() -> str:
    """Currency the Paystack account charges in (the $20 is converted to it). Set BOT_BUILDER_CHARGE_CURRENCY=USD if Paystack USD is enabled."""
    return (os.getenv("BOT_BUILDER_CHARGE_CURRENCY") or "GHS").strip().upper()


def compute_charge(currency: Optional[str] = None) -> Dict:
    """{'amount_minor': int, 'currency': str} for the $20 price. The currency actually used is returned (FX failure falls back to USD)."""
    from utils.currency import usd_to_minor_units
    minor, used = usd_to_minor_units(bb.PRICE_USD, currency or charge_currency())
    return {"amount_minor": int(minor), "currency": used.upper()}


def new_reference(build_id: int) -> str:
    return f"bb{int(build_id)}-{secrets.token_hex(8)}"


def default_email(owner_user_id: int) -> str:
    return f"user_{int(owner_user_id)}@animebot.com"      # same checkout-email convention as the per-user plans


def amount_matches(order: Dict, amount_minor, currency) -> bool:
    try:
        return (order.get("charge_amount_minor") is not None and int(amount_minor) == int(order["charge_amount_minor"])
                and str(currency or "").upper() == str(order.get("charge_currency") or "").upper())
    except (TypeError, ValueError):
        return False


async def start_checkout(owner_user_id: int, email: Optional[str] = None, now: Optional[datetime] = None) -> Dict:
    """Moves the owner's open order to awaiting_payment and returns {'ok': True, 'url', 'reference', ...} or {'ok': False, 'error'}."""
    order = await store.get_open_order(owner_user_id)
    if not order or not order.get("functions"):
        return {"ok": False, "error": "Pick at least one function first."}
    _, error = bb.validate_functions(order["functions"])
    if error:
        return {"ok": False, "error": error}
    charge = await asyncio.to_thread(compute_charge)
    reference = new_reference(order["id"])
    pool = await get_pool()
    # Save the reference and the amount we expect BEFORE asking Paystack, so a payment can never arrive for something we did not record.
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE bot_builds SET status = $2, provider = 'paystack', provider_ref = $3, charge_amount_minor = $4, charge_currency = $5, "
            "updated_at = NOW() WHERE id = $1 AND status = ANY($6::text[]) RETURNING id",
            order["id"], bb.AWAITING_PAYMENT, reference, charge["amount_minor"], charge["currency"], list(bb.OPEN_STATUSES))
    if not row:
        return {"ok": False, "error": "That order can't be paid any more."}
    from payments import paystack
    result = await asyncio.to_thread(
        paystack.initialize_payment, email or default_email(owner_user_id), charge["amount_minor"], owner_user_id,
        "Build your own bot", PAYMENT_TYPE, {"build_id": order["id"], "reference": reference}, None, charge["currency"])
    if not result or result.get("status") != "success" or not result.get("authorization_url"):
        return {"ok": False, "error": "Couldn't open the payment page. Try again in a minute."}
    return {"ok": True, "url": result["authorization_url"], "reference": reference, "build_id": order["id"],
            "amount_minor": charge["amount_minor"], "currency": charge["currency"]}


async def mark_paid(provider: str, reference: str, build_id: int, owner_user_id: int, amount_minor, currency,
                    now: Optional[datetime] = None) -> str:
    """Provider-agnostic core: pays the matching open order exactly once. Returns APPLIED, DUPLICATE or IGNORED."""
    now = now or datetime.now(timezone.utc)
    ready_by, expires = bb.license_window(now)
    await store.ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM bot_builds WHERE id = $1 AND provider = $2 AND provider_ref = $3 FOR UPDATE", build_id, provider, reference)
            if not row:
                logger.warning("[bot-builder] payment %s %s matches no order", provider, reference)
                return IGNORED
            order = dict(row)
            if order["owner_user_id"] != owner_user_id or not amount_matches(order, amount_minor, currency):
                logger.warning("[bot-builder] payment %s does not match order %s (buyer/amount/currency)", reference, build_id)
                return IGNORED
            if order["status"] not in bb.OPEN_STATUSES:
                # Already paid (repeated webhook) is fine; paid after cancel/expiry is not applied and needs a human (refund).
                return DUPLICATE if order["status"] in (bb.PAID, bb.PROVISIONING, bb.ACTIVE) else IGNORED
            await conn.execute(
                "UPDATE bot_builds SET status = $2, paid_at = $3, activate_by = $4, expires_at = $5, updated_at = NOW() WHERE id = $1",
                build_id, bb.PAID, now, ready_by, expires)
    return APPLIED


async def handle_paystack_charge(data: dict, now: Optional[datetime] = None) -> Optional[str]:
    """For a verified Paystack charge.success. None = not a bot-builder payment (webhook carries on as before)."""
    meta = (data or {}).get("metadata") or {}
    if not isinstance(meta, dict) or meta.get("type") != PAYMENT_TYPE:
        return None
    reference = data.get("reference")
    try:
        build_id, owner = int(meta.get("build_id")), int(meta.get("user_id"))
    except (TypeError, ValueError):
        return IGNORED
    if data.get("status") != "success" or not reference:
        return IGNORED
    result = await mark_paid("paystack", reference, build_id, owner, data.get("amount"), data.get("currency"), now)
    if result == IGNORED:
        try:
            from modules.admin_money import record_failure
            await record_failure("paystack", "bot_builder_unmatched", reference,
                                 f"Bot-builder payment for order {build_id} was not applied (no match, wrong amount, or order closed). Check and refund if needed.")
        except Exception:
            logger.debug("couldn't record bot-builder failure", exc_info=True)
    return result

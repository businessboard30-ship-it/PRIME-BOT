# path: modules/owner_checkout.py

"""
Checkout for built-bot owners' own payment accounts (Stripe, PayPal, Paystack). The money goes straight from the buyer to the owner's account;
we only create the checkout with the owner's (encrypted) key and, after the buyer returns, ASK THE PROVIDER whether it was paid. A return
link or a message from the bot is never trusted on its own. A sale row is marked paid at most once ((provider, provider_ref) is unique and the
update only moves pending -> paid), so a repeated return, a double click or a retry can never count a sale twice.
"""

from __future__ import annotations

import logging
import secrets
from typing import Dict, Optional, Tuple

from modules import owner_payments as op

logger = logging.getLogger(__name__)

TIMEOUT = 15
PENDING, PAID = "pending", "paid"


def _zero_decimal(cur: str) -> bool:
    return cur in ("UGX", "XOF", "IDR")       # providers count these without cents; price_minor is always hundredths


def provider_amount(minor: int, cur: str) -> int:
    """Amount in the provider's smallest unit (Stripe, Paystack). Zero-decimal currencies are whole units."""
    return minor // 100 if _zero_decimal(cur) else minor


def paypal_value(minor: int, cur: str) -> str:
    return str(minor // 100) if _zero_decimal(cur) else f"{minor / 100:.2f}"


async def _json(resp):
    try:
        return await resp.json(content_type=None)
    except Exception:
        return {}


async def create(provider_key: str, creds: Dict[str, str], mode: str, *, sale_id: int, title: str, minor: int, currency: str,
                 return_url: str, cancel_url: str, email: Optional[str] = None) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(provider_ref, pay_url, error). One real call to the provider."""
    import aiohttp
    timeout = aiohttp.ClientTimeout(total=TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as s:
            if provider_key == "stripe":
                data = {"mode": "payment", "success_url": return_url, "cancel_url": cancel_url, "client_reference_id": str(sale_id),
                        "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": currency.lower(),
                        "line_items[0][price_data][unit_amount]": str(provider_amount(minor, currency)),
                        "line_items[0][price_data][product_data][name]": title[:100], "metadata[sale]": str(sale_id)}
                async with s.post("https://api.stripe.com/v1/checkout/sessions", data=data, headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    j = await _json(r)
                    if r.status == 200 and j.get("id") and j.get("url"):
                        return j["id"], j["url"], None
                    return None, None, "Stripe couldn't start the checkout."
            if provider_key == "paystack":
                if not email:
                    return None, None, "An email address is needed for this payment method."
                ref = f"pb{sale_id}x{secrets.token_hex(6)}"
                body = {"email": email, "amount": provider_amount(minor, currency), "currency": currency, "reference": ref,
                        "callback_url": return_url, "metadata": {"sale": sale_id}}
                async with s.post("https://api.paystack.co/transaction/initialize", json=body, headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    j = await _json(r)
                    url = (j.get("data") or {}).get("authorization_url")
                    return (ref, url, None) if r.status == 200 and url else (None, None, "Paystack couldn't start the checkout.")
            if provider_key == "paypal":
                host = "api-m.sandbox.paypal.com" if mode == "sandbox" else "api-m.paypal.com"
                auth = aiohttp.BasicAuth(creds["client_id"], creds["client_secret"])
                async with s.post(f"https://{host}/v1/oauth2/token", auth=auth, data={"grant_type": "client_credentials"}) as r:
                    tok = (await _json(r)).get("access_token")
                if not tok:
                    return None, None, "PayPal didn't accept the saved details."
                body = {"intent": "CAPTURE", "purchase_units": [{"custom_id": str(sale_id), "description": title[:120],
                        "amount": {"currency_code": currency, "value": paypal_value(minor, currency)}}],
                        "payment_source": {"paypal": {"experience_context": {"return_url": return_url, "cancel_url": cancel_url, "user_action": "PAY_NOW"}}}}
                async with s.post(f"https://{host}/v2/checkout/orders", json=body, headers={"Authorization": f"Bearer {tok}", "PayPal-Request-Id": f"pb-{sale_id}"}) as r:
                    j = await _json(r)
                    link = next((l.get("href") for l in j.get("links", []) if l.get("rel") in ("payer-action", "approve")), None)
                    return (j["id"], link, None) if r.status in (200, 201) and j.get("id") and link else (None, None, "PayPal couldn't start the checkout.")
    except Exception:
        logger.warning("owner checkout create failed for %s", provider_key)
        return None, None, "Couldn't reach the payment provider. Try again in a minute."
    return None, None, "That payment method isn't available yet."


async def confirm(provider_key: str, creds: Dict[str, str], mode: str, ref: str) -> Tuple[bool, int, str, Optional[str]]:
    """(paid, amount in hundredths, currency, sale id the provider has on record). Asks the provider; paid is True only if it says so."""
    import aiohttp
    timeout = aiohttp.ClientTimeout(total=TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as s:
            if provider_key == "stripe":
                async with s.get(f"https://api.stripe.com/v1/checkout/sessions/{ref}", headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    j = await _json(r)
                    cur = str(j.get("currency") or "").upper()
                    amt = int(j.get("amount_total") or 0)
                    return (r.status == 200 and j.get("payment_status") == "paid"), (amt * 100 if _zero_decimal(cur) else amt), cur, j.get("client_reference_id")
            if provider_key == "paystack":
                async with s.get(f"https://api.paystack.co/transaction/verify/{ref}", headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    d = (await _json(r)).get("data") or {}
                    cur = str(d.get("currency") or "").upper()
                    amt = int(d.get("amount") or 0)
                    return (r.status == 200 and d.get("status") == "success"), (amt * 100 if _zero_decimal(cur) else amt), cur, str((d.get("metadata") or {}).get("sale") or "") or None
            if provider_key == "paypal":
                host = "api-m.sandbox.paypal.com" if mode == "sandbox" else "api-m.paypal.com"
                auth = aiohttp.BasicAuth(creds["client_id"], creds["client_secret"])
                async with s.post(f"https://{host}/v1/oauth2/token", auth=auth, data={"grant_type": "client_credentials"}) as r:
                    tok = (await _json(r)).get("access_token")
                if not tok:
                    return False, 0, "", None
                h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
                async with s.get(f"https://{host}/v2/checkout/orders/{ref}", headers=h) as r:
                    j = await _json(r)
                if j.get("status") == "APPROVED":                      # the buyer approved it: capture the money now
                    async with s.post(f"https://{host}/v2/checkout/orders/{ref}/capture", headers={**h, "PayPal-Request-Id": f"pb-cap-{ref}"}, data="{}") as r:
                        j = await _json(r)
                unit = (j.get("purchase_units") or [{}])[0]
                cap = ((unit.get("payments") or {}).get("captures") or [{}])[0]
                amount = cap.get("amount") or unit.get("amount") or {}
                cur = str(amount.get("currency_code") or "").upper()
                try:
                    hundredths = int(round(float(amount.get("value") or 0) * (1 if _zero_decimal(cur) else 100))) * (100 if _zero_decimal(cur) else 1)
                except ValueError:
                    hundredths = 0
                return (j.get("status") == "COMPLETED" and cap.get("status") == "COMPLETED"), hundredths, cur, unit.get("custom_id")
    except Exception:
        logger.warning("owner checkout confirm failed for %s", provider_key)
    return False, 0, "", None


# ---- storage -------------------------------------------------------------------------------------------------------------------

async def _pool():
    from database import get_pool
    return await get_pool()


async def account_creds(build_id: int, key: str) -> Optional[Tuple[Dict[str, str], str]]:
    """(credentials, mode) for the owner's connected account, decrypted for server-side use only."""
    pool = await _pool()
    async with pool.acquire() as c:
        row = await c.fetchrow("SELECT secret_enc, mode FROM bot_payment_accounts WHERE build_id = $1 AND provider = $2", int(build_id), key)
    if not row:
        return None
    creds = op.unseal(row["secret_enc"])
    return (creds, row["mode"]) if creds else None


async def new_sale(build_id: int, function_key: str, buyer_id: int, guild_id: int, provider_key: str, minor: int, currency: str) -> int:
    """A pending sale (provider_ref is a placeholder until the provider answers)."""
    pool = await _pool()
    async with pool.acquire() as c:
        return int(await c.fetchval(
            "INSERT INTO bot_sales (build_id, function_key, buyer_id, guild_id, provider, provider_ref, amount_minor, currency, status) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'pending') RETURNING id",
            int(build_id), function_key, int(buyer_id), int(guild_id), provider_key, f"new-{secrets.token_hex(8)}", int(minor), currency))


async def set_ref(sale_id: int, ref: str) -> bool:
    pool = await _pool()
    async with pool.acquire() as c:
        try:
            await c.execute("UPDATE bot_sales SET provider_ref = $2 WHERE id = $1 AND status = 'pending'", int(sale_id), ref)
            return True
        except Exception:
            return False


async def drop_sale(sale_id: int) -> None:
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute("DELETE FROM bot_sales WHERE id = $1 AND status = 'pending'", int(sale_id))


async def get_sale(sale_id: int) -> Optional[dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        row = await c.fetchrow("SELECT * FROM bot_sales WHERE id = $1", int(sale_id))
    return dict(row) if row else None


async def mark_paid(sale_id: int) -> bool:
    """True only for the one call that moves pending -> paid."""
    pool = await _pool()
    async with pool.acquire() as c:
        return bool(await c.fetchval("UPDATE bot_sales SET status = 'paid' WHERE id = $1 AND status = 'pending' RETURNING 1", int(sale_id)))


async def entitled_functions(build_id: int, guild_id: int) -> list:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT DISTINCT function_key FROM bot_sales WHERE build_id = $1 AND guild_id = $2 AND status = 'paid'", int(build_id), int(guild_id))
    return [r["function_key"] for r in rows]


def decide(sale: dict, ref: str, paid: bool, amount: int, currency: str, provider_sale: Optional[str]) -> Tuple[bool, str]:
    """(ok to mark paid, plain reason). The provider must say paid, for exactly this sale, amount and currency, under this reference."""
    if sale["status"] == PAID:
        return False, "already counted"
    if sale["provider_ref"] != ref:
        return False, "reference mismatch"
    if not paid:
        return False, "not paid yet"
    if provider_sale is not None and str(provider_sale) != str(sale["id"]):
        return False, "different sale"
    if int(amount) != int(sale["amount_minor"]) or str(currency).upper() != str(sale["currency"]).upper():
        return False, "amount mismatch"
    return True, "ok"

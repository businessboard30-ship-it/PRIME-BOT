# path: modules/owner_payments.py

"""
Owner payments for built bots. The owner of a Build-your-own-bot order connects THEIR OWN payment account and prices their functions;
buyers pay the owner directly, so we never hold or move the money. Credentials are encrypted at rest (utils.crypto.SecretManager,
ENCRYPTION_KEY), checked once against the provider, and never sent back to the browser (only a short hint such as the last 4 characters).

The PROVIDERS registry is data: one row per provider with the fields it needs. "ready" providers can be connected today (their
credentials are verified with a real call); "soon" providers are listed so owners can see what is coming and are not connectable yet.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Dict, List, Optional, Tuple

from modules import bot_builder as bb

logger = logging.getLogger(__name__)

MIN_PRICE_MINOR = 100            # 1.00 in the currency's main unit
MAX_PRICE_MINOR = 1_000_000      # 10,000.00
CURRENCIES = ("USD", "EUR", "GBP", "GHS", "NGN", "KES", "ZAR", "UGX", "TZS", "XOF", "INR", "BRL", "MXN", "CAD", "AUD", "PHP", "IDR", "TRY", "AED", "EGP")
VERIFY_TIMEOUT = 12


def _f(name, label, secret=True, **kw):
    return {"name": name, "label": label, "secret": secret, **kw}


def _p(key, label, fields, region="Global", status="soon", modes=False, note=""):
    return {"key": key, "label": label, "fields": fields, "region": region, "status": status, "modes": modes, "note": note}


PROVIDERS: List[dict] = [
    _p("stripe", "Stripe", [_f("secret_key", "Secret or restricted key (sk_ / rk_)")], "Global", "ready", note="Needs a Stripe account in a supported country."),
    _p("paypal", "PayPal", [_f("client_id", "Client ID", secret=False), _f("client_secret", "Client secret")], "Global", "ready", modes=True,
       note="Create a REST app at developer.paypal.com. Use Sandbox to test."),
    _p("paystack", "Paystack", [_f("secret_key", "Secret key (sk_live_ / sk_test_)")], "Africa", "ready"),
    _p("flutterwave", "Flutterwave", [_f("secret_key", "Secret key")], "Africa"),
    _p("razorpay", "Razorpay", [_f("key_id", "Key ID", secret=False), _f("key_secret", "Key secret")], "India"),
    _p("mollie", "Mollie", [_f("api_key", "API key")], "Europe"),
    _p("square", "Square", [_f("access_token", "Access token")], "Global"),
    _p("adyen", "Adyen", [_f("api_key", "API key"), _f("merchant_account", "Merchant account", secret=False)], "Global"),
    _p("checkout_com", "Checkout.com", [_f("secret_key", "Secret key")], "Global"),
    _p("mercadopago", "Mercado Pago", [_f("access_token", "Access token")], "Latin America"),
    _p("paddle", "Paddle", [_f("api_key", "API key")], "Global"),
    _p("lemonsqueezy", "Lemon Squeezy", [_f("api_key", "API key")], "Global"),
    _p("gumroad", "Gumroad", [_f("access_token", "Access token")], "Global"),
    _p("coinbase_commerce", "Coinbase Commerce", [_f("api_key", "API key")], "Crypto"),
    _p("payfast", "PayFast", [_f("merchant_id", "Merchant ID", secret=False), _f("merchant_key", "Merchant key")], "South Africa"),
    _p("authorize_net", "Authorize.net", [_f("api_login_id", "API login ID", secret=False), _f("transaction_key", "Transaction key")], "US / Canada"),
    _p("braintree", "Braintree", [_f("merchant_id", "Merchant ID", secret=False), _f("private_key", "Private key")], "Global"),
    _p("twocheckout", "2Checkout (Verifone)", [_f("merchant_code", "Merchant code", secret=False), _f("secret_key", "Secret key")], "Global"),
    _p("xendit", "Xendit", [_f("secret_key", "Secret API key")], "Southeast Asia"),
    _p("midtrans", "Midtrans", [_f("server_key", "Server key")], "Indonesia"),
    _p("dlocal", "dLocal", [_f("api_key", "API key"), _f("secret_key", "Secret key")], "Emerging markets"),
    _p("pesapal", "Pesapal", [_f("consumer_key", "Consumer key", secret=False), _f("consumer_secret", "Consumer secret")], "East Africa"),
    _p("selar", "Selar", [_f("api_key", "API key")], "Africa"),
]
_BY_KEY: Dict[str, dict] = {p["key"]: p for p in PROVIDERS}


def provider(key: str) -> Optional[dict]:
    return _BY_KEY.get(str(key or "").strip().lower())


def public_registry() -> List[dict]:
    """What the browser may see: no secrets exist here, only what each provider asks for."""
    return [{k: p[k] for k in ("key", "label", "fields", "region", "status", "modes", "note")} for p in PROVIDERS]


# ---- pure validation -------------------------------------------------------------------------------------------------------------

_MAX_FIELD = 400


def clean_credentials(prov: dict, raw) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """(clean {field: value}, error). Every field the provider asks for is required; no extras are kept."""
    if not isinstance(raw, dict):
        return None, "Fill in the connection details."
    out: Dict[str, str] = {}
    for f in prov["fields"]:
        v = str(raw.get(f["name"]) or "").strip()
        if not v:
            return None, f"{f['label']} is required."
        if len(v) > _MAX_FIELD or re.search(r"\s", v):
            return None, f"{f['label']} doesn't look right."
        out[f["name"]] = v
    if prov["key"] == "stripe" and not re.match(r"^(sk|rk)_(live|test)_", out["secret_key"]):
        return None, "That doesn't look like a Stripe secret or restricted key (it starts with sk_ or rk_)."
    if prov["key"] == "paystack" and not re.match(r"^sk_(live|test)_", out["secret_key"]):
        return None, "That doesn't look like a Paystack secret key (it starts with sk_live_ or sk_test_)."
    return out, None


def clean_mode(prov: dict, raw) -> str:
    return "sandbox" if prov.get("modes") and str(raw or "").lower() == "sandbox" else "live"


def hint_for(prov: dict, creds: Dict[str, str]) -> str:
    """A short, safe label: the last 4 characters of the main secret."""
    for f in prov["fields"]:
        if f["secret"]:
            return "\u2026" + creds[f["name"]][-4:]
    return ""


def clean_price(price, currency) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """(minor units, currency, error). price is in the main unit (e.g. 4.99); stored in minor units."""
    cur = str(currency or "USD").strip().upper()
    if cur not in CURRENCIES:
        return None, None, "That currency isn't supported."
    try:
        minor = int(round(float(str(price).strip()) * 100))
    except (TypeError, ValueError):
        return None, None, "Enter a price like 4.99."
    if minor < MIN_PRICE_MINOR or minor > MAX_PRICE_MINOR:
        return None, None, f"The price must be between {MIN_PRICE_MINOR / 100:g} and {MAX_PRICE_MINOR / 100:g}."
    return minor, cur, None


def valid_function(order: dict, key: str) -> bool:
    return str(key) in (order.get("functions") or []) and str(key) in bb.FUNCTIONS


# ---- provider checks (one real call each) ---------------------------------------------------------------------------------------

async def verify(prov: dict, creds: Dict[str, str], mode: str) -> Optional[str]:
    """None when the provider accepted the credentials, otherwise a plain-words error. Only providers marked ready can be checked."""
    import aiohttp
    if prov.get("status") != "ready":
        return "That provider isn't available yet."
    timeout = aiohttp.ClientTimeout(total=VERIFY_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as s:
            if prov["key"] == "stripe":
                async with s.get("https://api.stripe.com/v1/balance", headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    if r.status == 200:
                        return None
                    return "Stripe says that key is missing permissions. Give it read access to balance." if r.status == 403 else "Stripe didn't accept that key."
            if prov["key"] == "paystack":
                async with s.get("https://api.paystack.co/bank?perPage=1", headers={"Authorization": f"Bearer {creds['secret_key']}"}) as r:
                    return None if r.status == 200 else "Paystack didn't accept that key."
            if prov["key"] == "paypal":
                host = "api-m.sandbox.paypal.com" if mode == "sandbox" else "api-m.paypal.com"
                auth = aiohttp.BasicAuth(creds["client_id"], creds["client_secret"])
                async with s.post(f"https://{host}/v1/oauth2/token", auth=auth, data={"grant_type": "client_credentials"}) as r:
                    return None if r.status == 200 else f"PayPal didn't accept those details for {mode}."
    except Exception:
        logger.warning("owner payment check failed for %s", prov["key"])
        return "Couldn't reach the provider just now. Try again in a minute."
    return "That provider isn't available yet."


# ---- storage -------------------------------------------------------------------------------------------------------------------

def _cipher():
    from utils.crypto import SecretManager
    return SecretManager()


def seal(creds: Dict[str, str]) -> str:
    return _cipher().encrypt(json.dumps(creds, separators=(",", ":")))


def unseal(blob: str) -> Optional[Dict[str, str]]:
    """Used only by the server-side checkout (phase 2). Never returned by an API route."""
    raw = _cipher().decrypt(blob)
    return json.loads(raw) if raw else None


async def _pool():
    from database import get_pool
    return await get_pool()


async def list_accounts(build_id: int) -> List[dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT provider, hint, mode, verified_at FROM bot_payment_accounts WHERE build_id = $1 ORDER BY created_at", int(build_id))
    return [{"provider": r["provider"], "hint": r["hint"], "mode": r["mode"], "verified_at": r["verified_at"].isoformat()} for r in rows]


async def save_account(build_id: int, owner_id: int, prov: dict, creds: Dict[str, str], mode: str) -> None:
    blob = seal(creds)
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute(
            "INSERT INTO bot_payment_accounts (build_id, owner_id, provider, secret_enc, hint, mode) VALUES ($1,$2,$3,$4,$5,$6) "
            "ON CONFLICT (build_id, provider) DO UPDATE SET secret_enc = EXCLUDED.secret_enc, hint = EXCLUDED.hint, mode = EXCLUDED.mode, verified_at = NOW()",
            int(build_id), int(owner_id), prov["key"], blob, hint_for(prov, creds), mode)


async def remove_account(build_id: int, owner_id: int, key: str) -> bool:
    pool = await _pool()
    async with pool.acquire() as c:
        got = await c.fetchval("DELETE FROM bot_payment_accounts WHERE build_id = $1 AND owner_id = $2 AND provider = $3 RETURNING 1", int(build_id), int(owner_id), key)
    return bool(got)


async def list_prices(build_id: int) -> Dict[str, dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT function_key, price_minor, currency, active FROM bot_function_prices WHERE build_id = $1", int(build_id))
    return {r["function_key"]: {"price_minor": int(r["price_minor"]), "currency": r["currency"], "active": bool(r["active"])} for r in rows}


async def save_price(build_id: int, key: str, minor: int, currency: str, active: bool) -> None:
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute(
            "INSERT INTO bot_function_prices (build_id, function_key, price_minor, currency, active) VALUES ($1,$2,$3,$4,$5) "
            "ON CONFLICT (build_id, function_key) DO UPDATE SET price_minor = EXCLUDED.price_minor, currency = EXCLUDED.currency, active = EXCLUDED.active, updated_at = NOW()",
            int(build_id), key, int(minor), currency, bool(active))


async def sales_summary(build_id: int) -> dict:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch(
            "SELECT currency, COUNT(*) AS n, COALESCE(SUM(amount_minor),0) AS total FROM bot_sales WHERE build_id = $1 AND status = 'paid' GROUP BY currency", int(build_id))
        recent = await c.fetch(
            "SELECT function_key, provider, amount_minor, currency, created_at FROM bot_sales WHERE build_id = $1 ORDER BY created_at DESC LIMIT 20", int(build_id))
    return {"totals": [{"currency": r["currency"], "count": int(r["n"]), "total_minor": int(r["total"])} for r in rows],
            "recent": [{"function": r["function_key"], "provider": r["provider"], "amount_minor": int(r["amount_minor"]), "currency": r["currency"],
                        "at": r["created_at"].isoformat()} for r in recent]}

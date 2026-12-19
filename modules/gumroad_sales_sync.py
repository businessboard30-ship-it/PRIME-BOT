"""Gumroad sales ledger: every sale since the beginning, kept in sync by webhook + periodic API reconciliation.

Table gumroad_sales (one row per Gumroad sale id, created here on first use, no SCHEMA_VERSION bump). The existing
payment_logs rows are never rewritten by the import: it only READS them to match a sale to a Discord user.

Safety rules:
* The ledger is filled from Gumroad's authenticated API (or a webhook that is re-checked against the API before it can
  change anything). A ping alone is stored as verified=false and never grants or revokes anything.
* Importing history never grants premium. Activation stays with gumroad_payments.process_gumroad_ping (product, price and
  API sale checks, atomic claim); the reconcile only replays pending checkouts whose reference appears in a real, paid,
  non-refunded API sale, which is what payment_recover already does.
* A refund/chargeback seen in the API revokes the premium that exact sale paid for, once, and only when no other completed
  premium payment still covers that server. User-scoped plans are flagged for manual review, not revoked blindly.
* Rows are keyed by sale id: re-running never duplicates; a refund only ever moves a row forward (refunded stays refunded).
* The access token is read from config and is never logged, returned or stored.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

import config

logger = logging.getLogger(__name__)

GUMROAD_API = "https://api.gumroad.com/v2"
PREMIUM_TYPES = ("premium", "premium_plus", "premium_yearly")
MAX_PAGES = 2000            # hard stop (about 200k sales at 100 per page)
MAX_RETRIES = 5
BACKFILL_FLAG = "gumroad_sales_backfill_done"

_DDL = """
CREATE TABLE IF NOT EXISTS gumroad_sales (
    sale_id TEXT PRIMARY KEY,
    reference TEXT,
    product_id TEXT, product_name TEXT, subscription_id TEXT,
    email TEXT, amount_cents BIGINT, currency TEXT,
    sold_at TIMESTAMPTZ,
    refunded BOOLEAN NOT NULL DEFAULT FALSE,
    partially_refunded BOOLEAN NOT NULL DEFAULT FALSE,
    chargebacked BOOLEAN NOT NULL DEFAULT FALSE,
    is_test BOOLEAN NOT NULL DEFAULT FALSE,
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    matched_user_id BIGINT, matched_payment_id BIGINT, match_method TEXT,
    action TEXT, revoked_at TIMESTAMPTZ,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_gumroad_sales_reference ON gumroad_sales(reference);
CREATE INDEX IF NOT EXISTS idx_gumroad_sales_email ON gumroad_sales(lower(email));
CREATE INDEX IF NOT EXISTS idx_gumroad_sales_user ON gumroad_sales(matched_user_id);
"""
_ready = False
_runs = 0
FULL_EVERY = 24             # every 24th reconcile re-reads the whole history (a refund can land on an old sale)


# ── pure helpers ──────────────────────────────────────────────────────────

def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes")


def _ts(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _reference(s: dict) -> Optional[str]:
    up = s.get("url_params")
    ref = (up.get("reference") if isinstance(up, dict) else None) or s.get("url_params[reference]") or s.get("reference")
    return str(ref) if ref else None


def normalise_sale(s: dict, *, verified: bool) -> Optional[dict]:
    """Gumroad sale (API object or webhook form fields) -> ledger row. None if it has no sale id."""
    sid = str(s.get("id") or s.get("sale_id") or "").strip()
    if not sid:
        return None
    try:
        cents = int(float(s.get("price"))) if s.get("price") not in (None, "") else None
    except (TypeError, ValueError):
        cents = None
    cur = s.get("currency") or s.get("currency_symbol")
    return {
        "sale_id": sid, "reference": _reference(s), "product_id": str(s.get("product_id") or "") or None,
        "product_name": str(s.get("product_name") or "") or None, "subscription_id": str(s.get("subscription_id") or "") or None,
        "email": (str(s.get("email") or "").strip().lower() or None), "amount_cents": cents,
        "currency": (str(cur).upper()[:8] if cur else None), "sold_at": _ts(s.get("created_at") or s.get("sale_timestamp")),
        "refunded": _truthy(s.get("refunded")), "partially_refunded": _truthy(s.get("partially_refunded")),
        "chargebacked": _truthy(s.get("chargebacked") or s.get("chargedback") or s.get("disputed")),
        "is_test": _truthy(s.get("test")), "verified": verified,
    }


# Checkout references the bot creates: gum_{payment_type}_{discord_user_id}_{8 hex}  (ad placements add an _ad{id} tail).
# payment_type is lowercase letters and underscores only (premium, premium_plus, ...), so the first 17-20 digit segment is
# unambiguous. gum_renew_* references carry a Gumroad sale/subscription id, never a Discord id, so they never parse.
_REF_RE = re.compile(r"^gum_(?P<ptype>[a-z]+(?:_[a-z]+)*)_(?P<uid>[0-9]{17,20})_(?P<code>[0-9a-f]{8})(?P<tail>_ad[0-9]{1,12})?$")
_DISCORD_EPOCH_MS = 1420070400000
_MIN_SNOWFLAKE_MS = 1420070400000          # 2015-01-01: Discord did not exist before this
_NON_USER_TYPES = frozenset({"renew"})


def is_valid_discord_id(value) -> bool:
    """A real-looking Discord snowflake: 17-20 digits, fits a signed 64-bit id, and its embedded timestamp is between 2015 and tomorrow."""
    s = str(value).strip()
    if not s.isascii() or not s.isdigit() or not 17 <= len(s) <= 20:
        return False
    n = int(s)
    if n <= 0 or n >= 2 ** 63:
        return False
    ms = (n >> 22) + _DISCORD_EPOCH_MS
    return _MIN_SNOWFLAKE_MS <= ms <= int(time.time() * 1000) + 86_400_000


def parse_reference(ref) -> Optional[Tuple[str, int]]:
    """(payment_type, discord_user_id) from a well-formed checkout reference, else None. Never raises, never guesses."""
    if not isinstance(ref, str):
        return None
    m = _REF_RE.match(ref.strip())
    if not m:
        return None
    ptype, uid = m.group("ptype"), m.group("uid")
    if ptype in _NON_USER_TYPES or (m.group("tail") and ptype != "ad_placement"):
        return None
    if not is_valid_discord_id(uid):
        return None
    return ptype, int(uid)


def should_revoke(row: dict) -> bool:
    """Only an API-verified full refund or chargeback of a real sale ends access."""
    return bool(row.get("verified") and not row.get("is_test") and (row.get("refunded") or row.get("chargebacked")))


# ── API ───────────────────────────────────────────────────────────────────

async def _get(session: aiohttp.ClientSession, path: str, params: dict, sleep=asyncio.sleep) -> Optional[dict]:
    """GET with retries: 429 honours Retry-After, 5xx and network errors back off. None after the last try or on a hard 4xx."""
    delay = 2.0
    for attempt in range(MAX_RETRIES):
        try:
            async with session.get(f"{GUMROAD_API}{path}", params=params) as r:
                if r.status == 200:
                    return await r.json(content_type=None)
                if r.status == 429 or r.status >= 500:
                    try:
                        wait = float(r.headers.get("Retry-After", delay))
                    except (TypeError, ValueError):
                        wait = delay
                    logger.warning("[gumroad-sales] %s answered HTTP %s, retry %s/%s", path, r.status, attempt + 1, MAX_RETRIES)
                    await sleep(min(wait, 60))
                    delay = min(delay * 2, 60)
                    continue
                logger.warning("[gumroad-sales] %s refused with HTTP %s", path, r.status)   # 401/403: bad token or scope; never retried
                return None
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning("[gumroad-sales] %s network error %s, retry %s/%s", path, type(e).__name__, attempt + 1, MAX_RETRIES)
            await sleep(min(delay, 60))
            delay = min(delay * 2, 60)
    return None


async def fetch_sales(after: Optional[str] = None, *, session: Optional[aiohttp.ClientSession] = None, sleep=asyncio.sleep) -> Tuple[List[dict], bool]:
    """(sales, complete). `after` (YYYY-MM-DD) limits it; None = the whole history. complete=False when a page failed, so
    the caller must not treat the history as fully imported."""
    token = getattr(config, "GUMROAD_ACCESS_TOKEN", "") or ""
    if not token:
        return [], False
    own = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
    sales: List[dict] = []
    page_key = None
    complete = False
    try:
        for _ in range(MAX_PAGES):
            params = {"access_token": token}
            if after:
                params["after"] = after
            if page_key:
                params["page_key"] = page_key
            data = await _get(session, "/sales", params, sleep)
            if not data or not data.get("success", True):
                break
            sales += [x for x in (data.get("sales") or []) if isinstance(x, dict)]
            page_key = data.get("next_page_key")
            if not page_key:
                complete = True
                break
            await sleep(0.3)
    finally:
        if own:
            await session.close()
    return sales, complete


async def verify_sale(sale_id: str, session: Optional[aiohttp.ClientSession] = None, sleep=asyncio.sleep) -> Optional[dict]:
    """The sale as Gumroad's API reports it (the source of truth for webhooks), or None."""
    token = getattr(config, "GUMROAD_ACCESS_TOKEN", "") or ""
    if not token or not sale_id:
        return None
    own = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
    try:
        data = await _get(session, f"/sales/{sale_id}", {"access_token": token}, sleep)
    finally:
        if own:
            await session.close()
    sale = (data or {}).get("sale")
    return sale if (data or {}).get("success") and isinstance(sale, dict) else None


# ── database ──────────────────────────────────────────────────────────────

async def _pool():
    from database import get_pool
    return await get_pool()


async def ensure_table(conn) -> None:
    global _ready
    if not _ready:
        await conn.execute(_DDL)
        _ready = True


_UPSERT = """
INSERT INTO gumroad_sales (sale_id, reference, product_id, product_name, subscription_id, email, amount_cents, currency, sold_at,
                           refunded, partially_refunded, chargebacked, is_test, verified)
VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
ON CONFLICT (sale_id) DO UPDATE SET
    reference = COALESCE(gumroad_sales.reference, EXCLUDED.reference),
    product_id = COALESCE(gumroad_sales.product_id, EXCLUDED.product_id),
    product_name = COALESCE(gumroad_sales.product_name, EXCLUDED.product_name),
    subscription_id = COALESCE(gumroad_sales.subscription_id, EXCLUDED.subscription_id),
    email = COALESCE(gumroad_sales.email, EXCLUDED.email),
    amount_cents = COALESCE(gumroad_sales.amount_cents, EXCLUDED.amount_cents),
    currency = COALESCE(gumroad_sales.currency, EXCLUDED.currency),
    sold_at = COALESCE(gumroad_sales.sold_at, EXCLUDED.sold_at),
    refunded = gumroad_sales.refunded OR EXCLUDED.refunded,
    partially_refunded = gumroad_sales.partially_refunded OR EXCLUDED.partially_refunded,
    chargebacked = gumroad_sales.chargebacked OR EXCLUDED.chargebacked,
    verified = gumroad_sales.verified OR EXCLUDED.verified,
    updated_at = NOW()
RETURNING (xmax = 0) AS inserted, refunded, chargebacked, verified, is_test
"""


async def upsert_sale(conn, row: dict) -> dict:
    """Insert or move forward. Never replaces a stored value with a blank and never un-refunds a sale."""
    r = await conn.fetchrow(_UPSERT, row["sale_id"], row["reference"], row["product_id"], row["product_name"], row["subscription_id"],
                            row["email"], row["amount_cents"], row["currency"], row["sold_at"], row["refunded"],
                            row["partially_refunded"], row["chargebacked"], row["is_test"], row["verified"])
    return dict(r)


async def match_sale(conn, sale: dict) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """(user_id, payment_id, method). Never guesses; a conflict leaves the sale unmatched.
    1) the checkout reference in payment_logs (exact, the bot created it) -> "reference". If the reference also carries a
       Discord id that disagrees with that row, the sale is left unmatched (conflict) rather than trusting either side.
    2) no payment log, but a structurally valid reference with a valid Discord id -> "reference_user_id" (no payment id),
       unless another sale with the same reference already belongs to a different user.
    3) only for sales with NO reference at all: the buyer's email, when every earlier reference-matched sale with that
       email belongs to ONE Discord user. A sale that has a reference never falls back to email."""
    ref = sale.get("reference")
    if ref:
        parsed = parse_reference(ref)
        p = await conn.fetchrow("SELECT payment_id, user_id FROM payment_logs WHERE paystack_reference = $1 AND provider = 'gumroad'", ref)
        if p:
            uid = int(p["user_id"])
            if parsed and parsed[1] != uid:
                logger.warning("[gumroad-sales] sale %s: reference names a different Discord id than its payment log; left unmatched", sale.get("sale_id"))
                return None, None, None
            return uid, int(p["payment_id"]), "reference"
        if parsed:
            uid = parsed[1]
            owners = await conn.fetch("SELECT DISTINCT matched_user_id FROM gumroad_sales WHERE reference = $1 AND matched_user_id IS NOT NULL "
                                      "AND sale_id <> $2", ref, str(sale.get("sale_id") or ""))
            if any(int(o["matched_user_id"]) != uid for o in owners):
                logger.warning("[gumroad-sales] sale %s: same reference already belongs to another user; left unmatched", sale.get("sale_id"))
                return None, None, None
            return uid, None, "reference_user_id"
        return None, None, None
    email = sale.get("email")
    if email:
        users = await conn.fetch("SELECT DISTINCT matched_user_id FROM gumroad_sales WHERE lower(email) = $1 AND matched_user_id IS NOT NULL "
                                 "AND match_method = 'reference'", email)
        if len(users) == 1:
            return int(users[0]["matched_user_id"]), None, "email_history"
    return None, None, None


async def _revoke_for(conn, sale: dict) -> str:
    """End the access this sale paid for. Returns a short action label. Idempotent through gumroad_sales.revoked_at."""
    pid = sale.get("matched_payment_id")
    if not pid:
        return "refund_unmatched"
    pay = await conn.fetchrow("SELECT payment_id, payment_type, chat_id, clone_id, status FROM payment_logs WHERE payment_id = $1", pid)
    if not pay or pay["status"] not in ("completed", "refunded"):
        return "refund_never_unlocked"
    if pay["payment_type"] not in PREMIUM_TYPES or not pay["chat_id"]:
        return "refund_manual_review"            # user plans, packs, etc.: not revoked automatically
    other = await conn.fetchval(
        "SELECT 1 FROM payment_logs WHERE chat_id = $1 AND payment_type = ANY($2::text[]) AND status = 'completed' AND payment_id <> $3 "
        "AND paystack_reference NOT IN (SELECT reference FROM gumroad_sales WHERE (refunded OR chargebacked) AND reference IS NOT NULL) LIMIT 1",
        pay["chat_id"], list(PREMIUM_TYPES), pid)
    if other:
        return "refund_other_payment_still_covers"
    from modules import admin_controls
    await admin_controls.revoke_premium(int(pay["chat_id"]), pay["clone_id"])
    await conn.execute("UPDATE payment_logs SET status = 'refunded' WHERE payment_id = $1 AND status = 'completed'", pid)
    return "premium_revoked"


async def apply_sale(conn, row: dict) -> dict:
    """Store one sale, match it, and (refund + verified) revoke once. Returns {inserted, matched, action}."""
    await ensure_table(conn)
    st = await upsert_sale(conn, row)
    cur = dict(await conn.fetchrow("SELECT * FROM gumroad_sales WHERE sale_id = $1", row["sale_id"]))
    if cur["matched_user_id"] is None and not cur["is_test"]:
        uid, payid, how = await match_sale(conn, cur)
        if uid is not None:
            await conn.execute("UPDATE gumroad_sales SET matched_user_id=$2, matched_payment_id=$3, match_method=$4, updated_at=NOW() "
                               "WHERE sale_id=$1 AND matched_user_id IS NULL",
                               row["sale_id"], uid, payid, how)
            cur.update(matched_user_id=uid, matched_payment_id=payid, match_method=how)
    action = cur.get("action")
    if should_revoke(cur) and not cur.get("revoked_at"):
        action = await _revoke_for(conn, cur)
        await conn.execute("UPDATE gumroad_sales SET action=$2, revoked_at=CASE WHEN $2 = 'premium_revoked' THEN NOW() ELSE revoked_at END, "
                           "updated_at=NOW() WHERE sale_id=$1", row["sale_id"], action)
    return {"inserted": bool(st["inserted"]), "matched": cur["matched_user_id"] is not None, "action": action,
            "is_test": bool(cur["is_test"])}


# ── jobs ──────────────────────────────────────────────────────────────────

async def sync_sales(after: Optional[str] = None, *, sales: Optional[List[dict]] = None, complete: Optional[bool] = None) -> Dict[str, Any]:
    """Import/refresh sales (whole history when `after` is None). Returns counts. Safe to repeat."""
    if sales is None:
        sales, complete = await fetch_sales(after)
    out = {"fetched": len(sales), "complete": bool(complete), "imported_new": 0, "already_had": 0, "matched": 0, "unmatched": 0,
           "test_skipped": 0, "refunded_seen": 0, "revoked": 0, "manual_review": 0, "bad_rows": 0}
    pool = await _pool()
    for s in sales:
        row = normalise_sale(s, verified=True)          # came from the authenticated API
        if row is None:
            out["bad_rows"] += 1
            continue
        try:
            async with pool.acquire() as conn:
                res = await apply_sale(conn, row)
        except Exception:
            logger.exception("[gumroad-sales] could not store sale %s", row["sale_id"])
            out["bad_rows"] += 1
            continue
        out["imported_new" if res["inserted"] else "already_had"] += 1
        if res["is_test"]:
            out["test_skipped"] += 1
        elif res["matched"]:
            out["matched"] += 1
        else:
            out["unmatched"] += 1
        out["refunded_seen"] += 1 if (row["refunded"] or row["chargebacked"]) else 0
        out["revoked"] += 1 if res["action"] == "premium_revoked" else 0
        out["manual_review"] += 1 if res["action"] in ("refund_manual_review", "refund_unmatched") else 0
    return out


async def rematch_unmatched(limit: int = 2000) -> Dict[str, int]:
    """Re-run matching for sales already stored without an owner (imported before the reference rules existed, or whose
    payment log was missing). Reads gumroad_sales/payment_logs and writes ONLY matched_user_id / matched_payment_id /
    match_method on rows that are still unmatched. It never activates premium, never touches refund/test/dispute flags or
    actions, and never overwrites an existing owner (the UPDATE is guarded by matched_user_id IS NULL)."""
    out = {"checked": 0, "matched": 0, "by_reference": 0, "by_reference_user_id": 0, "by_email_history": 0, "still_unmatched": 0, "errors": 0}
    pool = await _pool()
    async with pool.acquire() as conn:
        await ensure_table(conn)
        rows = await conn.fetch("SELECT sale_id, reference, email FROM gumroad_sales WHERE matched_user_id IS NULL AND NOT is_test "
                                "ORDER BY first_seen_at LIMIT $1", limit)
        for r in rows:
            out["checked"] += 1
            sale = dict(r)
            try:
                uid, payid, how = await match_sale(conn, sale)
                if uid is None:
                    out["still_unmatched"] += 1
                    continue
                res = await conn.execute("UPDATE gumroad_sales SET matched_user_id=$2, matched_payment_id=$3, match_method=$4, updated_at=NOW() "
                                         "WHERE sale_id=$1 AND matched_user_id IS NULL", sale["sale_id"], uid, payid, how)
                if str(res).endswith(" 0"):          # someone else matched it first: leave their result alone
                    continue
                out["matched"] += 1
                out["by_" + how] = out.get("by_" + how, 0) + 1
            except Exception:
                logger.exception("[gumroad-sales] rematch failed for sale %s", sale.get("sale_id"))
                out["errors"] += 1
    return out


async def totals() -> Dict[str, int]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await ensure_table(conn)
        r = await conn.fetchrow("SELECT count(*) FILTER (WHERE NOT is_test) AS sales, "
                                "count(*) FILTER (WHERE NOT is_test AND matched_user_id IS NOT NULL) AS matched, "
                                "count(*) FILTER (WHERE NOT is_test AND matched_user_id IS NULL) AS unmatched, "
                                "count(*) FILTER (WHERE NOT is_test AND (refunded OR chargebacked)) AS refunded FROM gumroad_sales")
    return {k: int(v or 0) for k, v in dict(r).items()}


async def reconcile() -> Dict[str, Any]:
    """Periodic job: the first run imports the WHOLE history, later runs only the last 30 days (a refund can land on an old
    sale, so every 24th run re-reads everything). Activation of paid pending checkouts stays with payment_recover (same loop)."""
    if not getattr(config, "GUMROAD_ACCESS_TOKEN", ""):
        return {"skipped": "GUMROAD_ACCESS_TOKEN isn't set"}
    global _runs
    _runs += 1
    pool = await _pool()
    async with pool.acquire() as conn:
        flag = await conn.fetchval("SELECT value FROM admin_config WHERE key = $1", BACKFILL_FLAG)
    full = flag is None or _runs % FULL_EVERY == 0
    after = None if full else (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    res = await sync_sales(after)
    try:    # every run, not just new imports: old sales stored unmatched get another chance (database only, no API, no activation)
        res["rematch"] = await rematch_unmatched()
    except Exception:
        logger.exception("[gumroad-sales] rematch pass failed")
    if full and res["complete"]:
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO admin_config (key, value, updated_at) VALUES ($1, $2, NOW()) "
                               "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()", BACKFILL_FLAG,
                               datetime.now(timezone.utc).isoformat())
    res["full_history"] = full
    return res


# ── webhook ───────────────────────────────────────────────────────────────

async def record_ping(fields: dict) -> Optional[str]:
    """Called for every sale/refund ping. The ping is stored as unverified; a refund only takes effect after the API
    confirms it. Never raises into the payment path."""
    try:
        row = normalise_sale(fields, verified=False)
        if row is None or row["is_test"]:
            return None
        api = await verify_sale(row["sale_id"])
        if api:
            row = normalise_sale(api, verified=True) or row
            row["reference"] = row["reference"] or _reference(fields)
        pool = await _pool()
        async with pool.acquire() as conn:
            res = await apply_sale(conn, row)
        return res["action"]
    except Exception:
        logger.exception("[gumroad-sales] could not record ping")
        return None

"""Rebuild paid server features from Gumroad's sales history after a database reset.

Preview first, then Apply. Dates are replayed from each sale's ORIGINAL date, and Apply writes absolute expiry dates with
GREATEST, so running it twice never adds days. No messages are sent. Refunded, charged back and test sales are ignored.
"""
import logging
from datetime import datetime, timedelta, timezone

import config
from modules import gumroad_sales_sync as gs

logger = logging.getLogger(__name__)

# payment_type -> (tier, days)
TIMED = {"premium": ("premium", config.PREMIUM_DAYS), "premium_yearly": ("premium", config.PREMIUM_YEARLY_DAYS),
         "premium_ten_year": ("premium", config.PREMIUM_TEN_YEAR_DAYS),
         "premium_lifetime": ("premium", config.PREMIUM_LIFETIME_DAYS),
         "premium_plus": ("plus", config.PREMIUM_DAYS), "premium_plus_yearly": ("plus", config.PREMIUM_PLUS_YEARLY_DAYS)}
ONE_TIME = ("welcome_card_pack", "ultra_welcome_pack", "music_pro", "custom_role")


def purchases(sales) -> tuple:
    """(usable purchases oldest first, number of sales that can't be read). Renewals inherit from their subscription."""
    good = [s for s in sales if s["verified"] and not (s["is_test"] or s["refunded"] or s["chargebacked"]
                                                       or s["partially_refunded"]) and s["sold_at"]]
    good.sort(key=lambda s: s["sold_at"])
    subs, out, unread = {}, [], 0
    for s in sales:
        parsed = gs.parse_reference(s["reference"])
        if parsed and s["subscription_id"]:
            subs[s["subscription_id"]] = (*parsed, s["reference"])
    seen = set()
    for s in good:
        parsed, ref = gs.parse_reference(s["reference"]), s["reference"]
        first = subs.get(s["subscription_id"])
        if parsed is None and first:
            parsed, ref = first[:2], first[2]
        if parsed is None:
            unread += 1
            continue
        # A renewal can repeat the first charge's reference: give it the id the renewal handler uses.
        log_ref = ref if ref not in seen and s["reference"] else f"gum_renew_{s['sale_id']}"
        seen.add(ref)
        out.append({"type": parsed[0], "user_id": parsed[1], "reference": ref, "log_reference": log_ref,
                    "sold_at": s["sold_at"], "amount": (s["amount_cents"] or 0) / 100.0,
                    "subscription_id": s["subscription_id"]})
    return out, unread


def plan(buys, owned, assigned, now=None) -> list:
    """One item per (buyer, server, product). `owned`: user_id -> [(guild_id, clone_id)]; `assigned`: reference -> same pair."""
    now = now or datetime.now(timezone.utc)
    items = {}
    for b in sorted(buys, key=lambda x: x["sold_at"]):
        choices = owned.get(b["user_id"], [])
        target = assigned.get(b["reference"]) or (choices[0] if len(choices) == 1 else None)
        key = (b["user_id"], target or b["reference"], b["type"] if b["type"] not in TIMED else TIMED[b["type"]][0])
        it = items.setdefault(key, {"user_id": b["user_id"], "target": target, "choices": choices, "type": b["type"],
                                    "reference": b["reference"], "paid_at": b["sold_at"], "expires": None,
                                    "subscription_id": None, "buys": []})
        it.update(type=b["type"], paid_at=b["sold_at"])
        it["buys"].append(b)
        if b["type"] in TIMED:
            days = TIMED[b["type"]][1]
            if b["type"] in ("premium", "premium_plus") and b["subscription_id"]:
                days, it["subscription_id"] = config.PREMIUM_SUB_DAYS, b["subscription_id"]
            start = max(it["expires"] or b["sold_at"], b["sold_at"])
            it["expires"] = start + timedelta(days=days)
    for it in items.values():
        if it["type"] not in TIMED and it["type"] not in ONE_TIME:
            it["status"] = "by_hand"
        elif it["expires"] and it["expires"] <= now:
            it["status"] = "expired"
        elif not it["target"]:
            it["status"] = "needs_server"
        else:
            it["status"] = "ready"
    return list(items.values())


async def _tables(conn) -> None:
    await gs.ensure_table(conn)
    await conn.execute("CREATE TABLE IF NOT EXISTS recovery_assign (reference TEXT PRIMARY KEY, guild_id BIGINT NOT NULL, "
                       "clone_id INTEGER NOT NULL DEFAULT 0)")


async def _load() -> tuple:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await _tables(conn)
        sales = [dict(r) for r in await conn.fetch("SELECT * FROM gumroad_sales")]
        buys, unread = purchases(sales)
        rows = await conn.fetch("SELECT guild_id, clone_id, owner_id FROM discord_guilds WHERE left_at IS NULL "
                                "AND owner_id = ANY($1::bigint[])", list({b["user_id"] for b in buys}))
        assigned = {r["reference"]: (r["guild_id"], r["clone_id"] or None)
                    for r in await conn.fetch("SELECT * FROM recovery_assign")}
    owned = {}
    for r in rows:
        owned.setdefault(r["owner_id"], []).append((r["guild_id"], r["clone_id"]))
    return plan(buys, owned, assigned), unread


def _public(it) -> dict:
    pair = lambda p: {"guild_id": str(p[0]), "clone_id": p[1] or 0}
    return {"user_id": str(it["user_id"]), "product": it["type"], "reference": it["reference"], "status": it["status"],
            "paid_at": it["paid_at"].isoformat(), "payments": len(it["buys"]),
            "expires": it["expires"].isoformat() if it["expires"] else None,
            "target": pair(it["target"]) if it["target"] else None, "choices": [pair(c) for c in it["choices"]]}


async def preview() -> dict:
    items, unread = await _load()
    order = ["needs_server", "ready", "by_hand", "expired"]
    items.sort(key=lambda i: (order.index(i["status"]), i["paid_at"]))
    return {"rows": [_public(i) for i in items], "unreadable": unread}


async def assign(reference: str, guild_id: int, clone_id: int) -> None:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await _tables(conn)
        await conn.execute("INSERT INTO recovery_assign (reference, guild_id, clone_id) VALUES ($1, $2, $3) "
                           "ON CONFLICT (reference) DO UPDATE SET guild_id = $2, clone_id = $3", reference, guild_id, clone_id)


async def _grant(conn, it) -> None:
    guild_id, clone_id = it["target"]
    uid = it["user_id"]
    await conn.execute("INSERT INTO users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)  # FK for the rows below
    if it["type"] in TIMED:
        plus = it["expires"] if TIMED[it["type"]][0] == "plus" else None
        await conn.execute(
            "INSERT INTO discord_guild_subscriptions (guild_id, clone_id, expires_at, plus_expires_at, activated_by) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (guild_id, (COALESCE(clone_id, -1))) DO UPDATE SET "
            "expires_at = GREATEST(CASE WHEN discord_guild_subscriptions.is_trial THEN $3 ELSE "
            "discord_guild_subscriptions.expires_at END, $3), "
            "plus_expires_at = GREATEST(discord_guild_subscriptions.plus_expires_at, $4), "
            "is_trial = FALSE, activated_by = $5, updated_at = NOW()", guild_id, clone_id, it["expires"], plus, uid)
        if it["subscription_id"]:
            from database import db
            await db.set_guild_subscription_for_type(it["type"], guild_id, clone_id, it["subscription_id"])
    else:
        from payments_manual import UNLOCK_HANDLERS
        await UNLOCK_HANDLERS[it["type"]](it["reference"], uid, guild_id, clone_id)
    for b in it["buys"]:  # keeps refunds matching and stops a repeated webhook granting again
        await conn.execute(
            "INSERT INTO payment_logs (user_id, amount, status, paystack_reference, payment_type, chat_id, provider, clone_id) "
            "VALUES ($1, $2, 'completed', $3, $4, $5, 'gumroad', $6) ON CONFLICT (paystack_reference) DO NOTHING",
            uid, b["amount"], b["log_reference"], b["type"], guild_id, clone_id)


async def apply() -> dict:
    from database import get_pool
    items, _ = await _load()
    done = failed = 0
    async with (await get_pool()).acquire() as conn:
        for it in (i for i in items if i["status"] == "ready"):
            try:
                await _grant(conn, it)
                done += 1
            except Exception:
                failed += 1
                logger.exception("[payment-restore] %s failed", it["reference"])
    return {"applied": done, "failed": failed, "message": f"Restored {done} purchase(s). Failed: {failed}."}

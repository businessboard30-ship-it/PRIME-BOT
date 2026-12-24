"""Rebuild paid server features from Gumroad's sales history after a database reset.

Runs by itself after each Gumroad sync; only a buyer with several servers or none waits for the owner. Dates are replayed from each sale's ORIGINAL date, and Apply writes absolute expiry dates with
GREATEST, so running it twice never adds days. No messages are sent. Refunded, charged back and test sales are ignored.
"""
import logging
from datetime import datetime, timedelta, timezone

import config
from modules import gumroad_sales_sync as gs
from modules import user_subs

logger = logging.getLogger(__name__)

# payment_type -> (tier, days)
TIMED = {"premium": ("premium", config.PREMIUM_DAYS), "premium_yearly": ("premium", config.PREMIUM_YEARLY_DAYS),
         "premium_ten_year": ("premium", config.PREMIUM_TEN_YEAR_DAYS),
         "premium_lifetime": ("premium", config.PREMIUM_LIFETIME_DAYS),
         "premium_plus": ("plus", config.PREMIUM_DAYS), "premium_plus_yearly": ("plus", config.PREMIUM_PLUS_YEARLY_DAYS)}
ONE_TIME = ("welcome_card_pack", "ultra_welcome_pack", "music_pro", "custom_role")
FOLLOW_UP = ("ad_placement", "bot_builder")   # what was ordered lived only in the old database
NO_SERVER = ("user",)


def grants(ptype) -> list:
    """What one payment gives: [(kind, product, days, stacks)]. A Level Pass or boost pack gives two things."""
    if ptype in TIMED:
        return [(TIMED[ptype][0], ptype, TIMED[ptype][1], True)]
    if ptype in ONE_TIME:
        return [("unlock", ptype, 0, False)]
    if user_subs.is_plan(ptype):
        return [("user", ptype, user_subs.PLANS[ptype]["period_days"], True)]
    card = ("user", "card_plan", config.LEVEL_PASS_CARD_DAYS, True)
    if ptype == "level_pass":
        return [card, ("xp", "xp_boost", config.XP_BOOST_DURATION_DAYS, False)]
    if ptype in config.XP_BOOST_BUNDLES:
        return [card, ("xp", "xp_boost", config.XP_BOOST_BUNDLES[ptype]["boosts"] * config.XP_BOOST_DURATION_DAYS, True)]
    if ptype == "xp_boost":
        return [("xp", "xp_boost", config.XP_BOOST_DURATION_DAYS, False)]
    if ptype in config.XP_SERVER_BOOST_TIERS:
        return [("server_xp", ptype, config.XP_SERVER_BOOST_TIERS[ptype]["duration_hours"] / 24, False)]
    return [("follow_up" if ptype in FOLLOW_UP else "by_hand", ptype, 0, False)]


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
    """One item per thing owed. `owned`: user_id -> [(guild_id, clone_id)]; `assigned`: reference -> same pair."""
    now = now or datetime.now(timezone.utc)
    items = {}
    for b in sorted(buys, key=lambda x: x["sold_at"]):
        choices = owned.get(b["user_id"], [])
        if len({g for g, _ in choices}) == 1:  # one server with the main bot and clones in it: use the main bot
            choices = [min(choices, key=lambda c: c[1] or 0)]
        for kind, product, days, stacks in grants(b["type"]):
            server = kind not in NO_SERVER + ("follow_up", "by_hand")
            target = (assigned.get(b["reference"]) or (choices[0] if len(choices) == 1 else None)) if server else None
            slot = kind if kind in ("premium", "plus", "xp", "server_xp") else product
            where = (target or b["reference"]) if server else (b["reference"] if kind in ("follow_up", "by_hand") else None)
            it = items.setdefault((b["user_id"], slot, where), {
                "kind": kind, "type": product, "user_id": b["user_id"], "server": server, "target": target,
                "choices": choices if server else [], "reference": b["reference"], "paid_at": b["sold_at"],
                "expires": None, "subscription_id": None, "buys": []})
            it.update(type=product, paid_at=b["sold_at"])
            it["buys"].append(b)
            if days:
                if b["type"] in ("premium", "premium_plus") and b["subscription_id"]:
                    days, it["subscription_id"] = config.PREMIUM_SUB_DAYS, b["subscription_id"]
                start = max(it["expires"] or b["sold_at"], b["sold_at"]) if stacks else b["sold_at"]
                end = start + timedelta(days=days)
                it["expires"] = max(it["expires"] or end, end)  # a later, shorter boost never cuts paid time
    for it in items.values():
        if it["kind"] in ("follow_up", "by_hand"):
            it["status"] = it["kind"]
        elif it["expires"] and it["expires"] <= now:
            it["status"] = "expired"
        elif it["server"] and not it["target"]:
            it["status"] = "needs_server"
        else:
            it["status"] = "ready"
    return list(items.values())


def mark_done(items, applied, logged) -> list:
    """A ready item is already done when every payment in it was restored here, or handled by the normal webhook. So
    Premium the owner later removes is never granted again."""
    ours = {ref for ref, _ in applied}
    for it in items:
        if it["status"] == "ready" and all(
                (b["log_reference"], it["kind"]) in applied or (b["log_reference"] in logged and b["log_reference"] not in ours)
                for b in it["buys"]):
            it["status"] = "restored"
    return items


async def _tables(conn) -> None:
    await gs.ensure_table(conn)
    await conn.execute("CREATE TABLE IF NOT EXISTS recovery_assign (reference TEXT PRIMARY KEY, guild_id BIGINT NOT NULL, "
                       "clone_id INTEGER NOT NULL DEFAULT 0)")
    await conn.execute("CREATE TABLE IF NOT EXISTS recovery_applied (log_reference TEXT NOT NULL, kind TEXT NOT NULL, "
                       "PRIMARY KEY (log_reference, kind))")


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
        applied = {(r["log_reference"], r["kind"]) for r in await conn.fetch("SELECT * FROM recovery_applied")}
        logged = {r["paystack_reference"] for r in await conn.fetch(
            "SELECT paystack_reference FROM payment_logs WHERE provider = 'gumroad' AND status = 'completed'")}
    owned = {}
    for r in rows:
        owned.setdefault(r["owner_id"], []).append((r["guild_id"], r["clone_id"]))
    return mark_done(plan(buys, owned, assigned), applied, logged), unread


def _public(it) -> dict:
    pair = lambda p: {"guild_id": str(p[0]), "clone_id": p[1] or 0}
    return {"user_id": str(it["user_id"]), "product": it["type"], "reference": it["reference"], "status": it["status"],
            "server": it["server"], "paid_at": it["paid_at"].isoformat(), "payments": len(it["buys"]),
            "expires": it["expires"].isoformat() if it["expires"] else None,
            "target": pair(it["target"]) if it["target"] else None, "choices": [pair(c) for c in it["choices"]]}


async def preview() -> dict:
    items, unread = await _load()
    order = ["needs_server", "ready", "restored", "follow_up", "by_hand", "expired"]
    items.sort(key=lambda i: (order.index(i["status"]), i["paid_at"]))
    return {"rows": [_public(i) for i in items], "unreadable": unread}


async def assign(reference: str, guild_id: int, clone_id: int) -> None:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await _tables(conn)
        await conn.execute("INSERT INTO recovery_assign (reference, guild_id, clone_id) VALUES ($1, $2, $3) "
                           "ON CONFLICT (reference) DO UPDATE SET guild_id = $2, clone_id = $3", reference, guild_id, clone_id)


async def _grant(conn, it) -> None:
    from database import db
    guild_id, clone_id = it["target"] or (None, None)
    uid, kind = it["user_id"], it["kind"]
    await conn.execute("INSERT INTO users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)  # FK for the rows below
    if kind in ("premium", "plus"):
        plus = it["expires"] if kind == "plus" else None
        await conn.execute(
            "INSERT INTO discord_guild_subscriptions (guild_id, clone_id, expires_at, plus_expires_at, activated_by) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (guild_id, (COALESCE(clone_id, -1))) DO UPDATE SET "
            "expires_at = GREATEST(CASE WHEN discord_guild_subscriptions.is_trial THEN $3 ELSE "
            "discord_guild_subscriptions.expires_at END, $3), "
            "plus_expires_at = GREATEST(discord_guild_subscriptions.plus_expires_at, $4), "
            "is_trial = FALSE, activated_by = $5, updated_at = NOW()", guild_id, clone_id, it["expires"], plus, uid)
        if it["subscription_id"]:
            await db.set_guild_subscription_for_type(it["type"], guild_id, clone_id, it["subscription_id"])
    elif kind == "unlock":
        from payments_manual import UNLOCK_HANDLERS
        await UNLOCK_HANDLERS[it["type"]](it["reference"], uid, guild_id, clone_id)
    elif kind == "user":
        current = await db.entitlement_get(str(uid), it["type"])
        have = user_subs._aware((current or {}).get("expires_at"))
        if not have or have < it["expires"]:
            await db.entitlement_upsert(str(uid), it["type"], "active", it["expires"], source="restore",
                                        subscription_id=None, cancel_at_period_end=False)
        for b in it["buys"]:  # claim the ids a repeated webhook would use, so it can't add the days again
            prefix = "levelpass" if b["type"] == "level_pass" else "boostpack" if b["type"] in config.XP_BOOST_BUNDLES else "pay"
            await db.billing_event_claim(f"{prefix}:{b['log_reference']}", str(uid), it["type"], "restore", "charge")
    elif kind == "xp":
        await conn.execute(
            "INSERT INTO discord_xp_boosts (guild_id, user_id, clone_id, multiplier, expires_at, activated_at) "
            "VALUES ($1, $2, $3, $4, $5, NOW()) ON CONFLICT (guild_id, (COALESCE(clone_id, -1)), user_id) DO UPDATE SET "
            "expires_at = GREATEST(discord_xp_boosts.expires_at, $5)",
            guild_id, uid, clone_id, config.XP_BOOST_MULTIPLIER, it["expires"])
    elif kind == "server_xp":
        await conn.execute(
            "INSERT INTO discord_guild_xp_boosts (guild_id, clone_id, multiplier, expires_at, activated_at) "
            "VALUES ($1, $2, $3, $4, NOW()) ON CONFLICT (guild_id, (COALESCE(clone_id, -1))) DO UPDATE SET "
            "expires_at = GREATEST(discord_guild_xp_boosts.expires_at, $4)",
            guild_id, clone_id, config.XP_SERVER_BOOST_TIERS[it["type"]]["multiplier"], it["expires"])
    else:
        raise ValueError(f"nothing to grant for {kind}")
    for b in it["buys"]:  # keeps refunds matching and stops a repeated webhook granting again
        await conn.execute(
            "INSERT INTO payment_logs (user_id, amount, status, paystack_reference, payment_type, chat_id, provider, clone_id) "
            "VALUES ($1, $2, 'completed', $3, $4, $5, 'gumroad', $6) ON CONFLICT (paystack_reference) DO NOTHING",
            uid, b["amount"], b["log_reference"], b["type"], guild_id, clone_id)
        await conn.execute("INSERT INTO recovery_applied (log_reference, kind) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                           b["log_reference"], kind)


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

# path: api/dash_owner_builds.py
"""Owner area: every Build-your-own-bot order, with the controls the owner needs.

Same contract as api/dash_owner_ops.py: ROUTES = GET (section, handler(q)); WRITES = (section, per-minute limit, prepare). dash.py enforces the
section, session age, rate limit, step-up and typed confirmation, and runs `fn` through the fail-closed audit. Section used: servers (next to Clones).

Lists payment references (the owner needs them to refund) but never a licence key, a bot token or a database URL. Controls:
  * Retry: an order that gave up (or is stuck) is put back in the queue for the activation job, which does the real work.
  * Database off / on: managed databases only; the same switch the expiry job uses (role NOLOGIN + connections killed).
The purchase is non-refundable (see /refund/): a late order is waited for, not refunded, so the flags say who to deliver first. The only refunds
are the exceptions in the policy (duplicate, mistaken or unauthorized charges), made at the payment provider, not from here.
"""
import logging
from datetime import datetime, timedelta, timezone

from modules import bot_builder as bb

logger = logging.getLogger(__name__)
LIMIT = 100


def _refuse(status: int, message: str):
    from api import dash           # lazy: dash imports this module
    dash._fail(status, message)


def _int(raw, lo=1, hi=2 ** 31 - 1):
    s = str(raw if raw is not None else "").strip()
    return int(s) if s.isdigit() and lo <= int(s) <= hi else None


def flags(o: dict, now: datetime) -> list:
    """What needs the owner's attention, in plain words."""
    out = []
    status, attempts = o.get("status"), int(o.get("activation_attempts") or 0)
    if status in (bb.PAID, bb.PROVISIONING):
        from modules import bot_builder_jobs as jobs
        if o.get("paid_at") and o["paid_at"] + timedelta(days=bb.MAX_DELIVERY_DAYS) < now:
            out.append(f"Past {bb.MAX_DELIVERY_DAYS} days: deliver this one first")
        elif attempts >= jobs.MAX_ATTEMPTS:
            out.append("Gave up: fix the cause, then press Retry")
        elif o.get("activate_by") and o["activate_by"] < now:
            out.append("Late: past the 6-hour target")
    if status == bb.ACTIVE and o.get("expires_at") and o["expires_at"] - now <= timedelta(days=30):
        out.append("Expires within 30 days")
    return out


def _row(o: dict, now: datetime) -> dict:
    iso = lambda k: o[k].isoformat() if o.get(k) else None
    return {"id": int(o["id"]), "owner_user_id": str(o["owner_user_id"]), "status": o.get("status"), "bot_name": o.get("bot_name"),
            "functions": list(o.get("functions") or []), "db_mode": o.get("db_mode") or "managed", "provider": o.get("provider"),
            "provider_ref": o.get("provider_ref"), "github_username": o.get("github_username"), "repo_url": o.get("repo_url"),
            "paid_at": iso("paid_at"), "activate_by": iso("activate_by"), "expires_at": iso("expires_at"),
            "attempts": int(o.get("activation_attempts") or 0), "last_error": o.get("last_error"), "flags": flags(o, now),
            "can_retry": o.get("status") in (bb.PAID, bb.PROVISIONING),
            "can_switch_db": (o.get("db_mode") or "managed") == "managed" and o.get("status") in (bb.ACTIVE, bb.EXPIRED)}


async def builds(q) -> dict:
    from database import get_pool
    from modules import bot_builder_jobs_store as js
    await js.ensure_columns()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch("SELECT * FROM bot_builds WHERE status <> $1 ORDER BY id DESC LIMIT $2", bb.DRAFT, LIMIT)]
    now = datetime.now(timezone.utc)
    shown = [_row(o, now) for o in rows]
    paid = [r for r in shown if r["paid_at"]]
    return {"rows": shown, "limit": LIMIT,
            "summary": {"orders": len(shown), "paid": len(paid), "paid_usd": len(paid) * bb.PRICE_USD,
                        "active": sum(r["status"] == bb.ACTIVE for r in shown), "needs_you": sum(bool(r["flags"]) for r in shown)}}


async def prep_build_retry(sess, body) -> dict:
    oid = _int(body.get("order"))
    if oid is None:
        return {"_error": (422, "Give an order number.")}
    async def fn():
        from database import get_pool
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE bot_builds SET activation_attempts = 0, last_attempt_at = NULL, give_up_alerted_at = NULL, updated_at = NOW() "
                "WHERE id = $1 AND status = ANY($2::text[]) RETURNING id", oid, [bb.PAID, bb.PROVISIONING])
        if not row:
            _refuse(409, "Only a paid order that isn't active yet can be retried.")
        return {"order": oid, "message": "Back in the queue. The activation job picks it up within a minute or two."}
    return {"target": f"build:{oid}", "fn": fn, "fresh": True, "confirm": "RETRY"}


async def prep_build_db(sess, body) -> dict:
    oid = _int(body.get("order"))
    if oid is None:
        return {"_error": (422, "Give an order number.")}
    turn_on = body.get("enable") is True
    async def fn():
        from database import get_pool
        from modules import bot_builder_db as bdb
        pool = await get_pool()
        async with pool.acquire() as conn:
            o = await conn.fetchrow("SELECT status, db_mode FROM bot_builds WHERE id = $1", oid)
        if not o:
            _refuse(404, "No such order.")
        if (o["db_mode"] or "managed") != "managed" or o["status"] not in (bb.ACTIVE, bb.EXPIRED):
            _refuse(409, "Only the database of an active or expired bot that we manage can be switched.")
        admin = await bdb.connect_admin()
        try:
            if turn_on:
                await bdb.enable(admin, oid)
            else:
                await bdb.disable(admin, oid)
        finally:
            await admin.close()
        return {"order": oid, "message": "Database switched on." if turn_on else "Database switched off. The bot loses it now."}
    return {"target": f"build:{oid}", "fn": fn, "fresh": True, "confirm": "ENABLE" if turn_on else "DISABLE"}


WRITES = {
    "owner_build_retry": ("servers", 5, prep_build_retry),
    "owner_build_db": ("servers", 5, prep_build_db),
}
ROUTES = {"owner_builds": ("servers", builds)}

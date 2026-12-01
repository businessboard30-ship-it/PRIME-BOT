"""Premium owner gifts: free level-ups and XP boosts granted by a Premium
server's owner (or by a premium giveaway). Non-purchasable, non-transferable,
non-refundable, capped, and audited in discord_premium_gifts."""
from __future__ import annotations

import logging
from typing import Optional

import config

logger = logging.getLogger(__name__)

KINDS = ("levels", "boost")
MAX_LEVEL = 1000  # matches the level-role ceiling


class _AtMax(Exception):
    pass


def label_for(kind: str, amount: float, days: int = 0) -> str:
    if kind == "levels":
        return f"+{int(amount)} level{'s' if int(amount) != 1 else ''}"
    return f"{amount:g}x XP boost for {days} day{'s' if days != 1 else ''}"


def validate_request(kind: str, amount: float, days: int, *, giver_id: int, recipient_id: int,
                     recipient_is_bot: bool, owner_id: Optional[int], source: str = "owner") -> Optional[str]:
    """Static rules (no DB). Returns an error string or None."""
    if kind not in KINDS:
        return "Unknown gift type."
    if source == "owner" and giver_id != owner_id:
        return "Only the server owner can gift."
    if recipient_is_bot:
        return "Bots can't receive gifts."
    if recipient_id == giver_id and source == "owner":
        return "You can't gift yourself."
    if kind == "levels":
        if not float(amount).is_integer() or not 1 <= int(amount) <= config.GIFT_MAX_LEVELS_PER_GIFT:
            return f"Gift between 1 and {config.GIFT_MAX_LEVELS_PER_GIFT} levels at a time."
    else:
        if not 1.0 < float(amount) <= config.GIFT_MAX_BOOST_MULTIPLIER:
            return f"Boost multiplier must be above 1x and at most {config.GIFT_MAX_BOOST_MULTIPLIER:g}x."
        if not 1 <= int(days) <= config.GIFT_MAX_BOOST_DAYS:
            return f"Boost length must be 1 to {config.GIFT_MAX_BOOST_DAYS} days."
    return None


def check_limits(kind: str, amount: float, *, guild_levels: int, guild_boosts: int,
                 recipient_levels: int, recipient_recent_same_kind: int, source: str = "owner") -> Optional[str]:
    """Quota rules from already-counted usage (rolling 30 days)."""
    if kind == "levels":
        if guild_levels + int(amount) > config.GIFT_GUILD_LEVELS_PER_30D:
            return f"This server's monthly level-gift limit ({config.GIFT_GUILD_LEVELS_PER_30D}) would be exceeded."
        if recipient_levels + int(amount) > config.GIFT_RECIPIENT_LEVELS_PER_30D:
            return f"That member can receive at most {config.GIFT_RECIPIENT_LEVELS_PER_30D} gifted levels per 30 days."
    else:
        if guild_boosts + 1 > config.GIFT_GUILD_BOOSTS_PER_30D:
            return f"This server's monthly boost-gift limit ({config.GIFT_GUILD_BOOSTS_PER_30D}) is used up."
    if source == "owner" and config.GIFT_RECIPIENT_COOLDOWN_DAYS > 0 and recipient_recent_same_kind > 0:
        return f"That member already got this kind of gift in the last {config.GIFT_RECIPIENT_COOLDOWN_DAYS} days."
    return None


async def usage(guild_id: int, clone_id, user_id: Optional[int] = None) -> dict:
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await _usage(conn, guild_id, clone_id, user_id)


async def _usage(conn, guild_id, clone_id, user_id=None) -> dict:
    row = await conn.fetchrow(
        """
        SELECT COALESCE(SUM(CASE WHEN kind='levels' THEN amount END),0)::int AS levels,
               COUNT(*) FILTER (WHERE kind='boost')::int AS boosts
        FROM discord_premium_gifts
        WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2 AND status='granted'
          AND created_at > NOW() - INTERVAL '30 days'
        """, guild_id, clone_id)
    out = {"levels": row["levels"], "boosts": row["boosts"], "recipient_levels": 0,
           "recent_levels": 0, "recent_boost": 0}
    if user_id is not None:
        r = await conn.fetchrow(
            """
            SELECT COALESCE(SUM(CASE WHEN kind='levels' THEN amount END),0)::int AS lv
            FROM discord_premium_gifts
            WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2 AND recipient_id=$3
              AND status='granted' AND created_at > NOW() - INTERVAL '30 days'
            """, guild_id, clone_id, user_id)
        out["recipient_levels"] = r["lv"]
        cd = f"{int(config.GIFT_RECIPIENT_COOLDOWN_DAYS)} days"
        for kind, key in (("levels", "recent_levels"), ("boost", "recent_boost")):
            out[key] = await conn.fetchval(
                f"""SELECT COUNT(*) FROM discord_premium_gifts
                    WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2 AND recipient_id=$3
                      AND kind=$4 AND source='owner' AND status='granted'
                      AND created_at > NOW() - INTERVAL '{cd}'""",
                guild_id, clone_id, user_id, kind)
    return out


async def grant(guild, giver_id: int, recipient, kind: str, amount: float, days: int = 0,
                *, clone_id=None, source: str = "owner", giveaway_message_id: Optional[int] = None) -> tuple:
    """Validate, enforce limits atomically, write the audit row, apply the gift.
    Returns (ok, message)."""
    from database import db, get_pool
    from modules.leveling import compute_level, xp_for_level
    err = validate_request(kind, amount, days, giver_id=giver_id, recipient_id=recipient.id,
                           recipient_is_bot=bool(getattr(recipient, "bot", False)),
                           owner_id=getattr(guild, "owner_id", None), source=source)
    if err:
        return False, err
    if not await db.is_guild_premium_active(guild.id, clone_id):
        return False, "Gifting is a Premium feature and this server isn't Premium right now."
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", int(guild.id) % (2 ** 62))
            u = await _usage(conn, guild.id, clone_id, recipient.id)
            lim = check_limits(kind, amount, guild_levels=u["levels"], guild_boosts=u["boosts"],
                               recipient_levels=u["recipient_levels"],
                               recipient_recent_same_kind=u["recent_levels"] if kind == "levels" else u["recent_boost"],
                               source=source)
            if lim:
                return False, lim
            gift_id = await conn.fetchval(
                """INSERT INTO discord_premium_gifts
                   (guild_id, clone_id, giver_id, recipient_id, kind, amount, duration_days, source,
                    giveaway_message_id, status)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,'granted') RETURNING id""",
                guild.id, clone_id, giver_id, recipient.id, kind, float(amount), int(days), source,
                giveaway_message_id)
    try:
        if kind == "levels":
            row = await db.get_xp(guild.id, recipient.id, clone_id)
            total = int(row.get("total_xp") or 0)
            cur = compute_level(total)
            if cur >= MAX_LEVEL:
                raise _AtMax()
            target = min(cur + int(amount), MAX_LEVEL)
            await db.add_xp(guild.id, recipient.id, max(1, xp_for_level(target) - total), target, clone_id, count_nice=False)
        else:
            await _apply_boost(guild.id, recipient.id, float(amount), int(days), clone_id)
    except _AtMax:
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discord_premium_gifts SET status='failed' WHERE id=$1", gift_id)
        return False, f"{recipient.mention} is already at the maximum level ({MAX_LEVEL})."
    except Exception:
        logger.exception("premium gift apply failed")
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discord_premium_gifts SET status='failed' WHERE id=$1", gift_id)
        return False, "Something went wrong applying that gift. Nothing was counted against your limits."
    return True, f"🎁 Gifted {label_for(kind, amount, days)} to {recipient.mention}."


async def _apply_boost(guild_id, user_id, multiplier, days, clone_id):
    """Never downgrade: keep a higher active multiplier and just extend its time."""
    from database import db, get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        cur = await conn.fetchval(
            """SELECT multiplier FROM discord_xp_boosts
               WHERE guild_id=$1 AND user_id=$2 AND clone_id IS NOT DISTINCT FROM $3 AND expires_at > NOW()""",
            guild_id, user_id, clone_id)
    mult = max(multiplier, float(cur)) if cur else multiplier
    await db.activate_xp_boost(guild_id, user_id, mult, days, clone_id, stack=True)


async def recent(guild_id: int, clone_id, limit: int = 10) -> list:
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT * FROM discord_premium_gifts WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2
               AND status='granted' ORDER BY created_at DESC LIMIT $3""", guild_id, clone_id, limit)
    return [dict(r) for r in rows]

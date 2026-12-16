# path: modules/main_bot_guard.py
"""
Clone takeover phase 9: main-bot protection.

PRIME BOT (the main bot, clone_id None) is refused by every ordinary clone retirement control: as a replacement, a transfer source,
a redirect target or a departing bot. refuse_main() is the one place that rule lives.

A main-bot operation is a different thing and needs its own authorization: a short-lived record (MAIN_AUTH_MINUTES) created only
from a dedicated owner endpoint with a fresh sign-in, a typed phrase AND a second acknowledgement. This module only records and
reports that authorization. No clone-retirement code reads it, so it does not unlock anything in the ordinary controls; a future
main-bot operation would have to be built explicitly and check main_auth_active().
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

MAIN_AUTH_MINUTES = 15
MAIN_MSG = "PRIME BOT (the main bot) is protected and cannot be retired, redirected, disabled or transferred through clone controls."


def is_main(clone_id) -> bool:
    """Pure. The main bot is clone_id None (or anything that is not a positive clone number)."""
    try:
        return clone_id is None or int(clone_id) <= 0
    except (TypeError, ValueError):
        return True


def refuse_main(clone_id) -> str:
    """Pure. '' when the id is an ordinary clone, otherwise the refusal text."""
    return MAIN_MSG if is_main(clone_id) else ""


def auth_active(row: Optional[dict], now: Optional[datetime] = None) -> bool:
    """Pure. A main-bot authorization counts only while unexpired."""
    if not row or not row.get("expires_at"):
        return False
    exp = row["expires_at"]
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) < exp


async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS main_bot_operation_auth (id SMALLINT PRIMARY KEY CHECK (id = 1), "
                       "authorized_by BIGINT NOT NULL, authorized_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL)")


async def authorize(by_user: int) -> Dict[str, Any]:
    from modules import clone_takeover as tk
    pool = await _pool()
    exp = datetime.now(timezone.utc) + timedelta(minutes=MAIN_AUTH_MINUTES)
    async with pool.acquire() as conn:
        await _ensure(conn)
        await conn.execute("INSERT INTO main_bot_operation_auth (id, authorized_by, expires_at) VALUES (1, $1, $2) "
                           "ON CONFLICT (id) DO UPDATE SET authorized_by = EXCLUDED.authorized_by, authorized_at = NOW(), expires_at = EXCLUDED.expires_at",
                           by_user, exp)
        await tk._ensure_approvals(conn)
        await tk._log(conn, "main_auth_on", by_user, {"minutes": MAIN_AUTH_MINUTES})
    return {"expires_at": exp}


async def revoke(by_user: int) -> None:
    from modules import clone_takeover as tk
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await conn.execute("DELETE FROM main_bot_operation_auth WHERE id = 1")
        await tk._ensure_approvals(conn)
        await tk._log(conn, "main_auth_off", by_user, {})


async def status() -> Dict[str, Any]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT authorized_by, authorized_at, expires_at FROM main_bot_operation_auth WHERE id = 1")
    row = dict(row) if row else None
    return {"active": auth_active(row), "expires_at": row["expires_at"] if row else None,
            "authorized_by": None if not row else str(row["authorized_by"]), "minutes": MAIN_AUTH_MINUTES}


async def main_auth_active() -> bool:
    return (await status())["active"]

# path: modules/bot_builder_jobs_store.py

"""Postgres side of modules/bot_builder_jobs.py. Every change is ONE conditional UPDATE, so two workers or a repeated sweep cannot
activate, expire, remind or drop the same order twice."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from database import get_pool
from modules import bot_builder as bb
from modules import bot_builder_jobs as jobs
from modules import bot_builder_store as store

COLUMNS = (
    "activation_attempts INTEGER NOT NULL DEFAULT 0", "last_attempt_at TIMESTAMPTZ", "last_error TEXT",
    "late_alerted_at TIMESTAMPTZ", "give_up_alerted_at TIMESTAMPTZ", "reminded_30_at TIMESTAMPTZ", "reminded_7_at TIMESTAMPTZ",
    "expired_at TIMESTAMPTZ", "data_dropped_at TIMESTAMPTZ")
_STAMP_COLUMNS = {"late_alerted_at", "give_up_alerted_at", "reminded_30_at", "reminded_7_at", "data_dropped_at"}


async def ensure_columns() -> None:
    await store.ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        for col in COLUMNS:
            await conn.execute(f"ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS {col}")


class PgStore:
    async def due_orders(self, now: datetime) -> List[Dict]:
        await ensure_columns()
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM bot_builds WHERE status = ANY($1::text[]) OR (status = $2 AND data_dropped_at IS NULL AND expires_at IS NOT NULL "
                "AND expires_at + make_interval(days => $3) <= $4) ORDER BY paid_at NULLS LAST LIMIT 200",
                [bb.PAID, bb.PROVISIONING, bb.ACTIVE], bb.EXPIRED, jobs.GRACE_DAYS, now)
        return [dict(r) for r in rows]

    async def claim_attempt(self, order_id: int, now: datetime) -> Optional[Dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE bot_builds SET status = $2, activation_attempts = activation_attempts + 1, last_attempt_at = $3, updated_at = NOW() "
                "WHERE id = $1 AND status = ANY($4::text[]) AND activation_attempts < $5 "
                "AND (last_attempt_at IS NULL OR last_attempt_at + make_interval(mins => LEAST($6 * power(2, GREATEST(activation_attempts - 1, 0)), $7)::int) <= $3) "
                "RETURNING *", order_id, bb.PROVISIONING, now, [bb.PAID, bb.PROVISIONING], jobs.MAX_ATTEMPTS,
                jobs.RETRY_BASE_MINUTES, jobs.RETRY_CAP_MINUTES)
        return dict(row) if row else None

    async def mark_active(self, order_id: int, repo_url: str) -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE bot_builds SET status = $2, repo_url = $3, last_error = NULL, updated_at = NOW() "
                "WHERE id = $1 AND status = $4 RETURNING id", order_id, bb.ACTIVE, repo_url, bb.PROVISIONING)
        return bool(row)

    async def record_error(self, order_id: int, message: str) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE bot_builds SET last_error = $2 WHERE id = $1", order_id, message[:300])

    async def stamp(self, order_id: int, column: str, now: datetime) -> bool:
        if column not in _STAMP_COLUMNS:
            raise ValueError("unknown column")
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(f"UPDATE bot_builds SET {column} = $2 WHERE id = $1 AND {column} IS NULL RETURNING id", order_id, now)
        return bool(row)

    async def mark_expired(self, order_id: int, now: datetime) -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE bot_builds SET status = $2, expired_at = $3, updated_at = NOW() WHERE id = $1 AND status = $4 AND expires_at <= $3 "
                "RETURNING id", order_id, bb.EXPIRED, now, bb.ACTIVE)
        return bool(row)

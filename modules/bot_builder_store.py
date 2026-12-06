# path: modules/bot_builder_store.py

"""
Storage for "Build your own bot" orders. Self-contained like modules/confession_store.py: it creates its own table the first time
it is used, so nothing in database.py changes.

  bot_builds   one row per order. NO bot token and NO credentials are ever stored here: the token goes into the owner's own
               environment variables, never into an order or a repo. provider/provider_ref identify the payment (Stripe, PayPal...)
               and are unique together, so a repeated payment webhook can never create or pay an order twice.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from database import get_pool
from modules import bot_builder as bb

_ready = False


async def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(f"""
            CREATE TABLE IF NOT EXISTS bot_builds (
                id BIGSERIAL PRIMARY KEY,
                owner_user_id BIGINT NOT NULL,
                guild_id BIGINT,
                clone_id INTEGER,
                functions TEXT[] NOT NULL DEFAULT '{{}}',
                status TEXT NOT NULL DEFAULT 'draft',
                provider TEXT,
                provider_ref TEXT,
                amount_usd NUMERIC(8, 2) NOT NULL DEFAULT {bb.PRICE_USD},
                paid_at TIMESTAMPTZ,
                activate_by TIMESTAMPTZ,
                expires_at TIMESTAMPTZ,
                repo_url TEXT,
                db_mode TEXT NOT NULL DEFAULT 'managed',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT bot_builds_max_functions CHECK (cardinality(functions) <= {bb.MAX_FUNCTIONS})
            )""")
        # What we asked the gateway to charge (set by us at checkout, never taken from the buyer). The webhook must match it exactly.
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS charge_amount_minor BIGINT")
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS charge_currency TEXT")
        # The secure page keeps only these: the application id and name Discord reported, and where to send the repo.
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS application_id BIGINT")
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS bot_name TEXT")
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS github_username TEXT")
        await conn.execute("ALTER TABLE bot_builds ADD COLUMN IF NOT EXISTS secure_attempts INTEGER NOT NULL DEFAULT 0")
        await conn.execute("CREATE INDEX IF NOT EXISTS bot_builds_owner_idx ON bot_builds (owner_user_id, created_at DESC)")
        await conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS bot_builds_payment_uq ON bot_builds (provider, provider_ref)
            WHERE provider_ref IS NOT NULL""")
    _ready = True


async def get_open_order(owner_user_id: int) -> Optional[Dict]:
    """The owner's newest order that is still being put together (not paid yet), if any."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM bot_builds WHERE owner_user_id = $1 AND status = ANY($2::text[]) ORDER BY created_at DESC LIMIT 1",
            owner_user_id, list(bb.OPEN_STATUSES))
    return dict(row) if row else None


async def save_functions(owner_user_id: int, keys, guild_id: Optional[int] = None,
                         clone_id: Optional[int] = None) -> Dict:
    """Saves the owner's picks on their open order (creating it on the first pick). Raises ValueError for bad picks."""
    clean, error = bb.validate_functions(keys)
    if error:
        raise ValueError(error)
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow(
                "SELECT id FROM bot_builds WHERE owner_user_id = $1 AND status = ANY($2::text[]) "
                "ORDER BY created_at DESC LIMIT 1 FOR UPDATE", owner_user_id, list(bb.OPEN_STATUSES))
            if existing:
                row = await conn.fetchrow(
                    "UPDATE bot_builds SET functions = $2, updated_at = NOW() WHERE id = $1 RETURNING *",
                    existing["id"], clean)
            else:
                row = await conn.fetchrow(
                    "INSERT INTO bot_builds (owner_user_id, guild_id, clone_id, functions) VALUES ($1, $2, $3, $4) RETURNING *",
                    owner_user_id, guild_id, clone_id, clean)
    return dict(row)


async def list_orders(owner_user_id: int) -> List[Dict]:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM bot_builds WHERE owner_user_id = $1 ORDER BY created_at DESC LIMIT 20", owner_user_id)
    return [dict(r) for r in rows]


async def get_order(owner_user_id: int, build_id: int) -> Optional[Dict]:
    """One of THIS owner's orders (never someone else's)."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM bot_builds WHERE id = $1 AND owner_user_id = $2", int(build_id), int(owner_user_id))
    return dict(row) if row else None


async def set_github(owner_user_id: int, build_id: int, username: str) -> bool:
    """Changes where the repo invite goes. Only for orders that are paid or running, and only by their owner."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        res = await conn.execute(
            "UPDATE bot_builds SET github_username = $3, updated_at = NOW() WHERE id = $1 AND owner_user_id = $2 AND status = ANY($4::text[])",
            int(build_id), int(owner_user_id), username, [bb.PAID, bb.PROVISIONING, bb.ACTIVE])
    return res.endswith(" 1")

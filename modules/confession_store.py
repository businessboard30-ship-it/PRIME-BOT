# path: modules/confession_store.py

"""
Confession storage. Self-contained like modules/counting_store.py: it creates its own tables the first time it is used
(CREATE TABLE IF NOT EXISTS), so nothing in database.py has to change and no schema bump is needed.

  discord_confession_config   one row per server (+ clone): settings and the running confession number
  discord_confessions         every submission; author_id is kept ONLY so staff can ban by number, it is never shown
  discord_confession_posts    where each confession was posted (one row per server it reached), so it can be removed
  discord_confession_images   pictures of a confession: where in the storage channel each one is kept
  discord_confession_reports  one row per (confession, reporter)
  discord_confession_bans     people barred from confessing in a server
  discord_confession_usage    network confessions sent per person per UTC day
  discord_confession_nudge    one setup reminder per server, ever
"""

from __future__ import annotations

from typing import Dict, List, Optional

from database import get_pool

_ready = False

SETTING_FIELDS = (
    "enabled", "channel_id", "review_channel_id", "approval_on", "network_in", "network_out",
    "mod_role_id", "alert_role_id", "title", "color", "threads_on", "ping_on", "panel_message_id",
    "images_on", "spawn_on", "spawn_interval_minutes", "last_spawn_at", "panel_ver",
)


async def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_config (
                guild_id BIGINT NOT NULL,
                clone_id INTEGER,
                enabled BOOLEAN NOT NULL DEFAULT FALSE,
                channel_id BIGINT,
                review_channel_id BIGINT,
                approval_on BOOLEAN NOT NULL DEFAULT FALSE,
                network_in BOOLEAN NOT NULL DEFAULT FALSE,
                network_out BOOLEAN NOT NULL DEFAULT FALSE,
                mod_role_id BIGINT,
                alert_role_id BIGINT,
                title TEXT,
                color INTEGER,
                threads_on BOOLEAN NOT NULL DEFAULT FALSE,
                ping_on BOOLEAN NOT NULL DEFAULT FALSE,
                panel_message_id BIGINT,
                next_number BIGINT NOT NULL DEFAULT 1,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS discord_confession_config_guild_clone_key
            ON discord_confession_config (guild_id, COALESCE(clone_id, -1))
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confessions (
                id BIGSERIAL PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                clone_id INTEGER,
                number BIGINT NOT NULL,
                author_id BIGINT NOT NULL,
                content TEXT NOT NULL,
                network BOOLEAN NOT NULL DEFAULT FALSE,
                status TEXT NOT NULL DEFAULT 'posted',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS discord_confessions_guild_number
            ON discord_confessions (guild_id, number)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_posts (
                confession_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'post'
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS discord_confession_posts_conf
            ON discord_confession_posts (confession_id)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_reports (
                confession_id BIGINT NOT NULL,
                reporter_id BIGINT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (confession_id, reporter_id)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_bans (
                guild_id BIGINT NOT NULL,
                clone_id INTEGER,
                user_id BIGINT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS discord_confession_bans_key
            ON discord_confession_bans (guild_id, COALESCE(clone_id, -1), user_id)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_usage (
                user_id BIGINT NOT NULL,
                day TEXT NOT NULL,
                sent INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_nudge (
                guild_id BIGINT NOT NULL,
                clone_key BIGINT NOT NULL DEFAULT -1,
                nudged_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (guild_id, clone_key)
            )
        """)
        # added after the first release: safe to run on every start
        await conn.execute("ALTER TABLE discord_confession_config ADD COLUMN IF NOT EXISTS images_on BOOLEAN NOT NULL DEFAULT TRUE")
        await conn.execute("ALTER TABLE discord_confession_config ADD COLUMN IF NOT EXISTS spawn_on BOOLEAN NOT NULL DEFAULT FALSE")
        await conn.execute("ALTER TABLE discord_confession_config ADD COLUMN IF NOT EXISTS spawn_interval_minutes INTEGER NOT NULL DEFAULT 360")
        await conn.execute("ALTER TABLE discord_confession_config ADD COLUMN IF NOT EXISTS last_spawn_at TIMESTAMPTZ")
        await conn.execute("ALTER TABLE discord_confessions ADD COLUMN IF NOT EXISTS spawned_at TIMESTAMPTZ")
        await conn.execute("ALTER TABLE discord_confession_config ADD COLUMN IF NOT EXISTS panel_ver INTEGER NOT NULL DEFAULT 0")
        # confessions no longer need approval: switch it off everywhere (old pending ones can still be decided)
        await conn.execute("UPDATE discord_confession_config SET approval_on = FALSE WHERE approval_on")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discord_confession_images (
                confession_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                clone_id INTEGER,
                idx INTEGER NOT NULL,
                ext TEXT NOT NULL,
                channel_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL,
                PRIMARY KEY (confession_id, idx)
            )
        """)
    _ready = True


def defaults(guild_id: int, clone_id: Optional[int]) -> Dict:
    return {"guild_id": guild_id, "clone_id": clone_id, "enabled": False, "channel_id": None,
            "review_channel_id": None, "approval_on": False, "network_in": False, "network_out": False,
            "mod_role_id": None, "alert_role_id": None, "title": None, "color": None, "threads_on": False,
            "ping_on": False, "panel_message_id": None, "next_number": 1, "images_on": True,
            "spawn_on": False, "spawn_interval_minutes": 360, "last_spawn_at": None, "panel_ver": 0}


# ── config ───────────────────────────────────────────────────────────────

async def get_config(guild_id: int, clone_id: Optional[int] = None) -> Dict:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM discord_confession_config WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2",
            guild_id, clone_id)
    return dict(row) if row else defaults(guild_id, clone_id)


async def set_config(guild_id: int, clone_id: Optional[int] = None, **fields) -> Dict:
    """Upsert only the settings passed. Pass None explicitly to clear a nullable setting."""
    unknown = set(fields) - set(SETTING_FIELDS)
    if unknown:
        raise ValueError(f"unknown confession setting(s): {sorted(unknown)}")
    if not fields:
        return await get_config(guild_id, clone_id)
    await ensure_tables()
    cols = list(fields)
    marks = ", ".join(f"${i + 3}" for i in range(len(cols)))
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            INSERT INTO discord_confession_config (guild_id, clone_id, {", ".join(cols)}) VALUES ($1, $2, {marks})
            ON CONFLICT (guild_id, (COALESCE(clone_id, -1))) DO UPDATE SET {sets}, updated_at = NOW()
            RETURNING *
            """,
            guild_id, clone_id, *[fields[c] for c in cols])
    return dict(row)


async def next_number(guild_id: int, clone_id: Optional[int] = None) -> int:
    """Hands out the next confession number for a server. Atomic: two people confessing at once never share one."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO discord_confession_config (guild_id, clone_id, next_number) VALUES ($1, $2, 2)
            ON CONFLICT (guild_id, (COALESCE(clone_id, -1)))
            DO UPDATE SET next_number = discord_confession_config.next_number + 1, updated_at = NOW()
            RETURNING next_number - 1 AS number
            """,
            guild_id, clone_id)
    return int(row["number"])


async def network_targets(clone_id: Optional[int] = None) -> List[Dict]:
    """Every server that turned the confession channel on and agreed to receive network confessions."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM discord_confession_config
            WHERE enabled AND network_in AND channel_id IS NOT NULL AND clone_id IS NOT DISTINCT FROM $1
            """, clone_id)
    return [dict(r) for r in rows]


# ── confessions ──────────────────────────────────────────────────────────

async def add_confession(guild_id: int, clone_id: Optional[int], number: int, author_id: int, content: str,
                         network: bool, status: str) -> int:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        return int(await conn.fetchval(
            """
            INSERT INTO discord_confessions (guild_id, clone_id, number, author_id, content, network, status)
            VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id
            """, guild_id, clone_id, number, author_id, content, network, status))


async def get_confession(confession_id: int) -> Optional[Dict]:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM discord_confessions WHERE id = $1", int(confession_id))
    return dict(row) if row else None


async def find_by_number(guild_id: int, clone_id: Optional[int], number: int) -> Optional[Dict]:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT * FROM discord_confessions
            WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 AND number = $3
            ORDER BY id DESC LIMIT 1
            """, guild_id, clone_id, int(number))
    return dict(row) if row else None


async def set_status(confession_id: int, status: str) -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE discord_confessions SET status = $2 WHERE id = $1", int(confession_id), status)


async def claim_pending(confession_id: int, new_status: str) -> bool:
    """Moves a pending confession to new_status. True for exactly one caller, so two staff pressing Approve together
    can never post it twice."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "UPDATE discord_confessions SET status = $2 WHERE id = $1 AND status = 'pending' RETURNING 1",
            int(confession_id), new_status)
    return bool(got)


async def add_post(confession_id: int, guild_id: int, channel_id: int, message_id: int, kind: str = "post") -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO discord_confession_posts (confession_id, guild_id, channel_id, message_id, kind) "
            "VALUES ($1, $2, $3, $4, $5)", int(confession_id), guild_id, channel_id, message_id, kind)


async def posts_of(confession_id: int, kind: Optional[str] = None) -> List[Dict]:
    """Every posted copy of a confession (the normal post, its network copies and its throwback spawns). Pass kind to
    narrow it; the review-queue message is kind 'review' and is only returned when asked for."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        if kind is None:
            rows = await conn.fetch(
                "SELECT * FROM discord_confession_posts WHERE confession_id = $1 AND kind <> 'review'",
                int(confession_id))
        else:
            rows = await conn.fetch(
                "SELECT * FROM discord_confession_posts WHERE confession_id = $1 AND kind = $2",
                int(confession_id), kind)
    return [dict(r) for r in rows]


# ── pictures ─────────────────────────────────────────────────────────────

async def add_image(confession_id: int, guild_id: int, clone_id: Optional[int], idx: int, ext: str,
                    channel_id: int, message_id: int) -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO discord_confession_images (confession_id, guild_id, clone_id, idx, ext, channel_id, message_id) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (confession_id, idx) DO NOTHING",
            int(confession_id), guild_id, clone_id, int(idx), ext, channel_id, message_id)


async def images_of(confession_id: int) -> List[Dict]:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM discord_confession_images WHERE confession_id = $1 ORDER BY idx", int(confession_id))
    return [dict(r) for r in rows]


async def forget_images(confession_id: int) -> List[Dict]:
    """Deletes the picture rows and returns them, so the caller can delete the stored copies too."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "DELETE FROM discord_confession_images WHERE confession_id = $1 RETURNING *", int(confession_id))
    return [dict(r) for r in rows]


# ── throwback spawns ─────────────────────────────────────────────────────

async def due_spawns(clone_id: Optional[int] = None) -> List[Dict]:
    """Servers whose spawn interval has passed. Turning spawns on stamps last_spawn_at, so a server is never due at once."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM discord_confession_config
            WHERE enabled AND spawn_on AND channel_id IS NOT NULL AND clone_id IS NOT DISTINCT FROM $1
              AND (last_spawn_at IS NULL
                   OR last_spawn_at + (spawn_interval_minutes * INTERVAL '1 minute') <= NOW())
            """, clone_id)
    return [dict(r) for r in rows]


async def pick_spawn(guild_id: int, clone_id: Optional[int] = None, min_age_minutes: int = 60) -> Optional[Dict]:
    """Claims the confession to re-post: the one that hasn't spawned for the longest time (never-spawned first), random among
    ties, so the archive cycles through everything before repeating. The claim stamps spawned_at in the same statement
    (row-locked, SKIP LOCKED), so two passes or processes can never pick the same confession, and the one that spawned
    last is never picked again straight away, even when it is the only one. The row returned carries prev_spawned_at;
    pass it to release_spawn if the post fails."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            WITH pick AS (
                SELECT id, spawned_at AS prev_spawned_at FROM discord_confessions
                WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 AND status = 'posted'
                  AND created_at <= NOW() - ($3 * INTERVAL '1 minute')
                  AND (spawned_at IS NULL
                       OR spawned_at < (SELECT MAX(spawned_at) FROM discord_confessions
                                        WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2))
                ORDER BY spawned_at ASC NULLS FIRST, RANDOM() LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE discord_confessions c SET spawned_at = NOW()
            FROM pick WHERE c.id = pick.id
            RETURNING c.*, pick.prev_spawned_at
            """, guild_id, clone_id, int(min_age_minutes))
    return dict(row) if row else None


async def release_spawn(confession_id: int, prev_spawned_at) -> None:
    """Undoes a pick_spawn claim when the post couldn't be sent, so that confession isn't skipped for a whole cycle."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE discord_confessions SET spawned_at = $2 WHERE id = $1", int(confession_id), prev_spawned_at)


async def pick_pull(guild_id: int, clone_id: Optional[int] = None, scope: str = "server",
                    exclude_ids=()) -> Optional[Dict]:
    """A random posted confession for the Pull buttons. scope 'server' = this server's own archive; 'network' = a
    confession other servers sent to the network (never this server's own). exclude_ids are the ones pulled recently."""
    await ensure_tables()
    pool = await get_pool()
    ex = [int(i) for i in exclude_ids]
    async with pool.acquire() as conn:
        if scope == "network":
            row = await conn.fetchrow(
                """
                SELECT * FROM discord_confessions
                WHERE guild_id <> $1 AND clone_id IS NOT DISTINCT FROM $2 AND status = 'posted' AND network
                  AND NOT (id = ANY($3::bigint[]))
                ORDER BY RANDOM() LIMIT 1
                """, guild_id, clone_id, ex)
        else:
            row = await conn.fetchrow(
                """
                SELECT * FROM discord_confessions
                WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 AND status = 'posted'
                  AND NOT (id = ANY($3::bigint[]))
                ORDER BY RANDOM() LIMIT 1
                """, guild_id, clone_id, ex)
    return dict(row) if row else None


async def panels_to_refresh(clone_id: Optional[int], version: int, limit: int = 30) -> List[Dict]:
    """Servers whose posted panel was drawn by an older version of the panel: the bot edits it in place."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM discord_confession_config
            WHERE enabled AND channel_id IS NOT NULL AND panel_message_id IS NOT NULL AND panel_ver < $2
              AND clone_id IS NOT DISTINCT FROM $1
            ORDER BY updated_at DESC LIMIT $3
            """, clone_id, int(version), int(limit))
    return [dict(r) for r in rows]


async def mark_spawned(confession_id: int) -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE discord_confessions SET spawned_at = NOW() WHERE id = $1", int(confession_id))


# ── reports ──────────────────────────────────────────────────────────────

async def add_report(confession_id: int, reporter_id: int) -> Optional[int]:
    """Records one report. Returns how many different people have reported it, or None if this person already did."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "INSERT INTO discord_confession_reports (confession_id, reporter_id) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING RETURNING 1", int(confession_id), int(reporter_id))
        if not got:
            return None
        return int(await conn.fetchval(
            "SELECT COUNT(*) FROM discord_confession_reports WHERE confession_id = $1", int(confession_id)))


# ── bans ─────────────────────────────────────────────────────────────────

async def ban(guild_id: int, clone_id: Optional[int], user_id: int) -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO discord_confession_bans (guild_id, clone_id, user_id) VALUES ($1, $2, $3) "
            "ON CONFLICT DO NOTHING", guild_id, clone_id, int(user_id))


async def unban(guild_id: int, clone_id: Optional[int], user_id: int) -> bool:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "DELETE FROM discord_confession_bans WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 "
            "AND user_id = $3 RETURNING 1", guild_id, clone_id, int(user_id))
    return bool(got)


async def is_banned(guild_id: int, clone_id: Optional[int], user_id: int) -> bool:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "SELECT 1 FROM discord_confession_bans WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 "
            "AND user_id = $3", guild_id, clone_id, int(user_id))
    return bool(got)


# ── daily network usage ──────────────────────────────────────────────────

async def network_used(user_id: int, day: str) -> int:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        return int(await conn.fetchval(
            "SELECT sent FROM discord_confession_usage WHERE user_id = $1 AND day = $2", int(user_id), day) or 0)


async def claim_network_slot(user_id: int, day: str, limit: Optional[int]) -> bool:
    """Counts one network confession for today. With a limit, it only counts (and returns True) while the person is
    under it, atomically, so two quick submissions can't both slip through. limit None = unlimited, still counted."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        if limit is None:
            await conn.execute(
                "INSERT INTO discord_confession_usage (user_id, day, sent) VALUES ($1, $2, 1) "
                "ON CONFLICT (user_id, day) DO UPDATE SET sent = discord_confession_usage.sent + 1",
                int(user_id), day)
            return True
        got = await conn.fetchval(
            """
            INSERT INTO discord_confession_usage (user_id, day, sent) VALUES ($1, $2, 1)
            ON CONFLICT (user_id, day) DO UPDATE SET sent = discord_confession_usage.sent + 1
            WHERE discord_confession_usage.sent < $3
            RETURNING 1
            """, int(user_id), day, int(limit))
    return bool(got)


async def release_network_slot(user_id: int, day: str) -> None:
    """Gives a slot back when the confession was refused after it was counted."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE discord_confession_usage SET sent = GREATEST(sent - 1, 0) WHERE user_id = $1 AND day = $2",
            int(user_id), day)


async def prune_usage(keep_days: str) -> None:
    """Drops usage rows older than the given UTC day string (YYYY-MM-DD)."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM discord_confession_usage WHERE day < $1", keep_days)


# ── one-time setup reminder ──────────────────────────────────────────────

def _key(clone_id) -> int:
    return -1 if clone_id is None else int(clone_id)


async def nudged_guild_ids(clone_id: Optional[int] = None) -> set:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT guild_id FROM discord_confession_nudge WHERE clone_key = $1", _key(clone_id))
    return {int(r["guild_id"]) for r in rows}


async def claim_nudge(guild_id: int, clone_id: Optional[int] = None) -> bool:
    """True for exactly one caller per server, ever: the row is the claim."""
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "INSERT INTO discord_confession_nudge (guild_id, clone_key) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING RETURNING 1", int(guild_id), _key(clone_id))
    return bool(got)


async def release_nudge(guild_id: int, clone_id: Optional[int] = None) -> None:
    await ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM discord_confession_nudge WHERE guild_id = $1 AND clone_key = $2",
                           int(guild_id), _key(clone_id))

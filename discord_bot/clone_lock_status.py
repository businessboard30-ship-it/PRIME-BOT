"""Which clone processes may be parked (stopped) because every server they serve is locked.

Authoritative sources (same ones modules/clone_redirect.py uses to enforce the lock at runtime):
  * clone lock       -> clone_lock_state.locked            (owner-set, per clone; a clone that is not locked is never parked)
  * served servers   -> discord_guilds (clone_id, left_at IS NULL)
  * paid servers     -> clone_moved_guilds.paid  (one-time "Keep this bot", written by clone_redirect.mark_paid
                        after VERIFIED payment) OR an unexpired discord_guild_subscriptions row for this clone
                        or the main bot (clone_id IS NULL), honouring config.PREMIUM_GRACE_DAYS
Nothing here writes to the database or marks anything unlocked.

Fail-safe: any error raises to the caller, which must treat it as "keep running".
"""
import logging
import os
from typing import Dict, Iterable, Optional, Set

logger = logging.getLogger("discord_bot.clone_lock_status")


def auto_stop_enabled() -> bool:
    """Opt-in (CLONE_MANAGER_STOP_LOCKED=1): stopping a clone also takes its in-Discord payment buttons offline."""
    return os.environ.get("CLONE_MANAGER_STOP_LOCKED", "").strip().lower() in ("1", "true", "yes", "on")


def _always_run_ids() -> Set[int]:
    ids = set()
    for part in os.environ.get("CLONE_MANAGER_ALWAYS_RUN_IDS", "").replace(",", " ").split():
        try:
            ids.add(int(part))
        except ValueError:
            logger.warning("CLONE_MANAGER_ALWAYS_RUN_IDS: ignoring non-numeric entry %r", part)
    return ids


def decide_parkable(clone_id: int, *, locked: bool, owner_id: Optional[int], guild_ids: Set[int],
                    paid_guild_ids: Set[int], admin_ids: Iterable[int], always_run: Set[int],
                    linked_guild_ids: Optional[Set[int]] = None) -> bool:
    """Pure. True only when the clone is locked AND serves at least one server AND none of them has paid access.

    A locked clone with no servers stays up: a brand-new server's lock notice and payment buttons need it online.
    Clones owned by the project owner (config.DISCORD_CLONE_ADMIN_IDS) never park, so the owner exemption keeps working.
    """
    if clone_id in always_run or (owner_id is not None and int(owner_id) in set(admin_ids)):
        return False
    if not locked or not guild_ids:
        return False
    if guild_ids & paid_guild_ids:
        return False
    # Only park once every server's lock notice carries the web checkout link, so payment still works while parked.
    return linked_guild_ids is not None and guild_ids <= linked_guild_ids


async def find_parkable_clones(clone_ids: Iterable[int]) -> Set[int]:
    """Clone ids that may be stopped right now. Raises on ANY database problem (caller keeps clones running).

    Cheap by design: one query for lock flags; the rest only run if at least one candidate clone is locked.
    """
    import config
    from database import get_pool

    from modules import keep_clone_link
    ids = sorted({int(c) for c in clone_ids})
    if not ids or keep_clone_link.checkout_url(1, 1) is None:   # no link secret configured: never park
        return set()
    import gumroad_autocreate as _auto
    await _auto.load_runtime()
    if not _auto.link_for("keep_clone"):                          # no Gumroad product for the web checkout: never park
        return set()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS clone_lock_state (clone_id INTEGER PRIMARY KEY, "
            "locked BOOLEAN NOT NULL DEFAULT FALSE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_by BIGINT)")
        locked_ids = {r["clone_id"] for r in await conn.fetch(
            "SELECT clone_id FROM clone_lock_state WHERE locked AND clone_id = ANY($1::int[])", ids)}
        if not locked_ids:
            return set()
        lk = sorted(locked_ids)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS clone_moved_guilds (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
            "paid BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (guild_id, clone_id))")
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS clone_lock_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
            "sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id))")
        await conn.execute("ALTER TABLE clone_lock_notices ADD COLUMN IF NOT EXISTS linked BOOLEAN NOT NULL DEFAULT FALSE")
        linked: Dict[int, Set[int]] = {c: set() for c in lk}
        for r in await conn.fetch(
                "SELECT clone_id, guild_id FROM clone_lock_notices WHERE linked AND clone_id = ANY($1::int[])", lk):
            linked[r["clone_id"]].add(r["guild_id"])
        owners = {r["clone_id"]: r["owner_id"] for r in await conn.fetch(
            "SELECT clone_id, owner_id FROM discord_cloned_bots WHERE clone_id = ANY($1::int[])", lk)}
        guilds: Dict[int, Set[int]] = {c: set() for c in lk}
        for r in await conn.fetch(
                "SELECT DISTINCT clone_id, guild_id FROM discord_guilds "
                "WHERE clone_id = ANY($1::int[]) AND left_at IS NULL", lk):
            guilds[r["clone_id"]].add(r["guild_id"])
        paid: Dict[int, Set[int]] = {c: set() for c in lk}
        for r in await conn.fetch(
                "SELECT clone_id, guild_id FROM clone_moved_guilds WHERE paid AND clone_id = ANY($1::int[])", lk):
            paid[r["clone_id"]].add(r["guild_id"])
        grace = int(getattr(config, "PREMIUM_GRACE_DAYS", 0) or 0)
        subs = await conn.fetch(
            "SELECT clone_id, guild_id FROM discord_guild_subscriptions "
            "WHERE (clone_id = ANY($1::int[]) OR clone_id IS NULL) AND expires_at + make_interval(days => $2) > NOW()",
            lk, grace)
        for r in subs:
            for c in ([r["clone_id"]] if r["clone_id"] is not None else lk):
                paid[c].add(r["guild_id"])

    admin_ids = getattr(config, "DISCORD_CLONE_ADMIN_IDS", set())
    always = _always_run_ids()
    return {c for c in lk if decide_parkable(
        c, locked=True, owner_id=owners.get(c), guild_ids=guilds[c], paid_guild_ids=paid[c],
        admin_ids=admin_ids, always_run=always, linked_guild_ids=linked[c])}

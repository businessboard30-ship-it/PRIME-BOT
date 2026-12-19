# path: modules/admin_clones.py
"""Owner clone management that needs no live bot process.

Used by the web owner area (api/dash_owner_ops.py). Everything here is database writes plus Discord REST
calls made with the CLONE'S OWN token, so the web service can do it. The running clones are started and
stopped by discord_bot/clone_manager.py, which polls discord_cloned_bots.status every
POLL_INTERVAL_SECONDS, so no owner_jobs queue is needed for this.

Secrets: the bot token is only ever passed in, validated, encrypted and stored. It is never returned,
logged or put in an audit row, and list_clones() does not select the token column at all.
"""
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

STOP_NOTE = "The clone supervisor shuts the process down within about a minute."
START_NOTE = "The clone supervisor brings it online within about a minute."


def _db():
    from database import db
    return db


async def _lock_table(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_lock_state (clone_id INTEGER PRIMARY KEY, "
        "locked BOOLEAN NOT NULL DEFAULT FALSE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
        "updated_by BIGINT)"
    )


async def _park_table(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_park_setting (clone_id INTEGER PRIMARY KEY, "
        "enabled BOOLEAN NOT NULL DEFAULT FALSE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_by BIGINT)")


async def set_park(clone_id: int, enabled: bool, actor_id: int) -> Optional[str]:
    """Per-clone Park switch (owner dashboard). On = the supervisor stops this clone's process while every server it
    serves is locked and unpaid, and restarts it when one pays. The clone record stays active."""
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        if not await conn.fetchval("SELECT 1 FROM discord_cloned_bots WHERE clone_id = $1", clone_id):
            return "No clone with that id."
        await _park_table(conn)
        await conn.execute(
            "INSERT INTO clone_park_setting (clone_id, enabled, updated_by) VALUES ($1, $2, $3) "
            "ON CONFLICT (clone_id) DO UPDATE SET enabled = EXCLUDED.enabled, updated_by = EXCLUDED.updated_by, updated_at = NOW()",
            clone_id, bool(enabled), actor_id)
    return None


async def list_clones(limit: int = 100) -> List[Dict[str, Any]]:
    """Every clone, newest first. Never selects bot_token_encrypted or custom_data."""
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        await _lock_table(conn)
        await _park_table(conn)
        rows = await conn.fetch(
            "SELECT c.clone_id, c.owner_id, c.bot_user_id, c.bot_username, c.application_id, c.status, "
            "c.last_heartbeat, c.created_at, c.parent_clone_id, COALESCE(l.locked, FALSE) AS locked, "
            "COALESCE(p.enabled, FALSE) AS park "
            "FROM discord_cloned_bots c LEFT JOIN clone_lock_state l ON l.clone_id = c.clone_id "
            "LEFT JOIN clone_park_setting p ON p.clone_id = c.clone_id "
            "ORDER BY c.clone_id DESC LIMIT $1", limit)
    return [dict(r) for r in rows]


async def set_locked(clone_id: int, locked: bool, actor_id: int) -> Optional[str]:
    """Lock/unlock a clone's use in every server without stopping its process."""
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM discord_cloned_bots WHERE clone_id = $1", clone_id)
        if not exists:
            return "No clone with that id."
        await _lock_table(conn)
        await conn.execute(
            "INSERT INTO clone_lock_state (clone_id, locked, updated_by) VALUES ($1, $2, $3) "
            "ON CONFLICT (clone_id) DO UPDATE SET locked = EXCLUDED.locked, "
            "updated_by = EXCLUDED.updated_by, updated_at = NOW()",
            clone_id, bool(locked), actor_id)
        if locked:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS clone_lock_notices (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                "sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (guild_id, clone_id))"
            )
            await conn.execute("DELETE FROM clone_lock_notices WHERE clone_id = $1", clone_id)
    return None


async def register_for_owner(token: str, owner_id: int) -> Dict[str, Any]:
    """Register another distinct bot token for this owner.

    Owners may register multiple clones. Each registration creates a new clone_id so every bot
    keeps its own independent token, settings and server data. Reusing an existing bot token is
    rejected by the shared token validator/database uniqueness rules rather than silently relinking
    an earlier clone.
    """
    from discord_clone_service import validate_bot_token, build_invite_url, set_default_install_params
    from utils.crypto import secret_manager
    db = _db()
    result = await validate_bot_token(token)
    if not result.get("ok"):
        return {"ok": False, "error": f"Couldn't validate that token: {result.get('error')}"}
    install = await set_default_install_params(token)
    if not install.get("ok"):
        logger.warning("owner clone register: couldn't set default install params for application %s",
                       result.get("application_id"))
    clone_id = await db.create_discord_clone(
        owner_id=owner_id, bot_token_encrypted=secret_manager.encrypt(token),
        bot_user_id=result["bot_user_id"], bot_username=result["bot_username"],
        application_id=result["application_id"], parent_clone_id=None)
    return {"ok": True, "clone_id": clone_id, "bot_username": result["bot_username"],
            "invite_url": build_invite_url(result["application_id"]), "note": START_NOTE}


async def relink(clone_id: int, owner_id: int, token: str) -> Dict[str, Any]:
    """Point an existing clone the caller owns at a new bot token; all its data stays."""
    from discord_clone_service import validate_bot_token, build_invite_url, set_default_install_params
    from utils.crypto import secret_manager
    db = _db()
    row = await db.get_discord_clone(clone_id)
    if not row or row.get("owner_id") != owner_id:
        return {"ok": False, "error": "You don't own a clone with that id."}
    result = await validate_bot_token(token)
    if not result.get("ok"):
        return {"ok": False, "error": f"Couldn't validate that token: {result.get('error')}"}
    install = await set_default_install_params(token)
    if not install.get("ok"):
        logger.warning("owner clone relink: couldn't set default install params for application %s",
                       result.get("application_id"))
    ok = await db.relink_discord_clone(
        clone_id=clone_id, owner_id=owner_id, bot_token_encrypted=secret_manager.encrypt(token),
        bot_user_id=result["bot_user_id"], bot_username=result["bot_username"],
        application_id=result["application_id"])
    if not ok:
        return {"ok": False, "error": "You don't own a clone with that id."}
    return {"ok": True, "clone_id": clone_id, "bot_username": result["bot_username"],
            "invite_url": build_invite_url(result["application_id"]), "note": START_NOTE}


async def stop(clone_id: int) -> Optional[str]:
    """Mark a clone inactive. Returns None on success or a short reason it was not done."""
    db = _db()
    row = await db.get_discord_clone(clone_id)
    if not row:
        return "No clone with that id."
    if row.get("status") != "active":
        return "That clone is already stopped."
    await db.set_discord_clone_status(clone_id, "inactive")
    return None

# path: modules/clone_takeover.py
"""
Clone Management (takeover plan, phases 1 and 2): a read-only overview of every clone, plus the owner's
*proposed* replacement.

Selecting a replacement is preparation only. Nothing in this module moves data, redirects commands, stops a
bot or approves a transfer, and no other code reads the selection to do so. Later phases add their own
explicit approvals. Metrics we do not collect are returned as None and shown as "unavailable".
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from modules import clone_transfer as ct

logger = logging.getLogger(__name__)


async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    # one row at most: the current proposal
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_replacement_selection (id SMALLINT PRIMARY KEY CHECK (id = 1), "
        "clone_id INTEGER NOT NULL, selected_by BIGINT NOT NULL, selected_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")


async def get_selection() -> Optional[Dict[str, Any]]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT clone_id, selected_by, selected_at FROM clone_replacement_selection WHERE id = 1")
    return dict(row) if row else None


async def set_selection(clone_id: Optional[int], by_user: int) -> None:
    """Store (or with None, clear) the proposal. Writes this one table and nothing else."""
    from modules import main_bot_guard as mb
    if clone_id is not None and mb.is_main(clone_id):
        raise ValueError(mb.MAIN_MSG)
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await _ensure_approvals(conn)
        cur = await conn.fetchval("SELECT clone_id FROM clone_replacement_selection WHERE id = 1")
        if cur is not None and cur != clone_id:
            # approvals belong to the clone they were given for; a different (or no) proposal starts clean
            await conn.execute("UPDATE clone_takeover_approvals SET enabled = FALSE WHERE enabled")
            await _log(conn, "approvals_reset", by_user, {"reason": "selection changed", "from": cur, "to": clone_id})
        await _log(conn, "selection_set" if clone_id is not None else "selection_cleared", by_user, {"clone_id": clone_id})
        if clone_id is None:
            await conn.execute("DELETE FROM clone_replacement_selection WHERE id = 1")
        else:
            await conn.execute(
                "INSERT INTO clone_replacement_selection (id, clone_id, selected_by) VALUES (1, $1, $2) "
                "ON CONFLICT (id) DO UPDATE SET clone_id = EXCLUDED.clone_id, selected_by = EXCLUDED.selected_by, "
                "selected_at = NOW()", clone_id, by_user)


def build_cards(rows: List[dict], health: Optional[List[dict]], selected: Optional[int],
                now: Optional[datetime] = None, retired: Optional[set] = None, retiring: Optional[set] = None) -> List[Dict[str, Any]]:
    """Pure: merge clone rows with server/member counts. health=None means the counts could not be read."""
    now = now or datetime.now(timezone.utc)
    by_id = {h["clone_id"]: h for h in (health or [])}
    out = []
    for r in rows:
        cid = r["clone_id"]
        h = by_id.get(cid)
        state = ct.classify_source(r, r.get("last_heartbeat"), now)
        is_selected = cid == selected
        warnings = []
        if state == ct.DOWN:
            warnings.append("No heartbeat in the last 20 minutes." if r.get("last_heartbeat") else "Has never sent a heartbeat.")
        if is_selected and state != ct.LIVE:
            warnings.append("Proposed replacement is not online.")
        out.append({
            "clone_id": cid,
            "bot_username": r.get("bot_username"),
            # the clone's published avatar, else Discord's default picture for that bot
            "avatar_url": r.get("avatar_url") or f"https://cdn.discordapp.com/embed/avatars/{(int(r.get('bot_user_id') or 0) >> 22) % 6}.png",
            "bot_user_id": None if r.get("bot_user_id") is None else str(r["bot_user_id"]),
            "application_id": None if r.get("application_id") is None else str(r["application_id"]),
            "status": r.get("status"),
            "state": "online" if state == ct.LIVE else "offline" if state == ct.DOWN else "stopped",
            "last_heartbeat": r.get("last_heartbeat"),
            "servers": None if h is None else int(h.get("servers") or 0),
            "members": None if h is None else int(h.get("members") or 0),
            "role": ("Proposed Replacement" if is_selected else "Retired" if cid in (retired or ()) else
                     "Retiring" if cid in (retiring or ()) else "Active Clone" if r.get("status") == "active" else "Stopped"),
            "eligible": r.get("status") == "active",
            "park": bool(r.get("park")),         # the dashboard's Park switch reads this
            "locked": bool(r.get("locked")),      # the dashboard's Lock/Unlock button and pill read this
            "warnings": warnings,
        })
    return out


async def overview(limit: int = 100) -> Dict[str, Any]:
    from database import db
    from modules import admin_clones as acl
    rows = await acl.list_clones(limit)
    try:
        health = await db.get_clone_health_rows()
    except Exception:
        logger.exception("[clone-takeover] server counts unavailable")
        health = None
    selection = await get_selection()
    try:
        approved = await ct.list_authorizations()
    except Exception:
        logger.exception("[clone-takeover] transfer approvals unavailable")
        approved = None
    try:
        async with (await _pool()).acquire() as conn:
            avatars = {r["clone_id"]: r["avatar_url"] for r in await conn.fetch("SELECT clone_id, avatar_url FROM discord_cloned_bots")}
    except Exception:
        logger.exception("[clone-takeover] avatars unavailable")
        avatars = {}
    rows = [{**r, "avatar_url": avatars.get(r["clone_id"])} for r in rows]
    retired, retiring = set(), set()
    try:
        from modules import clone_retirement as cr
        retired = await cr.retired_ids()
        pool = await _pool()
        async with pool.acquire() as conn:
            retiring = {r["from_clone"] for r in await conn.fetch(
                "SELECT DISTINCT from_clone FROM clone_takeover_servers") } if await conn.fetchval(
                "SELECT to_regclass('clone_takeover_servers') IS NOT NULL") else set()
    except Exception:
        logger.exception("[clone-takeover] retirement roles unavailable")
    return {
        "cards": build_cards(rows, health, selection["clone_id"] if selection else None, retired=retired, retiring=retiring),
        "selection": selection,
        "approved_transfers": approved,
        "takeover": await approval_view(),
    }


# ───────────────────────── phase 3: approval controls ─────────────────────────
# Seven separate switches, all OFF by default. Turning one on only records the owner's permission for the clone
# currently proposed; this module never executes anything. Later phases must call is_enabled() before acting.
# MAIN_BOT_PROTECTED: the main bot has no switch here at all (phase 9 adds a separate, double-confirmed path).

APPROVALS: Dict[str, Dict[str, str]] = {
    "replacement_mode": {"title": "Enable replacement mode",
                         "effect": "Marks the proposed clone as the replacement. Required before any other switch can be turned on. Moves nothing."},
    "command_redirect": {"title": "Enable command redirection on retiring clones",
                         "effect": "Slash commands on the other clones will reply that they are retiring and give the replacement's invite link."},
    "interaction_redirect": {"title": "Enable button and menu redirection",
                             "effect": "Old buttons, menus and modals on retiring clones will show the replacement message and invite link."},
    "server_transfer": {"title": "Enable server-by-server data transfer",
                        "effect": "Allows transferring a server's data to the replacement, one server at a time, each after its own plan is shown."},
    "auto_transfer_new": {"title": "Auto-transfer (no tapping)",
                          "effect": "When the new bot joins, the old one goes quiet in that server, moves its data, checks it and leaves. Needs server transfer and auto departure on too."},
    "auto_departure": {"title": "Enable automatic departure of old clones after verification",
                       "effect": "An old clone leaves a server by itself, only after that server's transfer is verified and the replacement is online."},
    "final_retirement": {"title": "Enable final retirement of old clones",
                         "effect": "Allows an old clone to be retired for good once all its servers are handled."},
}
PRECONDITION = "replacement_mode"


async def _ensure_approvals(conn) -> None:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_takeover_approvals (key TEXT PRIMARY KEY, enabled BOOLEAN NOT NULL DEFAULT FALSE, "
        "replacement_clone_id INTEGER, approved_by BIGINT, approved_at TIMESTAMPTZ)")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_takeover_control (id SMALLINT PRIMARY KEY CHECK (id = 1), paused BOOLEAN NOT NULL DEFAULT FALSE, "
        "changed_by BIGINT, changed_at TIMESTAMPTZ)")
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_takeover_events (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
        "kind TEXT NOT NULL, actor BIGINT, detail JSONB)")


async def _log(conn, kind: str, actor: Optional[int], detail: Optional[dict] = None) -> None:
    import json
    await conn.execute("INSERT INTO clone_takeover_events (kind, actor, detail) VALUES ($1, $2, $3::jsonb)",
                       kind, actor, json.dumps(detail or {}))


def usable(key: str, approvals: Dict[str, dict], selected: Optional[int], paused: bool) -> bool:
    """Pure gate every later phase must pass. Off unless: known key, paused is off, a replacement is proposed,
    replacement mode is on for that same clone, and this switch is on for that same clone."""
    if key not in APPROVALS or paused or selected is None:
        return False

    def on(k):
        a = approvals.get(k)
        return bool(a and a.get("enabled") and a.get("replacement_clone_id") == selected)
    return on(key) and (key == PRECONDITION or on(PRECONDITION))


def in_scope(clone_id, source) -> bool:
    """None means every clone; a number or list means only the selected source clone(s)."""
    if source is None:
        return True
    if isinstance(source, (list, tuple, set)):
        return clone_id in source
    return clone_id == source


async def _ensure_source(conn) -> None:
    # Keep the legacy single-source row readable for rollback compatibility,
    # while the new table supports an explicit multi-clone selection.
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_takeover_source (id SMALLINT PRIMARY KEY CHECK (id = 1), clone_id INTEGER NOT NULL)")
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_takeover_sources (clone_id INTEGER PRIMARY KEY)")
    await conn.execute(
        "INSERT INTO clone_takeover_sources (clone_id) SELECT clone_id FROM clone_takeover_source "
        "ON CONFLICT DO NOTHING"
    )


async def set_source(clone_ids, by_user: int) -> None:
    """Choose source clone(s); None means all. A change switches every approval off."""
    if clone_ids is None:
        chosen = None
    elif isinstance(clone_ids, int):
        chosen = [clone_ids]
    elif isinstance(clone_ids, (list, tuple, set)):
        chosen = sorted({int(x) for x in clone_ids if int(x) > 0})
        if not chosen:
            chosen = []
    else:
        raise ValueError("Choose one or more source clones, or all clones.")
    async with (await _pool()).acquire() as conn:
        await _ensure_approvals(conn)
        await _ensure_source(conn)
        await conn.execute("DELETE FROM clone_takeover_sources")
        await conn.execute("DELETE FROM clone_takeover_source WHERE id = 1")
        if chosen is None:
            pass
        elif len(chosen) == 1:
            await conn.execute("INSERT INTO clone_takeover_source (id, clone_id) VALUES (1, $1)", chosen[0])
            await conn.execute("INSERT INTO clone_takeover_sources (clone_id) VALUES ($1) ON CONFLICT DO NOTHING", chosen[0])
        else:
            for cid in chosen:
                await conn.execute("INSERT INTO clone_takeover_sources (clone_id) VALUES ($1) ON CONFLICT DO NOTHING", cid)
        await conn.execute("UPDATE clone_takeover_approvals SET enabled = FALSE WHERE enabled")
        await _log(conn, "approvals_reset", by_user, {"reason": "source changed", "source": chosen})


async def get_approval_state() -> Dict[str, Any]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await _ensure_approvals(conn)
        rows = await conn.fetch("SELECT key, enabled, replacement_clone_id, approved_by, approved_at FROM clone_takeover_approvals")
        paused = bool(await conn.fetchval("SELECT paused FROM clone_takeover_control WHERE id = 1"))
        sel = await conn.fetchval("SELECT clone_id FROM clone_replacement_selection WHERE id = 1")
        await _ensure_source(conn)
        sources = [r["clone_id"] for r in await conn.fetch("SELECT clone_id FROM clone_takeover_sources ORDER BY clone_id")]
        source = None if not sources else sources
    return {"approvals": {r["key"]: dict(r) for r in rows}, "paused": paused, "selected": sel, "source": source}


async def is_enabled(key: str) -> bool:
    st = await get_approval_state()
    return usable(key, st["approvals"], st["selected"], st["paused"])


async def approval_view() -> Dict[str, Any]:
    st = await get_approval_state()
    items = []
    for key, meta in APPROVALS.items():
        a = st["approvals"].get(key) or {}
        items.append({"key": key, "title": meta["title"], "effect": meta["effect"],
                      "enabled": bool(a.get("enabled")), "for_clone": a.get("replacement_clone_id"),
                      "approved_by": None if a.get("approved_by") is None else str(a["approved_by"]),
                      "approved_at": a.get("approved_at"),
                      "active": usable(key, st["approvals"], st["selected"], st["paused"])})
    return {"items": items, "paused": st["paused"], "selected": st["selected"], "source": st.get("source")}


async def set_approval(key: str, enabled: bool, by_user: int) -> str:
    """Turn one switch on or off. Returns "" on success or the reason it was refused. Never executes anything."""
    if key not in APPROVALS:
        return "Unknown approval."
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await _ensure_approvals(conn)
        sel = await conn.fetchval("SELECT clone_id FROM clone_replacement_selection WHERE id = 1")
        if enabled:
            if sel is None:
                return "Propose a replacement clone first."
            if key != PRECONDITION:
                on = await conn.fetchval("SELECT enabled AND replacement_clone_id = $1 FROM clone_takeover_approvals WHERE key = $2",
                                         sel, PRECONDITION)
                if not on:
                    return "Enable replacement mode for this clone first."
            await conn.execute(
                "INSERT INTO clone_takeover_approvals (key, enabled, replacement_clone_id, approved_by, approved_at) "
                "VALUES ($1, TRUE, $2, $3, NOW()) ON CONFLICT (key) DO UPDATE SET enabled = TRUE, "
                "replacement_clone_id = EXCLUDED.replacement_clone_id, approved_by = EXCLUDED.approved_by, approved_at = NOW()",
                key, sel, by_user)
        else:
            await conn.execute("UPDATE clone_takeover_approvals SET enabled = FALSE WHERE key = $1", key)
            if key == PRECONDITION:   # nothing may stay on without replacement mode
                await conn.execute("UPDATE clone_takeover_approvals SET enabled = FALSE WHERE enabled")
        # Automatic transfer and automatic departure are one owner-approved workflow.
        # Enabling auto-transfer also grants departure permission for this exact replacement;
        # disabling it revokes that permission. Departure still requires 100% verification.
        if key == "auto_transfer_new":
            await conn.execute(
                "INSERT INTO clone_takeover_approvals (key, enabled, replacement_clone_id, approved_by, approved_at) "
                "VALUES ('auto_departure', $1, $2, $3, NOW()) "
                "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled, "
                "replacement_clone_id = EXCLUDED.replacement_clone_id, approved_by = EXCLUDED.approved_by, approved_at = NOW()",
                bool(enabled), sel, by_user)
        await _log(conn, "approval_on" if enabled else "approval_off", by_user, {"key": key, "clone_id": sel})
    return ""


async def revoke_all(by_user: int) -> int:
    """Revoke replacement authorization: every switch off. Returns how many were on."""
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await _ensure_approvals(conn)
        n = await conn.fetchval("SELECT COUNT(*) FROM clone_takeover_approvals WHERE enabled")
        await conn.execute("UPDATE clone_takeover_approvals SET enabled = FALSE WHERE enabled")
        await _log(conn, "revoked_all", by_user, {"was_on": int(n or 0)})
    return int(n or 0)


async def set_paused(paused: bool, by_user: int) -> None:
    """Pause stops every approved operation from acting; resume only lifts the pause, it approves nothing new."""
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        await _ensure_approvals(conn)
        await conn.execute(
            "INSERT INTO clone_takeover_control (id, paused, changed_by, changed_at) VALUES (1, $1, $2, NOW()) "
            "ON CONFLICT (id) DO UPDATE SET paused = EXCLUDED.paused, changed_by = EXCLUDED.changed_by, changed_at = NOW()",
            paused, by_user)
        await _log(conn, "paused" if paused else "resumed", by_user)

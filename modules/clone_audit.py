# path: modules/clone_audit.py
"""
Clone takeover phase 8: the activity timeline. Read-only view over clone_takeover_events (written by modules/clone_takeover.py and
modules/clone_server_takeover.py): who approved what, which replacement was proposed, approvals reset/revoked, pause/resume,
transfer started / result / refused, departure ready / refused. Access is the owner dashboard only (api/dash_owner_ops.py).
Nothing here writes. Events we do not record (e.g. a bot actually leaving, cancelled operations) are simply absent, never invented.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

LABELS = {
    "selection_set": "Replacement proposed", "selection_cleared": "Proposal cleared",
    "approvals_reset": "All approvals switched off (proposal changed)", "approval_on": "Approval granted",
    "approval_off": "Approval withdrawn", "revoked_all": "All authorization revoked", "paused": "Operations paused",
    "resumed": "Pause lifted", "transfer_started": "Transfer started", "server_transfer": "Transfer finished",
    "transfer_refused": "Transfer refused", "transfer_error": "Transfer error",
    "main_auth_on": "Main-bot operation authorized (separate, time-limited)", "main_auth_off": "Main-bot authorization removed",
    "server_held": "Server transfer cancelled (on hold)", "server_released": "Server transfer resumed", "rolled_back": "Transfer rolled back",
    "clone_retired": "Clone retired", "clone_unretired": "Clone unretired", "clone_rejoined": "Departed clone rejoined", "rows_recovered": "Changed rows recovered",
    "backup_retention": "Backup retention changed", "backups_purged": "Expired backups purged", "retirement_refused": "Retirement refused",
    "left_server": "Old clone left the server", "departure_error": "Old clone could not leave",
    "pending_cancelled": "Pending operations cancelled", "departure_ready": "Marked ready for departure", "departure_refused": "Departure refused",
}


def describe(kind: str, detail: Optional[dict]) -> str:
    """Pure. One readable line for an event."""
    d = detail or {}
    base = LABELS.get(kind, kind)
    if kind in ("approval_on", "approval_off"):
        return f"{base}: {d.get('key')} for clone #{d.get('clone_id')}"
    if kind in ("selection_set",):
        return f"{base}: clone #{d.get('clone_id')}"
    if kind == "approvals_reset":
        return f"{base}: #{d.get('from')} to #{d.get('to')}"
    if kind in ("server_held", "server_released"):
        return f"{base}: server {d.get('guild_id')}, clone #{d.get('from')}"
    if kind == "rolled_back":
        return f"{base}: server {d.get('guild_id')}, clone #{d.get('to')} back to #{d.get('from')}, restored {d.get('restored')}, left {d.get('not_restored')}"
    if kind in ("clone_retired", "clone_unretired", "retirement_refused"):
        tail = f" ({d['why']})" if d.get("why") else ""
        return f"{base}: clone #{d.get('clone_id')}{tail}"
    if kind in ("left_server", "departure_error"):
        tail = f" ({d['why']})" if d.get("why") else ""
        return f"{base}: server {d.get('guild_id')}, clone #{d.get('from')}{tail}"
    if kind in ("transfer_started", "transfer_refused", "transfer_error", "departure_ready", "departure_refused"):
        tail = f" ({d['why']})" if d.get("why") else ""
        return f"{base}: server {d.get('guild_id')}, clone #{d.get('from')} to #{d.get('to')}{tail}"
    if kind == "server_transfer":
        return (f"{base}: server {d.get('guild_id')}, clone #{d.get('from')} to #{d.get('to')}, {d.get('status')}, "
                f"moved {d.get('moved')} of {d.get('planned')}, skipped {d.get('skipped')}, failed {d.get('failed')}")
    return base


def matches(ev: Dict[str, Any], kind: Optional[str] = None, clone: Optional[int] = None, guild: Optional[str] = None) -> bool:
    """Pure filter used by the API and the tests."""
    d = ev.get("detail") or {}
    if kind and ev["kind"] != kind:
        return False
    if clone is not None and clone not in (d.get("clone_id"), d.get("from"), d.get("to")):
        return False
    if guild and str(d.get("guild_id")) != str(guild):
        return False
    return True


async def timeline(limit: int = 200) -> List[Dict[str, Any]]:
    import json
    from modules import clone_server_takeover as sv
    from modules import clone_takeover as tk
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await tk._ensure_approvals(conn)
        rows = await conn.fetch("SELECT id, at, kind, actor, detail FROM clone_takeover_events ORDER BY id DESC LIMIT $1", limit)
    out = []
    for r in rows:
        d = r["detail"]
        d = json.loads(d) if isinstance(d, str) else (d or {})
        out.append({"id": r["id"], "at": r["at"], "kind": r["kind"], "label": LABELS.get(r["kind"], r["kind"]),
                    "text": describe(r["kind"], d), "actor": None if r["actor"] is None else str(r["actor"]), "detail": d})
    return out

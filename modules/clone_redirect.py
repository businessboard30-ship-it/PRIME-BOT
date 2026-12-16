# path: modules/clone_redirect.py
"""
Clone takeover phase 4: retiring clones point users at the replacement, but ONLY when the owner has switched the
matching dashboard approval on (modules/clone_takeover.py). Nothing here moves data or makes a bot leave.

Rules, all enforced in compute_state() (pure, unit tested):
  * the main bot (clone_id None) is never redirected;
  * the replacement itself is never redirected;
  * no redirect without an invite link for the replacement;
  * slash commands follow "command_redirect", buttons/menus/modals follow "interaction_redirect", separately;
  * paused, revoked, or a changed selection turn it off (tk.usable already covers all three).

The bot reads a small in-memory state refreshed every REFRESH_SECONDS, so a hot interaction never waits on the
database. If the refresh fails the last known state is KEPT only for STALE_SECONDS, then redirecting stops
(fail open for users: an outage never strands people on a broken redirect).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional

from modules import clone_takeover as tk

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 20
STALE_SECONDS = 120
OFF: Dict[str, Any] = {"commands": False, "interactions": False, "invite": None, "replacement": None}
_state: Dict[str, Any] = dict(OFF)
_at = 0.0


def invite_url(app_id) -> Optional[str]:
    if not app_id:
        return None
    return f"https://discord.com/oauth2/authorize?client_id={int(app_id)}&permissions=8&scope=bot+applications.commands"


def compute_state(my_clone_id: Optional[int], selected: Optional[int], approvals: Dict[str, dict],
                  paused: bool, repl_app_id) -> Dict[str, Any]:
    """Pure: what THIS bot should do right now."""
    if my_clone_id is None or selected is None or my_clone_id == selected:
        return dict(OFF)
    invite = invite_url(repl_app_id)
    if invite is None:
        return dict(OFF)
    commands = tk.usable("command_redirect", approvals, selected, paused)
    interactions = tk.usable("interaction_redirect", approvals, selected, paused)
    if not (commands or interactions):
        return dict(OFF)                       # nothing approved: no invite, no replacement, nothing to say
    return {"commands": commands, "interactions": interactions, "invite": invite, "replacement": selected}


def message(invite: str) -> str:
    return ("This bot is being retired and replaced by a new one. Please add the replacement to your server and "
            f"use it from now on: {invite}")


async def refresh(my_clone_id: Optional[int]) -> Dict[str, Any]:
    global _state, _at
    if my_clone_id is None:
        _state, _at = dict(OFF), time.monotonic()
        return _state
    st = await tk.get_approval_state()
    app_id = None
    if st["selected"] is not None:
        from database import db
        row = await db.get_discord_clone(st["selected"])
        app_id = (row or {}).get("application_id") or (row or {}).get("bot_user_id")
    _state = compute_state(my_clone_id, st["selected"], st["approvals"], st["paused"], app_id)
    _at = time.monotonic()
    return _state


def current(kind: str) -> Optional[str]:
    """Sync and cheap. Returns the redirect message for "commands" or "interactions", or None."""
    if time.monotonic() - _at > STALE_SECONDS:
        return None
    return message(_state["invite"]) if _state.get(kind) and _state.get("invite") else None


async def _loop(bot) -> None:
    while True:
        try:
            await refresh(getattr(bot, "clone_id", None))
        except Exception:
            logger.exception("[clone-redirect] refresh failed")
        await asyncio.sleep(REFRESH_SECONDS)


async def _reply(interaction, text: str) -> None:
    """Answer an old interaction at once with an ephemeral message; never raise."""
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(text, ephemeral=True)
    except Exception:
        logger.debug("[clone-redirect] reply failed", exc_info=True)


def install(bot) -> None:
    """Clones only. Starts the refresh loop and wraps button/menu/modal dispatch. Safe to call once."""
    if getattr(bot, "clone_id", None) is None or getattr(bot, "_clone_redirect_installed", False):
        return
    bot._clone_redirect_installed = True
    bot._clone_redirect_task = asyncio.create_task(_loop(bot))
    store = bot._connection._view_store
    for name in ("dispatch_view", "dispatch_modal"):
        orig = getattr(store, name)

        def make(orig):
            def wrapped(*args, **kwargs):
                interaction = args[-1]
                text = current("interactions")
                if text:
                    asyncio.get_running_loop().create_task(_reply(interaction, text))
                    return
                return orig(*args, **kwargs)
            return wrapped
        setattr(store, name, make(orig))

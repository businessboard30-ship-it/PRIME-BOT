# path: modules/bot_builder_jobs.py

"""
Phase 6 of "Build your own bot": activation and expiry jobs.

  paid -> provisioning -> active     the 6-hour target, with retries and a one-time "running late" alert to the owner
  active -> expired                  licence over: database login switched off, connections killed (managed bots only)
  expired -> data dropped            14 days after expiry the bot's database and role are removed for good
  reminders                          30 and 7 days before expiry, each sent once

The decisions are pure functions (next_action), so they are tested without a database. The side effects (build and hand over the
repo, DM the owner, switch the database off) are passed in as `Steps`, so this file never holds a token or a credential, and a
failing step just means the order is tried again later. Nothing here logs or stores a bot token or a database password.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Dict, List, Optional, Protocol

from modules import bot_builder as bb

logger = logging.getLogger(__name__)

GRACE_DAYS = 14
REMIND_DAYS = (30, 7)
MAX_ATTEMPTS = 8
RETRY_BASE_MINUTES = 5
RETRY_CAP_MINUTES = 60

ACTIVATE, LATE_ALERT, GIVE_UP_ALERT, REMIND_30, REMIND_7, EXPIRE, DROP = (
    "activate", "late_alert", "give_up_alert", "remind_30", "remind_7", "expire", "drop")


def retry_delay(attempts: int) -> timedelta:
    """Wait before the next try: 5, 10, 20, 40, then 60 minutes."""
    return timedelta(minutes=min(RETRY_BASE_MINUTES * (2 ** max(attempts - 1, 0)), RETRY_CAP_MINUTES))


def next_action(order: Dict, now: datetime) -> Optional[str]:
    """The single thing to do for this order right now, or None. `order` is a bot_builds row as a dict."""
    status = order["status"]
    expires = order.get("expires_at")
    if status in (bb.PAID, bb.PROVISIONING):
        attempts = int(order.get("activation_attempts") or 0)
        last = order.get("last_attempt_at")
        if attempts >= MAX_ATTEMPTS:
            return None if order.get("give_up_alerted_at") else GIVE_UP_ALERT
        late = order.get("activate_by") and now > order["activate_by"] and not order.get("late_alerted_at")
        if late:
            return LATE_ALERT                       # tell the owner first; the next sweep does the retry
        if last and now < last + retry_delay(attempts):
            return None
        return ACTIVATE
    if status == bb.ACTIVE and expires:
        if now >= expires:
            return EXPIRE
        left = expires - now
        if left <= timedelta(days=REMIND_DAYS[1]) and not order.get("reminded_7_at"):
            return REMIND_7
        if left <= timedelta(days=REMIND_DAYS[0]) and not order.get("reminded_30_at") and not order.get("reminded_7_at"):
            return REMIND_30
    if status == bb.EXPIRED and expires and order.get("db_mode") == "managed" and not order.get("data_dropped_at"):
        if now >= expires + timedelta(days=GRACE_DAYS):
            return DROP
    return None


@dataclass
class Steps:
    """Side effects, supplied by the caller. Each may raise; a raise is recorded and retried, never fatal."""
    activate: Callable[[Dict], Awaitable[Dict]]           # build + hand over the repo; returns {"repo_url": ...}
    notify: Callable[[Dict, str], Awaitable[None]]        # DM the owner: kind is one of the action names above
    disable_db: Callable[[Dict], Awaitable[None]]         # managed bots: role NOLOGIN + kill connections
    drop_db: Callable[[Dict], Awaitable[None]]            # managed bots: database and role removed
    alert_staff: Callable[[Dict, str], Awaitable[None]]   # tell the bot's operator about an order that needs a human


class Store(Protocol):
    async def due_orders(self, now: datetime) -> List[Dict]: ...
    async def claim_attempt(self, order_id: int, now: datetime) -> Optional[Dict]: ...
    async def mark_active(self, order_id: int, repo_url: str) -> bool: ...
    async def record_error(self, order_id: int, message: str) -> None: ...
    async def stamp(self, order_id: int, column: str, now: datetime) -> bool: ...
    async def mark_expired(self, order_id: int, now: datetime) -> bool: ...


_STAMPS = {LATE_ALERT: "late_alerted_at", GIVE_UP_ALERT: "give_up_alerted_at", REMIND_30: "reminded_30_at", REMIND_7: "reminded_7_at",
           DROP: "data_dropped_at"}


def _safe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


async def run_order(order: Dict, steps: Steps, store: Store, now: datetime) -> Optional[str]:
    """Does what next_action says for one order. Returns the action taken (or None). Never raises."""
    action = next_action(order, now)
    if not action:
        return None
    oid = order["id"]
    try:
        if action == ACTIVATE:
            claimed = await store.claim_attempt(oid, now)      # one worker only; also bumps the attempt counter
            if not claimed:
                return None
            result = await steps.activate(claimed)
            repo = (result or {}).get("repo_url")
            if not repo:
                raise RuntimeError("activation returned no repo_url")
            if await store.mark_active(oid, repo):
                await steps.notify({**claimed, **(result or {})}, ACTIVATE)   # result may carry a one-time database_url: DM it, never store it
        elif action in (LATE_ALERT, GIVE_UP_ALERT):
            if await store.stamp(oid, _STAMPS[action], now):
                await steps.alert_staff(order, action)
                await steps.notify(order, action)
        elif action in (REMIND_30, REMIND_7):
            # Stamp first: a failed DM is not retried every minute, and a seven-day reminder also covers the 30-day one.
            if await store.stamp(oid, _STAMPS[action], now):
                if action == REMIND_7:
                    await store.stamp(oid, _STAMPS[REMIND_30], now)
                await steps.notify(order, action)
        elif action == EXPIRE:
            if await store.mark_expired(oid, now):
                if order.get("db_mode") == "managed":
                    await steps.disable_db(order)
                await steps.notify(order, EXPIRE)
        elif action == DROP:
            await steps.drop_db(order)
            await store.stamp(oid, _STAMPS[DROP], now)
    except Exception as exc:                                    # noqa: BLE001 - one bad order must not stop the others
        logger.warning("[bot-builder] order %s action %s failed: %s", oid, action, _safe(exc))
        try:
            await store.record_error(oid, _safe(exc))
        except Exception:                                       # noqa: BLE001
            pass
    return action


async def run_once(steps: Steps, store: Store, now: Optional[datetime] = None) -> Dict[str, int]:
    """One sweep. Returns how many times each action ran, for the log and the owner panel."""
    now = now or datetime.now(timezone.utc)
    counts: Dict[str, int] = {}
    for order in await store.due_orders(now):
        done = await run_order(order, steps, store, now)
        if done:
            counts[done] = counts.get(done, 0) + 1
    return counts

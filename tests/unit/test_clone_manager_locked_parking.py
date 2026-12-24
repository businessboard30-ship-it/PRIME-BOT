"""Fully-locked clones are parked (process stopped) by the supervisor and restarted after verified payment."""
import asyncio
import subprocess
import sys

import pytest

from discord_bot import clone_lock_status as cls
from discord_bot import clone_manager as cm

OWNER = 1534574875274903562


class FakeConn:
    """Answers the exact queries find_parkable_clones makes from in-memory tables."""

    def __init__(self, db):
        self.db = db

    async def execute(self, *a, **k):
        return None

    async def fetch(self, q, *args):
        if self.db.get("down"):
            raise ConnectionError("database unavailable")
        if "FROM clone_lock_state" in q:
            # the real query joins clone_park_setting: only clones whose Park switch is ON can be candidates
            return [{"clone_id": c} for c in self.db["locked"] if c in self.db["park"] and c in args[0]]
        if "FROM discord_cloned_bots" in q:
            return [{"clone_id": c, "owner_id": o} for c, o in self.db["owners"].items() if c in args[0]]
        if "FROM discord_guilds" in q:
            return [{"clone_id": c, "guild_id": g} for c, gs in self.db["guilds"].items() if c in args[0] for g in gs]
        if "FROM clone_lock_notices" in q:
            return [{"clone_id": c, "guild_id": g} for c, gs in self.db["linked"].items() if c in args[0] for g in gs]
        if "FROM clone_moved_guilds" in q:
            return [{"clone_id": c, "guild_id": g} for c, gs in self.db["moved_paid"].items() if c in args[0] for g in gs]
        if "FROM discord_guild_subscriptions" in q:
            return [{"clone_id": c, "guild_id": g} for c, g in self.db["subs"]]
        raise AssertionError(q)


class FakePool:
    def __init__(self, db):
        self.db = db

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(self_):
                return FakeConn(pool.db)

            async def __aexit__(self_, *a):
                return False
        return Ctx()


@pytest.fixture
def db(monkeypatch):
    cls.reset_cache()
    state = {"locked": {2}, "owners": {2: 111, 3: 111, 4: OWNER}, "guilds": {2: {10, 11}, 3: {20}, 4: {30}},
             "moved_paid": {}, "subs": [], "down": False, "park": {2, 3, 4},
             "linked": {2: {10, 11}, 3: {20}, 4: {30}}}
    import database

    async def get_pool():
        return FakePool(state)
    monkeypatch.setattr(database, "get_pool", get_pool, raising=False)
    from modules import keep_clone_link as kl

    async def noop():
        return None
    monkeypatch.setattr(kl, "ensure_secret", noop)
    monkeypatch.setattr(kl, "_cached", "test-secret")
    monkeypatch.delenv("KEEP_CLONE_LINK_SECRET", raising=False)
    import gumroad_autocreate as auto

    async def no_reload(*a, **k):
        return None
    monkeypatch.setattr(auto, "load_runtime", no_reload)
    monkeypatch.setattr(auto, "link_for", lambda t: "https://gumroad.example/l/keep")
    return state


def parkable(*ids):
    return asyncio.run(cls.find_parkable_clones(ids))


def test_all_servers_locked_clone_is_parked(db):
    assert parkable(2, 3) == {2}


def test_one_paid_server_among_locked_keeps_clone_running(db):
    db["moved_paid"] = {2: {11}}                 # verified one-time unlock
    assert parkable(2) == set()
    db["moved_paid"] = {}
    db["subs"] = [(None, 10)]                    # active Premium (main-bot / any-clone subscription row)
    assert parkable(2) == set()


def test_pending_or_failed_payment_stays_locked(db):
    # Pending/failed checkouts live in payment logs only; nothing is written to clone_moved_guilds until
    # clone_redirect.mark_paid runs after verified confirmation, so the clone stays parked.
    db["moved_paid"] = {}
    db["subs"] = []
    assert parkable(2) == {2}


def test_database_unavailable_never_parks(db, monkeypatch):
    db["down"] = True
    with pytest.raises(ConnectionError):
        parkable(2)
    # and the supervisor treats that failure as "leave everything running"
    stopped = _run_reconcile(monkeypatch, active=[2], parked_result=ConnectionError("boom"), managed_running={2})
    assert stopped == []


def test_owner_owned_clone_is_not_parked(db):
    db["locked"] = {2, 3, 4}
    assert parkable(2, 3, 4) == {2, 3}           # clone 4 is owned by the project owner


def test_park_switch_off_means_never_parked(db):
    db["locked"] = {2, 3}
    db["park"] = {3}                             # only clone 3 has Park turned on in the dashboard
    assert parkable(2, 3) == {3}
    db["park"] = set()
    assert parkable(2, 3) == set()


def test_locked_clone_with_no_servers_stays_up_and_unlocked_clone_untouched(db):
    db["guilds"][2] = set()
    assert parkable(2) == set()
    db["guilds"][2] = {10}
    db["locked"] = set()
    assert parkable(2, 3) == set()


def test_not_parked_until_every_notice_has_the_web_link(db, monkeypatch):
    db["linked"] = {2: {10}}                      # guild 11's old notice has not been edited yet
    assert parkable(2) == set()
    db["linked"] = {2: {10, 11}}
    assert parkable(2) == {2}
    from modules import keep_clone_link as kl
    monkeypatch.setattr(kl, "_cached", None)
    assert parkable(2) == set()                   # no link secret -> no web checkout -> never park


def test_no_gumroad_product_means_never_park(db, monkeypatch):
    import gumroad_autocreate as auto
    monkeypatch.setattr(auto, "link_for", lambda t: "")
    assert parkable(2) == set()


def test_pure_decision_ignores_paid_guild_of_other_clone():
    assert cls.decide_parkable(2, locked=True, owner_id=1, guild_ids={1, 2}, paid_guild_ids={9},
                               admin_ids={OWNER}, always_run=set(), linked_guild_ids={1, 2})


def test_server_list_cached_but_unlock_is_immediate(db):
    assert parkable(2) == {2}
    db["guilds"][2] = {10, 11, 12}                 # served from cache until it expires
    assert parkable(2) == {2}
    db["moved_paid"] = {2: {11}}                   # payments are never cached
    assert parkable(2) == set()


def test_newly_parking_clone_rereads_server_list(db):
    db["linked"] = {2: {10}}
    assert parkable(2) == set()
    db["guilds"][2] = {10, 11, 12}                 # joined a server after the list was cached
    db["linked"] = {2: {10, 11}}
    assert parkable(2) == set()


# ---- supervisor wiring -------------------------------------------------------------------------------------------

def _run_reconcile(monkeypatch, active, parked_result, managed_running=(), managed=None, started=None):
    monkeypatch.setenv("CLONE_MANAGER_INCLUDE_IDS", "")
    monkeypatch.setenv("CLONE_MANAGER_EXCLUDE_IDS", "")
    stopped = []
    started = started if started is not None else []

    async def dupes():
        return []

    async def get_active():
        return [{"clone_id": c} for c in active]

    async def parkable_ids(ids):
        list(ids)
        if isinstance(parked_result, Exception):
            raise parked_result
        return set(parked_result)

    async def ready(*a, **k):
        return True

    class Fake:
        def __init__(self, clone_id, label=""):
            self.clone_id, self.backoff, self.next_restart_at = clone_id, 1, 0
            self.running = False
            self.process = None

        def is_running(self):
            return self.running

        def uptime(self):
            return 0

        def start(self):
            self.running = True
            started.append(self.clone_id)

        def stop(self):
            self.running = False
            stopped.append(self.clone_id)

    monkeypatch.setattr(cm.db, "get_duplicate_active_clone_tokens", dupes)
    monkeypatch.setattr(cm.db, "get_active_discord_clones", get_active)
    monkeypatch.setattr(cm._lock_status, "find_parkable_clones", parkable_ids)
    monkeypatch.setattr(cm, "_wait_for_clone_ready", ready)
    monkeypatch.setattr(cm, "ManagedClone", Fake)
    mg = managed if managed is not None else {}
    for c in managed_running:
        f = Fake(c)
        f.running = True
        mg[c] = f
    asyncio.run(cm._reconcile(mg))
    return stopped


def test_supervisor_stops_parked_clone_and_leaves_others_including_main(monkeypatch):
    managed, started = {}, []
    for c in (2, 3):
        pass
    stopped = _run_reconcile(monkeypatch, active=[2, 3], parked_result={2}, managed_running={2, 3}, managed=managed,
                             started=started)
    assert stopped == [2] and 3 in managed and 2 not in managed
    assert started == []                          # nothing re-spawned while still locked
    # the supervisor only ever manages discord_cloned_bots rows: the main bot (no clone row) is never touched


def test_confirmed_unlock_restarts_stopped_clone(monkeypatch):
    managed, started = {}, []
    _run_reconcile(monkeypatch, active=[2], parked_result={2}, managed=managed, started=started)
    assert started == [] and managed == {}        # parked, not spawned, no restart loop
    _run_reconcile(monkeypatch, active=[2], parked_result=set(), managed=managed, started=started)
    assert started == [2] and managed[2].running  # unlock confirmed -> next poll starts it, no Railway restart


# ---- processes ---------------------------------------------------------------------------------------------------

def test_stop_terminates_process_and_leaves_no_orphan():
    m = cm.ManagedClone(99, "t")
    m.process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pid = m.process.pid
    proc = m.process
    m.stop()
    assert proc.poll() is not None and m.process is None and not m.is_running()
    assert pid not in {p for p, _ in cm._iter_processes() if "time.sleep(60)" in _}


def test_supervisor_restart_kills_leftover_clone_processes(monkeypatch):
    killed = []
    monkeypatch.setattr(cm, "_iter_processes", lambda: iter([
        (4001, "python -m discord_bot.bot --clone-id 2"), (4002, "python -m discord_bot.bot")]))
    monkeypatch.setattr(cm.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)
    cm._kill_orphaned_clone_processes()
    assert killed == [4001]                       # clone orphan only; the main bot process is never matched

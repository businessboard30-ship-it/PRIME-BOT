import asyncio
from datetime import datetime, timedelta, timezone

from modules import bot_builder as bb
from modules import bot_builder_jobs as j

T0 = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def order(**kw):
    base = dict(id=1, status=bb.PAID, db_mode="managed", paid_at=T0, activate_by=T0 + timedelta(hours=6), expires_at=T0 + timedelta(days=730),
                activation_attempts=0, last_attempt_at=None)
    base.update(kw)
    return base


def test_paid_order_activates_then_backs_off():
    assert j.next_action(order(), T0) == j.ACTIVATE
    waiting = order(status=bb.PROVISIONING, activation_attempts=1, last_attempt_at=T0)
    assert j.next_action(waiting, T0 + timedelta(minutes=4)) is None
    assert j.next_action(waiting, T0 + timedelta(minutes=5)) == j.ACTIVATE


def test_late_alert_once_and_give_up_once():
    late = order(status=bb.PROVISIONING, activation_attempts=2, last_attempt_at=T0 + timedelta(hours=6, minutes=50))
    assert j.next_action(late, T0 + timedelta(hours=7)) == j.LATE_ALERT
    assert j.next_action({**late, "late_alerted_at": T0}, T0 + timedelta(hours=6, minutes=55)) is None
    assert j.next_action({**late, "late_alerted_at": T0}, T0 + timedelta(hours=7)) == j.ACTIVATE
    dead = order(status=bb.PROVISIONING, activation_attempts=j.MAX_ATTEMPTS, last_attempt_at=T0)
    assert j.next_action(dead, T0 + timedelta(days=1)) == j.GIVE_UP_ALERT
    assert j.next_action({**dead, "give_up_alerted_at": T0}, T0 + timedelta(days=1)) is None


def test_reminders_expiry_and_drop():
    exp = T0 + timedelta(days=100)
    act = order(status=bb.ACTIVE, expires_at=exp)
    assert j.next_action(act, exp - timedelta(days=31)) is None
    assert j.next_action(act, exp - timedelta(days=30)) == j.REMIND_30
    assert j.next_action({**act, "reminded_30_at": T0}, exp - timedelta(days=29)) is None
    assert j.next_action({**act, "reminded_30_at": T0}, exp - timedelta(days=7)) == j.REMIND_7
    assert j.next_action({**act, "reminded_7_at": T0}, exp - timedelta(days=2)) is None
    assert j.next_action(act, exp) == j.EXPIRE
    gone = order(status=bb.EXPIRED, expires_at=exp)
    assert j.next_action(gone, exp + timedelta(days=13)) is None
    assert j.next_action(gone, exp + timedelta(days=14)) == j.DROP
    assert j.next_action({**gone, "data_dropped_at": exp}, exp + timedelta(days=30)) is None
    assert j.next_action({**gone, "db_mode": "own"}, exp + timedelta(days=30)) is None


class FakeStore:
    def __init__(self, rows):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.errors = []

    async def due_orders(self, now):
        return [dict(r) for r in self.rows.values()]

    async def claim_attempt(self, oid, now):
        r = self.rows[oid]
        if r["status"] not in (bb.PAID, bb.PROVISIONING):
            return None
        r.update(status=bb.PROVISIONING, activation_attempts=r["activation_attempts"] + 1, last_attempt_at=now)
        return dict(r)

    async def mark_active(self, oid, url):
        self.rows[oid].update(status=bb.ACTIVE, repo_url=url)
        return True

    async def record_error(self, oid, msg):
        self.errors.append(msg)

    async def stamp(self, oid, col, now):
        if self.rows[oid].get(col):
            return False
        self.rows[oid][col] = now
        return True

    async def mark_expired(self, oid, now):
        self.rows[oid]["status"] = bb.EXPIRED
        return True


def make_steps(log, fail=False):
    async def activate(o):
        if fail:
            raise RuntimeError("github down")
        return {"repo_url": "https://github.com/x/y"}

    async def notify(o, kind): log.append(("notify", kind))
    async def disable_db(o): log.append(("disable", o["id"]))
    async def drop_db(o): log.append(("drop", o["id"]))
    async def alert(o, kind): log.append(("staff", kind))
    return j.Steps(activate, notify, disable_db, drop_db, alert)


def test_sweep_activates_once_and_repeat_sweep_does_nothing():
    log, store = [], FakeStore([order()])
    assert asyncio.run(j.run_once(make_steps(log), store, T0)) == {j.ACTIVATE: 1}
    assert store.rows[1]["status"] == bb.ACTIVE and ("notify", j.ACTIVATE) in log
    assert asyncio.run(j.run_once(make_steps(log), store, T0)) == {}


def test_failed_activation_is_recorded_and_retried_later():
    log, store = [], FakeStore([order()])
    asyncio.run(j.run_once(make_steps(log, fail=True), store, T0))
    assert store.rows[1]["status"] == bb.PROVISIONING and store.errors and "github down" in store.errors[0]
    assert asyncio.run(j.run_once(make_steps(log), store, T0 + timedelta(minutes=1))) == {}
    assert asyncio.run(j.run_once(make_steps(log), store, T0 + timedelta(minutes=6))) == {j.ACTIVATE: 1}


def test_expiry_switches_managed_db_off_but_not_own_db():
    exp = T0
    for mode, expect in (("managed", True), ("own", False)):
        log = []
        store = FakeStore([order(status=bb.ACTIVE, expires_at=exp, db_mode=mode)])
        asyncio.run(j.run_once(make_steps(log), store, exp))
        assert store.rows[1]["status"] == bb.EXPIRED
        assert (("disable", 1) in log) is expect

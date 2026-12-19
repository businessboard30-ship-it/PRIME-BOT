"""A bot logged in twice (two hosts, same token) is detected and the owner is DMed once; a single copy is silent."""
import asyncio
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import config
from modules import duplicate_instance as di


def run(c):
    return asyncio.run(c)


class DB:
    def __init__(self, others=()):
        self.rows = {}
        for n, o in enumerate(others):
            self.rows[o["instance_id"]] = o
        self.claims = 0
        self.can_claim = True
        self.upserts = []

    async def upsert_bot_instance(self, key, iid, service, host, pid):
        self.upserts.append((key, iid))
        self.rows[iid] = {"instance_id": iid, "service": service, "host": host, "pid": pid, "started_at": datetime.now(timezone.utc) - timedelta(hours=3),
                          "last_seen": datetime.now(timezone.utc)}

    async def remove_bot_instance(self, key, iid):
        self.rows.pop(iid, None)

    async def live_bot_instances(self, key, window):
        return list(self.rows.values())

    async def claim_duplicate_alert(self, key, interval):
        self.claims += 1
        return self.can_claim


class User:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


class Bot:
    def __init__(self, clone_id=None):
        self.clone_id = clone_id
        self.user = User()

    def get_user(self, uid):
        return self.user

    async def fetch_user(self, uid):
        return self.user


OTHER = {"instance_id": "ffff0000", "service": "clone-service", "host": "abc", "pid": 7, "started_at": datetime.now(timezone.utc) - timedelta(days=2),
         "last_seen": datetime.now(timezone.utc) - timedelta(minutes=1)}


@pytest.fixture(autouse=True)
def _fresh_memory(monkeypatch):
    monkeypatch.setenv("DUPLICATE_ALERT_DM", "1")      # the DM is off unless this is set; most tests exercise the DM itself
    di._seen.clear()
    yield
    di._seen.clear()


def two_beats(bot, db):
    """Two heartbeats 5 minutes apart in which the other copy ALSO beat again (a real duplicate). Returns the second result."""
    run(di.check(bot, db))
    for r in db.rows.values():
        if r["instance_id"] != di.INSTANCE_ID:
            r["last_seen"] = r["last_seen"] + timedelta(minutes=5)
    return run(di.check(bot, db))


def test_a_single_copy_records_itself_and_stays_silent():
    db, bot = DB(), Bot(12)
    assert two_beats(bot, db) is False and db.claims == 0 and bot.user.sent == []
    assert db.upserts == [(12, di.INSTANCE_ID)] * 2


def test_a_second_live_copy_dms_the_owner_with_where_each_runs():
    db, bot = DB([OTHER]), Bot(12)
    assert two_beats(bot, db) is True
    (msg,) = bot.user.sent
    assert "Clone #12 is running 2 times" in msg and "clone-service" in msg and "ffff0000" in msg and di.INSTANCE_ID in msg
    assert "CLONE_MANAGER_EXCLUDE_IDS" in msg and "`12`" in msg and len(msg) <= 2000   # different services: manager advice


def test_the_dm_is_off_by_default_so_nobody_is_messaged(monkeypatch):
    monkeypatch.delenv("DUPLICATE_ALERT_DM", raising=False)
    db, bot = DB([OTHER]), Bot(12)
    assert two_beats(bot, db) is False and bot.user.sent == []


def test_the_alert_is_rate_limited_across_copies():
    db, bot = DB([OTHER]), Bot(12)
    db.can_claim = False                                   # another copy (or an earlier beat) already told the owner
    assert two_beats(bot, db) is False and bot.user.sent == [] and db.claims == 1


def test_main_bot_uses_key_zero_and_its_own_advice():
    db, bot = DB([OTHER]), Bot(None)
    two_beats(bot, db)
    assert db.upserts[0][0] == 0 and "The main bot is running 2 times" in bot.user.sent[0] and "1 replica" in bot.user.sent[0]


def test_dm_failures_never_break_the_bot():
    class Closed(Bot):
        async def fetch_user(self, uid):
            raise RuntimeError("closed DMs")

        def get_user(self, uid):
            return None
    assert two_beats(Closed(5), DB([OTHER])) is False

    class Boom(DB):
        async def upsert_bot_instance(self, *a):
            raise RuntimeError("db down")
    assert run(di.check(Bot(5), Boom())) is False


def test_the_owner_is_the_dashboard_owner_set():
    assert config.DASH_OWNER_IDS and config.DISCORD_CLONE_ADMIN_IDS <= config.DASH_OWNER_IDS


def test_wired_into_login_and_the_heartbeat_and_schema():
    src = Path("discord_bot/bot.py").read_text(encoding="utf-8")
    assert src.count("duplicate_instance.check(self, db") == 2 and "check(self, db, alert=False)" in src and "instance_id = duplicate_instance.INSTANCE_ID" in src
    sql = Path("database/migrations/108_bot_instances.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS bot_instances" in sql and "CREATE TABLE IF NOT EXISTS bot_instance_alerts" in sql
    assert "DROP" not in sql.upper() and "DELETE" not in sql.upper()


def test_same_service_on_two_replicas_gets_replica_advice_not_manager_advice(monkeypatch):
    a = dict(OTHER, instance_id="a1", service="honey pot bot", host="host-1")
    db, bot = DB([a]), Bot(13)
    monkeypatch.setattr(di, "host_info", lambda: {"service": "honey pot bot", "host": "host-2", "pid": 1})
    two_beats(bot, db)
    msg = bot.user.sent[0]
    assert "SAME service" in msg and "Replicas to **1**" in msg and "CLONE_MANAGER_EXCLUDE_IDS" not in msg


def test_login_time_call_only_records_so_a_redeploy_never_alerts():
    db, bot = DB([OTHER]), Bot(12)
    assert run(di.check(bot, db, alert=False)) is False and bot.user.sent == [] and db.claims == 0 and db.upserts == [(12, di.INSTANCE_ID)]


def test_a_redeploy_overlap_never_alerts_even_across_many_beats():
    """The old copy is seen once or twice during the overlap, then stops beating (its last_seen never advances again) -> silence."""
    db, bot = DB([OTHER]), Bot(12)
    for _ in range(4):
        assert run(di.check(bot, db)) is False                 # same last_seen every time: it is not beating any more
    assert bot.user.sent == [] and db.claims == 0


def test_a_single_sighting_is_never_enough():
    db, bot = DB([OTHER]), Bot(12)
    assert run(di.check(bot, db)) is False and bot.user.sent == []


def test_a_copy_that_keeps_beating_is_reported_on_the_next_heartbeat():
    db, bot = DB([OTHER]), Bot(12)
    assert run(di.check(bot, db)) is False
    db.rows["ffff0000"]["last_seen"] += timedelta(minutes=5)
    assert run(di.check(bot, db)) is True and len(bot.user.sent) == 1


def test_shutdown_removes_this_copy_so_the_replacement_sees_nothing():
    db, bot = DB(), Bot(12)
    run(di.check(bot, db))
    assert di.INSTANCE_ID in db.rows
    run(di.release(bot, db))
    assert di.INSTANCE_ID not in db.rows
    src = Path("discord_bot/bot.py").read_text(encoding="utf-8")
    assert "duplicate_instance.release(self, db)" in src and "await super().close()" in src

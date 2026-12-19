import asyncio
from modules import admin_snapshot as sn


class DB:
    def __init__(self): self.puts, self.touches = [], []
    async def bot_snapshot_put(self, key, payload): self.puts.append(key)
    async def bot_snapshot_touch(self, key): self.touches.append(key); return True


def run(coro): return asyncio.new_event_loop().run_until_complete(coro)


def test_unchanged_logs_and_config_are_touched_not_resent(monkeypatch):
    monkeypatch.setattr(sn, "build_main", lambda bot: {"up": 1})
    monkeypatch.setattr(sn, "build_logs", lambda: [{"m": "same"}])
    monkeypatch.setattr(sn, "build_config", lambda: [{"n": "same"}])
    sn._last_hash.clear(); sn._last_full.clear()
    db = DB()
    run(sn.publish(None, db))
    assert db.puts == ["main", "logs", "config"] and not db.touches      # first tick sends everything
    run(sn.publish(None, db))
    assert db.puts == ["main", "logs", "config", "main"]                 # main always; others only touched
    assert db.touches == ["logs", "config"]


def test_changed_payload_is_sent_and_stale_full_refresh_happens(monkeypatch):
    state = {"logs": [{"m": "a"}]}
    monkeypatch.setattr(sn, "build_main", lambda bot: {"up": 1})
    monkeypatch.setattr(sn, "build_logs", lambda: state["logs"])
    monkeypatch.setattr(sn, "build_config", lambda: [])
    sn._last_hash.clear(); sn._last_full.clear()
    db = DB(); run(sn.publish(None, db)); db.puts.clear()
    state["logs"] = [{"m": "b"}]
    run(sn.publish(None, db))
    assert "logs" in db.puts                                             # changed: resent
    db.puts.clear(); sn._last_full["config"] = 0.0                      # old: forced full rewrite
    run(sn.publish(None, db))
    assert "config" in db.puts


def test_missing_row_falls_back_to_full_write(monkeypatch):
    monkeypatch.setattr(sn, "build_main", lambda bot: {})
    monkeypatch.setattr(sn, "build_logs", lambda: [])
    monkeypatch.setattr(sn, "build_config", lambda: [])
    sn._last_hash.clear(); sn._last_full.clear()
    db = DB(); run(sn.publish(None, db)); db.puts.clear()
    async def nope(key): return False
    db.bot_snapshot_touch = nope
    run(sn.publish(None, db))
    assert "logs" in db.puts and "config" in db.puts

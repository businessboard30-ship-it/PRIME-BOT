"""Resume all releases holds in small batches, and a migration locks only its own server's rows."""
import asyncio
import inspect

import pytest

from modules import clone_server_takeover as sv


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, *a, **k):
        return self.rows

    async def execute(self, *a, **k):
        return "OK"


class _Pool:
    def __init__(self, rows):
        self.conn = _Conn(rows)

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self_inner):
                return pool.conn

            async def __aexit__(self_inner, *a):
                return False
        return _Ctx()


def test_migration_no_longer_locks_whole_tables():
    src = inspect.getsource(sv._execute_locked)
    assert "LOCK TABLE" not in src
    assert "FOR UPDATE" in src and "guild_id = $1" in src


@pytest.mark.asyncio
async def test_resume_all_releases_one_batch_then_drips(monkeypatch):
    rows = [{"guild_id": g, "from_clone": 8} for g in range(1, 11)]
    released = []

    async def fake_pool():
        return _Pool(rows)

    async def fake_hold(guild_id, old, hold, by):
        released.append(guild_id)

    async def fake_ensure(conn):
        return None

    async def fake_state():
        return {"paused": False}

    async def no_sleep(_):
        return None

    monkeypatch.setattr(sv, "_pool", fake_pool)
    monkeypatch.setattr(sv, "set_hold", fake_hold)
    monkeypatch.setattr(sv, "_ensure", fake_ensure)
    monkeypatch.setattr(sv.tk, "get_approval_state", fake_state)
    monkeypatch.setattr(sv.asyncio, "sleep", no_sleep)
    monkeypatch.setattr("modules.clone_log_report.post", lambda *a, **k: asyncio.sleep(0))
    sv._resume_task = None
    out = await sv.resume_all(1)
    assert out["resumed"] == sv.RESUME_BATCH and released == [1, 2, 3]
    assert "the other 7" in out["message"]
    await sv._resume_task
    assert released == list(range(1, 11))


@pytest.mark.asyncio
async def test_drip_stops_when_paused(monkeypatch):
    rows = [{"guild_id": g, "from_clone": 8} for g in range(1, 9)]
    released = []

    async def fake_hold(guild_id, old, hold, by):
        released.append(guild_id)

    async def paused():
        return {"paused": True}

    async def no_sleep(_):
        return None

    monkeypatch.setattr(sv, "set_hold", fake_hold)
    monkeypatch.setattr(sv.tk, "get_approval_state", paused)
    monkeypatch.setattr(sv.asyncio, "sleep", no_sleep)
    monkeypatch.setattr("modules.clone_log_report.post", lambda *a, **k: asyncio.sleep(0))
    await sv._drip(rows, 1)
    assert released == []

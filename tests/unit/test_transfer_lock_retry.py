import asyncio

import pytest

from modules import clone_log_report as lr
from modules import clone_transfer as ct


class LockNotAvailableError(Exception):
    pass


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Conn:
    def transaction(self):
        return _Tx()

    async def execute(self, *a, **k):
        return "OK"

    async def fetchval(self, *a, **k):
        return 1


def _run(monkeypatch, failures):
    calls = {"n": 0}

    async def fake_move(conn, t, g, o, n, rk):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise LockNotAvailableError("canceling statement due to lock timeout")
        return {"moved": 3, "skipped": 0, "merged": 0, "replaced": 0, "removed": 0, "conflicts": [], "problems": []}

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(ct, "_move_table", fake_move)
    monkeypatch.setattr(ct, "_ensure", noop)
    monkeypatch.setattr(ct, "LOCK_RETRY_PAUSE", 0)
    return asyncio.run(ct.transfer_guild(_Conn(), ["discord_automod_config"], 1, 8, 11)), calls


def test_busy_table_is_retried_and_succeeds(monkeypatch):
    res, calls = _run(monkeypatch, failures=2)
    assert res["moved"] == {"discord_automod_config": 3} and res["failed"] == {} and res["retries"] == {"discord_automod_config": 2}
    assert calls["n"] == 3


def test_still_locked_after_all_attempts_counts_as_failed(monkeypatch):
    res, calls = _run(monkeypatch, failures=99)
    assert "discord_automod_config" in res["failed"] and calls["n"] == ct.LOCK_RETRIES


def test_report_shows_retries():
    t = lr.format_report("x", 1, 8, 11, {}, {"retries": {"discord_clan_cards": 1}})
    assert "discord_clan_cards (1x)" in t

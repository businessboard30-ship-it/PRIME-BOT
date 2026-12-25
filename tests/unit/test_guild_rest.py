"""Inactivity rest: 6h quiet -> 2h rests, 48h -> 17h, 4 days -> 34h. Nothing is exempt."""
import pytest

from modules.guild_activity import REST_OPEN_SECONDS, ActivityTracker

H = 3600


def _tracker():
    now = [10_000_000.0]
    t = ActivityTracker(clock=lambda: now[0])
    t.touch(1)
    return t, now, now[0]


@pytest.mark.parametrize("quiet, allowed", [
    (0, True), (6 * H - 1, True),
    (6 * H, False), (8 * H - 1, False), (8 * H, True),          # 2h rest
    (48 * H, False), (65 * H - 1, False), (65 * H, True),       # 17h rest
    (82 * H, True),                                             # ...and it continues
    (96 * H, False), (130 * H - 1, False), (130 * H, True),     # 34h rest
    (164 * H, True),
])
def test_tiers(quiet, allowed, monkeypatch):
    monkeypatch.delenv("GUILD_REST", raising=False)
    t, now, start = _tracker()
    now[0] = start + quiet
    assert t.allow("job", 1) is allowed


def test_window_closes_then_next_cycle_opens():
    t, now, start = _tracker()
    now[0] = start + 8 * H
    assert t.allow("job", 1)
    now[0] += REST_OPEN_SECONDS
    assert not t.allow("job", 1)
    now[0] = start + 10 * H
    assert t.allow("job", 1)


def test_late_first_call_still_runs_and_activity_wakes():
    t, now, start = _tracker()
    now[0] = start + 9 * H                 # a slow job that missed the start of the cycle
    assert t.allow("hourly", 1)
    now[0] = start + 50 * H
    assert not t.allow("hourly", 1)
    t.touch(1)
    assert t.allow("hourly", 1)


def test_fails_open_and_off_switch(monkeypatch):
    t, now, start = _tracker()
    now[0] = start + 7 * H
    assert t.allow("job", 999) and t.allow("job", None)
    monkeypatch.setenv("GUILD_REST", "0")
    assert t.allow("job", 1)

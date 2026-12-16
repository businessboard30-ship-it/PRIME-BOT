"""Clone Management phases 1-2: cards use real data only, and selecting a replacement executes nothing."""
from datetime import datetime, timedelta, timezone

import pytest

from modules import clone_takeover as tk
from modules import clone_transfer as ct
from tests.unit.test_dash_api import env, call  # noqa: F401
from tests.unit.test_dash_owner import own, OWNER_ID  # noqa: F401
from tests.unit.test_dash_owner_phase5 import p5  # noqa: F401

NOW = datetime.now(timezone.utc)


def row(cid, status="active", age=1):
    return {"clone_id": cid, "bot_username": f"c{cid}", "status": status, "bot_user_id": 10 ** 18 + cid,
            "application_id": None, "last_heartbeat": NOW - timedelta(minutes=age)}


def test_any_clone_can_be_proposed():
    rows = [row(11), row(12), row(13)]
    for chosen in (11, 12, 13):
        cards = tk.build_cards(rows, [], chosen, NOW)
        assert [c["clone_id"] for c in cards if c["role"] == "Proposed Replacement"] == [chosen]


def test_missing_counts_are_unavailable_not_zero():
    card = tk.build_cards([row(1)], None, None, NOW)[0]
    assert card["servers"] is None and card["members"] is None
    assert card["bot_user_id"] == str(10 ** 18 + 1)


def test_offline_and_stopped():
    offline, stopped = tk.build_cards([row(1, age=60), row(2, status="inactive")], [], 1, NOW)
    assert offline["state"] == "offline" and "Proposed replacement is not online." in offline["warnings"]
    assert stopped["state"] == "stopped" and not stopped["eligible"]


@pytest.fixture
def chosen(p5, monkeypatch):
    saved = []

    async def set_selection(cid, by): saved.append((cid, by))

    async def forbidden(*a, **k): raise AssertionError("selection must not execute anything")
    monkeypatch.setattr(tk, "set_selection", set_selection)
    for name in ("authorize", "transfer_guild", "auto_migrate_on_join"):
        monkeypatch.setattr(ct, name, forbidden)
    p5.saved = saved
    return p5


def post(m, clone, who="owner"):  # m: fixture, keeps the fakes installed
    return call("POST", token=who, body={"action": "owner_clone_replacement_set", "clone": clone})


def test_select_change_and_clear(chosen):
    assert post(chosen, "3")[0] == 200
    assert post(chosen, "")[0] == 200
    assert chosen.saved == [(3, OWNER_ID), (None, OWNER_ID)]


def test_unknown_or_stopped_clone_refused(chosen):
    assert post(chosen, "99")[0] == 404
    assert post(chosen, "abc")[0] == 422
    chosen.st["clone"]["status"] = "inactive"
    assert post(chosen, "3")[0] == 409
    assert chosen.saved == []


def test_non_owner_cannot_select_or_read(chosen):
    assert post(chosen, "3", who="sid")[0] == 403
    assert call("GET", {"action": "owner_clone_overview"}, token="sid")[0] == 403
    assert chosen.saved == []

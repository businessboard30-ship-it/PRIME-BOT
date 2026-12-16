import asyncio

from modules import clone_server_takeover as sv
from modules import clone_transfer_monitor as m
from modules import clone_audit as au


def test_rollback_refusals():
    ok = {"run_key": "r", "status": "completed", "departed_at": None}
    assert sv.rollback_refusal(ok, 5) == ""
    assert sv.rollback_refusal(None, 5) and sv.rollback_refusal({"status": "completed"}, 5)
    assert "left" in sv.rollback_refusal({**ok, "departed_at": "x"}, 5)
    assert sv.rollback_refusal({**ok, "status": "rolled_back"}, 5)
    assert sv.rollback_refusal(ok, None)                                  # main bot


def test_held_server_shows_cancelled_and_cannot_retry():
    v = m.server_view(1, "S", 5, 11, None, True, 4, 1, None, held=True)
    assert v["status_label"] == "Cancelled" and v["held"] and not v["retry_available"]
    assert m.status_for(None, True, False) == "approved"


def test_rolled_back_status_and_rollback_availability():
    row = {"status": "completed", "planned": 2, "moved": 2, "skipped": 0, "failed": 0, "verified": True, "run_key": "r"}
    assert m.server_view(1, "S", 5, 11, row, True, None, None, None)["rollback_available"]
    assert not m.server_view(1, "S", 5, 11, {**row, "departed_at": "x"}, True, None, None, None)["rollback_available"]
    rb = {**row, "status": "rolled_back", "verified": False}
    v = m.server_view(1, "S", 5, 11, rb, True, None, None, None)
    assert v["status_label"] == "Rolled back" and not v["rollback_available"] and v["retry_available"]


def test_hold_endpoint_and_main_bot_hold_refused():
    from api import dash_owner_ops as ops
    s = {"user": {"id": 1}}
    assert "fn" in asyncio.run(ops.prep_clone_server_hold(s, {"guild": "123456789012345678", "old": "5", "hold": True}))
    assert "_error" in asyncio.run(ops.prep_clone_server_hold(s, {}))


def test_rollback_endpoint_needs_fresh_signin_and_typed_word():
    from api import dash_owner_ops as ops
    p = asyncio.run(ops.prep_clone_server_rollback({"user": {"id": 1}}, {"guild": "123456789012345678", "old": "5"}))
    assert p["fresh"] is True and p["confirm"] == "ROLLBACK"


def test_labels_for_new_events_exist():
    for k in ("server_held", "server_released", "rolled_back"):
        assert k in au.LABELS
    assert "restored 3" in au.describe("rolled_back", {"guild_id": 1, "from": 5, "to": 11, "restored": 3, "not_restored": 0})


def test_rollback_never_touches_protected_tables_or_deletes():
    src = open("modules/clone_server_takeover.py").read().split("async def rollback(")[1]
    assert "is_movable" in src and "DELETE" not in src

from datetime import datetime, timedelta, timezone

from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct
from modules import main_bot_guard as mb

ACTIVE = {"status": "active"}
NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def test_main_bot_identification():
    assert mb.is_main(None) and mb.is_main(0) and mb.is_main(-1) and mb.is_main("x")
    assert not mb.is_main(11) and not mb.is_main("12")


def test_main_bot_refused_as_source_replacement_and_departure():
    assert sv.source_refusal(None, 11, ct.DOWN, ACTIVE) == mb.MAIN_MSG
    assert sv.source_refusal(5, 0, ct.DOWN, ACTIVE) == mb.MAIN_MSG
    g = sv.departure_gate(verification={"verified": True}, replacement_state=ct.LIVE, approvals={}, selected=11,
                          paused=False, old=None, auto=False)
    assert not g["allowed"] and g["why"] == mb.MAIN_MSG


def test_no_approval_switch_targets_the_main_bot():
    for key, meta in tk.APPROVALS.items():
        assert "main" not in key and "main bot" not in (meta["title"] + meta["effect"]).lower()


def test_redirect_never_applies_to_the_main_bot():
    from modules import clone_redirect as cr
    ap = {"replacement_mode": {"enabled": True, "replacement_clone_id": 11}, "command_redirect": {"enabled": True, "replacement_clone_id": 11}}
    s = cr.compute_state(None, 11, ap, False, 123)
    assert not s["commands"] and not s["interactions"]


def test_authorization_expires():
    assert mb.auth_active({"expires_at": NOW + timedelta(minutes=5)}, NOW)
    assert not mb.auth_active({"expires_at": NOW - timedelta(seconds=1)}, NOW)
    assert not mb.auth_active(None, NOW) and not mb.auth_active({}, NOW)


def test_authorization_endpoint_needs_double_confirmation_and_unlocks_nothing():
    import asyncio
    from api import dash_owner_ops as ops
    sess = {"user": {"id": 1}}
    assert "_error" in asyncio.run(ops.prep_main_bot_authorize(sess, {}))
    plan = asyncio.run(ops.prep_main_bot_authorize(sess, {"acknowledge": "THE MAIN BOT IS LIVE"}))
    assert plan["fresh"] is True and plan["confirm"] == "MAIN BOT"
    for f in ("modules/clone_server_takeover.py", "modules/clone_takeover.py", "modules/clone_redirect.py"):
        assert "main_auth_active" not in open(f).read()

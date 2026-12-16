"""Clone Management phase 3: seven separate approvals, all off by default, nothing executes, pause/revoke work."""
import time

import pytest

from modules import clone_takeover as tk
from modules import clone_transfer as ct
from tests.unit.test_dash_api import env, call  # noqa: F401
from tests.unit.test_dash_owner import own, OWNER_ID  # noqa: F401
from tests.unit.test_dash_owner_phase5 import p5  # noqa: F401


def A(clone, **extra):
    return {"enabled": True, "replacement_clone_id": clone, **extra}


# ── the pure gate every later phase must use ──

def test_everything_is_off_by_default():
    assert not any(tk.usable(k, {}, 11, False) for k in tk.APPROVALS)


def test_selecting_a_clone_is_not_approval():
    for chosen in (11, 12, 13):
        assert not any(tk.usable(k, {}, chosen, False) for k in tk.APPROVALS)


def test_switch_needs_replacement_mode_for_same_clone():
    only_redirect = {"command_redirect": A(11)}
    assert not tk.usable("command_redirect", only_redirect, 11, False)
    both = {"replacement_mode": A(11), "command_redirect": A(11)}
    assert tk.usable("command_redirect", both, 11, False)


def test_approval_for_clone_11_does_not_cover_12_or_13():
    st = {"replacement_mode": A(11), "server_transfer": A(11)}
    assert tk.usable("server_transfer", st, 11, False)
    assert not tk.usable("server_transfer", st, 12, False)
    assert not tk.usable("server_transfer", st, 13, False)


def test_pause_blocks_even_approved_switches_and_resume_keeps_them_as_they_were():
    st = {"replacement_mode": A(12), "auto_departure": A(12)}
    assert not tk.usable("auto_departure", st, 12, True)
    assert tk.usable("auto_departure", st, 12, False)


def test_unknown_key_and_no_selection_are_refused():
    assert not tk.usable("main_bot_retire", {"replacement_mode": A(1)}, 1, False)
    assert not tk.usable("replacement_mode", {"replacement_mode": A(1)}, None, False)


def test_main_bot_has_no_ordinary_switch():
    assert not any("main" in k for k in tk.APPROVALS)
    assert len(tk.APPROVALS) == 7


# ── dashboard actions ──

@pytest.fixture
def fake(p5, monkeypatch):
    calls = []

    async def set_approval(key, enabled, by):
        calls.append(("set", key, enabled, by))
        return "Propose a replacement clone first." if p5.no_selection else ""

    async def set_paused(paused, by): calls.append(("pause", paused, by))

    async def revoke_all(by):
        calls.append(("revoke", by))
        return 3

    async def forbidden(*a, **k): raise AssertionError("approving must not execute anything")
    monkeypatch.setattr(tk, "set_approval", set_approval)
    monkeypatch.setattr(tk, "set_paused", set_paused)
    monkeypatch.setattr(tk, "revoke_all", revoke_all)
    for name in ("authorize", "transfer_guild", "auto_migrate_on_join"):
        monkeypatch.setattr(ct, name, forbidden)
    p5.calls = calls
    p5.no_selection = False
    p5.sessions["owner"]["fresh_until"] = time.time() + 300
    return p5


def approve(key, enable=True, confirm="APPROVE", who="owner"):
    return call("POST", token=who, body={"action": "owner_clone_approval_set", "key": key, "enable": enable, "confirm": confirm})


def test_granting_needs_typed_word_and_logs_nothing_without_it(fake):
    assert approve("replacement_mode", confirm="")[0] == 422
    assert fake.calls == []
    assert approve("replacement_mode")[0] == 200
    assert fake.calls == [("set", "replacement_mode", True, OWNER_ID)]


def test_granting_needs_fresh_signin(fake):
    fake.sessions["owner"]["fresh_until"] = 0
    assert approve("replacement_mode")[0] == 403
    assert fake.calls == []


def test_withdrawing_needs_no_typed_word(fake):
    assert approve("server_transfer", enable=False, confirm="")[0] == 200


def test_unknown_approval_and_refusal_reason(fake):
    assert approve("retire_main_bot")[0] == 422
    fake.no_selection = True
    assert approve("replacement_mode")[0] == 409


def test_pause_resume_revoke(fake):
    assert call("POST", token="owner", body={"action": "owner_clone_takeover_pause", "paused": True})[0] == 200
    assert call("POST", token="owner", body={"action": "owner_clone_takeover_pause", "paused": False})[0] == 200
    s, j, _ = call("POST", token="owner", body={"action": "owner_clone_approvals_revoke", "confirm": "REVOKE"})
    assert s == 200
    assert fake.calls == [("pause", True, OWNER_ID), ("pause", False, OWNER_ID), ("revoke", OWNER_ID)]


def test_non_owner_cannot_touch_approvals(fake):
    assert approve("replacement_mode", who="sid")[0] == 403
    for body in ({"action": "owner_clone_takeover_pause", "paused": True}, {"action": "owner_clone_approvals_revoke"}):
        assert call("POST", token="sid", body=body)[0] == 403
    assert fake.calls == []


def test_revoke_needs_typed_word_and_fresh_signin(fake):
    assert call("POST", token="owner", body={"action": "owner_clone_approvals_revoke"})[0] == 422
    fake.sessions["owner"]["fresh_until"] = 0
    assert call("POST", token="owner", body={"action": "owner_clone_approvals_revoke", "confirm": "REVOKE"})[0] == 403
    assert fake.calls == []


def test_cancel_pending_is_owner_only(fake, monkeypatch):
    async def cancel_pending(by):
        fake.calls.append(("cancel", by))
        return 2
    monkeypatch.setattr(tk, "cancel_pending", cancel_pending)
    body = {"action": "owner_clone_takeover_cancel"}
    assert call("POST", token="sid", body=body)[0] == 403
    assert fake.calls == []
    s, j, _ = call("POST", token="owner", body=body)
    assert s == 200 and j["cancelled"] == 2
    assert fake.calls == [("cancel", OWNER_ID)]

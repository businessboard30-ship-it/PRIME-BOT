"""Takeover phase 5: preflight, verification and departure gates (pure) plus the endpoint wiring."""
from modules import clone_server_takeover as st
from modules import clone_takeover as tk
from modules import clone_transfer as ct

ACTIVE = {"status": "active"}


def A(clone):
    return {"enabled": True, "replacement_clone_id": clone}


def checks(**kw):
    base = dict(replacement_row=ACTIVE, replacement_state=ct.LIVE, installed=True, db_ok=True)
    base.update(kw)
    return st.preflight_checks(**base)


def test_preflight_passes_and_marks_unreadable_checks_unavailable():
    c = checks()
    assert st.preflight_passed(c)
    names = {x["name"]: x["status"] for x in c}
    assert names["Replacement has the needed permissions"] == st.UNAVAILABLE
    assert names["Replacement setup is complete"] == st.UNAVAILABLE


def test_preflight_fails_when_replacement_missing_offline_or_db_down():
    assert not st.preflight_passed(checks(installed=False))
    assert not st.preflight_passed(checks(replacement_state=ct.DOWN))
    assert not st.preflight_passed(checks(db_ok=False))
    assert not st.preflight_passed(checks(replacement_row=None))
    assert not st.preflight_passed(checks(permissions_ok=False))
    assert not st.preflight_passed(checks(setup_ok=False))


def test_main_bot_is_never_a_source():
    assert "protected" in st.source_refusal(None, 11, ct.DOWN, ACTIVE)


def test_live_source_and_same_clone_are_refused():
    assert st.source_refusal(5, 11, ct.LIVE, ACTIVE)
    assert st.source_refusal(11, 11, ct.DOWN, ACTIVE)
    assert st.source_refusal(5, 11, ct.DOWN, ACTIVE) == ""


def test_no_replacement_proposed_is_refused():
    assert st.source_refusal(5, None, ct.DOWN, ACTIVE)


def test_works_for_any_replacement_clone():
    for repl in (11, 12, 13):
        assert st.source_refusal(5, repl, ct.DOWN, ACTIVE) == ""


def test_verification_success():
    v = st.verify_transfer({"a": 3, "b": 2}, {"moved": {"a": 3, "b": 2}, "skipped": {}, "failed": {}}, {})
    assert v["verified"] and v["status"] == "completed"


def test_verification_failed_transfer():
    v = st.verify_transfer({"a": 3}, {"moved": {}, "skipped": {}, "failed": {"a": "Err"}}, {"a": 3})
    assert not v["verified"] and v["status"] == "failed"


def test_verification_partial_or_skipped_is_not_verified():
    assert not st.verify_transfer({"a": 3}, {"moved": {"a": 2}, "skipped": {"a": 1}, "failed": {}}, {"a": 1})["verified"]
    assert not st.verify_transfer({"a": 3}, {"moved": {"a": 3}, "skipped": {}, "failed": {}}, {"a": 1})["verified"]


def gate(**kw):
    base = dict(verification={"verified": True}, replacement_state=ct.LIVE,
                approvals={"replacement_mode": A(11), "auto_departure": A(11)}, selected=11, paused=False, old=5, auto=False)
    base.update(kw)
    return st.departure_gate(**base)


def test_departure_allowed_only_after_verification():
    assert gate()["allowed"]
    assert not gate(verification=None)["allowed"]
    assert not gate(verification={"verified": False})["allowed"]


def test_departure_blocked_when_replacement_offline_or_main_bot():
    assert not gate(replacement_state=ct.DOWN)["allowed"]
    assert not gate(old=None)["allowed"]


def test_departure_needs_replacement_mode_and_not_paused():
    assert not gate(approvals={})["allowed"]
    assert not gate(paused=True)["allowed"]


def test_auto_departure_needs_its_own_switch_for_the_same_clone():
    assert gate(auto=True)["allowed"]
    assert not gate(auto=True, approvals={"replacement_mode": A(11)})["allowed"]
    assert not gate(auto=True, approvals={"replacement_mode": A(11), "auto_departure": A(12)})["allowed"]


def test_server_transfer_switch_is_per_clone():
    ap = {"replacement_mode": A(11), "server_transfer": A(11)}
    assert tk.usable("server_transfer", ap, 11, False)
    assert not tk.usable("server_transfer", ap, 12, False)
    assert not tk.usable("server_transfer", ap, 11, True)


def test_endpoints_registered_and_transfer_needs_fresh_signin_and_typed_word():
    import asyncio
    from api import dash_owner_ops as ops
    for k in ("owner_clone_server_plan", "owner_clone_server_transfer", "owner_clone_server_departure"):
        assert k in ops.WRITES
    plan = asyncio.run(ops.prep_clone_server_transfer({"user": {"id": 1}}, {"guild": "123456789012345678", "old": "5"}))
    assert plan["fresh"] is True and plan["confirm"] == "TRANSFER"
    assert "_error" in asyncio.run(ops.prep_clone_server_transfer({"user": {"id": 1}}, {}))
    dep = asyncio.run(ops.prep_clone_server_departure({"user": {"id": 1}}, {"guild": "123456789012345678", "old": "5"}))
    assert dep["confirm"] == "DEPART"


def test_module_never_makes_a_bot_leave():
    src = open("modules/clone_server_takeover.py").read()
    assert ".leave(" not in src and "leave_guild" not in src

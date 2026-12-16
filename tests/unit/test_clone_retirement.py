import asyncio

from modules import clone_retirement as cr
from modules import clone_takeover as tk
from modules import clone_transfer as ct


def A(c):
    return {"enabled": True, "replacement_clone_id": c}


ON = {"replacement_mode": A(11), "final_retirement": A(11)}


def refuse(clone=5, sel=11, ap=ON, paused=False, remaining=0, unverified=0, state=ct.LIVE):
    return cr.retirement_refusal(clone, sel, ap, paused, remaining, unverified, state)


def test_allowed_only_when_every_gate_holds():
    assert refuse() == ""


def test_main_bot_and_replacement_cannot_be_retired():
    assert refuse(clone=None) and refuse(clone=0) and refuse(clone=11)


def test_needs_its_own_approval_for_the_same_clone_and_no_pause():
    assert refuse(ap={}) and refuse(ap={"replacement_mode": A(11)}) and refuse(paused=True)
    assert refuse(ap={"replacement_mode": A(12), "final_retirement": A(12)})   # approved for another clone


def test_blocked_while_in_servers_or_unverified_or_replacement_offline():
    assert "server" in refuse(remaining=2)
    assert "not verified" in refuse(unverified=1)
    assert refuse(state=ct.DOWN)


def test_no_selection_refused():
    assert refuse(sel=None)


def test_works_for_any_replacement_choice():
    for r in (11, 12, 13):
        assert refuse(sel=r, ap={"replacement_mode": A(r), "final_retirement": A(r)}) == ""


def test_roles_retired_and_retiring():
    rows = [{"clone_id": 5, "status": "inactive"}, {"clone_id": 6, "status": "active"}, {"clone_id": 11, "status": "active"}]
    cards = {c["clone_id"]: c["role"] for c in tk.build_cards(rows, [], 11, retired={5}, retiring={6})}
    assert cards == {5: "Retired", 6: "Retiring", 11: "Proposed Replacement"}


def test_endpoint_needs_fresh_signin_and_typed_word_and_deletes_nothing():
    from api import dash_owner_ops as ops
    plan = asyncio.run(ops.prep_clone_retire({"user": {"id": 1}}, {"clone": "5"}))
    assert plan["fresh"] is True and plan["confirm"] == "RETIRE"
    assert "_error" in asyncio.run(ops.prep_clone_retire({"user": {"id": 1}}, {}))
    src = open("modules/clone_retirement.py").read()
    assert "DELETE" not in src and "TRUNCATE" not in src and "DROP" not in src

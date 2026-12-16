"""Takeover phase 10: acceptance gaps. The legacy automatic path obeys the dashboard; cancel/pause/resume; failed vs successful transfer;
replacement offline; departure prevention; Clone 11 vs 12 vs 13."""
import asyncio

import pytest

from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct


def A(clone):
    return {"enabled": True, "replacement_clone_id": clone}


def state(sel, approvals, paused=False):
    async def f():
        return {"selected": sel, "approvals": approvals, "paused": paused}
    return f


def allows(monkeypatch, sel, approvals, new, paused=False):
    monkeypatch.setattr(tk, "get_approval_state", state(sel, approvals, paused))
    return asyncio.run(ct._takeover_allows(new))


def test_automatic_join_transfer_is_off_without_dashboard_approval(monkeypatch):
    assert not allows(monkeypatch, None, {}, 11)
    assert not allows(monkeypatch, 11, {}, 11)                                          # selecting is not approving
    assert not allows(monkeypatch, 11, {"replacement_mode": A(11)}, 11)                 # mode alone is not enough


def test_automatic_join_transfer_only_for_the_approved_replacement(monkeypatch):
    ap = {"replacement_mode": A(12), "auto_transfer_new": A(12)}
    assert allows(monkeypatch, 12, ap, 12)
    assert not allows(monkeypatch, 12, ap, 11)
    assert not allows(monkeypatch, 12, ap, 13)
    assert not allows(monkeypatch, 12, ap, 12, paused=True)


def test_revoked_approval_stops_automatic_transfer(monkeypatch):
    on = {"replacement_mode": A(11), "auto_transfer_new": A(11)}
    assert allows(monkeypatch, 11, on, 11)
    assert not allows(monkeypatch, 11, {"replacement_mode": A(11), "auto_transfer_new": {**A(11), "enabled": False}}, 11)


def test_unreadable_approval_counts_as_not_approved(monkeypatch):
    async def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(tk, "get_approval_state", boom)
    assert not asyncio.run(ct._takeover_allows(11))


def test_the_legacy_path_checks_the_dashboard_before_touching_the_database():
    src = open("modules/clone_transfer.py").read().split("async def auto_migrate_on_join")[1]
    assert src.index("_takeover_allows") < src.index("_pool()")


@pytest.mark.parametrize("repl", [11, 12, 13])
def test_any_replacement_can_be_chosen_and_each_needs_its_own_approval(repl):
    ap = {"replacement_mode": A(repl), "server_transfer": A(repl)}
    assert tk.usable("server_transfer", ap, repl, False)
    for other in {11, 12, 13} - {repl}:
        assert not tk.usable("server_transfer", ap, other, False)


def test_failed_transfer_never_allows_departure():
    v = sv.verify_transfer({"a": 2}, {"moved": {}, "skipped": {}, "failed": {"a": "Err"}}, {"a": 2})
    g = sv.departure_gate(verification=v, replacement_state=ct.LIVE, approvals={"replacement_mode": A(11)}, selected=11,
                          paused=False, old=5, auto=False)
    assert not v["verified"] and not g["allowed"]


def test_successful_transfer_with_online_replacement_allows_departure_request():
    v = sv.verify_transfer({"a": 2}, {"moved": {"a": 2}, "skipped": {}, "failed": {}}, {})
    ap = {"replacement_mode": A(11)}
    assert sv.departure_gate(verification=v, replacement_state=ct.LIVE, approvals=ap, selected=11, paused=False, old=5, auto=False)["allowed"]
    assert not sv.departure_gate(verification=v, replacement_state=ct.DOWN, approvals=ap, selected=11, paused=False, old=5, auto=False)["allowed"]


def test_offline_replacement_fails_preflight():
    c = sv.preflight_checks(replacement_row={"status": "active"}, replacement_state=ct.DOWN, installed=True, db_ok=True)
    assert not sv.preflight_passed(c)


def test_pause_blocks_every_switch_and_resume_approves_nothing_new():
    ap = {k: A(11) for k in tk.APPROVALS}
    assert not any(tk.usable(k, ap, 11, True) for k in tk.APPROVALS)
    assert all(tk.usable(k, ap, 11, False) for k in tk.APPROVALS)
    assert not any(tk.usable(k, {}, 11, False) for k in tk.APPROVALS)


def test_cancel_pending_route_and_label_exist():
    from api import dash_owner_ops as ops
    from modules import clone_audit as au
    assert "owner_clone_pending_cancel" in ops.WRITES and "pending_cancelled" in au.LABELS
    plan = asyncio.run(ops.prep_clone_pending_cancel({"user": {"id": 1}}, {}))
    assert "fn" in plan and "fresh" not in plan


def test_every_takeover_endpoint_is_owner_section_gated():
    from api import dash_owner_ops as ops
    for k, v in {**ops.WRITES, **ops.ROUTES}.items():
        if "clone" in k or "main_bot" in k:
            assert v[0] in ("servers", "access", "database"), k

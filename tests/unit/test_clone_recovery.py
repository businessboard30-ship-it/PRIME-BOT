import asyncio

from api import dash_owner_ops as ops
from modules import clone_recovery as rc


def test_recovery_only_after_rollback_and_never_after_departure():
    ok = {"run_key": "r", "status": "rolled_back"}
    assert rc.recovery_refusal(ok, 1) == ""
    assert rc.recovery_refusal(None, 1) and rc.recovery_refusal({**ok, "status": "completed"}, 1)
    assert rc.recovery_refusal({**ok, "departed_at": 1}, 1) and rc.recovery_refusal(ok, None)


def test_recovery_needs_typed_word_but_preview_does_not():
    body = {"guild": "123456789012345678", "old": "2"}
    apply = asyncio.run(ops.WRITES["owner_clone_recover"][2]({}, body))
    assert apply["fresh"] is True and apply["confirm"] == "RECOVER"
    assert "confirm" not in asyncio.run(ops.WRITES["owner_clone_recover_preview"][2]({}, body))

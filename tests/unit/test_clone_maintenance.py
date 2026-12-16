from modules import clone_audit as au
from modules import clone_maintenance as cm


def test_retention_bounds():
    assert cm.retention_refusal(6) and cm.retention_refusal(366) and cm.retention_refusal(None)
    assert cm.retention_refusal(7) == cm.retention_refusal(365) == ""


def test_table_rows_cover_moved_skipped_failed_and_purged():
    rows = {r["table"]: r for r in cm.table_rows({"a": 2}, {"a": 2}, {"b": 1}, {"c": "DataError"})}
    assert rows["a"]["status"] == "moved" and rows["a"]["backed_up"] == 2
    assert rows["b"]["status"] == "skipped" and rows["b"]["backed_up"] is None
    assert rows["c"]["status"] == "failed" and rows["c"]["error"] == "DataError"


def test_rejoin_needs_departure_unretired_and_reinvited():
    gone = {"departed_at": 1}
    assert cm.rejoin_refusal(None, True, False) and cm.rejoin_refusal(gone, False, False) and cm.rejoin_refusal(gone, True, True)
    assert cm.rejoin_refusal(gone, True, False) == ""


def test_new_actions_need_fresh_sign_in_and_a_typed_word():
    import asyncio
    from api import dash_owner_ops as ops
    for action, body, word in (("owner_clone_backup_purge", {}, "PURGE"), ("owner_clone_backup_retention", {"days": "30"}, "RETENTION"),
                               ("owner_clone_unretire", {"clone": "3"}, "UNRETIRE"),
                               ("owner_clone_server_rejoin", {"guild": "123456789012345678", "old": "2"}, "REJOIN")):
        plan = asyncio.run(ops.WRITES[action][2]({}, body))
        assert plan["fresh"] is True and plan["confirm"] == word, action


def test_new_events_have_labels():
    for k in ("clone_unretired", "clone_rejoined", "backup_retention", "backups_purged"):
        assert k in au.LABELS

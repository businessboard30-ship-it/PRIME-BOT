from modules import clone_audit as au


def ev(kind, **d):
    return {"kind": kind, "detail": d}


def test_describe_names_who_what_and_clones():
    assert "clone #12" in au.describe("selection_set", {"clone_id": 12})
    assert "replacement_mode" in au.describe("approval_on", {"key": "replacement_mode", "clone_id": 12})
    t = au.describe("server_transfer", {"guild_id": 1, "from": 5, "to": 12, "status": "failed", "moved": 0, "planned": 4, "skipped": 0, "failed": 1})
    assert "failed" in t and "#5" in t and "#12" in t


def test_refusals_and_errors_are_readable():
    assert "backup failed" in au.describe("transfer_error", {"guild_id": 1, "from": 5, "to": 12, "why": "backup failed"})
    assert au.describe("unknown_kind", None) == "unknown_kind"


def test_filters_by_kind_clone_and_server():
    e = ev("server_transfer", guild_id=99, **{"from": 5, "to": 12})
    assert au.matches(e, kind="server_transfer") and not au.matches(e, kind="paused")
    assert au.matches(e, clone=12) and au.matches(e, clone=5) and not au.matches(e, clone=13)
    assert au.matches(e, guild="99") and not au.matches(e, guild="100")


def test_every_logged_kind_has_a_label():
    import re
    src = open("modules/clone_takeover.py").read() + open("modules/clone_server_takeover.py").read()
    kinds = set(re.findall(r'_log\(conn, "(\w+)"', src)) | {"selection_set", "selection_cleared", "approval_on", "approval_off", "paused", "resumed"}
    assert kinds <= set(au.LABELS), kinds - set(au.LABELS)


def test_timeline_route_is_owner_only_read():
    from api import dash_owner_ops as ops
    assert "owner_clone_timeline" in ops.ROUTES and ops.ROUTES["owner_clone_timeline"][0] == "servers"
    assert "INSERT" not in open("modules/clone_audit.py").read().split("async def timeline")[1].replace("ORDER BY", "")

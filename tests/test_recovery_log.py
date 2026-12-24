from datetime import datetime, timezone

from modules import recovery_log


def test_build_groups_by_server():
    item = {"kind": "panel", "clone_id": 0, "guild_id": 1, "message_id": 5, "channel_name": "roles", "label": "Red",
            "found_at": None}
    out = recovery_log.build(
        [{"clone_id": 0, "total": 2, "done": 2, "unreadable": 1, "updated_at": datetime.now(timezone.utc)}],
        [{"guild_id": 1, "clone_id": 0, "guild_name": "A"}, {"guild_id": 2, "clone_id": 0, "guild_name": None}],
        [item, {**item, "label": "Blue"}, {**item, "kind": "background", "guild_id": 2}])
    assert out["totals"] == {"servers": 2, "panels": 1, "roles": 2, "backgrounds": 1}
    assert out["rows"][1]["panels"][0]["roles"] == ["Red", "Blue"]
    assert out["rows"][1]["guild_id"] == "1"

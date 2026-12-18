import config
from modules import clone_departure as cd


def test_support_server_is_never_left(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_ID", 555, raising=False)
    assert cd.is_support_server(555)
    assert cd.is_support_server("555")
    assert not cd.is_support_server(556)
    row = {"guild_id": 555, "from_clone": 13, "to_clone": 11, "verified": True, "status": "completed",
           "planned": 3, "moved": 3, "skipped": 0, "failed": 0}
    ok, why = cd.decide(row, 13, replacement_state="live", installed=True, db_ok=True,
                        approvals={}, selected=11, paused=False)
    assert not ok and "support server" in why


import asyncio


def test_overdue_leave_is_paused_by_default(monkeypatch):
    monkeypatch.setattr(cd, "OVERDUE_LEAVE_ENABLED", False)
    assert asyncio.run(cd.leave_overdue(object())) == 0

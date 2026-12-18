import asyncio
import types
from datetime import datetime, timezone

import config
from modules import image_host as ih


def _bot():
    sent = []

    class U:
        async def send(self, t):
            sent.append(t)

    b = types.SimpleNamespace(clone_id=13, get_user=lambda uid: U(), fetch_user=None)
    return b, sent


def test_alert_not_repeated_after_restart(monkeypatch):
    store = {}

    class DB:
        async def get_global_setting(self, k):
            return store.get(k)

        async def set_global_setting(self, k, v):
            store[k] = v

    import database
    monkeypatch.setattr(database, "db", DB(), raising=False)
    monkeypatch.setattr(config, "DISCORD_OWNER_BROADCAST_IDS", {1}, raising=False)
    bot, sent = _bot()
    ih._alert_sent.clear()
    assert asyncio.run(ih.notify_owners(bot, "startup", "x")) is True
    ih._alert_sent.clear()          # simulates a redeploy: memory is empty, database is not
    assert asyncio.run(ih.notify_owners(bot, "startup", "x")) is False
    assert len(sent) == 1

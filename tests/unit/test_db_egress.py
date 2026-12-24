import asyncio

import database


def test_card_asset_bytes_are_downloaded_once(monkeypatch):
    queries = []

    class Conn:
        async def fetchrow(self, sql, *a):
            queries.append(sql)
            row = {"sha256": "s1", "status": "approved", "reason": ""}
            return {**row, "data": b"png"} if "SELECT data" in sql else row

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Pool:
        def acquire(self):
            return Conn()

    async def pool():
        return Pool()

    monkeypatch.setattr(database, "get_pool", pool)
    database._card_asset_cache.clear()
    for _ in range(3):
        assert asyncio.run(database.db.card_asset_get("1", "bg"))["data"] == b"png"
    assert sum("SELECT data" in q for q in queries) == 1

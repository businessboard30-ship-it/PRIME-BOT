"""The per-process read cache that cuts repeat XP and moderation reads."""
import asyncio

import database


def test_only_empty_answers_are_cached_and_writes_forget():
    calls, rows = [], [None]

    class Fake:
        @database._cached_read("t", 60, only_empty=True)
        async def get(self, guild_id, clone_id=None):
            calls.append(1)
            return rows[0]

        @database._forgets("t")
        async def put(self):
            rows[0] = {"multiplier": 2}

    async def run():
        f = Fake()
        assert await f.get(1) is None and await f.get(1, clone_id=None) is None
        assert len(calls) == 1
        await f.put()
        assert await f.get(1) == {"multiplier": 2}
        await f.get(1)
        assert len(calls) == 3

    asyncio.run(run())

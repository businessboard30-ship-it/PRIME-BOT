import asyncio
from modules import clone_server_takeover as sv


class Conn:
    def __init__(self, fail=()):
        self.sql, self.fail = [], set(fail)

    def transaction(self):
        c = self

        class T:
            async def __aenter__(s): return None
            async def __aexit__(s, *a): return False
        return T()

    async def execute(self, q, *a):
        if q.startswith("DELETE") and any(t in q for t in self.fail):
            raise RuntimeError("locked")
        self.sql.append(q)


def test_failed_soft_table_is_reset_and_removed_from_failed():
    res = {"failed": {"discord_clan_cards": "LockNotAvailableError", "discord_levels": "X"},
           "problems": [{"table": "discord_clan_cards"}, {"table": "discord_levels"}]}
    out = asyncio.run(sv.reset_failed_soft_tables(Conn(), res, 1, 8))
    assert out == ["discord_clan_cards"]
    assert res["failed"] == {"discord_levels": "X"}          # a non-soft failure still fails the server
    assert res["problems"] == [{"table": "discord_levels"}]


def test_reset_that_cannot_run_keeps_the_failure():
    res = {"failed": {"discord_automod_config": "E"}, "problems": []}
    out = asyncio.run(sv.reset_failed_soft_tables(Conn(fail=["discord_automod_config"]), res, 1, 8))
    assert out == [] and "discord_automod_config" in res["failed"]


def test_verify_ignores_reset_tables():
    planned = {"discord_welcome_config": 1}
    v = sv.verify_transfer(planned, {"moved": {"discord_welcome_config": 1}, "failed": {}, "skipped": {}}, {}, {"discord_welcome_config": 1})
    assert v["verified"] and v["status"] == "completed"

"""Quiet server: writes are refused for the moving (server, old clone) only, and the transfer is let through."""
import asyncio

import pytest

from modules import clone_quiet as cq, clone_transfer as ct

pgserver = pytest.importorskip("pgserver")
asyncpg = pytest.importorskip("asyncpg")


def test_quiet_blocks_old_clone_writes_but_not_the_transfer(tmp_path):
    server = pgserver.get_server(tmp_path)

    async def run():
        conn = await asyncpg.connect(server.get_uri())
        await conn.execute("CREATE TABLE xp (guild_id BIGINT, clone_id INTEGER, user_id BIGINT, n INTEGER, "
                           "UNIQUE (guild_id, clone_id, user_id))")
        await conn.execute("INSERT INTO xp VALUES (1,5,10,1), (2,5,10,1)")
        await cq.quiet(conn, 1, 5, 9)
        assert (await ct.discover_tables(conn))[0] == ["xp"]
        for sql in ("UPDATE xp SET n = 2 WHERE guild_id = 1", "DELETE FROM xp WHERE guild_id = 1",
                    "INSERT INTO xp VALUES (1,5,11,1)"):
            with pytest.raises(asyncpg.RaiseError):
                await conn.execute(sql)
        await conn.execute("UPDATE xp SET n = 3 WHERE guild_id = 2")          # other servers carry on
        result = await ct.transfer_guild(conn, ["xp"], 1, 5, 9)
        assert not result["failed"] and result["moved"] == {"xp": 1}
        with pytest.raises(asyncpg.RaiseError):                                # the bypass ended with the transfer
            await conn.execute("INSERT INTO xp VALUES (1,5,12,1)")
        await cq.unquiet(conn, 1, 5)
        await conn.execute("INSERT INTO xp VALUES (1,5,12,1)")
        await conn.close()

    try:
        asyncio.run(run())
    finally:
        server.cleanup()


def test_just_joined_defaults_are_replaced_and_restorable(tmp_path):
    from modules import clone_server_takeover as sv
    server = pgserver.get_server(tmp_path)

    async def run():
        conn = await asyncpg.connect(server.get_uri())
        await conn.execute("CREATE TABLE cfg (guild_id BIGINT, clone_id INTEGER, v TEXT, UNIQUE (guild_id, clone_id))")
        await conn.execute("INSERT INTO cfg VALUES (1,5,'owner'), (1,9,'default')")
        result = await ct.transfer_guild(conn, ["cfg"], 1, 5, 9, replace_run_key="k")
        assert not result["skipped"] and not result["failed"]
        assert [tuple(r) for r in await conn.fetch("SELECT clone_id, v FROM cfg")] == [(9, "owner")]
        await conn.execute("UPDATE cfg SET clone_id = 5")          # what rollback does with moved rows
        await sv.restore_replaced(conn, "k")
        assert [tuple(r) for r in await conn.fetch("SELECT clone_id, v FROM cfg ORDER BY 1")] == [(5, "owner"), (9, "default")]
        await conn.close()

    try:
        asyncio.run(run())
    finally:
        server.cleanup()

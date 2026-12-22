import asyncio
from unittest.mock import MagicMock

import discord

from modules import clone_redirect as cr


def http_error(status, code=0):
    resp = MagicMock(status=status, reason="x")
    e = discord.HTTPException(resp, {"message": "x", "code": code})
    return e


def forbidden():
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), {"message": "Missing Access", "code": 50001})


def harness(monkeypatch, edit_exc=None, send_ok=True):
    updates, sends = [], []

    class Msg:
        id, channel = 55, type("C", (), {"id": 7})()

        async def edit(self, content=None, view=None):
            if edit_exc:
                raise edit_exc

    class Chan:
        async def fetch_message(self, mid):
            return Msg()

    class Guild:
        id = 10
        def get_channel(self, cid): return Chan()

    class Bot:
        clone_id = 2
        def get_guild(self, gid): return Guild()

    class Conn:
        async def fetch(self, q, *a): return [{"guild_id": 10, "channel_id": 7, "message_id": 55}]
        async def execute(self, q, *a): updates.append(q)

    class Pool:
        def acquire(self):
            class C:
                async def __aenter__(s): return Conn()
                async def __aexit__(s, *a): return False
            return C()

    async def pool(): return Pool()
    async def send(guild, my_id, text):
        sends.append(guild.id)
        return send_ok
    async def nosleep(s): return None
    monkeypatch.setattr(cr.tk, "_pool", pool)
    monkeypatch.setattr(cr, "_send_lock_notice", send)
    monkeypatch.setattr(cr, "_state", {"locked": True, "invite": None}, raising=False)
    monkeypatch.setattr(cr, "_my_clone_id", 2)
    monkeypatch.setattr(cr, "_ready", {"clone_lock_notices", "clone_lock_notices_cols", "clone_lock_notices_premium_btn", "clone_lock_notices_rev"})
    monkeypatch.setattr(cr.asyncio, "sleep", nosleep)
    asyncio.run(cr.link_existing_notices(Bot()))
    return updates, sends


def test_lost_access_sends_a_fresh_notice_elsewhere(monkeypatch):
    updates, sends = harness(monkeypatch, edit_exc=forbidden(), send_ok=True)
    assert sends == [10] and updates == []


def test_lost_access_and_nowhere_to_post_gives_up_so_it_is_not_retried_forever(monkeypatch):
    updates, sends = harness(monkeypatch, edit_exc=forbidden(), send_ok=False)
    assert sends == [10] and len(updates) == 1 and "linked = TRUE" in updates[0]


def test_a_temporary_discord_error_is_retried_not_given_up(monkeypatch):
    for status in (429, 500, 503):
        updates, sends = harness(monkeypatch, edit_exc=http_error(status))
        assert sends == [] and updates == []


def test_notice_gone_and_no_channel_to_post_in_gives_up(monkeypatch):
    nf = discord.NotFound(MagicMock(status=404, reason="Not Found"), {"message": "Unknown Message", "code": 10008})
    updates, sends = harness(monkeypatch, edit_exc=nf, send_ok=False)
    assert len(updates) == 1 and "linked = TRUE" in updates[0]

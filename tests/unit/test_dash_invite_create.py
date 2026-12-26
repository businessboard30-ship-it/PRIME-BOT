"""Dashboard invite links respect the channel's own permissions, for the admin and for the bot."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import dash_guild_admin as GA
from modules import support_access_store as store

GID, OWNER, ADMIN, BOT = 100, 1, 2, 3
BOTH = GA.VIEW_CHANNEL | GA.CREATE_INVITE


class Refused(Exception):
    pass


def _fail(status, message):
    raise Refused(status, message)


@pytest.fixture
def run(monkeypatch):
    sent = AsyncMock(return_value=(200, {"code": "abc123"}))
    monkeypatch.setattr(GA, "_dc", sent)
    monkeypatch.setattr(GA, "_record", AsyncMock())
    channel = {"id": "555555555555555555", "type": 0, "name": "general", "permission_overwrites": []}
    monkeypatch.setattr(GA, "_channel_or_fail", AsyncMock(return_value=channel))

    async def go(overwrites=(), mine=BOTH, bots=BOTH, support=False, allowed=False, **body):
        request = {"status": "open", "invite_allowed": allowed, "consent_granted_at": datetime.now(timezone.utc),
                   "consent_expires_at": datetime.now(timezone.utc) + timedelta(hours=1)}
        monkeypatch.setattr(store, "get_request", AsyncMock(return_value=request))
        channel["permission_overwrites"] = list(overwrites)
        ctx = SimpleNamespace(gid=GID, uid=ADMIN, owner_id=OWNER, bot_id=BOT, my_roles=[], perms=mine, bot_perms=bots)
        monkeypatch.setattr(GA, "_ctx", AsyncMock(return_value=ctx))
        D = SimpleNamespace(_fail=_fail, _bot_get=AsyncMock(return_value={"roles": []}))
        sess = {"user": {"id": str(ADMIN), "username": "a"}, "support": {"request_id": 9} if support else None}
        return await GA.invite_create(D, sess, GID, {"channel_id": channel["id"], **body})

    go.sent = sent
    return go


def _deny(target):
    return {"id": str(target), "type": 1, "allow": "0", "deny": str(GA.VIEW_CHANNEL)}


@pytest.mark.asyncio
async def test_creates_a_link_with_the_chosen_limits(run):
    result = await run(max_age="3600", max_uses="5")
    assert result["url"] == "https://discord.gg/abc123"
    assert run.sent.await_args.kwargs["body"] == {"max_age": 3600, "max_uses": 5, "unique": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs, status", [
    ({"overwrites": [_deny(ADMIN)]}, 403),       # admin can't see this channel
    ({"overwrites": [_deny(GID)]}, 403),         # private to @everyone
    ({"overwrites": [_deny(BOT)]}, 422),         # bot can't see it
    ({"mine": GA.VIEW_CHANNEL}, 403),            # no Create Invite
    ({"support": True}, 403),
    ({"max_age": "99"}, 422),
    ({"max_uses": "7"}, 422),
])
async def test_refusals_never_reach_discord(run, kwargs, status):
    with pytest.raises(Refused) as err:
        await run(**kwargs)
    assert err.value.args[0] == status
    run.sent.assert_not_awaited()


@pytest.mark.asyncio
async def test_support_with_permission_gets_only_a_one_use_one_hour_link(run):
    await run(support=True, allowed=True, max_age="0", max_uses="100")
    assert run.sent.await_args.kwargs["body"] == {"max_age": 3600, "max_uses": 1, "unique": True}

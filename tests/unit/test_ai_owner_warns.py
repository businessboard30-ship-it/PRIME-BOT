import asyncio
from unittest.mock import AsyncMock

import pytest

from modules import ai_owner_warns as ow

OWNER = 1534574875274903562


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("text", [
    "remove my warns", "Remove my warns", "clear my warns", "delete all my warns", "wipe all of my warnings",
    "can you remove my warnings please", "remove my warns in every server", "remove my warns from all servers",
    "get rid of my warns", "remove all my warns", "remove the warns on me", "reset my warnings",
    "remove my warns pls", "hey, remove my warns, thanks!", "remove my warns now.",
])
def test_phrasings_that_mean_remove_my_warns(text):
    assert ow.detect(text)


@pytest.mark.parametrize("text", [
    "remove his warns", "remove warns from @someone", "how many warns do I have", "my warns are scary",
    "what are warns", "remove my warnings from the wall", "warn me", "hello", "", None, "clear my cache",
])
def test_everything_else_is_normal_chat(text):
    assert not ow.detect(text)


def test_only_the_owner_is_the_owner():
    assert ow.is_owner(OWNER) and not ow.is_owner(1) and not ow.is_owner("junk")


def test_non_owner_is_told_no_and_nothing_is_deleted(monkeypatch):
    from modules import moderation_adapter
    gone = AsyncMock(return_value=3)
    monkeypatch.setattr(moderation_adapter, "clear_all_warns_for_user", gone)
    assert run(ow.quick_answer("remove my warns", 42)) == (ow.NOT_OWNER, None)
    gone.assert_not_awaited()


def test_owner_clears_all_servers_and_gets_the_count(monkeypatch):
    from modules import moderation_adapter
    gone = AsyncMock(return_value=3)
    monkeypatch.setattr(moderation_adapter, "clear_all_warns_for_user", gone)
    text, view = run(ow.quick_answer("hey remove my warns", OWNER))
    gone.assert_awaited_once_with(OWNER)
    assert "3 warns" in text and "every server" in text and view is None
    gone.return_value = 1
    assert "1 warn " in run(ow.quick_answer("remove my warns", OWNER))[0]


def test_owner_with_no_warns_and_a_database_error(monkeypatch):
    from modules import moderation_adapter
    monkeypatch.setattr(moderation_adapter, "clear_all_warns_for_user", AsyncMock(return_value=0))
    assert run(ow.quick_answer("remove my warns", OWNER)) == (ow.NOTHING, None)
    monkeypatch.setattr(moderation_adapter, "clear_all_warns_for_user", AsyncMock(side_effect=RuntimeError("db")))
    assert "couldn't remove" in run(ow.quick_answer("remove my warns", OWNER))[0]


def test_ordinary_messages_return_none():
    assert run(ow.quick_answer("what's the weather", OWNER)) is None


def test_adapter_deletes_across_every_server(monkeypatch):
    from modules import moderation_adapter as ma
    seen = {}

    async def fetchval(sql, *args):
        seen["sql"], seen["args"] = sql, args
        return 5
    monkeypatch.setattr(ma.db, "fetchval", fetchval)
    assert run(ma.clear_all_warns_for_user(77)) == 5
    assert "DELETE FROM user_warns WHERE user_id = $1" in seen["sql"] and "chat_id" not in seen["sql"] and seen["args"] == (77,)


def test_chat_wiring_runs_before_the_ai_and_never_for_other_bots():
    from pathlib import Path
    src = Path("discord_bot/cogs/ai_tools.py").read_text(encoding="utf-8")
    i = src.index("owner_warns = None if (peer_turn or getattr(message.author, "bot", False))")
    assert i < src.index("pref = None if (peer_turn or private)")
    assert "check_reply_limit(user_id, guild_id, premium, plus)" in src[i:]

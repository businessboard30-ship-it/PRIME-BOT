import asyncio
from unittest.mock import AsyncMock

from api import dash_owner
from modules import owner_broadcast


def _db():
    db = AsyncMock()
    db.list_active_discord_clones.return_value = [{"clone_id": 7}]
    db.get_discord_bot_user_ids.side_effect = lambda c: [1, 2] if c is None else [2, 3]
    db.get_discord_clone_owner_ids.return_value = [99, 5]
    return db


def test_users_are_deduped_main_bot_first():
    kind, groups, _ = asyncio.run(owner_broadcast.collect(_db(), 99, "users"))
    assert kind == "user" and groups == [(None, [1, 2]), (7, [3])]


def test_one_clone_skips_main_bot():
    _, groups, _ = asyncio.run(owner_broadcast.collect(_db(), 99, "users", {"clone_id": 7}))
    assert groups == [(7, [2, 3])]


def test_admins_exclude_sender():
    _, groups, _ = asyncio.run(owner_broadcast.collect(_db(), 99, "admins"))
    assert 99 not in groups[0][1] and 5 in groups[0][1]


def test_web_validation_and_confirm(monkeypatch):
    monkeypatch.setattr(dash_owner, "_db", _db)
    sess = {"user": {"id": "99"}}
    run = lambda body: asyncio.run(dash_owner.prep_broadcast(sess, body))
    assert run({"message": "", "target": "users"})["_error"][0] == 422
    assert run({"message": "x", "target": "admins", "clone_id": "7"})["_error"][0] == 422
    plan = run({"message": "x", "target": "users"})
    assert plan["confirm"] == "SEND" and plan["fresh"]

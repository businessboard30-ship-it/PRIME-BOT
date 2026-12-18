import asyncio
import types

import database
from modules import image_host as ih


class _DB:
    async def welcome_custom_bg_clone_ids(self):
        return [11, 13]


def test_only_the_main_bot_rehosts(monkeypatch):
    monkeypatch.setattr(database, "db", _DB(), raising=False)
    assert asyncio.run(ih.rehost_other_clones(types.SimpleNamespace(clone_id=13))) is None


def test_main_bot_goes_through_every_clone(monkeypatch):
    monkeypatch.setattr(database, "db", _DB(), raising=False)
    seen = []

    async def fake_move(bot, *, clone=None, **kw):
        seen.append(clone)
        r = ih.MoveResult()
        r.checked, r.moved = 2, 1
        if clone == 13:
            r.failed = [(555, "its hosting message is gone or unreachable")]
        return r

    posted = []

    async def fake_post(source, text):
        posted.append(text)

    from modules import clone_log_report as lr
    monkeypatch.setattr(ih, "move_backgrounds", fake_move)
    monkeypatch.setattr(lr, "post", fake_post)
    out = asyncio.run(ih.rehost_other_clones(types.SimpleNamespace(clone_id=None)))
    assert seen == [11, 13] and out["moved"] == 2 and out["failed"] == [(13, 555, "its hosting message is gone or unreachable")]
    assert posted and "clone #13 server 555" in posted[0]

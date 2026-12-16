"""Every owner write must hand the dispatcher a target and an fn; "Move from" once did not and answered 500."""
import asyncio

from api import dash_owner_ops as ops


def test_choosing_the_old_bot_saves_it(monkeypatch):
    from modules import clone_takeover as tk
    saved = []

    async def set_source(cid, by):
        saved.append((cid, by))

    monkeypatch.setattr(tk, "set_source", set_source)
    for raw, cid in (("5", 5), ("", None)):
        plan = asyncio.run(ops.prep_clone_source({"user": {"id": "7"}}, {"clone": raw}))
        assert plan["target"] and asyncio.run(plan["fn"]())["message"]
        assert saved[-1] == (cid, 7)

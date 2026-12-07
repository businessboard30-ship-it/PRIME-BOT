"""Build your own bot: the rules, the order store, and the Settings hub views."""
import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from discord_bot.cogs import _views_bot_builder as vb
from modules import bot_builder as bb
from modules import bot_builder_store as store

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ═════════════════ rules ═════════════════

def test_the_numbers_are_the_agreed_ones():
    assert (bb.PRICE_USD, bb.MAX_FUNCTIONS, bb.ACTIVATION_HOURS, bb.LICENSE_YEARS) == (20, 3, 6, 5)
    assert set(bb.FUNCTIONS) == {"leveling", "welcome", "tickets", "automod", "confessions", "music"}


def test_every_function_points_at_real_cogs_the_main_bot_loads():
    bot_py = open(os.path.join(ROOT, "discord_bot", "bot.py"), encoding="utf-8").read()
    for f in bb.FUNCTIONS.values():
        for cog in f.cogs:
            assert os.path.exists(os.path.join(ROOT, "discord_bot", "cogs", f"{cog}.py")), cog
            assert f'"discord_bot.cogs.{cog}"' in bot_py, cog


def test_validate_functions():
    assert bb.validate_functions(["Music", "music", " leveling "]) == (["music", "leveling"], None)
    assert bb.validate_functions([])[1] == "Pick at least one function."
    assert "up to 3" in bb.validate_functions(["music", "welcome", "tickets", "automod"])[1]
    assert "isn't one of" in bb.validate_functions(["music", "heist"])[1]


def test_cogs_for_has_no_duplicates_and_keeps_order():
    assert bb.cogs_for(["leveling", "welcome"]) == ["leveling", "voice_xp", "welcome", "welcome_extras"]
    assert bb.cogs_for(["music", "music"]) == ["music"]


def test_licence_window():
    paid = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    ready, expires = bb.license_window(paid)
    assert ready == datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
    assert expires == datetime(2031, 12, 6, 10, 0, tzinfo=timezone.utc)
    leap = datetime(2028, 2, 29, 0, 0, tzinfo=timezone.utc)
    assert bb.license_window(leap)[1] == datetime(2033, 2, 28, 0, 0, tzinfo=timezone.utc)


def test_status_flow_and_liveness():
    assert bb.can_move(bb.DRAFT, bb.PAID) and bb.can_move(bb.PAID, bb.ACTIVE)
    assert not bb.can_move(bb.EXPIRED, bb.ACTIVE) and not bb.can_move(bb.CANCELLED, bb.PAID)
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert bb.is_live(bb.ACTIVE, datetime(2028, 1, 1, tzinfo=timezone.utc), now)
    assert not bb.is_live(bb.ACTIVE, datetime(2026, 1, 1, tzinfo=timezone.utc), now)
    assert not bb.is_live(bb.PAID, None, now)


def test_terms_state_price_term_and_that_it_is_not_hosted():
    t = bb.terms_text()
    assert "$20" in t and "5 years" in t and "6 hours" in t and "don't host" in t and "never goes through Discord" in t


def test_terms_say_it_is_non_refundable_and_a_late_delivery_can_take_two_days():
    t = bb.terms_text()
    assert "Non-refundable" in t and "up to **2 days**" in t and bb.MAX_DELIVERY_DAYS == 2


# ═════════════════ store ═════════════════

class FakeConn:
    def __init__(self, existing=None):
        self.existing, self.calls = existing, []

    async def execute(self, sql, *a): self.calls.append(("execute", sql, a))

    async def fetchrow(self, sql, *a):
        self.calls.append(("fetchrow", sql, a))
        if sql.lstrip().startswith("SELECT id"):
            return self.existing
        if sql.lstrip().startswith("UPDATE"):
            return {"id": 7, "functions": a[1], "status": "draft"}
        if sql.lstrip().startswith("INSERT"):
            return {"id": 8, "functions": a[3], "status": "draft"}
        return self.existing

    def transaction(self):
        class T:
            async def __aenter__(s): return None
            async def __aexit__(s, *e): return False
        return T()


def _pool(conn):
    class A:
        async def __aenter__(s): return conn
        async def __aexit__(s, *e): return False
    return SimpleNamespace(acquire=lambda: A())


def _use(monkeypatch, conn):
    monkeypatch.setattr(store, "_ready", True)
    monkeypatch.setattr(store, "get_pool", AsyncMock(return_value=_pool(conn)))


def test_save_functions_creates_then_updates_the_open_order(monkeypatch):
    conn = FakeConn(existing=None)
    _use(monkeypatch, conn)
    row = run(store.save_functions(42, ["music", "welcome"], 1, None))
    assert row["id"] == 8 and row["functions"] == ["music", "welcome"]
    assert any(c[1].lstrip().startswith("INSERT") for c in conn.calls)

    conn = FakeConn(existing={"id": 7})
    _use(monkeypatch, conn)
    row = run(store.save_functions(42, ["tickets"], 1, None))
    assert row["id"] == 7 and any(c[1].lstrip().startswith("UPDATE") for c in conn.calls)


def test_save_functions_rejects_bad_picks_before_touching_the_database(monkeypatch):
    conn = FakeConn()
    _use(monkeypatch, conn)
    for bad in ([], ["music", "welcome", "tickets", "automod"], ["nope"]):
        with pytest.raises(ValueError):
            run(store.save_functions(42, bad))
    assert conn.calls == []


def test_the_table_never_holds_a_token_and_enforces_the_limit(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(store, "_ready", False)
    monkeypatch.setattr(store, "get_pool", AsyncMock(return_value=_pool(conn)))
    run(store.ensure_tables())
    sql = " ".join(c[1] for c in conn.calls).lower()
    assert "token" not in sql and "password" not in sql and "secret" not in sql
    assert "cardinality(functions) <= 3" in sql
    assert "unique index" in sql and "provider_ref" in sql          # a repeated webhook can't pay an order twice


# ═════════════════ views ═════════════════

def _items(view):
    out, stack = [], list(view.children)
    while stack:
        n = stack.pop(0)
        if isinstance(n, discord.ui.ActionRow):
            out.extend(n.children)
        elif hasattr(n, "children"):
            stack = list(n.children) + stack
    return out


def test_hub_has_both_entries_and_ids_survive_a_restart():
    ids = [i.custom_id for i in _items(vb.hub_view(5, 1))]
    assert ids == ["bb:open:5", "bb:xp:5"]
    for cls, cid in ((vb.BuilderOpenButton, "bb:open:-"), (vb.XPAdminButton, "bb:xp:12"), (vb.BuilderFunctionSelect, "bb:fn:-")):
        assert cls.__discord_ui_compiled_template__.match(cid)


def test_picker_offers_every_function_allows_three_and_preselects_saved_picks():
    sel = next(i.item for i in _items(vb.builder_view(None, ["music", "tickets"])) if isinstance(getattr(i, "item", i), discord.ui.Select))
    assert [o.value for o in sel.options] == list(bb.FUNCTIONS)
    assert sel.min_values == 1 and sel.max_values == 3
    assert {o.value for o in sel.options if o.default} == {"music", "tickets"}
    def go(picks):
        return [i for i in _items(vb.builder_view(None, picks)) if isinstance(getattr(i, "item", i), discord.ui.Button)
                and getattr(getattr(i, "item", i), "custom_id", "").startswith("bb:go:")]
    assert go([]) and all(b.item.disabled for b in go([]))           # nothing picked: Continue is locked
    assert go(["music"]) and not any(b.item.disabled for b in go(["music"]))


def _inter(user_id=42, values=("music",)):
    inter = MagicMock()
    inter.user = SimpleNamespace(id=user_id)
    inter.guild = SimpleNamespace(id=1)
    inter.response.send_message = AsyncMock()
    inter.response.edit_message = AsyncMock()
    inter.response.defer = AsyncMock()
    inter.followup.send = AsyncMock()
    inter.edit_original_response = AsyncMock()
    return inter


def test_picking_saves_and_redraws(monkeypatch):
    monkeypatch.setattr(vb.store, "save_functions",
                        AsyncMock(return_value={"functions": ["music", "welcome"]}))
    item = vb.BuilderFunctionSelect(None)
    item.item._values = ["music", "welcome"]
    inter = _inter()
    run(item.callback(inter))
    vb.store.save_functions.assert_awaited_once_with(42, ["music", "welcome"], 1, None)
    inter.response.defer.assert_awaited_once()                      # acknowledged before the save
    inter.edit_original_response.assert_awaited_once()


def test_a_database_error_is_told_kindly_and_not_raised(monkeypatch):
    monkeypatch.setattr(vb.store, "save_functions", AsyncMock(side_effect=RuntimeError("db down")))
    item = vb.BuilderFunctionSelect(None)
    item.item._values = ["music"]
    inter = _inter()
    run(item.callback(inter))
    assert "couldn't save" in inter.followup.send.await_args.args[0]


def test_xp_admin_still_reachable_from_the_hub(monkeypatch):
    import discord_bot.cogs._views_xp_admin as xa
    called = AsyncMock()
    monkeypatch.setattr(xa, "open_xp_admin", called)
    inter = _inter()
    run(vb.XPAdminButton(3).callback(inter))
    called.assert_awaited_once_with(inter, 3)


def test_the_leaderboard_settings_button_now_opens_the_hub(monkeypatch):
    from discord_bot.cogs import _views_leveling_leaderboard as lb
    sent = AsyncMock()
    monkeypatch.setattr(vb, "open_settings_hub", sent)
    inter = _inter()
    run(lb.LeaderboardSettingsButton(1, None).callback(inter))
    sent.assert_awaited_once_with(inter, None)


def test_open_button_needs_no_database_and_points_at_the_dashboard(monkeypatch):
    boom = AsyncMock(side_effect=AssertionError("must not touch the database"))
    monkeypatch.setattr(vb.store, "get_open_order", boom)
    monkeypatch.setattr(vb.store, "save_functions", boom)
    inter = _inter()
    run(vb.BuilderOpenButton(None).callback(inter))
    view = inter.response.send_message.await_args.kwargs["view"]
    urls = [getattr(i, "url", None) for i in _items(view)]
    assert any(u and u.endswith("/#/bots") for u in urls)
    boom.assert_not_awaited()


def test_continue_button_sends_to_the_dashboard_not_a_signed_link():
    inter = _inter()
    run(vb.BuilderContinueButton(None).callback(inter))
    view = inter.response.send_message.await_args.kwargs["view"]
    assert any((getattr(i, "url", "") or "").endswith("/#/bots") for i in _items(view))


def test_settings_hub_acknowledges_before_any_lookup(monkeypatch):
    order = []
    inter = _inter()
    inter.response.defer = AsyncMock(side_effect=lambda **k: order.append("defer"))
    async def slow(*a, **k): order.append("lookup"); return True
    monkeypatch.setattr(vb.db, "is_guild_premium_active", slow, raising=False)
    run(vb.open_settings_hub(inter, None))
    assert order[0] == "defer" and "lookup" in order
    inter.followup.send.assert_awaited_once()

"""Gumroad-only checkout for Build Your Own Bot: registration in the existing Gumroad flow (no database needed)."""
import asyncio

import config
import gumroad_autocreate as auto
import gumroad_payments as gp
import payments_manual
from modules import bot_builder as bb
from modules import bot_builder_checkout as co


def test_the_product_is_auto_created_one_time_at_the_one_price():
    spec = auto.PRODUCTS["bot_builder"]
    assert spec["name"] == "Build Your Own Bot" and spec["kind"] == "one_time"
    assert spec["price"]() == float(bb.PRICE_USD) == 20.0
    assert auto._cents("bot_builder") == 2000
    for fact in (str(bb.MAX_FUNCTIONS), str(bb.LICENSE_YEARS), str(bb.ACTIVATION_HOURS)):
        assert fact in spec["description"]


def test_the_gumroad_price_check_uses_the_same_price():
    assert gp.expected_price_usd("bot_builder") == 20.0


def test_it_is_not_a_server_scoped_payment():
    assert "bot_builder" not in gp._GUILD_SCOPED_TYPES      # no server needed, so the ping must not hold it for a server pick


def test_the_unlock_handler_is_wired_and_config_has_the_env_overrides():
    assert payments_manual.UNLOCK_HANDLERS["bot_builder"] is payments_manual._unlock_bot_builder
    assert "bot_builder" in config.GUMROAD_PRODUCT_LINKS and "bot_builder" in config.GUMROAD_PRODUCT_IDS


def test_the_checkout_link_carries_the_order_reference(monkeypatch):
    monkeypatch.setitem(auto.RUNTIME, "bot_builder", {"id": "p1", "url": "https://x.gumroad.com/l/bbot"})
    monkeypatch.setitem(config.GUMROAD_PRODUCT_LINKS, "bot_builder", "")
    ref = gp.new_reference("bot_builder", 77)
    link = gp.build_link("bot_builder", 77, ref)
    assert link.startswith("https://x.gumroad.com/l/bbot?") and f"reference={ref}" in link and ref.startswith("gum_bot_builder_77_")


def test_start_checkout_refuses_while_the_product_does_not_exist_yet(monkeypatch):
    from modules import bot_builder_store as store

    async def open_order(_):
        return {"id": 1, "functions": ["leveling"], "provider": None, "provider_ref": None}

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(store, "get_open_order", open_order)
    monkeypatch.setattr(auto, "load_runtime", noop)
    monkeypatch.setattr(auto, "link_for", lambda _t: "")
    result = asyncio.new_event_loop().run_until_complete(co.start_checkout(5))
    assert result["ok"] is False and "ready" in result["error"]


def test_start_checkout_needs_a_pick(monkeypatch):
    from modules import bot_builder_store as store

    async def none(_):
        return None
    monkeypatch.setattr(store, "get_open_order", none)
    assert asyncio.new_event_loop().run_until_complete(co.start_checkout(5))["ok"] is False


def test_test_payment_is_off_by_default_and_owner_only(monkeypatch):
    monkeypatch.setattr(config, "DASH_OWNER_IDS", {111})
    monkeypatch.setattr(config, "BOT_BUILDER_TEST_PAYMENTS", False)
    assert co.test_payment_allowed(111) is False                  # flag off: even the owner pays
    monkeypatch.setattr(config, "BOT_BUILDER_TEST_PAYMENTS", True)
    assert co.test_payment_allowed(111) is True                   # flag on + owner account
    assert co.test_payment_allowed(222) is False                  # flag on, not an owner: still pays through Gumroad


def test_start_checkout_uses_the_test_path_only_for_an_allowed_owner(monkeypatch):
    from modules import bot_builder_store as store
    monkeypatch.setattr(config, "DASH_OWNER_IDS", {111})
    monkeypatch.setattr(config, "BOT_BUILDER_TEST_PAYMENTS", True)

    async def open_order(_):
        return {"id": 1, "functions": ["leveling"], "provider": None, "provider_ref": None}
    called = []

    async def fake_test(order, uid):
        called.append(uid)
        return {"ok": True, "url": "x", "test": True}

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(store, "get_open_order", open_order)
    monkeypatch.setattr(co, "_start_test_checkout", fake_test)
    monkeypatch.setattr(auto, "load_runtime", noop)
    monkeypatch.setattr(auto, "link_for", lambda _t: "")
    loop = asyncio.new_event_loop()
    assert loop.run_until_complete(co.start_checkout(111))["test"] is True and called == [111]
    other = loop.run_until_complete(co.start_checkout(222))        # not an owner: goes the Gumroad route (refused here, product missing)
    assert other["ok"] is False and called == [111]

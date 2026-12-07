import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from modules import owner_payments as op
from api import dash_owner_payments as dp


def run(c):
    return asyncio.run(c)


def test_registry_lists_twenty_plus_providers_and_three_are_ready():
    assert len(op.PROVIDERS) >= 20
    assert {p["key"] for p in op.PROVIDERS if p["status"] == "ready"} == {"stripe", "paypal", "paystack"}
    assert len({p["key"] for p in op.PROVIDERS}) == len(op.PROVIDERS)


def test_credentials_are_validated_and_extras_dropped():
    stripe = op.provider("stripe")
    ok, err = op.clean_credentials(stripe, {"secret_key": "sk_test_abc123", "evil": "x"})
    assert err is None and ok == {"secret_key": "sk_test_abc123"}
    assert op.clean_credentials(stripe, {"secret_key": "nope"})[1]
    assert op.clean_credentials(stripe, {})[1]
    assert op.clean_credentials(op.provider("paypal"), {"client_id": "a"})[1]


def test_hint_shows_only_the_last_four_of_the_secret():
    paypal = op.provider("paypal")
    assert op.hint_for(paypal, {"client_id": "CLIENTID", "client_secret": "supersecret9876"}) == "\u20269876"


def test_prices():
    assert op.clean_price("4.99", "usd") == (499, "USD", None)
    assert op.clean_price("0.10", "USD")[2] and op.clean_price("999999", "USD")[2]
    assert op.clean_price("abc", "USD")[2] and op.clean_price("5", "XXX")[2]


def test_registry_for_the_browser_has_no_secret_values():
    blob = json.dumps(op.public_registry())
    assert "secret_enc" not in blob and "value" not in blob


def test_seal_round_trip(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    sealed = op.seal({"secret_key": "sk_test_abc"})
    assert "sk_test_abc" not in sealed and op.unseal(sealed) == {"secret_key": "sk_test_abc"}


def test_a_soon_provider_cannot_be_connected(monkeypatch):
    monkeypatch.setattr(dp.store, "get_order", AsyncMock(return_value={"id": 1, "status": "active", "functions": ["music"]}))
    out = run(dp.payments_connect(5, {"id": 1, "provider": "mollie", "credentials": {"api_key": "x"}}, None))
    assert out["_status"] == 409


def test_connect_needs_a_paid_bot(monkeypatch):
    monkeypatch.setattr(dp.store, "get_order", AsyncMock(return_value={"id": 1, "status": "draft", "functions": ["music"]}))
    assert run(dp.payments_connect(5, {"id": 1, "provider": "stripe", "credentials": {}}, None))["_status"] == 409


def test_connect_stores_only_after_the_provider_accepts(monkeypatch):
    monkeypatch.setattr(dp.store, "get_order", AsyncMock(return_value={"id": 1, "status": "active", "functions": ["music"]}))
    save = AsyncMock()
    monkeypatch.setattr(dp.op, "save_account", save)
    monkeypatch.setattr(dp.op, "verify", AsyncMock(return_value="Stripe didn't accept that key."))
    dp._writes.clear()
    assert run(dp.payments_connect(5, {"id": 1, "provider": "stripe", "credentials": {"secret_key": "sk_test_abc"}}, None))["_status"] == 422
    save.assert_not_awaited()
    monkeypatch.setattr(dp.op, "verify", AsyncMock(return_value=None))
    out = run(dp.payments_connect(5, {"id": 1, "provider": "stripe", "credentials": {"secret_key": "sk_test_abcd1234"}}, None))
    assert out["ok"] and out["hint"] == "\u20261234" and "sk_test" not in json.dumps(out)
    save.assert_awaited_once()


def test_price_only_for_functions_of_that_bot(monkeypatch):
    monkeypatch.setattr(dp.store, "get_order", AsyncMock(return_value={"id": 1, "status": "active", "functions": ["music"]}))
    dp._writes.clear()
    assert run(dp.payments_set_price(5, {"id": 1, "function": "tickets", "price": "5"}, None))["_status"] == 400


def test_get_lists_bots_without_any_secret(monkeypatch):
    monkeypatch.setattr(dp.store, "list_orders", AsyncMock(return_value=[{"id": 1, "status": "active", "bot_name": "B", "functions": ["music"]}]))
    monkeypatch.setattr(dp.op, "list_prices", AsyncMock(return_value={"music": {"price_minor": 499, "currency": "USD", "active": True}}))
    monkeypatch.setattr(dp.op, "list_accounts", AsyncMock(return_value=[{"provider": "stripe", "hint": "\u20261234", "mode": "live", "verified_at": "x"}]))
    monkeypatch.setattr(dp.op, "sales_summary", AsyncMock(return_value={"totals": [], "recent": []}))
    out = run(dp.payments_get(5, {}, None))
    assert out["bots"][0]["functions"][0]["price"] == 4.99
    assert "secret" not in json.dumps(out["bots"])


# ---- phase 2: checkout, shop API, shipped module ----
from modules import owner_checkout as oc, built_shop, bot_builder as bb


def _sale(**kw):
    base = {"id": 7, "status": "pending", "provider_ref": "cs_1", "amount_minor": 499, "currency": "USD"}
    return {**base, **kw}


def test_decide_only_accepts_a_paid_matching_sale():
    assert oc.decide(_sale(), "cs_1", True, 499, "usd", "7") == (True, "ok")
    assert not oc.decide(_sale(), "cs_1", False, 499, "USD", "7")[0]
    assert not oc.decide(_sale(), "cs_1", True, 100, "USD", "7")[0]
    assert not oc.decide(_sale(), "cs_1", True, 499, "EUR", "7")[0]
    assert not oc.decide(_sale(), "cs_1", True, 499, "USD", "8")[0]
    assert not oc.decide(_sale(), "other", True, 499, "USD", "7")[0]
    assert not oc.decide(_sale(status="paid"), "cs_1", True, 499, "USD", "7")[0]


def test_amounts():
    assert oc.provider_amount(499, "USD") == 499 and oc.provider_amount(50000, "UGX") == 500
    assert oc.paypal_value(499, "USD") == "4.99" and oc.paypal_value(50000, "UGX") == "500"


def test_shipped_cog_map_matches_the_rules():
    from modules import bot_builder_repo as repo
    import tempfile, pathlib
    out = pathlib.Path(tempfile.mkdtemp())
    repo.build(pathlib.Path("."), ["music", "tickets"], out, "PUB", "https://x.example/api/bot_shop")
    shop = (out / "modules/built_shop.py").read_text()
    assert 'API_BASE = "https://x.example/api/bot_shop"' in shop
    for k in ("music", "tickets"):
        for cog in bb.FUNCTIONS[k].cogs:
            assert f"'{cog}': '{k}'" in shop
    assert (out / "discord_bot/cogs/built_shop.py").exists()
    assert 'load_extension("discord_bot.cogs.built_shop")' in (out / "bot.py").read_text()
    assert "sk_live" not in shop and "secret_key" not in shop


def test_locking_is_off_without_a_price_and_when_unreachable(monkeypatch):
    built_shop._cache.clear()
    monkeypatch.setattr(built_shop, "API_BASE", "")
    assert run(built_shop.is_locked(1, "music")) is False
    built_shop._cache.clear()
    monkeypatch.setattr(built_shop, "call", AsyncMock(side_effect=lambda a, **k: {"ok": True, "items": [{"key": "music"}]} if a == "catalog" else {"ok": True, "functions": []}))
    assert run(built_shop.is_locked(1, "music")) is True
    assert run(built_shop.is_locked(1, "tickets")) is False
    built_shop._cache.clear()
    monkeypatch.setattr(built_shop, "call", AsyncMock(side_effect=lambda a, **k: {"ok": True, "items": [{"key": "music"}]} if a == "catalog" else {"ok": True, "functions": ["music"]}))
    assert run(built_shop.is_locked(1, "music")) is False
    built_shop._cache.clear()


def test_shop_api_rejects_a_bad_licence(monkeypatch):
    from api import bot_shop
    import modules.bot_builder_license as lic
    monkeypatch.setattr(lic, "ensure_keys", AsyncMock(return_value=("", "pub")))
    status, out = run(bot_shop.process({"action": "catalog", "license": "nope"}))
    assert status == 401 and out["ok"] is False


def test_return_page_settles_the_recorded_sale_not_the_query(monkeypatch):
    from api import bot_shop
    sale = {"id": 7, "build_id": 1, "status": "pending", "provider": "stripe", "provider_ref": "cs_1", "amount_minor": 499, "currency": "USD", "function_key": "music"}
    monkeypatch.setattr(oc, "get_sale", AsyncMock(return_value=sale))
    monkeypatch.setattr(oc, "account_creds", AsyncMock(return_value=({"secret_key": "k"}, "live")))
    seen = {}
    async def fake_confirm(prov, creds, mode, ref):
        seen["ref"] = ref
        return True, 499, "USD", "7"
    monkeypatch.setattr(oc, "confirm", fake_confirm)
    marked = AsyncMock(return_value=True)
    monkeypatch.setattr(oc, "mark_paid", marked)
    msg, ok = run(bot_shop.process_return({"b": "1", "s": "7", "ref": "attacker_ref"}))
    assert ok and seen["ref"] == "cs_1"
    marked.assert_awaited_once()
    assert run(bot_shop.process_return({"b": "2", "s": "7"}))[1] is False

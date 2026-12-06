"""Phase 4 checkout: the parts that need no database (amount rules, references, which webhook events are ours)."""
import asyncio

import pytest

from modules import bot_builder as bb
from modules import bot_builder_checkout as co


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_amount_must_match_what_we_stored_exactly():
    order = {"charge_amount_minor": 23000, "charge_currency": "GHS"}
    assert co.amount_matches(order, 23000, "GHS")
    assert co.amount_matches(order, "23000", "ghs")
    assert not co.amount_matches(order, 22999, "GHS")
    assert not co.amount_matches(order, 23000, "USD")
    assert not co.amount_matches(order, None, "GHS")
    assert not co.amount_matches({}, 23000, "GHS")           # no stored amount: never pays
    assert not co.amount_matches(order, "abc", "GHS")


def test_references_are_unique_and_carry_the_order_id():
    refs = {co.new_reference(7) for _ in range(50)}
    assert len(refs) == 50 and all(r.startswith("bb7-") for r in refs)


def test_charge_is_the_twenty_dollar_price_in_the_chosen_currency(monkeypatch):
    seen = {}

    def fake(usd, currency):
        seen["args"] = (usd, currency)
        return 23000, currency
    monkeypatch.setattr("utils.currency.usd_to_minor_units", fake)
    monkeypatch.setenv("BOT_BUILDER_CHARGE_CURRENCY", "ghs")
    assert co.compute_charge() == {"amount_minor": 23000, "currency": "GHS"}
    assert seen["args"] == (bb.PRICE_USD, "GHS")


def test_usd_charge_is_exactly_2000_cents(monkeypatch):
    monkeypatch.setenv("BOT_BUILDER_CHARGE_CURRENCY", "USD")
    assert co.compute_charge() == {"amount_minor": 2000, "currency": "USD"}


def test_other_payments_are_not_touched():
    assert run(co.handle_paystack_charge({"metadata": {"type": "premium_group_join"}, "reference": "x"})) is None
    assert run(co.handle_paystack_charge({"metadata": None})) is None
    assert run(co.handle_paystack_charge({})) is None


def test_malformed_builder_payments_are_ignored_not_applied():
    assert run(co.handle_paystack_charge({"metadata": {"type": "bot_builder", "build_id": "x", "user_id": 1}, "reference": "r"})) == co.IGNORED
    assert run(co.handle_paystack_charge({"metadata": {"type": "bot_builder", "build_id": 1}, "reference": "r"})) == co.IGNORED
    assert run(co.handle_paystack_charge({"metadata": {"type": "bot_builder", "build_id": 1, "user_id": 2}, "status": "failed",
                                           "reference": "r"})) == co.IGNORED
    assert run(co.handle_paystack_charge({"metadata": {"type": "bot_builder", "build_id": 1, "user_id": 2}, "status": "success"})) == co.IGNORED


def test_default_checkout_email_matches_the_existing_convention():
    assert co.default_email(123456789012345678) == "user_123456789012345678@animebot.com"

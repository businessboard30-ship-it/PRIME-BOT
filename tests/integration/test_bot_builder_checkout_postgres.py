"""Real-Postgres tests for the $20 checkout (modules/bot_builder_checkout.py): one payment pays one order exactly once.

Skipped unless BOT_BUILDER_TEST_DSN is the ADMIN url of a DISPOSABLE Postgres. It uses its own scratch database.
"""
import asyncio
import os
from urllib.parse import urlparse
from datetime import datetime, timezone

import pytest

DSN = os.environ.get("BOT_BUILDER_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="BOT_BUILDER_TEST_DSN not set")

SCRATCH = "bb_checkout_scratch"
OWNER, OTHER = 5001, 5002


def scenario(fn):
    import asyncpg
    import database
    from modules import bot_builder_checkout as co
    from modules import bot_builder_store as store

    async def main():
        admin = await asyncpg.connect(DSN)
        await admin.execute(f'DROP DATABASE IF EXISTS "{SCRATCH}"')
        await admin.execute(f'CREATE DATABASE "{SCRATCH}"')
        scratch_url = urlparse(DSN)._replace(path="/" + SCRATCH).geturl()
        old_url, old_pool = database.DATABASE_URL, database._pool
        database.DATABASE_URL, database._pool = scratch_url, None
        store._ready = False
        try:
            await fn(co, store, database)
        finally:
            if database._pool is not None:
                await database._pool.close()
            database.DATABASE_URL, database._pool = old_url, old_pool
            store._ready = False
            await admin.execute(f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)')
            await admin.close()
    asyncio.new_event_loop().run_until_complete(main())


async def awaiting(co, store, database, owner=OWNER, minor=2000, currency="USD", ref="bb-ref-1"):
    """An order the way start_checkout leaves it (without calling Paystack)."""
    order = await store.save_functions(owner, ["leveling", "music"])
    pool = await database.get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE bot_builds SET status='awaiting_payment', provider='paystack', provider_ref=$2, charge_amount_minor=$3, "
            "charge_currency=$4 WHERE id=$1", order["id"], ref, minor, currency)
    return order["id"]


async def row(database, build_id):
    pool = await database.get_pool()
    async with pool.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM bot_builds WHERE id=$1", build_id))


def test_a_payment_pays_the_order_once_and_sets_the_licence_window():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "USD", now) == co.APPLIED
        r = await row(database, bid)
        assert r["status"] == "paid" and r["paid_at"] == now
        assert r["activate_by"] == datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)      # +6 hours
        assert r["expires_at"] == datetime(2028, 12, 6, 12, 0, tzinfo=timezone.utc)       # +2 years
    scenario(go)


def test_a_repeated_webhook_never_pays_twice():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        first = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "USD", first) == co.APPLIED
        later = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "USD", later) == co.DUPLICATE
        r = await row(database, bid)
        assert r["paid_at"] == first                      # the repeat did not move the dates
    scenario(go)


def test_ten_webhooks_at_once_pay_exactly_once():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        results = await asyncio.gather(*[co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "USD") for _ in range(10)])
        assert results.count(co.APPLIED) == 1 and results.count(co.DUPLICATE) == 9
    scenario(go)


def test_wrong_amount_currency_buyer_or_reference_does_not_pay():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 1999, "USD") == co.IGNORED      # underpaid
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "GHS") == co.IGNORED      # wrong currency
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OTHER, 2000, "USD") == co.IGNORED      # someone else's id
        assert await co.mark_paid("paystack", "other-ref", bid, OWNER, 2000, "USD") == co.IGNORED     # unknown reference
        assert await co.mark_paid("stripe", "bb-ref-1", bid, OWNER, 2000, "USD") == co.IGNORED        # wrong provider
        assert (await row(database, bid))["status"] == "awaiting_payment"
    scenario(go)


def test_paying_a_cancelled_order_is_not_applied():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        pool = await database.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE bot_builds SET status='cancelled' WHERE id=$1", bid)
        assert await co.mark_paid("paystack", "bb-ref-1", bid, OWNER, 2000, "USD") == co.IGNORED
        assert (await row(database, bid))["status"] == "cancelled"
    scenario(go)


def test_order_with_no_stored_amount_can_never_be_paid():
    async def go(co, store, database):
        order = await store.save_functions(OWNER, ["welcome"])
        pool = await database.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE bot_builds SET provider='paystack', provider_ref='x' WHERE id=$1", order["id"])
        assert await co.mark_paid("paystack", "x", order["id"], OWNER, 2000, "USD") == co.IGNORED
    scenario(go)


def test_the_paystack_event_pays_the_order_and_ignores_the_rest():
    async def go(co, store, database):
        bid = await awaiting(co, store, database)
        event = {"status": "success", "reference": "bb-ref-1", "amount": 2000, "currency": "USD",
                 "metadata": {"type": "bot_builder", "build_id": bid, "user_id": OWNER}}
        assert await co.handle_paystack_charge(event) == co.APPLIED
        assert await co.handle_paystack_charge(event) == co.DUPLICATE
        assert await co.handle_paystack_charge({**event, "metadata": {"type": "other"}}) is None
    scenario(go)

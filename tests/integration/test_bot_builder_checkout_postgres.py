"""Real-Postgres tests for the Gumroad $20 checkout (modules/bot_builder_checkout.py): one payment pays one order exactly once.

Skipped unless BOT_BUILDER_TEST_DSN is the ADMIN url of a DISPOSABLE Postgres. It uses its own scratch database.
"""
import asyncio
import os
from datetime import datetime, timezone
from urllib.parse import urlparse

import pytest

DSN = os.environ.get("BOT_BUILDER_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="BOT_BUILDER_TEST_DSN not set")

SCRATCH = "bb_checkout_scratch"
OWNER, OTHER = 5001, 5002
REF = "gum_bot_builder_5001_abcd1234"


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


async def awaiting(store, database, owner=OWNER, ref=REF, functions=("leveling", "music")):
    """An order the way start_checkout leaves it."""
    order = await store.save_functions(owner, list(functions))
    pool = await database.get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE bot_builds SET status='awaiting_payment', provider='gumroad', provider_ref=$2, "
                           "charge_amount_minor=2000, charge_currency='USD' WHERE id=$1", order["id"], ref)
    return order["id"]


async def row(database, build_id):
    pool = await database.get_pool()
    async with pool.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM bot_builds WHERE id=$1", build_id))


def test_a_payment_pays_the_order_once_and_sets_the_licence_window():
    async def go(co, store, database):
        bid = await awaiting(store, database)
        now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        assert await co.mark_paid("gumroad", REF, OWNER, now) == co.APPLIED
        r = await row(database, bid)
        assert r["status"] == "paid" and r["paid_at"] == now
        assert r["activate_by"] == datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)      # +6 hours
        assert r["expires_at"] == datetime(2028, 12, 6, 12, 0, tzinfo=timezone.utc)       # +2 years
    scenario(go)


def test_a_repeated_ping_never_pays_twice_or_moves_the_dates():
    async def go(co, store, database):
        bid = await awaiting(store, database)
        first = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        assert await co.mark_paid("gumroad", REF, OWNER, first) == co.APPLIED
        assert await co.mark_paid("gumroad", REF, OWNER, datetime(2026, 12, 7, tzinfo=timezone.utc)) == co.DUPLICATE
        assert (await row(database, bid))["paid_at"] == first
    scenario(go)


def test_ten_pings_at_once_pay_exactly_once():
    async def go(co, store, database):
        await awaiting(store, database)
        results = await asyncio.gather(*[co.mark_paid("gumroad", REF, OWNER) for _ in range(10)])
        assert results.count(co.APPLIED) == 1 and results.count(co.DUPLICATE) == 9
    scenario(go)


def test_wrong_buyer_unknown_reference_or_other_provider_does_not_pay():
    async def go(co, store, database):
        bid = await awaiting(store, database)
        assert await co.mark_paid("gumroad", REF, OTHER) == co.IGNORED                 # someone else's id
        assert await co.mark_paid("gumroad", "gum_other", OWNER) == co.IGNORED         # unknown reference
        assert await co.mark_paid("paystack", REF, OWNER) == co.IGNORED                # other provider
        assert (await row(database, bid))["status"] == "awaiting_payment"
    scenario(go)


def test_paying_a_cancelled_order_is_not_applied():
    async def go(co, store, database):
        bid = await awaiting(store, database)
        pool = await database.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE bot_builds SET status='cancelled' WHERE id=$1", bid)
        assert await co.mark_paid("gumroad", REF, OWNER) == co.IGNORED
        assert (await row(database, bid))["status"] == "cancelled"
    scenario(go)


def test_two_orders_never_share_a_reference():
    async def go(co, store, database):
        await awaiting(store, database)
        pool = await database.get_pool()
        with pytest.raises(Exception):
            async with pool.acquire() as conn:
                other = await store.save_functions(OTHER, ["welcome"])
                await conn.execute("UPDATE bot_builds SET provider='gumroad', provider_ref=$2 WHERE id=$1", other["id"], REF)
    scenario(go)


def test_start_checkout_gives_the_same_link_again_and_logs_one_payment(monkeypatch):
    async def go(co, store, database):
        import gumroad_autocreate as auto
        logged = []

        async def fake_log(*a, **k):
            logged.append((a, k))

        async def nothing(*a, **k):
            return None
        monkeypatch.setattr(database.db, "log_payment", fake_log)
        monkeypatch.setattr(auto, "load_runtime", nothing)
        monkeypatch.setitem(auto.RUNTIME, "bot_builder", {"id": "p1", "url": "https://x.gumroad.com/l/bbot"})
        await store.save_functions(OWNER, ["tickets"])
        one = await co.start_checkout(OWNER)
        two = await co.start_checkout(OWNER)
        assert one["ok"] and two["ok"] and one["reference"] == two["reference"] and one["url"] == two["url"]
        assert one["url"].startswith("https://x.gumroad.com/l/bbot?") and one["reference"] in one["url"]
        assert len(logged) == 1 and logged[0][0][1] == 20.0 and logged[0][1]["payment_type"] == "bot_builder"
        r = await row(database, one["build_id"])
        assert r["status"] == "awaiting_payment" and r["charge_amount_minor"] == 2000 and r["charge_currency"] == "USD"
        # and the ping flow's unlock then pays exactly that order
        assert await co.mark_paid("gumroad", one["reference"], OWNER) == co.APPLIED
    scenario(go)

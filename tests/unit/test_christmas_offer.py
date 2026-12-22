from datetime import datetime, timedelta, timezone

from modules import christmas_offer as offer

END = datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_price_changes_at_the_end(monkeypatch):
    monkeypatch.delenv("CHRISTMAS_OFFER_ENDS", raising=False)
    assert offer.price(END - timedelta(seconds=1)) == 35.0
    assert offer.price(END) == 99.99


def test_late_confirmation_still_accepted(monkeypatch):
    monkeypatch.delenv("CHRISTMAS_OFFER_ENDS", raising=False)
    assert offer.lowest_accepted(END + timedelta(hours=23)) == 35.0
    assert offer.lowest_accepted(END + timedelta(days=2)) == 99.99


def test_env_can_end_it_and_bad_values_are_ignored(monkeypatch):
    monkeypatch.setenv("CHRISTMAS_OFFER_ENDS", "2020-01-01")
    assert offer.price() == 99.99 and offer.info() is None
    monkeypatch.setenv("CHRISTMAS_OFFER_ENDS", "soon")
    assert offer.ends_at() == END


def test_gumroad_price_is_sent_once(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    import config
    import gumroad_autocreate as ga

    response = MagicMock(json=AsyncMock(return_value={"success": True}))
    session = MagicMock()
    session.put.return_value.__aenter__ = AsyncMock(return_value=response)
    client = MagicMock()
    client.return_value.__aenter__ = AsyncMock(return_value=session)
    monkeypatch.setattr(ga.aiohttp, "ClientSession", client)
    monkeypatch.setattr(ga, "load_runtime", AsyncMock())
    monkeypatch.setattr(ga, "id_for", lambda p: "prod1")
    monkeypatch.setattr(ga, "_lifetime_synced", None)
    monkeypatch.setattr(config, "GUMROAD_ACCESS_TOKEN", "t", raising=False)
    monkeypatch.setitem(config.GUMROAD_PRODUCT_LINKS, "premium_lifetime", "")
    monkeypatch.delenv("CHRISTMAS_OFFER_ENDS", raising=False)
    monkeypatch.setattr(ga, "_cents", lambda p: 3500)

    async def go():
        await ga.sync_lifetime_price()
        await ga.sync_lifetime_price()

    asyncio.run(go())
    session.put.assert_called_once()
    assert session.put.call_args.kwargs["data"]["price"] == 3500

"""Customize Card costs $2.99 and Gumroad is told."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import config
import gumroad_autocreate as ga


def test_price_is_pushed_to_the_gumroad_product_once(monkeypatch):
    response = MagicMock()
    response.json = AsyncMock(return_value={"success": True})
    session = MagicMock()
    session.put.return_value.__aenter__ = AsyncMock(return_value=response)
    session.__aenter__ = AsyncMock(return_value=session)
    monkeypatch.setattr(ga.aiohttp, "ClientSession", MagicMock(return_value=session))
    monkeypatch.setattr(ga, "load_runtime", AsyncMock())
    monkeypatch.setattr(ga, "_ultra_synced", None)
    monkeypatch.setattr(config, "GUMROAD_ACCESS_TOKEN", "t", raising=False)

    async def go():
        await ga.sync_ultra_price()
        await ga.sync_ultra_price()

    asyncio.run(go())
    session.put.assert_called_once_with(f"{ga.API}/{config.GUMROAD_PRODUCT_IDS['ultra_welcome_pack']}",
                                        data={"access_token": "t", "price": 299})

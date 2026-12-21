"""Downloads a member's avatar for the card renderers, and only hands back bytes that really are an image.

The renderers used to take whatever Discord's CDN answered, so a 404/429/5xx error page ended up in PIL and logged
"cannot identify image file". Now: check the status, check the bytes look like an image, retry once, fall back to the
default avatar, and return b"" if all of that fails (the renderers already draw a blank circle for that).
"""
import asyncio
import logging

import aiohttp

logger = logging.getLogger(__name__)
_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")


def looks_like_image(data: bytes) -> bool:
    if not data:
        return False
    return data.startswith(_MAGIC) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


async def _get(session: aiohttp.ClientSession, url: str) -> bytes:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return b""
            data = await resp.read()
            return data if looks_like_image(data) else b""
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return b""


async def fetch_avatar_bytes(user, size: int = 256, session: aiohttp.ClientSession = None) -> bytes:
    own = session is None
    session = session or aiohttp.ClientSession()
    try:
        asset = getattr(user, "display_avatar", None)
        urls = []
        if asset is not None:
            urls.append(str(asset.replace(size=size, static_format="png").url))
        default = getattr(user, "default_avatar", None)
        for attempt in range(2):
            if urls:
                data = await _get(session, urls[0])
                if data:
                    return data
            if attempt == 0:
                await asyncio.sleep(0.5)
        if default is not None:
            data = await _get(session, str(default.url))
            if data:
                return data
        logger.warning("[avatar] couldn't download an avatar for %s, the card will use a blank circle", getattr(user, "id", "?"))
        return b""
    finally:
        if own:
            await session.close()

# path: modules/site_music.py
"""The website's music library (website/music/tracks.json), read by the bot so /music can list what is streamable.

List-only: the bot never plays these in voice. Cached for 5 minutes; a failed fetch keeps serving the last good copy.
Only tracks that can actually be streamed (https audio url or a SoundCloud page) are returned, each with a stream link.
"""
import logging
import time
from typing import Dict, List

import aiohttp

import config

logger = logging.getLogger(__name__)
CACHE_SECONDS = 300
MAX_TRACKS = 200
_cache: Dict[str, object] = {"at": 0.0, "tracks": []}


def library_url() -> str:
    return f"{config.WEBSITE_URL}/music/tracks.json"


def clean_tracks(data) -> List[Dict]:
    """Keep only streamable entries: a title plus an https audio url or a soundcloud.com page. Adds a `link` to stream it."""
    out = []
    for t in (data or {}).get("tracks", [])[:MAX_TRACKS] if isinstance(data, dict) else []:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").strip()
        url = str(t.get("url") or "").strip()
        sc = str(t.get("soundcloud_page") or "").strip()
        link = sc if sc.lower().startswith("https://soundcloud.com/") else (url if url.lower().startswith("https://") else "")
        if not title or not link:
            continue
        out.append({
            "id": str(t.get("id") or title.lower().replace(" ", "-"))[:80],
            "title": title[:100],
            "artist": str(t.get("artist") or "")[:80],
            "genre": str(t.get("genre") or "")[:40],
            "link": link,
            "featured": t.get("featured") is True,
        })
    out.sort(key=lambda t: not t["featured"])      # featured first (stable: the rest keep the file's order)
    return out


async def get_tracks(force: bool = False) -> List[Dict]:
    now = time.monotonic()
    if not force and _cache["tracks"] and now - float(_cache["at"]) < CACHE_SECONDS:
        return list(_cache["tracks"])  # type: ignore[arg-type]
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.get(library_url(), headers={"Accept": "application/json"}) as r:
                if r.status != 200:
                    raise RuntimeError(f"HTTP {r.status}")
                data = await r.json(content_type=None)
        _cache["tracks"], _cache["at"] = clean_tracks(data), now
    except Exception as e:
        logger.warning("site music library fetch failed: %r", e)
        _cache["at"] = now - CACHE_SECONDS + 30  # retry in 30s, keep serving what we had
    return list(_cache["tracks"])  # type: ignore[arg-type]

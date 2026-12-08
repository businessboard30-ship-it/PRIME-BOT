# path: modules/site_music.py
"""The website's music library (website/music/tracks.json) as a source for the bot's voice player.

One file feeds both places: the site page lists/streams/downloads the tracks, and /sitemusic plays them in voice.
Cached for 5 minutes; a failed fetch keeps serving the last good copy. Only https tracks are ever returned.
"""
import logging
import time
from typing import Dict, List, Optional

import aiohttp

import config

logger = logging.getLogger(__name__)
CACHE_SECONDS = 300
MAX_TRACKS = 200
_cache: Dict[str, object] = {"at": 0.0, "tracks": []}


def library_url() -> str:
    return f"{config.WEBSITE_URL}/music/tracks.json"


def clean_tracks(data) -> List[Dict]:
    """Keep only playable entries: an id, a title and an https audio url. Everything else is dropped."""
    out = []
    for t in (data or {}).get("tracks", [])[:MAX_TRACKS] if isinstance(data, dict) else []:
        if not isinstance(t, dict):
            continue
        url = str(t.get("url") or "").strip()
        title = str(t.get("title") or "").strip()
        if not title or not url.lower().startswith("https://"):
            continue
        out.append({
            "id": str(t.get("id") or title.lower().replace(" ", "-"))[:80],
            "title": title[:100],
            "artist": str(t.get("artist") or "")[:80],
            "genre": str(t.get("genre") or "")[:40],
            "duration": float(t.get("duration") or 0) if str(t.get("duration") or 0).replace(".", "", 1).isdigit() else 0.0,
            "url": url,
        })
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


def find(tracks: List[Dict], query: str) -> Optional[Dict]:
    q = (query or "").strip().lower()
    if not q:
        return None
    for t in tracks:
        if q in (t["id"].lower(), t["title"].lower()):
            return t
    for t in tracks:
        if q in t["title"].lower():
            return t
    return None

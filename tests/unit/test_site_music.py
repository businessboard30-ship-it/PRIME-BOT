"""Website music library -> bot: only playable https tracks pass, lookup by id/title, cache survives a failed fetch."""
import asyncio
import json
import pathlib
from unittest.mock import patch

from modules import site_music as sm

ROOT = pathlib.Path(__file__).resolve().parents[2]


def run(c):
    return asyncio.run(c)


def test_clean_tracks_keeps_only_playable_https():
    data = {"tracks": [
        {"id": "a", "title": "Song A", "url": "https://x.test/a.mp3", "duration": 120},
        {"id": "b", "title": "Coming soon", "url": ""},
        {"id": "c", "title": "Insecure", "url": "http://x.test/c.mp3"},
        {"title": "", "url": "https://x.test/d.mp3"},
        "junk",
    ]}
    out = sm.clean_tracks(data)
    assert [t["id"] for t in out] == ["a"] and out[0]["duration"] == 120.0
    assert sm.clean_tracks(None) == [] and sm.clean_tracks({"tracks": "x"}) == []


def test_find_by_id_title_and_partial():
    tracks = sm.clean_tracks({"tracks": [{"id": "no-love-here", "title": "No Love Here", "url": "https://x.test/n.mp3"}]})
    assert sm.find(tracks, "no-love-here") and sm.find(tracks, "NO LOVE HERE") and sm.find(tracks, "love")
    assert sm.find(tracks, "") is None and sm.find(tracks, "zzz") is None


def test_failed_fetch_keeps_last_good_copy():
    sm._cache.update({"at": 0.0, "tracks": [{"id": "k", "title": "Kept", "artist": "", "genre": "", "duration": 0.0, "url": "https://x.test/k.mp3"}]})
    with patch("aiohttp.ClientSession", side_effect=RuntimeError("down")):
        got = run(sm.get_tracks(force=True))
    assert [t["id"] for t in got] == ["k"]


def test_shipped_library_file_is_valid_and_page_is_wired():
    data = json.loads((ROOT / "website/music/tracks.json").read_text(encoding="utf-8"))
    assert data["tracks"] and all(t.get("title") and "url" in t for t in data["tracks"])
    page = (ROOT / "website/music/index.html").read_text(encoding="utf-8")
    assert "/assets/music.js" in page and 'id="tracks"' in page and "/sitemusic" in page
    assert "media-src" in (ROOT / "website/_headers").read_text(encoding="utf-8")
    assert "/music/" in (ROOT / "website/sitemap.xml").read_text(encoding="utf-8")


def test_soundcloud_embed_is_wired_and_not_downloadable():
    data = json.loads((ROOT / "website/music/tracks.json").read_text(encoding="utf-8"))
    sc = [t for t in data["tracks"] if t.get("soundcloud_id")]
    assert sc and all(t["soundcloud_id"].isdigit() and not t.get("download") for t in sc)
    assert "frame-src https://w.soundcloud.com" in (ROOT / "website/_headers").read_text(encoding="utf-8")
    js = (ROOT / "website/assets/music.js").read_text(encoding="utf-8")
    assert "w.soundcloud.com/player" in js and "scEmbed" in js

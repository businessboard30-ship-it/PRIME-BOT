"""Music page page-views and taps: anonymous counters only, validated input, rate limited, wired into the page."""
import asyncio
import pathlib
from unittest.mock import patch

from api import music_stats as ms

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_parse_event_accepts_only_known_shapes():
    assert ms.parse_event({"event": "view"}) == ("view", ms.PAGE_KEY)
    assert ms.parse_event({"event": "PLAY", "track": " song-a "}) == ("play", "song-a")
    assert ms.parse_event({"event": "download", "track": "x"}) == ("download", "x")
    assert ms.parse_event({"event": "soundcloud", "track": "x"}) == ("soundcloud", "x")
    for bad in (None, "x", [], {}, {"event": "play"}, {"event": "play", "track": ""},
                {"event": "play", "track": "a" * 81}, {"event": "delete", "track": "x"}):
        assert ms.parse_event(bad) is None


def test_rate_limit_is_per_ip_and_resets():
    ms._hits.clear()
    for _ in range(ms.RATE_LIMIT):
        assert ms.rate_limited("1.1.1.1", now=100.0) is False
    assert ms.rate_limited("1.1.1.1", now=100.0) is True
    assert ms.rate_limited("2.2.2.2", now=100.0) is False
    assert ms.rate_limited("1.1.1.1", now=100.0 + ms.RATE_WINDOW + 1) is False


def test_unknown_track_is_not_counted_and_never_touches_the_db():
    async def fake_ids():
        return {"known"}
    with patch.object(ms, "_known_track_ids", fake_ids), patch.object(ms, "_pool", side_effect=AssertionError("db used")):
        assert asyncio.run(ms.record("play", "made-up")) is False


def test_build_summary_groups_views_and_track_taps():
    rows = [
        {"item": "_page", "event": "view", "n": 5},
        {"item": "a", "event": "play", "n": 3},
        {"item": "a", "event": "download", "n": 1},
        {"item": "a", "event": "soundcloud", "n": 2},
        {"item": "b", "event": "play", "n": 4},
        {"item": "_page", "event": "play", "n": 99},  # never counted as a page view
    ]
    out = ms.build_summary(rows)
    assert out["views"] == 5
    assert out["tracks"]["a"] == {"plays": 3, "downloads": 1, "soundcloud": 2}
    assert out["tracks"]["b"] == {"plays": 4, "downloads": 0, "soundcloud": 0}


def test_stores_no_visitor_identity():
    src = (ROOT / "api/music_stats.py").read_text(encoding="utf-8")
    table = src[src.index("CREATE TABLE IF NOT EXISTS music_stats"):src.index("_ready = True")]
    cols = [ln.split()[0] for ln in table.splitlines()[1:] if ln.strip() and not ln.strip().startswith(("PRIMARY", ");", '"""'))]
    assert cols == ["day", "item", "event", "count"]  # aggregate counters only: no ip / hash / user agent column
    assert "hashlib" not in src


def test_route_and_page_are_wired():
    assert '"/api/music_stats": "api.music_stats"' in (ROOT / "api_server.py").read_text(encoding="utf-8")
    js = (ROOT / "website/assets/music.js").read_text(encoding="utf-8")
    assert 'track("view")' in js and 'once("play"' in js and 'track("download"' in js and 'once("soundcloud"' in js
    assert 'id="music-views"' in (ROOT / "website/music/index.html").read_text(encoding="utf-8")
    assert "anonymous counters" in (ROOT / "website/privacy/index.html").read_text(encoding="utf-8")

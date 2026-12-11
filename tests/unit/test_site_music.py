"""Website music library -> bot: only playable https tracks pass, lookup by id/title, cache survives a failed fetch."""
import asyncio
import json
import pathlib
from unittest.mock import patch

from modules import site_music as sm

ROOT = pathlib.Path(__file__).resolve().parents[2]


def run(c):
    return asyncio.run(c)


def test_clean_tracks_keeps_only_streamable_and_adds_link():
    data = {"tracks": [
        {"id": "a", "title": "Song A", "url": "https://x.test/a.mp3"},
        {"id": "sc", "title": "On SoundCloud", "soundcloud_page": "https://soundcloud.com/u/sc"},
        {"id": "b", "title": "Coming soon", "url": ""},
        {"id": "c", "title": "Insecure", "url": "http://x.test/c.mp3"},
        {"id": "d", "title": "Wrong host", "soundcloud_page": "https://evil.test/x"},
        {"title": "", "url": "https://x.test/d.mp3"},
        "junk",
    ]}
    out = sm.clean_tracks(data)
    assert [t["id"] for t in out] == ["a", "sc"]
    assert out[1]["link"] == "https://soundcloud.com/u/sc" and out[0]["link"] == "https://x.test/a.mp3"
    assert sm.clean_tracks(None) == [] and sm.clean_tracks({"tracks": "x"}) == []


def test_failed_fetch_keeps_last_good_copy():
    sm._cache.update({"at": 0.0, "tracks": [{"id": "k", "title": "Kept", "artist": "", "genre": "", "link": "https://x.test/k.mp3"}]})
    with patch("aiohttp.ClientSession", side_effect=RuntimeError("down")):
        got = run(sm.get_tracks(force=True))
    assert [t["id"] for t in got] == ["k"]


def test_shipped_library_file_is_valid_and_page_is_wired():
    data = json.loads((ROOT / "website/music/tracks.json").read_text(encoding="utf-8"))
    assert data["tracks"] and all(t.get("title") and "url" in t for t in data["tracks"])
    page = (ROOT / "website/music/index.html").read_text(encoding="utf-8")
    assert "/assets/music.js" in page and 'id="tracks"' in page and "sitemusic" not in page and "/music" in page
    assert "media-src" in (ROOT / "website/_headers").read_text(encoding="utf-8")
    assert "/music/" in (ROOT / "website/sitemap.xml").read_text(encoding="utf-8")


def test_soundcloud_embed_is_wired_and_not_downloadable():
    data = json.loads((ROOT / "website/music/tracks.json").read_text(encoding="utf-8"))
    sc = [t for t in data["tracks"] if t.get("soundcloud_id")]
    assert sc and all(t["soundcloud_id"].isdigit() and not t.get("download") for t in sc)
    assert "frame-src https://w.soundcloud.com" in (ROOT / "website/_headers").read_text(encoding="utf-8")
    js = (ROOT / "website/assets/music.js").read_text(encoding="utf-8")
    assert "w.soundcloud.com/player" in js and "scEmbed" in js


def test_music_command_lives_outside_the_banned_music_cog_and_ai_can_run_it():
    from modules.ai_command_allowlist import AI_COMMANDS_BY_NAME, module_is_banned
    spec = AI_COMMANDS_BY_NAME["music"]
    assert spec.cog_module == "discord_bot.cogs.site_library" and not module_is_banned(spec.cog_module)
    assert not spec.ai_only and spec.needs_perms == ()
    assert 'name="music"' not in (ROOT / "discord_bot/cogs/music.py").read_text(encoding="utf-8")
    assert "discord_bot.cogs.site_library" in (ROOT / "discord_bot/bot.py").read_text(encoding="utf-8")


def test_featured_track_is_first_everywhere_and_highlighted():
    data = json.loads((ROOT / "website/music/tracks.json").read_text(encoding="utf-8"))
    first = data["tracks"][0]
    assert first["id"] == "heaven-pull-up" and first["featured"] is True and first["soundcloud_id"] == "2454912132"
    assert first["soundcloud_page"] == "https://soundcloud.com/jay-brown-986992244/heaven-pull-up" and not first.get("download")
    out = sm.clean_tracks({"tracks": [{"id": "a", "title": "A", "url": "https://x.test/a.mp3"}, {"id": "f", "title": "F", "url": "https://x.test/f.mp3", "featured": True}, {"id": "g", "title": "G", "url": "https://x.test/g.mp3", "featured": "yes"}]})
    assert [t["id"] for t in out] == ["f", "a", "g"] and [t["featured"] for t in out] == [True, False, False]
    assert sm.clean_tracks(data)[0]["id"] == "heaven-pull-up"            # the bot's /music and the dashboard get it first too
    js = (ROOT / "website/assets/music.js").read_text(encoding="utf-8")
    assert 'track-badge' in js and "featured" in js
    assert "New banger" in (ROOT / "dashboard/assets/dash.js").read_text(encoding="utf-8")

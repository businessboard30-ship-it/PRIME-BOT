"""Browse & Play: the website's Music tracks are in the picker (first) and play in the voice channel; uploads still work."""
import asyncio
from types import SimpleNamespace

from discord_bot.cogs import _views_download_wizard as dw
from modules import site_music


def run(c):
    return asyncio.run(c)


SITE = [
    {"id": "heaven-pull-up", "title": "Heaven-Pull-Up", "artist": "Jay Brown", "genre": "", "link": "https://soundcloud.com/jay-brown-986992244/heaven-pull-up", "featured": True},
    {"id": "devil-failed", "title": "Devil Failed", "artist": "Jay Brown", "genre": "", "link": "https://soundcloud.com/jay-brown-986992244/devil-failed", "featured": False},
]
UPLOAD = {"id": 9, "title": "My upload", "media_type": "audio", "uploader_id": 1, "stream_url": "https://cdn.discordapp.com/x.mp3"}


class _Resp:
    def __init__(self):
        self.deferred = False

    async def defer(self, **k):
        self.deferred = True

    async def send_message(self, *a, **k):
        self.sent = (a, k)


class _Follow:
    def __init__(self):
        self.sent = []

    async def send(self, *a, **k):
        self.sent.append((a, k))


def _inter(in_vc=True, cog=None):
    voice = SimpleNamespace(channel=SimpleNamespace(id=77)) if in_vc else None
    guild = SimpleNamespace(id=5, get_channel=lambda cid: None)
    client = SimpleNamespace(get_cog=lambda name: cog)
    return SimpleNamespace(response=_Resp(), followup=_Follow(), user=SimpleNamespace(id=1, voice=voice), guild=guild, channel="HERE", client=client)


def test_picker_lists_site_tracks_first_with_a_prefixed_value_and_keeps_uploads():
    sel = dw.LibraryPlaySelect(5, None, [UPLOAD], SITE)
    labels = [o.label for o in sel.options]
    assert labels == ["⭐ Heaven-Pull-Up", "🎵 Devil Failed", "My upload"]
    assert [o.value for o in sel.options] == ["site:heaven-pull-up", "site:devil-failed", "9"]
    assert "from our website" in sel.options[0].description and len(sel.options) <= 25


def test_picker_still_works_with_no_site_tracks():
    sel = dw.LibraryPlaySelect(5, None, [UPLOAD])
    assert [o.value for o in sel.options] == ["9"]


def test_browse_shows_the_picker_with_site_tracks_even_when_the_server_has_no_uploads(monkeypatch):
    async def tracks(force=False):
        return SITE

    async def entries(*a, **k):
        assert k["limit"] == 25 - len(SITE)
        return []
    monkeypatch.setattr(site_music, "get_tracks", tracks)
    monkeypatch.setattr(dw.db, "list_library_entries", entries, raising=False)
    i = _inter()
    run(dw.LibraryBrowseButton(5, None).callback(i))
    (args, kw), = i.followup.sent
    assert "Pick something to play" in args[0] and kw["view"].children[0].options[0].value == "site:heaven-pull-up"


def test_browse_survives_the_website_being_down(monkeypatch):
    async def boom(force=False):
        raise RuntimeError("site down")

    async def entries(*a, **k):
        return [UPLOAD]
    monkeypatch.setattr(site_music, "get_tracks", boom)
    monkeypatch.setattr(dw.db, "list_library_entries", entries, raising=False)
    i = _inter()
    run(dw.LibraryBrowseButton(5, None).callback(i))
    assert [o.value for o in i.followup.sent[0][1]["view"].children[0].options] == ["9"]


def test_browse_needs_a_voice_channel_first():
    i = _inter(in_vc=False)
    run(dw.LibraryBrowseButton(5, None).callback(i))
    assert "Join a voice channel first" in i.response.sent[0][0] and i.followup.sent == []


class _Cog:
    def __init__(self, reason=None):
        self.calls, self.reason = [], reason

    async def queue_track_for_submission(self, guild, member, url, clone_id, channel, **k):
        self.calls.append((url, clone_id, channel))
        return self.reason


def _pick(value, cog, monkeypatch, tracks=SITE):
    async def get_tracks(force=False):
        return tracks

    async def cfg(*a, **k):
        return {}
    monkeypatch.setattr(site_music, "get_tracks", get_tracks)
    monkeypatch.setattr(dw.db, "get_download_config", cfg, raising=False)
    sel = dw.LibraryPlaySelect(5, None, [], SITE)
    sel._values = [value]
    i = _inter(cog=cog)
    run(sel._handle_pick(i))
    return i


def test_picking_a_site_track_queues_its_soundcloud_link_in_voice(monkeypatch):
    cog = _Cog()
    i = _pick("site:heaven-pull-up", cog, monkeypatch)
    assert cog.calls == [("https://soundcloud.com/jay-brown-986992244/heaven-pull-up", None, "HERE")]
    assert "Queued **Heaven-Pull-Up**" in i.followup.sent[0][0][0]


def test_a_queue_failure_is_explained_not_crashed(monkeypatch):
    i = _pick("site:devil-failed", _Cog("couldn't resolve an audio stream for that link"), monkeypatch)
    assert "Not queued: couldn't resolve an audio stream" in i.followup.sent[0][0][0]
    i = _pick("site:devil-failed", _Cog("you're not in a voice channel"), monkeypatch)
    assert "join one" in i.followup.sent[0][0][0]


def test_a_track_removed_from_the_site_and_a_missing_music_module_are_handled(monkeypatch):
    assert "no longer on the website" in _pick("site:gone", _Cog(), monkeypatch).followup.sent[0][0][0]
    assert "music module isn't loaded" in _pick("site:devil-failed", None, monkeypatch).followup.sent[0][0][0]

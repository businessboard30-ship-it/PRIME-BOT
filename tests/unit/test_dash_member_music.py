import asyncio

from api import dash_member
from modules import site_music


def test_member_music_needs_no_server(monkeypatch):
    async def tracks():
        return [{"id": "1", "title": "A", "artist": "B", "genre": "g", "link": "https://x", "featured": True, "secret": 1}]

    monkeypatch.setattr(site_music, "get_tracks", tracks)
    assert "member_music" in dash_member.ROUTES
    out = asyncio.run(dash_member.member_music("5", {}, None))
    assert out["tracks"][0]["title"] == "A" and "secret" not in out["tracks"][0]
    assert out["page"].endswith("/music/")

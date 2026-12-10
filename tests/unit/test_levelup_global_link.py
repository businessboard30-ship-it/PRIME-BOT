"""Every level-up announcement (image card, custom/tier/evolved card, text-only, voice) links to the public global leaderboard,
alongside the existing "Pings off" button, and never depends on the website being reachable."""
import asyncio
import inspect

import discord
import pytest

import config
from discord_bot.cogs import _views_leveling_leaderboard as lb
from discord_bot.cogs import leveling as lv
from discord_bot.cogs import voice_xp

URL = config.GLOBAL_LEADERBOARD_URL
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class _Chan:
    def __init__(self):
        self.sent = []

    async def send(self, *a, **k):
        self.sent.append((a, k))


class _Resp:
    async def read(self):
        return b"avatar"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def get(self, *a, **k):
        return _Resp()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Avatar:
    def replace(self, **k):
        return self

    url = "https://cdn.discordapp.com/avatars/9/a.png"


class _Member:
    id = 9
    mention = "<@9>"
    display_name = "Ann"
    display_avatar = _Avatar()
    guild = type("G", (), {"id": 5, "name": "Guild"})()


@pytest.fixture
def cog(monkeypatch):
    c = lv.LevelingCog.__new__(lv.LevelingCog)

    async def mentions(*a, **k):
        return discord.AllowedMentions.none()

    async def text(member, level, clone_id=None, card=False):
        return "🎉 <@9> leveled up!" if card else f"🎉 <@9> leveled up to **level {level}**!"

    async def ping(member):
        return lb.level_up_ping_view(5, 9)
    c._mentions_for, c._levelup_text, c._ping_button_view = mentions, text, ping
    monkeypatch.setattr(lv.aiohttp, "ClientSession", lambda *a, **k: _Session())
    monkeypatch.setattr(lv, "get_tier_image_for_level", lambda level: None)
    monkeypatch.setattr(lv, "render_level_card", lambda *a, **k: PNG)
    monkeypatch.setattr(lv, "render_level_card_evolved", lambda *a, **k: PNG)
    from modules import level_card_design

    async def no_custom(*a, **k):
        return None
    monkeypatch.setattr(level_card_design, "card_for_user", no_custom)
    return c


def send(cog, style="card", level=3):
    ch = _Chan()
    asyncio.run(cog._send_level_up_card(ch, _Member(), level, 1500, style))
    assert len(ch.sent) == 1
    return ch.sent[0]


def parts(view):
    return [getattr(c, "custom_id", None) or ("link", c.url) for c in view.children]


def assert_has_link(args, kw):
    content = kw.get("content") if "content" in kw else args[0]
    assert f"[Global Leaderboard]({URL})" in content
    assert ("link", URL) in parts(kw["view"])
    btn = [c for c in kw["view"].children if getattr(c, "url", None) == URL][0]
    assert btn.style is discord.ButtonStyle.link and btn.label == "Global Leaderboard"


def test_url_comes_from_the_configured_website_not_a_hardcoded_host():
    assert URL == config.WEBSITE_URL + "/leaderboard/"
    for mod in (lv, lb):
        assert "pages.dev" not in inspect.getsource(mod)
    assert lb.global_leaderboard_url() == URL


def test_image_card_has_link_button_caption_link_and_keeps_the_ping_button_and_card(cog):
    args, kw = send(cog, "card")
    assert_has_link(args, kw)
    assert "lvlup_ping:5:9" in parts(kw["view"])                        # existing XP-ping button still there, same view
    assert kw["file"].filename == "levelup.png"                         # the card image is still attached
    assert kw["content"].startswith("🎉 <@9> leveled up!")             # caption + mention intact
    assert isinstance(kw["allowed_mentions"], discord.AllowedMentions)


def test_text_only_announcement_gets_the_link_without_rendering(cog, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("text mode must not render a card")
    monkeypatch.setattr(lv, "render_level_card", boom)
    monkeypatch.setattr(lv.aiohttp, "ClientSession", boom)
    args, kw = send(cog, "text")
    assert_has_link(args, kw)
    assert "file" not in kw and "lvlup_ping:5:9" in parts(kw["view"])
    assert args[0].startswith("🎉 <@9> leveled up to **level 3**!")


def test_evolved_tier_and_custom_cards_keep_their_renderers_and_get_the_link(cog, monkeypatch):
    seen = []
    monkeypatch.setattr(lv, "render_level_card_evolved", lambda *a, **k: seen.append("evolved") or PNG)
    args, kw = send(cog, "card", level=12)
    assert seen == ["evolved"] and kw["file"]
    assert_has_link(args, kw)

    monkeypatch.setattr(lv, "get_tier_image_for_level", lambda level: ("tier.png", "Tier"))
    monkeypatch.setattr(lv, "render_level_card_tiered", lambda *a, **k: seen.append("tier") or PNG)
    args, kw = send(cog, "card", level=12)
    assert seen[-1] == "tier"
    assert_has_link(args, kw)

    from modules import level_card_design

    async def custom(*a, **k):
        return ("bg", "x")

    async def render(*a, **k):
        seen.append("custom")
        return b"\xff\xd8\xff" + b"0" * 10
    monkeypatch.setattr(level_card_design, "card_for_user", custom)
    monkeypatch.setattr(level_card_design, "render_async", render)
    args, kw = send(cog, "card", level=12)
    assert seen[-1] == "custom" and kw["file"].filename == "levelup.jpg"
    assert_has_link(args, kw)


def test_link_alone_when_there_is_no_ping_button(cog):
    async def none(member):
        return None
    cog._ping_button_view = none
    args, kw = send(cog, "card")
    assert parts(kw["view"]) == [("link", URL)]


def test_render_failure_fallback_still_announces_with_the_link(cog, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("pillow exploded")
    monkeypatch.setattr(lv, "render_level_card", boom)
    args, kw = send(cog, "card")
    assert "file" not in kw and args[0].startswith("🎉")
    assert_has_link(args, kw)


def test_a_failure_building_the_link_never_blocks_the_announcement(cog, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("link builder broke")
    monkeypatch.setattr(lv, "level_up_view", boom)
    args, kw = send(cog, "card")
    assert kw["file"] and kw["content"] == "🎉 <@9> leveled up!"        # unchanged caption, card still sent
    assert parts(kw["view"]) == ["lvlup_ping:5:9"]                      # the ping button is untouched


def test_no_network_call_to_the_website_while_announcing(cog, monkeypatch):
    urls = []

    class Spy(_Session):
        def get(self, url, *a, **k):
            urls.append(str(url))
            return _Resp()
    monkeypatch.setattr(lv.aiohttp, "ClientSession", lambda *a, **k: Spy())
    send(cog, "card")
    assert urls and all("leaderboard" not in u and "pages.dev" not in u for u in urls)    # only the member's avatar is fetched


def test_caption_link_is_left_off_rather_than_overflowing_discords_limit():
    long = "x" * 1990
    assert lb.with_leaderboard_link(long) == long
    assert lb.with_leaderboard_link("hi").endswith(f"[Global Leaderboard]({URL})")


def test_voice_xp_uses_the_same_shared_sender():
    src = inspect.getsource(voice_xp)
    assert "leveling_cog._send_level_up_card(" in src and "pages.dev" not in src

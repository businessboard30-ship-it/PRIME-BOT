"""A roast target who is a real member but not in the bot's member cache must still be accepted (was: "Pick a real member ... (not a bot)")."""
import asyncio
from types import SimpleNamespace

import discord

from discord_bot.cogs import roast


def run(c):
    return asyncio.run(c)


class _Guild:
    id = 5

    def __init__(self, cached=None, remote=None, error=None):
        self.cached, self.remote, self.error, self.fetches = cached or {}, remote or {}, error, 0

    def get_member(self, uid):
        return self.cached.get(uid)

    async def fetch_member(self, uid):
        self.fetches += 1
        if self.error:
            raise self.error
        if uid in self.remote:
            return self.remote[uid]
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "unknown member")


def _member(uid, bot=False):
    m = SimpleNamespace(id=uid, bot=bot, display_name=f"user{uid}")
    return m


def test_cached_member_needs_no_api_call():
    g = _Guild(cached={1: _member(1)})
    assert run(roast.resolve_member(g, 1)).id == 1 and g.fetches == 0


def test_uncached_member_is_fetched_from_discord():
    g = _Guild(remote={2: _member(2)})
    assert run(roast.resolve_member(g, 2)).id == 2 and g.fetches == 1


def test_a_user_who_is_not_in_the_server_is_none_and_errors_never_raise():
    assert run(roast.resolve_member(_Guild(), 3)) is None
    assert run(roast.resolve_member(_Guild(error=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "boom")), 3)) is None
    assert run(roast.resolve_member(_Guild(), 0)) is None


class _Resp:
    def __init__(self):
        self.msg = self.edited = None

    async def send_message(self, text, **k):
        self.msg = text

    async def edit_message(self, **k):
        self.edited = k

    def is_done(self):
        return False


def test_target_picker_accepts_an_uncached_real_member_and_rejects_bots():
    cls = next(c for n, c in vars(roast).items() if isinstance(c, type) and hasattr(c, "_on_target") and hasattr(c, "_status_embed"))
    guild = _Guild(remote={7: _member(7)})
    v = cls.__new__(cls)
    v.guild, v.chosen_target, v.chosen_channel = guild, None, SimpleNamespace(name="open-to-all")
    v.confirm_btn, v.hardcore_btn = SimpleNamespace(disabled=True), SimpleNamespace(disabled=True)
    v._status_embed = lambda: "EMBED"
    v.target_select = SimpleNamespace(values=[SimpleNamespace(id=7)])          # a plain user object, not a cached Member
    i = SimpleNamespace(response=_Resp())
    run(v._on_target(i))
    assert v.chosen_target.id == 7 and i.response.msg is None and i.response.edited["embed"] == "EMBED" and v.confirm_btn.disabled is False

    guild.remote[8] = _member(8, bot=True)
    v.target_select = SimpleNamespace(values=[SimpleNamespace(id=8)])
    i = SimpleNamespace(response=_Resp())
    run(v._on_target(i))
    assert "not a bot" in i.response.msg

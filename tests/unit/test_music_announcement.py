"""One-time Music/updates broadcast: right channel (never the mod-log), masked link, once-only claim, dashboard wiring."""
import asyncio
import pathlib
from types import SimpleNamespace as NS
from unittest.mock import patch

from modules import music_announcement as ma

ROOT = pathlib.Path(__file__).resolve().parents[2]


def chan(cid, name, pos=0, send=True, embed=True, view=True, public=True):
    perms = NS(view_channel=view, send_messages=send, embed_links=embed)
    pub = NS(view_channel=public)
    c = NS(id=cid, name=name, position=pos)
    c.permissions_for = lambda who: perms if who == "me" else pub
    return c


def guild(chans, system=None):
    return NS(me="me", default_role="everyone", system_channel=system, text_channels=chans)


def test_prefers_system_channel_and_skips_modlog_and_log_like_names():
    sysc, log = chan(1, "welcome"), chan(2, "mod-logs")
    assert ma.pick_channel(guild([log, sysc], system=sysc)).id == 1
    assert ma.pick_channel(guild([log, chan(3, "general", 5)], system=log)).id == 3          # system channel IS the modlog
    assert ma.pick_channel(guild([chan(4, "random", 1), chan(5, "general", 9)])).id == 5      # prefers a main-looking name
    assert ma.pick_channel(guild([chan(6, "staff-chat"), chan(7, "ban-appeals")]), exclude_ids=[7]) is None


def test_explicit_modlog_channel_id_is_excluded_even_with_innocent_name():
    assert ma.pick_channel(guild([chan(10, "general"), chan(11, "town-hall", 3)]), exclude_ids=[10]).id == 11


def test_unusable_channels_are_skipped():
    g = guild([chan(1, "general", send=False), chan(2, "chat", embed=False), chan(3, "lounge", public=False), chan(4, "hub")])
    assert ma.pick_channel(g).id == 4


def test_embed_has_title_masked_link_and_no_bare_url():
    e = ma.build_embed()
    assert e.title and "Music" in e.title
    assert "](" in e.description and "/music/)" in e.description
    bare = e.description.replace("(" + ma.config.WEBSITE_URL + "/music/)", "")
    assert "http" not in bare                                    # the only URL is inside the masked link


def test_run_posts_once_and_releases_claim_on_failure():
    sent, claimed, released = [], set(), []

    class Ch:
        id = 1
        name = "general"
        position = 0
        def permissions_for(self, who):
            return NS(view_channel=True, send_messages=True, embed_links=True)
        async def send(self, **kw):
            sent.append(kw)

    g = NS(id=99, me="me", default_role="everyone", system_channel=None, text_channels=[Ch()])
    bot = NS(guilds=[g], clone_id=None)

    async def claim(gid, cid):
        if gid in claimed:
            return False
        claimed.add(gid)
        return True

    async def release(gid, cid):
        released.append(gid)
        claimed.discard(gid)

    async def no_sleep(*_a, **_k):
        return None

    class DB:
        async def get_discord_modlog_channels(self, clone_id):
            return []

    with patch.object(ma, "_claim", claim), patch.object(ma, "_release", release), patch("asyncio.sleep", no_sleep), \
            patch("database.db", DB()):
        asyncio.run(ma.run(bot))
        asyncio.run(ma.run(bot))                  # a restart: must not post again
    assert len(sent) == 1 and not released


def test_dashboard_music_category_is_wired():
    js = (ROOT / "dashboard/assets/dash.js").read_text(encoding="utf-8")
    assert 'text: "Music"' in js and "renderMusic" in js and "music: renderMusic" in js
    assert 'action == "music"' in (ROOT / "api/dash.py").read_text(encoding="utf-8")
    assert "music_announcement" in (ROOT / "discord_bot/bot.py").read_text(encoding="utf-8")

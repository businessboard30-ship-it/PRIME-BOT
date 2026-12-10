import pytest

from api import dash
from utils import dash_schema as S
from tests.unit.test_dash_actions import act  # noqa: F401  (fixture)
from tests.unit.test_dash_api import env, call, GUILD  # noqa: F401


def _start(**over):
    body = {"action": "giveaway_start", "guild_id": str(GUILD), "channel_id": "100", "prize": "Nitro",
            "duration": "2h", "winners": "2"}
    body.update(over)
    return call("POST", token="sid", body=body)


@pytest.fixture
def gw(act, monkeypatch):
    act.created, act.deleted = [], []

    async def create(gid, cid, mid, host, prize, winners, ends_at, clone_id=None, **kw):
        act.created.append((gid, cid, mid, host, prize, winners, ends_at, clone_id))
        return {}
    act.create_giveaway = create

    async def req(method, path, reason=None, json_body=None):
        act.deleted.append((method, path)); return 204
    monkeypatch.setattr(dash, "_bot_request", req)
    return act


def test_start_posts_the_same_message_and_button_as_the_command_and_saves_it(gw):
    st, p, _ = _start()
    assert st == 200 and "#general" in p["message"]
    path, body, _ = gw.posts[0]
    assert path == "/channels/100/messages"
    assert body["components"][0]["components"][0]["custom_id"] == "giveaway:enter"
    assert body["allowed_mentions"] == {"parse": []}
    emb = body["embeds"][0]
    assert emb["title"] == "🎉 Giveaway: Nitro" and "**Winners:** 2" in emb["description"]
    gid, cid, mid, host, prize, winners, ends_at, clone = gw.created[0]
    assert (cid, mid, prize, winners) == (100, 9001, "Nitro", 2) and gw.audit


def test_bad_input_is_explained_and_nothing_is_posted(gw):
    for over in ({"channel_id": "424242"}, {"prize": "   "}, {"duration": "soon"}, {"duration": "400d"},
                 {"winners": "0"}, {"winners": "99"}, {"winners": "x"}):
        st, p, _ = _start(**over)
        assert st == 422 and p["message"], over
    assert not gw.posts and not gw.created


def test_cant_post_means_no_giveaway_is_saved(gw):
    gw.fail = 403
    st, p, _ = _start()
    assert st == 422 and "can't post" in p["message"] and not gw.created


def test_if_saving_fails_the_posted_message_is_removed(gw):
    async def boom(*a, **k): raise RuntimeError("db down")
    gw.create_giveaway = boom
    st, p, _ = _start()
    assert st == 502 and gw.deleted == [("DELETE", "/channels/100/messages/9001")]


def test_validator_limits_match_the_slash_command_rules():
    from modules import giveaway_rules as gr
    ok, err = S.validate_giveaway_start({"channel_id": "5", "prize": "x" * 500, "winners": 20, "duration": "1d12h"}, ["5"])
    assert err is None and len(ok["prize"]) == gr.PRIZE_MAX and ok["seconds"] == 129600
    assert S.validate_giveaway_start({"channel_id": "5", "prize": "x", "winners": 1, "duration": "5s"}, ["5"])[1]


def test_cog_and_dashboard_share_one_embed_and_one_duration_parser():
    import discord_bot.cogs.giveaways as cog
    from modules import giveaway_embed, giveaway_rules
    assert cog._giveaway_embed is giveaway_embed.giveaway_embed and cog._parse_duration is giveaway_rules.parse_duration

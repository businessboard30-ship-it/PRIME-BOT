"""'@Bot mute @Sam' must find Sam. The AI often answers with a NAME instead of <@id>, the member may not be in the bot's cache, and
the asker's own @mention is the one thing we can always trust. People from the reply chain must still never be picked."""
from types import SimpleNamespace as N

from discord_bot.cogs import ai_tools as at

BOT, ASKER, PALE, OTHER = 99, 1, 111, 222


def person(i, name, display=None, glob=None):
    return N(id=i, name=name, display_name=display or name, global_name=glob, roles=[], mention=f"<@{i}>")


def cog(types=("user",)):
    c = at.AIToolsCog.__new__(at.AIToolsCog)
    c._param_defs = lambda command: [{"name": n, "type": "user"} for n in (["member"] + [f"other{i}" for i in range(len(types) - 1)])]
    return c


def inter(content, mentions, cached=()):
    guild = N(get_member=lambda i: next((m for m in cached if m.id == i), None), members=list(cached), channels=[], roles=[])
    msg = N(content=content, mentions=list(mentions))
    return N(guild=guild, user=N(id=ASKER), message=msg, client=N(user=N(id=BOT)))


PALE_M = person(PALE, "palewhite", display="Pale white")
OTHER_M = person(OTHER, "sam", display="Sam")


def test_a_name_from_the_model_resolves_to_the_person_the_asker_mentioned():
    i = inter(f"<@{BOT}> mute <@{PALE}>", [N(id=BOT, roles=[]), PALE_M])
    assert cog()._resolve_tool_args(i, None, {"member": "Pale white"}) == {"member": PALE_M}
    assert cog()._resolve_tool_args(i, None, {"member": "@Pale white"}) == {"member": PALE_M}


def test_a_vague_word_means_the_one_person_mentioned():
    i = inter(f"<@{BOT}> mute <@{PALE}>", [PALE_M])
    assert cog()._resolve_tool_args(i, None, {"member": "them"}) == {"member": PALE_M}


def test_an_uncached_member_is_found_from_the_message_itself():
    i = inter(f"<@{BOT}> mute <@{PALE}>", [PALE_M], cached=())          # the bot's cache has nobody
    assert cog()._resolve_tool_args(i, None, {"member": f"<@{PALE}>"}) == {"member": PALE_M}
    assert cog()._resolve_tool_args(i, None, {"member": str(PALE)}) == {"member": PALE_M}


def test_someone_the_asker_did_not_mention_is_never_picked():
    i = inter(f"<@{BOT}> mute <@{PALE}>", [PALE_M], cached=[OTHER_M])    # OTHER is e.g. from the reply chain
    assert cog()._resolve_tool_args(i, None, {"member": f"<@{OTHER}>"}) == {}
    assert cog()._resolve_tool_args(i, None, {"member": "Sam"}) == {}


def test_two_mentions_and_an_unmatched_name_is_not_guessed():
    i = inter(f"<@{BOT}> mute <@{PALE}> <@{OTHER}>", [PALE_M, OTHER_M])
    assert cog()._resolve_tool_args(i, None, {"member": "them"}) == {}
    assert cog()._resolve_tool_args(i, None, {"member": "Sam"}) == {"member": OTHER_M}


def test_the_bot_itself_is_never_the_target():
    me = person(BOT, "welcomebot")
    i = inter(f"<@{BOT}> mute <@{BOT}>", [me])
    assert cog()._resolve_tool_args(i, None, {"member": "them"}) == {}


def test_the_asker_can_still_name_themselves():
    me = person(ASKER, "doc")
    i = inter(f"<@{BOT}> mute me", [], cached=[me])
    assert cog()._resolve_tool_args(i, None, {"member": f"<@{ASKER}>"}) == {"member": me}


def test_slash_commands_still_match_a_plain_name_in_the_server():
    c = cog()
    guild = N(get_member=lambda i: None, members=[PALE_M], channels=[], roles=[])
    i = N(guild=guild, user=N(id=ASKER), message=None, client=N(user=N(id=BOT)))
    assert c._resolve_tool_args(i, None, {"member": "pale white"}) == {"member": PALE_M}

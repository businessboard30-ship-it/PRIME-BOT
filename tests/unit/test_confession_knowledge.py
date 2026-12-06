"""The AI's confession knowledge: triggers, and that it states the real rules."""
from modules import confession as cf
from modules import confession_images as ci
from modules import confession_knowledge as ck
from modules.command_reference import is_command_question


def test_confession_questions_are_detected():
    assert ck.is_confession_question("how do confessions work?")
    assert ck.is_confession_question("what is the network confession limit")
    assert ck.is_confession_question("can I Pull from network?")
    assert not ck.is_confession_question("recommend me an anime")
    assert is_command_question("tell me about confessions")        # also gets the command list


def test_guide_states_the_real_rules():
    g = ck.guide()
    for n in (cf.MIN_LEN, cf.MAX_LEN, cf.COOLDOWN_SECONDS, cf.REPLY_MAX, cf.REPORTS_TO_HIDE, cf.FREE_NETWORK_DAILY,
              cf.PULL_COOLDOWN_SECONDS, ci.PREMIUM_IMAGES):
        assert str(n) in g
    assert "no approval" in g.lower() and "Pull one" in g and "Pull from network" in g


def test_guide_never_lets_the_ai_unmask_an_author():
    g = ck.guide()
    assert "NEVER guess" in g and "who wrote" in g
    assert "can't post, read or remove" in g

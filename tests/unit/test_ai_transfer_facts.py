"""The AI gets the move facts for the ways people actually ask, and not for ordinary chat."""
import pytest

from modules import ai_features as ai, dev_chat


@pytest.mark.parametrize("q", [
    "why is the bot moving?", "can I keep the old bot", "why are you leaving my server", "do I have to pay $10?",
    "will I lose my levels if I switch", "will my xp carry over", "why did you go quiet", "how much to keep this one",
    "the bot says it is moving, what do I do", "is my data safe in the move", "how do I add the new one"])
def test_move_questions_get_the_facts(q):
    assert "FACTS about moving" in ai.transfer_prompt(q)


@pytest.mark.parametrize("q", ["tell me a joke", "move the channel up", "I want to keep my streak", "what level am I"])
def test_ordinary_chat_does_not(q):
    assert ai.transfer_prompt(q) == ""


def test_website_chat_keeps_the_facts_for_a_follow_up():
    chat = [{"role": "user", "content": "why is the bot moving?"}, {"role": "assistant", "content": "x"},
            {"role": "user", "content": "and how long?"}]
    facts = dev_chat._transfer(chat)
    assert "FACTS about moving" in facts and ai.SUPPORT_TOKEN not in facts

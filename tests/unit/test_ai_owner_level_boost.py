"""Owner/admin XP-level-boost ACTION requests must reach the admin tools, not the canned level-up answer."""
import types

import pytest

from modules import ai_features as af
from modules.ai_command_allowlist import AI_COMMANDS_BY_NAME


@pytest.mark.parametrize("text", ["give me level 50", "set <@123> to level 25", "boost me 5x for 7 days",
                                  "gift boost to <@123>", "give me 500 xp", "level up <@123> to 40"])
def test_admin_actions_detected(text):
    assert af.is_admin_xp_action(text)


@pytest.mark.parametrize("text", ["how do I level up?", "how can i get more xp", "xp faster?"])
def test_plain_questions_not_actions(text):
    assert not af.is_admin_xp_action(text)


def _cog():
    from discord_bot.cogs.ai_tools import AIToolsCog
    return AIToolsCog(types.SimpleNamespace())


def test_quick_answer_bypassed_only_when_privileged():
    cog = _cog()
    g = types.SimpleNamespace(id=5)
    for phrase in ("boost my xp 5x for 7 days", "level up <@123> to 50", "give me 500 more xp to level up"):
        assert cog._quick_answer(phrase, True, g, privileged=False) is not None, phrase
        assert cog._quick_answer(phrase, True, g, privileged=True) is None, phrase
    assert cog._quick_answer("how do I level up?", True, g, privileged=True) is not None


def test_adminboost_is_owner_only():
    spec = AI_COMMANDS_BY_NAME["adminboost"]
    assert spec.owner_only and spec.ai_only

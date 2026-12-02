from discord_bot.cogs.automod import effective_action, VALID_FILTERS, VALID_ACTIONS


def test_override_wins_else_server_wide_else_delete():
    cfg = {"action": "kick", "filter_actions": {"word_filter": "warn", "spam": "timeout"}}
    assert effective_action(cfg, "word_filter") == "warn"
    assert effective_action(cfg, "spam") == "timeout"
    assert effective_action(cfg, "anti_invite") == "kick"            # no override: server-wide
    assert effective_action(cfg, None) == "kick"
    assert effective_action({}, "spam") == "delete"                   # nothing set at all


def test_garbage_overrides_are_ignored_and_ban_is_impossible():
    cfg = {"action": "warn", "filter_actions": {"word_filter": "ban", "spam": 5}}
    assert effective_action(cfg, "word_filter") == "warn"
    assert effective_action(cfg, "spam") == "warn"
    assert "ban" not in VALID_ACTIONS
    assert effective_action({"action": "ban"}, "word_filter") == "delete"


def test_every_enforce_call_names_its_filter():
    import re
    from pathlib import Path
    src = Path("discord_bot/cogs/automod.py").read_text()
    calls = re.findall(r"await self\._enforce\(message, config, .*\)\n", src)
    assert len(calls) == 4
    keys = {re.search(r'filter_key="(\w+)"', c).group(1) for c in calls}
    assert keys == VALID_FILTERS


def test_db_defaults_and_roundtrip_shape():
    from database import Database as D
    assert D._AUTOMOD_DEFAULTS["filter_actions"] == {}

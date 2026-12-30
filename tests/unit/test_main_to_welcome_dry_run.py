from scripts.main_to_welcome_dry_run import classify, summary


def test_classify():
    assert classify("discord_welcome_config", {"guild_id", "clone_id"}) == "move"
    assert classify("discord_pro_guilds", {"guild_id", "clone_id"}).startswith("skip: billing")
    assert classify("discord_prefix_settings", {"guild_id", "clone_key"}).startswith("review")
    assert classify("something", {"guild_id"}).startswith("review")
    assert classify("users", {"user_id"}) == ""


def test_summary_counts():
    data = {"needs_review": {}, "guilds": {1: {"welcome_bot_present": True, "tables": {
        "t": {"main": 1, "welcome": 2, "action": "move"}}}}}
    out = summary(data)
    assert "Main bot servers: 1" in out and "possible conflicts): 1" in out

from modules import rate_limit_alerts as rl


def test_detects_discord_py_messages():
    assert rl.is_rate_limit("We are being rate limited. PATCH https://discord.com/api/v10/channels/123456789012345678 responded with 429. Retrying in 2.50 seconds.")
    assert rl.is_rate_limit("Shard ID None WebSocket is ratelimited, waiting ~59 seconds")
    assert not rl.is_rate_limit("Shard connected")


def test_key_groups_same_route():
    a = rl.key_of("rate limited POST /channels/111111111111/messages retrying in 2.5 seconds")
    b = rl.key_of("rate limited POST /channels/222222222222/messages retrying in 9.1 seconds")
    assert a == b


def test_batcher_cooldown_and_counts():
    t = [0.0]
    b = rl.Batcher(cooldown=600, clock=lambda: t[0])
    msg = "We are being rate limited. Retrying in 3.0 seconds."
    b.add("discord.http", msg); b.add("discord.http", msg)
    rows = b.take()
    assert len(rows) == 1 and rows[0]["count"] == 2 and rows[0]["max_retry"] == 3.0
    b.add("discord.http", msg)
    assert b.take() == []              # inside the cooldown
    t[0] = 601.0
    b.add("discord.http", msg)
    assert len(b.take()) == 1


def test_ignores_other_lines_and_renders():
    b = rl.Batcher()
    b.add("discord.http", "all good")
    assert b.take() == []
    assert "rate limit" in rl.render([{"count": 1, "source": "discord.http", "sample": "x", "max_retry": 0.0}]).lower()

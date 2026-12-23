import asyncio
from types import SimpleNamespace

from discord_bot.cogs import prefix_commands as cog_mod
from modules import prefix_commands as pc


def test_validation():
    assert pc.validate_prefix("?")[0] == "?"
    for bad in ("", "a b", "/x", "@", "toolong"):
        assert pc.validate_prefix(bad)[1]
    assert pc.validate_command("Rules", "hi")[0] == ("rules", "hi")
    for name, reply in (("a b", "x"), ("a", ""), ("a", "@everyone"), ("a", "<@&1>")):
        assert pc.validate_command(name, reply)[1]


def test_parse():
    assert pc.parse("?Rules now", "?") == "rules"
    assert pc.parse("? rules", "?") is None and pc.parse("rules", "?") is None and pc.parse("?", "?") is None


def _run(monkeypatch, premium):
    async def is_premium(*a):
        return premium

    async def get_prefix(*a):
        return "?"

    async def list_commands(*a):
        return {"rules": "be kind"}
    monkeypatch.setattr(pc, "is_premium", is_premium)
    monkeypatch.setattr(pc, "get_prefix", get_prefix)
    monkeypatch.setattr(pc, "list_commands", list_commands)

    async def has_saved_prefix(*a):
        return False
    monkeypatch.setattr(pc, "has_saved_prefix", has_saved_prefix)
    sent = []

    async def send(text, **kw):
        sent.append(text)
    message = SimpleNamespace(author=SimpleNamespace(bot=False), guild=SimpleNamespace(id=1), content="?rules",
                              channel=SimpleNamespace(id=2, send=send))
    asyncio.run(cog_mod.PrefixCommandsCog(SimpleNamespace()).on_message(message))
    return sent


def test_only_premium_servers_get_replies(monkeypatch):
    assert _run(monkeypatch, True) == ["be kind"]
    assert _run(monkeypatch, False) == []

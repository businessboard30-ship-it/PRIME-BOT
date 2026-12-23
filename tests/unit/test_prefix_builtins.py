import asyncio
from types import SimpleNamespace

import discord

from discord_bot.cogs import _prefix_builtins as pb
from modules import prefix_commands as pc


def test_builtin_names_are_reserved():
    assert pc.validate_command("ban", "hi")[1]


def test_rank_problem():
    guild = SimpleNamespace(owner_id=1)
    mod = SimpleNamespace(id=2, top_role=5)
    assert pb.rank_problem(guild, mod, SimpleNamespace(id=3, top_role=4)) is None
    for target in (mod, SimpleNamespace(id=1, top_role=0), SimpleNamespace(id=3, top_role=5)):
        assert pb.rank_problem(guild, mod, target)


def _run(name, args, perms, allow=True, target_role=1):
    called, sent = [], []

    async def check(_i):
        return allow

    async def send(content=None, **kw):
        assert kw["allowed_mentions"].everyone is False
        sent.append(content)

    async def callback(*a):
        called.append(a)

    cog = SimpleNamespace(**{name: SimpleNamespace(callback=callback)})
    bot = SimpleNamespace(tree=SimpleNamespace(interaction_check=check, get_command=lambda n: None),
                          get_cog=lambda n: cog)
    target = SimpleNamespace(id=10**17, top_role=target_role)
    guild = SimpleNamespace(id=1, owner_id=5, get_member=lambda i: target)
    author = SimpleNamespace(id=2, top_role=3)
    channel = SimpleNamespace(id=3, send=send, permissions_for=lambda m: perms)
    message = SimpleNamespace(guild=guild, author=author, channel=channel)
    asyncio.run(pb.run(bot, message, name, args))
    return called, sent


def test_moderation_gates():
    args = [f"<@{10**17}>", "spam"]
    allowed = discord.Permissions(kick_members=True)
    assert _run("kick", args, allowed)[0]
    assert not _run("kick", args, discord.Permissions.none())[0]
    assert not _run("kick", args, allowed, allow=False)[0]
    assert not _run("kick", args, allowed, target_role=3)[0]
    assert not _run("unban", [str(10**17)], discord.Permissions.none())[0]

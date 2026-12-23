# path: discord_bot/cogs/_prefix_builtins.py
"""Text versions of some slash commands, run with a server's own saved prefix.

Each one goes through the same global gate as a slash command and calls the same cog code.
Replies are ordinary channel messages (nothing is private) and never ping anyone.
"""

import logging
import re

import discord
from discord import app_commands

from discord_bot.cogs._ai_interaction_proxy import ProxyInteraction
from modules import prefix_commands as pc

logger = logging.getLogger(__name__)

_USER = re.compile(r"^(?:<@!?(\d{15,21})>|(\d{15,21}))$")
_NO_PINGS = discord.AllowedMentions.none()
# command -> guild permission the caller needs before a target is even looked up
_MOD = {"kick": "kick_members", "ban": "ban_members", "timeout": "moderate_members",
        "untimeout": "moderate_members", "warn": None}
_USAGE = {"kick": "kick @member [reason]", "ban": "ban @member|ID [reason]", "unban": "unban ID",
          "timeout": "timeout @member minutes [reason]", "untimeout": "untimeout @member",
          "warn": "warn @member [reason]"}


class _Response:
    def __init__(self, send):
        self._send, self._done = send, False

    def is_done(self):
        return self._done

    async def defer(self, **_kw):
        self._done = True

    async def send_message(self, content=None, **kw):
        self._done = True
        return await self._send(content, **kw)


class _Followup:
    def __init__(self, send):
        self.send = send


def _proxy(bot, message, name, to=None):
    """A stand-in interaction that replies in the channel, or in `to` (a DM) when given."""
    proxy = ProxyInteraction(message, bot)
    proxy.command = bot.tree.get_command(name)
    target = to or message.channel

    async def send(content=None, **kw):
        kwargs = {k: kw[k] for k in ("embed", "embeds", "view", "file") if kw.get(k) is not None}
        return await target.send(content, allowed_mentions=_NO_PINGS, **kwargs)

    proxy.response, proxy.followup = _Response(send), _Followup(send)
    return proxy


def _user_id(token):
    match = _USER.match(token or "")
    return int(match.group(1) or match.group(2)) if match else None


async def _member(guild, user_id):
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound:
            return None
    return member


def rank_problem(guild, author, target):
    """Why `author` may not act on `target`, or None."""
    if target.id == author.id:
        return "You can't use that on yourself."
    if target.id == guild.owner_id:
        return "You can't use that on the server owner."
    if author.id != guild.owner_id and target.top_role >= author.top_role:
        return "Their highest role is the same as or above yours."
    return None


async def run(bot, message, name, args):
    proxy = _proxy(bot, message, name)
    try:
        # Blacklist, maintenance, kill switches, privileged-role lockout, clone redirects.
        if not await bot.tree.interaction_check(proxy):
            return
        await _dispatch(bot, message, name, args, proxy)
    except app_commands.CheckFailure as error:
        from discord_bot.cogs._perm_guard import GUARD_MESSAGE, TooManyPrivilegedMembers
        if isinstance(error, TooManyPrivilegedMembers):
            text = GUARD_MESSAGE.format(limit=error.limit, count=error.count)
        else:
            text = getattr(error, "message", "That command isn't available here.")
        await proxy.followup.send(text)
    except Exception:
        logger.exception("[prefix] %s failed in guild %s", name, message.guild.id)
        try:
            await proxy.followup.send("⚠️ That command didn't work. Try the slash version.")
        except discord.HTTPException:
            pass


async def _dispatch(bot, message, name, args, proxy):
    guild, author = message.guild, message.author
    prefix_usage = f"Usage: `{_USAGE.get(name, name)}` (put the server prefix in front)."

    if name in ("help", "invite", "rank", "leaderboard"):
        cog = bot.get_cog({"help": "HelpCog", "invite": "AdminCog"}.get(name, "LevelingCog"))
        if name == "rank":
            member = None
            if args:
                uid = _user_id(args[0])
                member = await _member(guild, uid) if uid else None
                if member is None:
                    return await proxy.followup.send("Mention a member of this server, or leave it empty.")
            return await cog.rank.callback(cog, proxy, member)
        return await getattr(cog, name).callback(cog, proxy)

    cog = bot.get_cog("ModerationCog")
    if name == "modlogs":
        if not proxy.permissions.moderate_members:
            return await proxy.followup.send("You need the **Timeout Members** permission to do that.")
        # Logs are private in the slash version, so send them by DM (without the page buttons).
        private = _proxy(bot, message, name, to=author)

        async def send(content=None, **kw):
            await author.send(content, embed=kw.get("embed"), allowed_mentions=_NO_PINGS)

        private.response = _Response(send)
        try:
            await cog.send_modlogs(private)
        except discord.Forbidden:
            return await proxy.followup.send("I couldn't DM you. Use `/modlogs` instead.")
        return await proxy.followup.send("Sent the mod logs to your DMs.")

    perm = _MOD.get(name, "ban_members")
    if perm and not getattr(proxy.permissions, perm):
        return await proxy.followup.send("You don't have permission to do that.")
    if name == "warn":
        from discord_bot.cogs.moderation import _require_warn_access
        if not await _require_warn_access(proxy):
            return await proxy.followup.send("You don't have permission to do that.")

    uid = _user_id(args[0]) if args else None
    if uid is None:
        return await proxy.followup.send(prefix_usage)
    if name == "unban":
        return await cog.unban.callback(cog, proxy, str(uid))

    member = await _member(guild, uid)
    if member is None and name != "ban":
        return await proxy.followup.send("That person isn't in this server.")
    if member is not None:
        problem = rank_problem(guild, author, member)
        if problem:
            return await proxy.followup.send(problem)

    rest = args[1:]
    if name == "timeout":
        if not rest or not rest[0].isdigit() or not 1 <= int(rest[0]) <= 40320:
            return await proxy.followup.send(prefix_usage)
        return await cog.timeout.callback(cog, proxy, member, int(rest[0]), " ".join(rest[1:])[:400] or "No reason given")
    if name == "untimeout":
        return await cog.untimeout.callback(cog, proxy, member)
    reason = " ".join(rest)[:400] or "No reason given"
    if name == "kick":
        return await cog.kick.callback(cog, proxy, member, reason)
    if name == "ban":
        return await cog.ban.callback(cog, proxy, str(uid), reason, 0)
    await cog.ai_warn(proxy, member, reason)


assert set(_USAGE) <= pc.BUILTINS

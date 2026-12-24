"""Starting on an EMPTY database while the bot is already in servers, without greeting anyone again.

It switches itself off per bot once that bot's panel scan has finished.

config.QUIET_REBUILD (temporary): nothing is sent or created unless a person used a slash command, button, menu or modal.
The servers the bot is in are remembered in quiet_baseline, and stay skipped by onboarding, nudge and announcement
passes after the switch is turned off. Reaction role panels are recovered from the bot's own messages.
"""
import asyncio
import logging
import time
import types

import discord

logger = logging.getLogger(__name__)

# discord.py's task names for work a person just asked for.
_USER_TASKS = ("CommandTree-invoker", "discord-ui-view-dispatch", "discord-ui-modal-dispatch", "discord-ui-dynamic-item")
_baseline: set = set()
SCAN_LIMIT = 200          # newest messages read per channel when looking for panels
_done = False             # this bot's rebuild has finished
_is_bot = False           # load() ran here, so this process follows its own bot's flag
_next_check = 0.0


def _key(clone_id) -> str:
    return f"quiet_rebuild_done:{clone_id or 0}"


def active() -> bool:
    import config
    return bool(getattr(config, "QUIET_REBUILD", False)) and not _done


def user_initiated() -> bool:
    task = asyncio.current_task()
    return bool(task) and task.get_name().startswith(_USER_TASKS)


def blocked() -> bool:
    return active() and not user_initiated()


async def dm_blocked() -> bool:
    """blocked(), for code that also runs outside a bot (API, payment hooks): those follow the main bot's flag."""
    global _done, _next_check
    if not blocked():
        return False
    if not _is_bot and time.monotonic() >= _next_check:
        _next_check = time.monotonic() + 300
        try:
            from database import db
            _done = bool(await db.get_global_setting(_key(None)))
        except Exception:
            logger.warning("[quiet-rebuild] couldn't read the finished flag", exc_info=True)
    return blocked()


async def finish(clone_id) -> None:
    global _done
    from database import db
    await db.set_global_setting(_key(clone_id), str(int(time.time())))
    _done = True
    logger.warning("[quiet-rebuild] finished: switched OFF, normal messages resume")


def seen(guild_id: int) -> bool:
    return guild_id in _baseline


def fresh(guilds) -> list:
    """The servers that may still get onboarding, nudges and announcements."""
    return [g for g in guilds if g.id not in _baseline]


def _guard(owner, name):
    original = getattr(owner, name)

    async def guarded(*args, **kwargs):
        if blocked():
            response = types.SimpleNamespace(status=403, reason="quiet rebuild")
            raise discord.Forbidden(response, "Blocked while QUIET_REBUILD is on")
        return await original(*args, **kwargs)

    setattr(owner, name, guarded)


def install() -> None:
    if not active() or getattr(discord.abc.Messageable, "_quiet_installed", False):
        return
    discord.abc.Messageable._quiet_installed = True
    _guard(discord.abc.Messageable, "send")
    for name in ("create_text_channel", "create_voice_channel", "create_category", "create_forum", "create_role",
                 "create_automod_rule"):
        _guard(discord.Guild, name)
    logger.warning("[quiet-rebuild] ON: no automatic messages, channels or roles")


async def _table(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS quiet_baseline (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                       "PRIMARY KEY (guild_id, clone_id))")


async def load(clone_id) -> None:
    global _done, _is_bot
    from database import db, get_pool
    _is_bot = True
    if await db.get_global_setting(_key(clone_id)):
        _done = True
    async with (await get_pool()).acquire() as conn:
        await _table(conn)
        rows = await conn.fetch("SELECT guild_id FROM quiet_baseline WHERE clone_id = $1", clone_id or 0)
    _baseline.update(r["guild_id"] for r in rows)


async def remember(clone_id, guild_ids) -> None:
    from database import get_pool
    ids = list(guild_ids)
    _baseline.update(ids)
    async with (await get_pool()).acquire() as conn:
        await _table(conn)
        await conn.executemany("INSERT INTO quiet_baseline (guild_id, clone_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                               [(g, clone_id or 0) for g in ids])


def panel_roles(message) -> list:
    """(role_id, label, emoji) for every reaction role button on a message."""
    out = []
    for row in message.components:
        for item in getattr(row, "children", [row]):
            custom_id = getattr(item, "custom_id", None) or ""
            if custom_id.startswith("rr:") and custom_id[3:].isdigit():
                emoji = getattr(item, "emoji", None)
                out.append((int(custom_id[3:]), item.label or "Role", str(emoji) if emoji else None))
    return out


async def recover_panels(bot) -> int:
    from database import db
    from modules import recovery_log
    found = unreadable = 0
    clone_id = getattr(bot, "clone_id", None)
    guilds = list(bot.guilds)
    for done, guild in enumerate(guilds):
        await recovery_log.progress(clone_id, len(guilds), done, unreadable)
        for channel in guild.text_channels:
            perms = channel.permissions_for(guild.me)
            if not (perms.read_messages and perms.read_message_history):
                unreadable += 1
                continue
            try:
                async for message in channel.history(limit=SCAN_LIMIT):
                    if message.author.id != bot.user.id:
                        continue
                    roles = panel_roles(message)
                    for role_id, label, emoji in roles:
                        if await db.add_reaction_role(guild.id, channel.id, message.id, role_id, label, emoji,
                                                      guild.owner_id or bot.user.id, clone_id=clone_id):
                            await recovery_log.record("panel", clone_id, guild.id, message.id, role_id, channel.name, label)
                    found += bool(roles)
            except discord.HTTPException:
                unreadable += 1
                logger.info("[quiet-rebuild] couldn't read #%s in %s", channel.id, guild.id)
            except Exception:
                logger.exception("[quiet-rebuild] panel scan failed in %s", guild.id)
    await recovery_log.progress(clone_id, len(guilds), len(guilds), unreadable)
    logger.warning("[quiet-rebuild] recovered %d reaction role panel(s)", found)
    await finish(clone_id)
    return found

"""Starting on an EMPTY database while the bot is already in servers, without greeting anyone again.

config.QUIET_REBUILD (temporary): nothing is sent or created unless a person used a slash command, button, menu or modal.
The servers the bot is in are remembered in quiet_baseline, and stay skipped by onboarding, nudge and announcement
passes after the switch is turned off. Reaction role panels are recovered from the bot's own messages.
"""
import asyncio
import logging
import types

import discord

logger = logging.getLogger(__name__)

# discord.py's task names for work a person just asked for.
_USER_TASKS = ("CommandTree-invoker", "discord-ui-view-dispatch", "discord-ui-modal-dispatch", "discord-ui-dynamic-item")
_baseline: set = set()
SCAN_LIMIT = 200          # newest messages read per channel when looking for panels
SCAN_WORKERS = 5          # servers scanned at once; kept low to leave Discord's rate limit for normal use


def active() -> bool:
    import config
    return bool(getattr(config, "QUIET_REBUILD", False))


def user_initiated() -> bool:
    task = asyncio.current_task()
    return bool(task) and task.get_name().startswith(_USER_TASKS)


def blocked() -> bool:
    return active() and not user_initiated()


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
    from database import get_pool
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


async def _scanned(clone_id) -> set:
    """Servers already searched for panels, so a redeploy carries on instead of starting over."""
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await conn.execute("CREATE TABLE IF NOT EXISTS quiet_scanned (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, "
                           "PRIMARY KEY (guild_id, clone_id))")
        ids = {r["guild_id"] for r in await conn.fetch("SELECT guild_id FROM quiet_scanned WHERE clone_id = $1", clone_id or 0)}
        if ids:
            return ids
        # A scan that finished before this table existed counts too.
        try:
            old = await conn.fetchrow("SELECT total, done FROM recovery_scan WHERE clone_id = $1", clone_id or 0)
        except Exception:
            return ids
        if old and old["total"] and old["done"] >= old["total"]:
            ids = set(_baseline)
            await conn.executemany("INSERT INTO quiet_scanned (guild_id, clone_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                                   [(g, clone_id or 0) for g in ids])
    return ids


async def _mark_scanned(guild_id, clone_id) -> None:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await conn.execute("INSERT INTO quiet_scanned (guild_id, clone_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                           guild_id, clone_id or 0)


async def recover_panels(bot) -> int:
    from database import db
    from modules import recovery_log
    found = unreadable = 0
    clone_id = getattr(bot, "clone_id", None)
    skip = await _scanned(clone_id)
    total = len(bot.guilds)
    guilds = [g for g in bot.guilds if g.id not in skip]
    if not guilds:
        return 0
    done = total - len(guilds)
    queue = iter(guilds)

    async def scan(guild):
        nonlocal found, unreadable
        complete = True
        for channel in guild.text_channels:
            if channel.last_message_id is None:      # nothing was ever posted, so no panel
                continue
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
            except discord.HTTPException as error:
                complete = complete and isinstance(error, discord.Forbidden)
                unreadable += 1
                logger.info("[quiet-rebuild] couldn't read #%s in %s", channel.id, guild.id)
            except Exception:
                complete = False
                logger.exception("[quiet-rebuild] panel scan failed in %s", guild.id)
        if complete:
            await _mark_scanned(guild.id, clone_id)

    async def worker():
        nonlocal done
        for guild in queue:          # one shared iterator, so each server is scanned once
            await scan(guild)
            done += 1
            await recovery_log.progress(clone_id, total, done, unreadable)

    await recovery_log.progress(clone_id, total, done, unreadable)
    await asyncio.gather(*(worker() for _ in range(SCAN_WORKERS)))
    logger.warning("[quiet-rebuild] recovered %d reaction role panel(s)", found)
    return found

# path: modules/prefix_commands.py
"""Premium custom commands with a per-server prefix: rules and storage shared by the dashboard API and the bot."""

import re

from database import db

DEFAULT_PREFIX = "!"
MAX_COMMANDS = 50
MAX_RESPONSE = 1500
BUILTINS = frozenset({"help", "invite", "rank", "leaderboard", "kick", "ban", "unban",
                      "timeout", "untimeout", "warn", "modlogs"})
_NAME = re.compile(r"^[a-z0-9_-]{1,32}$")
_MASS_MENTION = re.compile(r"@everyone|@here|<@&\d+>")


def validate_prefix(raw):
    """(prefix, error). 1-5 visible characters that don't collide with Discord's own syntax."""
    p = str(raw or "").strip()
    if not 1 <= len(p) <= 5 or any(c.isspace() for c in p):
        return None, "The prefix must be 1 to 5 characters with no spaces."
    if p[0] in "/@#<`":
        return None, "The prefix can't start with / @ # < or `."
    return p, None


def validate_command(name, response):
    """((name, response), error)."""
    name, response = str(name or "").strip().lower(), str(response or "").strip()
    if not _NAME.match(name):
        return None, "Names are 1 to 32 letters, numbers, - or _."
    if name in BUILTINS:
        return None, f"'{name}' is a built-in command. Choose another name."
    if not 1 <= len(response) <= MAX_RESPONSE:
        return None, f"The reply must be 1 to {MAX_RESPONSE} characters."
    if _MASS_MENTION.search(response):
        return None, "@everyone, @here and role mentions aren't allowed."
    return (name, response), None


def parse(content, prefix):
    """The command name a message invokes, or None."""
    if not content.startswith(prefix):
        return None
    rest = content[len(prefix):]
    if not rest or rest[0].isspace():
        return None
    name = rest.split()[0].lower()
    return name if _NAME.match(name) else None


async def is_premium(guild_id, clone_id=None) -> bool:
    """Premium on this bot or on the main bot. A failed lookup counts as not premium."""
    try:
        if await db.is_guild_premium_active(int(guild_id), clone_id):
            return True
        return clone_id is not None and bool(await db.is_guild_premium_active(int(guild_id), None))
    except Exception:
        return False


async def get_prefix(guild_id, clone_id=None) -> str:
    row = await db.fetchrow(
        "SELECT prefix FROM discord_prefix_settings WHERE guild_id = $1 AND clone_key = $2",
        int(guild_id), clone_id or 0)
    return row["prefix"] if row else DEFAULT_PREFIX


async def has_saved_prefix(guild_id, clone_id=None) -> bool:
    return await db.fetchrow(
        "SELECT 1 FROM discord_prefix_settings WHERE guild_id = $1 AND clone_key = $2",
        int(guild_id), clone_id or 0) is not None


async def set_prefix(guild_id, clone_id, prefix) -> None:
    await db.execute(
        "INSERT INTO discord_prefix_settings (guild_id, clone_key, prefix) VALUES ($1, $2, $3) "
        "ON CONFLICT (guild_id, clone_key) DO UPDATE SET prefix = EXCLUDED.prefix",
        int(guild_id), clone_id or 0, prefix)


async def list_commands(guild_id, clone_id=None) -> dict:
    rows = await db.fetch(
        "SELECT name, response FROM discord_prefix_commands WHERE guild_id = $1 AND clone_key = $2 ORDER BY name",
        int(guild_id), clone_id or 0)
    return {r["name"]: r["response"] for r in rows}


async def save_command(guild_id, clone_id, name, response, user_id) -> None:
    await db.execute(
        "INSERT INTO discord_prefix_commands (guild_id, clone_key, name, response, created_by) "
        "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (guild_id, clone_key, name) "
        "DO UPDATE SET response = EXCLUDED.response, created_by = EXCLUDED.created_by",
        int(guild_id), clone_id or 0, name, response, int(user_id))


async def delete_command(guild_id, clone_id, name) -> None:
    await db.execute(
        "DELETE FROM discord_prefix_commands WHERE guild_id = $1 AND clone_key = $2 AND name = $3",
        int(guild_id), clone_id or 0, str(name or "").lower())

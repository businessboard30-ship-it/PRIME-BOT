# path: modules/music_announcement.py
"""ONE-TIME announcement posted in every server's main channel: recent updates + the new Music section.

Rules the owner asked for:
  * once only, per server: a row in one_time_broadcasts is claimed BEFORE sending (primary key = key + guild + clone),
    so restarts, redeploys and a second bot process can never post it twice. A failed send releases the claim so a
    later start can retry; a successful send is permanent.
  * never the mod-log channel (or anything that looks like a log/staff channel): the main chat channel instead.
  * the link is masked and sits inside an embed, so Discord does not expand it into a preview card.
Disable entirely with the env var DISABLE_ONE_TIME_ANNOUNCEMENTS=1.
"""
from modules import quiet_rebuild
import asyncio
import logging
import os
from typing import Iterable, Optional

import discord

import config

logger = logging.getLogger(__name__)

ANNOUNCE_KEY = "music-section-2026-12"
START_DELAY_SECONDS = 90          # let the bot finish starting before posting anything
SEND_SPACING_SECONDS = 4          # gentle on Discord's rate limits across hundreds of servers
_AVOID = ("log", "mod", "admin", "staff", "audit", "ticket", "report", "bot-command", "bot-cmd", "private", "team")
_PREFER = ("general", "chat", "main", "lounge", "community", "announcement", "news", "welcome", "hangout")


def build_embed() -> discord.Embed:
    page = f"{config.WEBSITE_URL}/music/"
    e = discord.Embed(
        title="\U0001f384 Merry Christmas! What's new: Music + recent updates",
        description=(
            "\u2744\ufe0f Wishing every member of this server a warm, peaceful Christmas. "
            "Thank you for being here, and be kind to yourselves this season. You matter, and so does everyone in this chat. \U0001f56f\ufe0f\n\n"
            "\U0001f3b6 **New Music section.** Original tracks you can stream on our website. "
            f"[Open the Music page]({page}). Run `/music` or just ask the AI what music is available. A little something to enjoy over the holidays.\n\n"
            "\U0001f6e1\ufe0f **AI message scan.** Ask the AI to check a member's last 100 messages for racism or bad words, "
            "then act with one-tap Delete, Warn, Timeout or Kick buttons. Premium servers can scan every channel and use Ban.\n\n"
            "\U0001f4ca **Dashboard.** A new Music library page, in the same place as your other server settings.\n\n"
            "\U0001f9ed **Website.** A cleaner header, so every page link fits on one row.\n\n"
            "\U0001f381 Merry Christmas, and a happy, healthy new year to you and the people you love."),
        colour=0x1B6B3A)
    e.set_footer(text="Merry Christmas from the PRIME BOT team \U0001f9e6")
    return e


def _name_has(channel, words: Iterable[str]) -> bool:
    n = (getattr(channel, "name", "") or "").lower()
    return any(w in n for w in words)


def pick_channel(guild: discord.Guild, exclude_ids: Iterable[int] = ()) -> Optional[discord.TextChannel]:
    """The server's main chat channel the bot can post an embed in. Never a mod-log or log/staff-looking channel."""
    skip = {int(i) for i in exclude_ids if i}
    me = guild.me
    everyone = guild.default_role

    def ok(c) -> bool:
        if c is None or c.id in skip or _name_has(c, _AVOID):
            return False
        p = c.permissions_for(me)
        if not (p.view_channel and p.send_messages and p.embed_links):
            return False
        return c.permissions_for(everyone).view_channel      # public to members, i.e. a "main" channel, not a hidden one

    sys_ch = guild.system_channel
    if ok(sys_ch):
        return sys_ch
    chans = sorted(guild.text_channels, key=lambda c: c.position)
    for c in chans:
        if _name_has(c, _PREFER) and ok(c):
            return c
    return next((c for c in chans if ok(c)), None)


async def _ensure_table(conn) -> None:
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS one_time_broadcasts (
            key TEXT NOT NULL, guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL DEFAULT 0,
            sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (key, guild_id, clone_id))""")


async def _claim(guild_id: int, clone_id) -> bool:
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        await _ensure_table(conn)
        row = await conn.fetchrow(
            "INSERT INTO one_time_broadcasts (key, guild_id, clone_id) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING RETURNING 1",
            ANNOUNCE_KEY, guild_id, int(clone_id or 0))
        return row is not None


async def _release(guild_id: int, clone_id) -> None:
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM one_time_broadcasts WHERE key=$1 AND guild_id=$2 AND clone_id=$3",
                           ANNOUNCE_KEY, guild_id, int(clone_id or 0))


async def run(bot) -> None:
    """Fire-and-forget from on_ready. Never raises."""
    if os.getenv("DISABLE_ONE_TIME_ANNOUNCEMENTS", "").strip() in ("1", "true", "yes"):
        return
    try:
        from database import db
        await asyncio.sleep(START_DELAY_SECONDS)
        clone_id = getattr(bot, "clone_id", None)
        try:
            logs = await db.get_discord_modlog_channels(clone_id)
        except Exception:
            logs = []
        log_by_guild = {}
        for r in logs:
            log_by_guild.setdefault(int(r["guild_id"]), set()).add(int(r["log_channel_id"]))
        sent = 0
        for guild in quiet_rebuild.fresh(bot.guilds):
            try:
                channel = pick_channel(guild, log_by_guild.get(guild.id, ()))
                if channel is None or not await _claim(guild.id, clone_id):
                    continue                    # nowhere safe to post, or this server already got it
                try:
                    await channel.send(embed=build_embed(), allowed_mentions=discord.AllowedMentions.none())
                    sent += 1
                except (discord.Forbidden, discord.HTTPException):
                    await _release(guild.id, clone_id)     # not delivered: let a later start try again
                await asyncio.sleep(SEND_SPACING_SECONDS)
            except Exception:
                logger.warning("[music-announcement] guild %s failed", getattr(guild, "id", "?"), exc_info=True)
        logger.info("[music-announcement] posted in %d server(s)", sent)
    except Exception:
        logger.warning("[music-announcement] run failed", exc_info=True)

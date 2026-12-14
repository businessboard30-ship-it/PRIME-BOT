# path: discord_bot/cogs/_views_admin_cmds.py

"""
The Discord side of "@Bot warn @user Spamming" (owner / Administrator mention commands).

All the rules live in modules/admin_cmds.py (parse, authorize, plan, run) and are shared with the AI's hidden tools,
so this file only: checks the message really mentions THIS bot, asks admin_cmds who is allowed, finds the member,
shows the result as an embed, and for the destructive ones asks for a Confirm click first (the existing
ConfirmActionView, which only the person who asked can press). The permission check is repeated on the click.

Called from AIToolsCog.on_bot_chat BEFORE any AI call, so a recognised command costs no AI quota and the model never
sees it. Anything that is not a well-formed command returns False and carries on as ordinary chat.
"""

import logging
import re
from typing import Optional

import discord

from modules import admin_cmds as ac

logger = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()
GREEN = discord.Color.green()
RED = discord.Color.red()


def result_embed(result: ac.Result) -> discord.Embed:
    embed = discord.Embed(title=("✅ " if result.ok else "❌ ") + result.title[:240],
                          description=(result.description or None), color=GREEN if result.ok else RED)
    for name, value, inline in result.fields[:20]:
        embed.add_field(name=name[:250], value=(value or "—")[:1024], inline=inline)
    return embed


def error_embed(text: str, title: str = "Can't do that") -> discord.Embed:
    return discord.Embed(title="❌ " + title, description=text[:4000], color=RED)


async def _find_member(guild: discord.Guild, user_id: int) -> Optional[discord.Member]:
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.HTTPException:       # not in this server (NotFound) or Discord hiccup: treated as "can't find"
        return None


async def _reply(message: discord.Message, **kw) -> None:
    try:
        await message.reply(mention_author=False, allowed_mentions=NO_PINGS, **kw)
    except discord.HTTPException:
        logger.warning("[admin-cmds] couldn't post the reply in channel %s", getattr(message.channel, "id", None),
                       exc_info=True)


async def _send_result(message: discord.Message, bot, ctx: ac.Ctx, result: ac.Result) -> None:
    if result.kind == "leaderboard":
        from discord_bot.cogs._views_leveling_leaderboard import build_leaderboard_view
        view = await build_leaderboard_view(bot, ctx.guild, ctx.clone_id, mode="local", page=0,
                                            stats_for_user_id=ctx.actor.id)
        if view is None:
            return await _reply(message, embed=result_embed(ac.Result(True, "Leaderboard", "No XP earned yet.")))
        return await _reply(message, view=view)
    await _reply(message, embed=result_embed(result))


def _confirm_callback(bot, parsed: ac.Parsed, guild_id: int, clone_id):
    """What the Confirm button does. Everything is decided AGAIN here from the person who clicked: they must still be
    allowed, the member must still be there, and the plan is rebuilt against the server as it is now."""
    async def on_confirm(interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild or bot.get_guild(guild_id)
        actor = interaction.user
        denial = ac.authorize(actor.id, getattr(actor, "guild_permissions", None), clone_id) if guild else ac.DENIED
        if denial:
            return await interaction.edit_original_response(content=None, embed=error_embed(denial), view=None)
        target = await _find_member(guild, parsed.target_id) if parsed.target_id else None
        ctx = ac.make_ctx(guild, actor, clone_id)
        plan = await ac.plan_action(ctx, parsed, target)
        result = await ac.run_plan(plan)
        await interaction.edit_original_response(content=None, embed=result_embed(result), view=None)
    return on_confirm


async def handle_message(bot, message: discord.Message, content: str) -> bool:
    """True when this message was an admin command and has been answered (so the caller must not chat about it).
    `content` is the message with the bot's own mention removed. Never raises."""
    try:
        return await _handle(bot, message, content)
    except Exception:
        logger.exception("[admin-cmds] handler failed")
        await _reply(message, embed=error_embed("Something went wrong and I couldn't finish that. "
                                                "It may not have completed, so check before trying again.",
                                                "Something went wrong"))
        return True


async def _handle(bot, message: discord.Message, content: str) -> bool:
    guild, me = message.guild, getattr(bot, "user", None)
    if guild is None or me is None or message.author.bot:
        return False
    # An explicit "@Bot" typed in the message. A reply to the bot also lists it in message.mentions, which is not
    # enough: commands only run when the mention is really in the text.
    if not re.search(rf"<@!?{me.id}>", message.content or ""):
        return False
    parsed = ac.parse(content)
    if parsed is None:
        return False
    clone_id = getattr(bot, "clone_id", None)
    author = message.author
    denial = ac.authorize(author.id, getattr(author, "guild_permissions", None), clone_id)
    if denial:
        if parsed.action in ac.SOFT_DENY:
            return False                    # read-only view anyone can already get with /leaderboard: ordinary chat
        await _reply(message, embed=error_embed(denial, "Not allowed"))
        return True
    target = await _find_member(guild, parsed.target_id) if parsed.target_id else None
    ctx = ac.make_ctx(guild, author, clone_id)
    plan = await ac.plan_action(ctx, parsed, target)
    if plan.error:
        await _reply(message, embed=error_embed(plan.error))
        return True
    if plan.confirm:
        from discord_bot.cogs._views_moderation import ConfirmActionView
        view = ConfirmActionView(author.id, _confirm_callback(bot, parsed, guild.id, clone_id),
                                 confirm_label="Confirm", danger=True)
        await _reply(message, content="⚠️ " + plan.confirm, view=view)
        return True
    await _send_result(message, bot, ctx, await ac.run_plan(plan))
    return True

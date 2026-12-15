# path: discord_bot/cogs/ai_admin_ops.py

"""
AI-ONLY owner/Administrator tools: remove a member's last (or one specific) warning, list a member's warnings, add /
remove / set / reset XP, set / remove / reset levels, and look up XP + level progress. "Give John 500 XP", "set John's
level to 25", "remove John's last warning".

Same rules as the "@Bot warn @user" mention commands because it IS the same code: modules/admin_cmds.py decides who may
do it (the bot owner by Discord user ID on the main bot, or a member holding Administrator), validates the target and
the numbers (server owner, bots, role hierarchy, no negative XP/levels, Premium gate on XP edits) and does the work
through the existing storage. This file only turns the AI's arguments into the same Parsed command.

Hidden from Discord exactly like ai_server_ops.py: this cog is never added to the command tree (setup() hands the
commands to the AI-only registry), so they cost no command slots and nobody can type them.

Layers of checking, none of which trusts what the person SAID about themselves:
  1. the allowlist spec (needs_perms=administrator, bot_owner_ok) decides whether the tool is even offered / runnable,
  2. every plan_*/handler here calls admin_cmds.authorize() again with the asker's real Discord permissions,
  3. every mutating tool needs an explicit Confirm click, and the plan is rebuilt AFTER the click.
A failed step is reported as a failure; success is only ever reported from a Result that really completed.
"""

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from modules import admin_cmds as ac

logger = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()

XP_ACTIONS = {"give": "xp", "add": "xp", "remove": "removexp", "take": "removexp", "set": "setxp", "reset": "resetxp"}
LEVEL_ACTIONS = {"set": "setlevel", "remove": "removelevel", "reset": "resetlevel"}
READS = frozenset({"adminwarnlist", "adminxpinfo"})


async def _say(i, text: str, **kw):
    """Reply to whichever kind of interaction this is (fresh call, deferred /aichat message, confirm click, or the
    reply/mention-chat proxy that accepts fewer keywords)."""
    kw.setdefault("allowed_mentions", NO_PINGS)
    try:
        if i.response.is_done():
            return await i.followup.send(text[:1990], ephemeral=True, **kw)
        return await i.response.send_message(text[:1990], ephemeral=True, **kw)
    except TypeError:
        kw.pop("allowed_mentions", None)
        return await i.followup.send(text[:1990], ephemeral=True, **kw)


def _parsed(key: str, member, **kw) -> ac.Parsed:
    """The same Parsed the typed command would produce. ValueError carries a sentence to show."""
    mid = getattr(member, "id", None)
    if key == "adminwarn":
        reason = str(kw.get("reason") or "No reason given").strip()
        return ac.Parsed("warn", mid, reason=reason)
    if key == "adminunwarn":
        wid = int(kw.get("warn_id") or 0)
        return ac.Parsed("unwarn", mid, warn_id=str(wid) if wid else None)
    if key == "adminwarnlist":
        wid = int(kw.get("warn_id") or 0)
        return ac.Parsed("warninfo" if wid else "warns", mid, warn_id=str(wid) if wid else None)
    if key == "adminxpinfo":
        return ac.Parsed("xpinfo", mid)
    action = str(kw.get("action") or "").strip().lower()
    amount = int(kw.get("amount") or 0)
    table = XP_ACTIONS if key == "adminxp" else LEVEL_ACTIONS
    if action not in table:
        raise ValueError("`action` must be one of: " + ", ".join(sorted(set(table))) + ".")
    canon = table[action]
    if canon in ("resetxp", "resetlevel"):
        return ac.Parsed(canon, mid)
    if canon == "removelevel" and amount == 0:
        amount = 1                       # "remove a level" means one
    # str(): a negative number reaches parse_amount as "-5" and is refused there, same as typing it.
    return ac.Parsed(canon, mid, amount=str(amount))


def _describe(p: ac.Parsed, member) -> str:
    who = member.mention
    n = p.amount
    return {
        "warn": f"Issue a warning to {who}: {p.reason or 'No reason given'}",
        "unwarn": f"Remove {'warning #' + p.warn_id if p.warn_id else 'the most recent warning'} from {who}",
        "xp": f"Give {who} **{n}** XP", "removexp": f"Remove **{n}** XP from {who}",
        "setxp": f"Set {who}'s total XP to **{n}**", "resetxp": f"Reset ALL XP and the level for {who} to 0",
        "setlevel": f"Set {who} to level **{n}**", "removelevel": f"Take **{n}** level(s) off {who}",
        "resetlevel": f"Reset the level and ALL XP for {who} to 0",
    }.get(p.action, p.action)


class AIAdminOpsCog(commands.Cog):
    """See the module docstring: hidden from Discord, runnable only by the AI."""

    AI_CONFIRM_PROMPTS: dict = {}
    AI_CONFIRMED_HANDLERS: dict = {}

    def __init__(self, bot):
        self.bot = bot

    # ── shared engine ────────────────────────────────────────────────────
    async def _plan(self, key: str, i, member=None, **kw) -> ac.Plan:
        guild, actor = getattr(i, "guild", None), getattr(i, "user", None)
        if guild is None or actor is None:
            return ac.Plan(error="This only works inside a server.")
        clone_id = getattr(getattr(i, "client", None), "clone_id", None)
        denial = ac.authorize(actor.id, getattr(actor, "guild_permissions", None), clone_id)   # real permissions, every time
        if denial:
            return ac.Plan(error=denial)
        if member is None:
            return ac.Plan(error="Tell me which member (@mention).")
        try:
            parsed = _parsed(key, member, **kw)
        except ValueError as e:
            return ac.Plan(error=str(e))
        except (TypeError, OverflowError):
            return ac.Plan(error="The number must be a whole number.")
        return await ac.plan_action(ac.make_ctx(guild, actor, clone_id), parsed, member)

    async def _prompt(self, key: str, i, member=None, **kw):
        plan = await self._plan(key, i, member, **kw)
        if plan.error:
            return False, f"❌ {plan.error}"
        return True, _describe(_parsed(key, member, **kw), member) + "\nConfirm?"

    async def _confirmed(self, key: str, i, member=None, **kw):
        """Runs after the Confirm click: re-check the asker, re-plan against the server as it is NOW, then do it."""
        if not i.response.is_done():
            await i.response.defer(ephemeral=True)
        result = await ac.run_plan(await self._plan(key, i, member, **kw))
        await _say(i, result.as_text())

    async def _slash(self, i, key: str, member=None, **kw):
        """What the callback does if invoked directly (the AI normally goes through the Confirm hooks): reads run, writes ask."""
        plan = await self._plan(key, i, member, **kw)
        if plan.error:
            return await _say(i, f"❌ {plan.error}")
        if key in READS:
            return await _say(i, (await ac.run_plan(plan)).as_text())
        from discord_bot.cogs._views_moderation import ConfirmActionView

        async def go(ci):
            await self._confirmed(key, ci, member, **kw)
        await _say(i, _describe(_parsed(key, member, **kw), member),
                   view=ConfirmActionView(i.user.id, go, confirm_label="Confirm", danger=True))

    async def _boost(self, i, member, multiplier, days, confirmed: bool):
        """Owner-only XP boost gift: same db.activate_xp_boost as /levelrole giftboost. Re-checks the asker every time."""
        from modules.ai_server_ops import is_bot_owner_asker
        if not is_bot_owner_asker(i):
            return await _say(i, "❌ Only the bot owner can gift XP boosts.")
        if member is None:
            return await _say(i, "❌ Tell me which member (@mention).")
        if getattr(member, "bot", False):
            return await _say(i, "❌ Bots don't earn XP.")
        try:
            mult, d = float(multiplier), int(days)
        except (TypeError, ValueError):
            return await _say(i, "❌ The multiplier and the days must be numbers.")
        if not (1.0 <= mult <= 100.0) or not (1 <= d <= 365):
            return await _say(i, "❌ Multiplier must be 1-100 and days 1-365.")
        if not confirmed:
            return await _say(i, f"Gift {member.mention} a **{mult:g}x** XP boost for **{d}** day{'s' if d != 1 else ''}?\nConfirm?")
        if not i.response.is_done():
            await i.response.defer(ephemeral=True)
        from database import db
        clone_id = getattr(getattr(i, "client", None), "clone_id", None)
        try:
            row = await db.activate_xp_boost(i.guild.id, member.id, mult, d, clone_id=clone_id)
        except Exception:
            logger.exception("[ai_admin_ops] activate_xp_boost failed")
            return await _say(i, "❌ Something went wrong. Nothing was changed.")
        await _say(i, f"🎁 Gifted {member.mention} a **{row['multiplier']}x** XP boost for **{d}** day{'s' if d != 1 else ''} "
                      f"(expires <t:{int(row['expires_at'].timestamp())}:R>).")

    # ── the tools ────────────────────────────────────────────────────────
    @app_commands.command(name="adminwarn", description="[Owner/Admin] Issue a warning to a member")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", reason="Why the member is being warned")
    async def adminwarn(self, interaction: discord.Interaction, member: discord.Member, reason: str = "No reason given"):
        await self._slash(interaction, "adminwarn", member, reason=reason)

    @app_commands.command(name="adminunwarn", description="[Owner/Admin] Remove a member's most recent warning, or one by ID")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", warn_id="Warning ID to remove; leave out for the most recent")
    async def adminunwarn(self, interaction: discord.Interaction, member: discord.Member, warn_id: int = 0):
        await self._slash(interaction, "adminunwarn", member, warn_id=warn_id)

    @app_commands.command(name="adminwarnlist", description="[Owner/Admin] Show a member's warning history (or one warning by ID)")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", warn_id="Show just this warning ID")
    async def adminwarnlist(self, interaction: discord.Interaction, member: discord.Member, warn_id: int = 0):
        await self._slash(interaction, "adminwarnlist", member, warn_id=warn_id)

    @app_commands.command(name="adminxp", description="[Owner/Admin] Give, remove, set or reset a member's XP")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", action="give, remove, set or reset",
                           amount="Whole number of XP (not needed for reset)")
    async def adminxp(self, interaction: discord.Interaction, member: discord.Member, action: str, amount: int = 0):
        await self._slash(interaction, "adminxp", member, action=action, amount=amount)

    @app_commands.command(name="adminlevel", description="[Owner/Admin] Set, remove or reset a member's level")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", action="set, remove or reset",
                           amount="Level to set, or how many levels to remove (default 1)")
    async def adminlevel(self, interaction: discord.Interaction, member: discord.Member, action: str, amount: int = 0):
        await self._slash(interaction, "adminlevel", member, action=action, amount=amount)

    @app_commands.command(name="adminboost", description="[Bot owner] Gift a member a temporary XP boost")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)", multiplier="XP multiplier, e.g. 2 = double XP (1-100)",
                           days="How many days it lasts (1-365)")
    async def adminboost(self, interaction: discord.Interaction, member: discord.Member, multiplier: float = 2.0, days: int = 7):
        await self._boost(interaction, member, multiplier, days, confirmed=False)

    @app_commands.command(name="adminxpinfo", description="[Owner/Admin] Show a member's XP, level and progress to the next level")
    @app_commands.guild_only()
    @app_commands.describe(member="The member (@mention)")
    async def adminxpinfo(self, interaction: discord.Interaction, member: discord.Member):
        await self._slash(interaction, "adminxpinfo", member)


async def _boost_prompt(self, interaction, member=None, **kw):
    from modules.ai_server_ops import is_bot_owner_asker
    if not is_bot_owner_asker(interaction):
        return False, "❌ Only the bot owner can gift XP boosts."
    if member is None:
        return False, "❌ Tell me which member (@mention)."
    try:
        mult, d = float(kw.get("multiplier") or 2), int(kw.get("days") or 7)
    except (TypeError, ValueError):
        return False, "❌ The multiplier and the days must be numbers."
    if not (1.0 <= mult <= 100.0) or not (1 <= d <= 365):
        return False, "❌ Multiplier must be 1-100 and days 1-365."
    return True, f"Gift {member.mention} a **{mult:g}x** XP boost for **{d}** day{'s' if d != 1 else ''}?\nConfirm?"


async def _boost_confirmed(self, interaction, member=None, **kw):
    return await self._boost(interaction, member, kw.get("multiplier") or 2, kw.get("days") or 7, confirmed=True)


def _wire(cls):
    """One Confirm prompt + one confirmed handler per mutating tool (reads need neither)."""
    keys = ["adminwarn", "adminunwarn", "adminxp", "adminlevel"]
    for key in keys:
        async def prompt(self, interaction, member=None, _k=key, **kw):
            return await self._prompt(_k, interaction, member, **kw)

        async def handler(self, interaction, member=None, _k=key, **kw):
            return await self._confirmed(_k, interaction, member, **kw)

        setattr(cls, f"ai_{key}_prompt", prompt)
        setattr(cls, f"ai_{key}", handler)
        cls.AI_CONFIRM_PROMPTS[key] = f"ai_{key}_prompt"
        cls.AI_CONFIRMED_HANDLERS[key] = f"ai_{key}"
    cls.ai_adminboost_prompt, cls.ai_adminboost = _boost_prompt, _boost_confirmed
    cls.AI_CONFIRM_PROMPTS["adminboost"] = "ai_adminboost_prompt"
    cls.AI_CONFIRMED_HANDLERS["adminboost"] = "ai_adminboost"
    return keys + ["adminboost"]


WRITE_KEYS = _wire(AIAdminOpsCog)


async def setup(bot: commands.Bot):
    """Deliberately NOT bot.add_cog: these commands stay off Discord's command tree entirely (see module docstring)."""
    from modules.ai_command_guard import register_hidden_cog
    n = register_hidden_cog(AIAdminOpsCog(bot))
    logger.info("[ai_admin_ops] registered %s AI-only commands (not on the slash tree)", n)

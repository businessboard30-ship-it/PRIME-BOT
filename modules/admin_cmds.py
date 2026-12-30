# path: modules/admin_cmds.py

"""
Owner/Admin moderation + XP + level commands, shared by BOTH ways of reaching them:

  * "@Bot warn @user Spamming" typed in a server (discord_bot/cogs/_views_admin_cmds.py -> parse() below), and
  * the AI's hidden tools (discord_bot/cogs/ai_admin_ops.py).

Both go through the same three steps, so the rules cannot drift apart:

  1. authorize()     who may do this at all (bot owner, or a member holding Administrator), decided from IDs and the
                     permissions Discord itself reports for the member. Names and message text are never trusted.
  2. plan_action()   validate the target (member_problem: server owner, bots, role hierarchy), the numbers, the
                     Premium gate on XP edits, and say whether the action needs a Confirm click. Nothing is written.
  3. plan.run()      do it through the EXISTING storage (moderation_adapter -> user_warns, database.get_xp/add_xp/
                     set_xp -> discord_xp) and return a Result describing what REALLY happened.

No new tables. XP math is modules/xp_admin.py and modules/leveling.py, the same code the /xp panel uses, so the level
stored is always compute_level(total_xp) and the two can never disagree. Nothing here posts a level-up card.

Who counts as "the owner": config.DISCORD_CLONE_ADMIN_IDS, on the MAIN bot only (the same rule the AI guard's
bot_owner_ok override uses -- clones belong to customers). On a clone, a person needs Administrator in that server.
"""

from modules import primary_bot
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from database import db
from modules import moderation_adapter as mod
from modules import moderation_extra as modx
from modules import xp_admin as xa
from modules.leveling import compute_level, xp_for_level, xp_progress

logger = logging.getLogger(__name__)

DENIED = "Only the bot owner and server administrators can do that."
NO_REASON = "No reason given"
MAX_REASON = 500
HISTORY_SHOWN = 10

# ── what exists ──────────────────────────────────────────────────────────────────────────────────────────────────
# canonical action -> kind. Aliases are folded onto a canonical action in parse().
ALIASES = {"addxp": "xp", "givexp": "xp", "resetwarns": "clearwarns"}
WARN_WRITES = frozenset({"warn", "unwarn", "clearwarns"})
XP_WRITES = frozenset({"xp", "removexp", "setxp", "resetxp", "setlevel", "removelevel", "resetlevel"})
TARGET_READS = frozenset({"warns", "warninfo", "xpinfo", "levelinfo"})
NO_TARGET = frozenset({"leaderboard", "topxp", "toplevels", "topwarns", "warnlist"})
WRITES = WARN_WRITES | XP_WRITES
ALL_ACTIONS = WRITES | TARGET_READS | NO_TARGET
# Always ask "are you sure?" first: they wipe a record that cannot be rebuilt.
DESTRUCTIVE = frozenset({"clearwarns", "resetxp", "resetlevel"})
# Read-only public-ish views: for someone who is NOT allowed, the message is just treated as ordinary chat.
SOFT_DENY = frozenset({"leaderboard", "topxp", "toplevels"})

_MENTION = re.compile(r"<@!?(\d{15,25})>")


# ── parsing ──────────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Parsed:
    action: str
    target_id: Optional[int] = None
    amount: Optional[str] = None      # the number as typed; validated later by plan_action
    reason: str = ""
    warn_id: Optional[str] = None     # as typed; validated later
    error: Optional[str] = None       # the sentence is a command but malformed; shown to the (authorized) person


def parse(text: str) -> Optional[Parsed]:
    """Turns "warn @user Spamming" (bot mention already removed) into a Parsed, or None when it is not a command.

    Deliberately strict so ordinary chat is never hijacked: the verb must be the FIRST word, and every action that
    names a member needs that member's @mention right after the verb. "xp is fun", "warn John" (no mention) and
    "how many warns do I have" all return None and go on to normal AI chat."""
    text = (text or "").strip()
    if not text:
        return None
    verb, _, rest = text.partition(" ")
    verb = verb.strip().lower().strip(".,:;!?")
    action = ALIASES.get(verb, verb)
    if action not in ALL_ACTIONS:
        return None
    rest = rest.strip()
    if action in NO_TARGET:
        return Parsed(action)
    m = _MENTION.match(rest)
    if not m:
        return None
    target_id = int(m.group(1))
    after = rest[m.end():].strip()

    def bad(msg: str) -> Parsed:
        return Parsed(action, target_id, error=msg)

    if action == "warn":
        return Parsed(action, target_id, reason=(after or NO_REASON)[:MAX_REASON])
    if action in ("unwarn", "warninfo"):
        if not after:
            return Parsed(action, target_id)
        if len(after.split()) != 1:
            return bad("Use `%s @member` or `%s @member warning_id`." % (verb, verb))
        return Parsed(action, target_id, warn_id=after)
    if action == "warns":
        return Parsed(action, target_id) if not after else bad("Use `warns @member`.")
    if action in ("clearwarns", "resetxp", "resetlevel", "xpinfo", "levelinfo"):
        return Parsed(action, target_id) if not after else bad("Use `%s @member` with nothing after it." % verb)
    if action == "removelevel":
        if not after:
            return Parsed(action, target_id, amount="1")
    if not after:
        return bad("Tell me the number, for example `%s @member 500`." % verb)
    if len(after.split()) != 1:
        return bad("I need a single whole number after the member, for example `%s @member 500`." % verb)
    return Parsed(action, target_id, amount=after)


# ── who may do this ──────────────────────────────────────────────────────────────────────────────────────────────
def owner_ids() -> frozenset:
    try:
        import config
        return frozenset(int(x) for x in (getattr(config, "DISCORD_CLONE_ADMIN_IDS", ()) or ()))
    except Exception:
        return frozenset()


def is_bot_owner(user_id, clone_id=None) -> bool:
    """The real bot owner, by Discord user ID, on the main bot only. Never by name or message text."""
    if not primary_bot.is_primary(clone_id):
        return False
    try:
        return int(user_id) in owner_ids()
    except (TypeError, ValueError):
        return False


def authorize(user_id, perms, clone_id=None) -> Optional[str]:
    """None when allowed, otherwise the sentence to show. `perms` must be the permissions Discord reports for the
    member in THIS server (member.guild_permissions), never anything derived from what the person typed."""
    if is_bot_owner(user_id, clone_id):
        return None
    if perms is not None and getattr(perms, "administrator", False):
        return None
    return DENIED


# ── context, plan, result ────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Ctx:
    guild: object
    actor: object                    # the discord.Member who asked
    clone_id: Optional[int] = None
    bot_owner: bool = False


def make_ctx(guild, actor, clone_id=None) -> Ctx:
    return Ctx(guild, actor, clone_id, is_bot_owner(getattr(actor, "id", None), clone_id))


@dataclass
class Result:
    ok: bool
    title: str
    description: str = ""
    fields: List[Tuple[str, str, bool]] = field(default_factory=list)   # (name, value, inline)
    kind: str = "card"               # "card", or "leaderboard" (the caller renders the existing leaderboard panel)

    def as_text(self) -> str:
        lines = [("✅ " if self.ok else "❌ ") + f"**{self.title}**"]
        if self.description:
            lines.append(self.description)
        lines += [f"**{n}:** {v}" for n, v, _i in self.fields]
        return "\n".join(lines)[:1900]


@dataclass
class Plan:
    error: Optional[str] = None
    confirm: Optional[str] = None                       # set => ask "Confirm?" with this text before running
    run: Optional[Callable[[], Awaitable[Result]]] = None
    target_id: Optional[int] = None


def _fail(msg: str) -> Plan:
    return Plan(error=msg)


def _fmt(n) -> str:
    return f"{int(n):,}"


def _when(dt) -> str:
    try:
        return f"<t:{int(dt.timestamp())}:f>"
    except Exception:
        return "unknown"


def _warn_limits() -> Tuple[int, int]:
    """(warns before an automatic timeout, minutes), the same numbers /warn uses."""
    try:
        from discord_bot.cogs.moderation import DEFAULT_TIMEOUT_MINUTES, WARN_LIMIT_BEFORE_TIMEOUT
        return WARN_LIMIT_BEFORE_TIMEOUT, DEFAULT_TIMEOUT_MINUTES
    except Exception:
        return 3, 60


def _target_problem(ctx: Ctx, action: str, target) -> Optional[str]:
    if target is None:
        return "I can't find that member in this server."
    if getattr(target, "bot", False):
        return "That's a bot. Bots can't be warned and don't earn XP."
    if action in WRITES:
        from modules.ai_server_ops import member_problem
        return member_problem(ctx.guild, ctx.actor, target, allow_self=action in XP_WRITES, bot_owner=ctx.bot_owner)
    return None


def _need_int(raw: Optional[str], what: str) -> Tuple[Optional[int], Optional[str]]:
    n = xa.parse_amount(raw or "")
    if n is None:
        return None, f"{what} must be a whole number (no minus sign, decimals or letters)."
    return n, None


# ── planning (no writes) ─────────────────────────────────────────────────────────────────────────────────────────
async def plan_action(ctx: Ctx, p: Parsed, target) -> Plan:
    """Validates everything and returns what would happen. Call authorize() first; this still re-checks the parts
    that depend on the server (target, hierarchy, Premium), because the world may have changed since the last call."""
    if p.error:
        return _fail(p.error)
    action = p.action
    if action not in NO_TARGET:
        problem = _target_problem(ctx, action, target)
        if problem:
            return _fail(problem)
    try:
        return await _PLANNERS[action](ctx, p, target)
    except Exception:
        logger.exception("[admin-cmds] planning %s failed", action)
        return _fail("Something went wrong working that out. Nothing was changed.")


async def _premium_gate(ctx: Ctx) -> Optional[str]:
    """Level admin is a Premium feature (the /xp panel). The bot owner is exempt; everyone else needs it on."""
    if ctx.bot_owner:
        return None
    if await db.is_guild_premium_active(ctx.guild.id, ctx.clone_id):
        return None
    return "Adjusting XP and levels is a **Premium** feature in this server. Use **/premium** to see the options."


# warnings ----------------------------------------------------------------------------------------------------------
async def _plan_warn(ctx, p, target) -> Plan:
    async def run() -> Result:
        rec = await mod.add_warn_record(target.id, ctx.guild.id, ctx.actor.id, p.reason)
        await modx.log_action(ctx.guild.id, "warn", ctx.actor.id, target_user_id=target.id, reason=p.reason)
        limit, minutes = _warn_limits()
        note = ""
        if rec["count"] >= limit:
            try:
                await target.timeout(timedelta(minutes=minutes), reason=f"Reached {rec['count']}/{limit} warns")
                note = f"Timed out for {minutes} min for reaching the warn limit."
            except Exception as e:     # Forbidden (role above mine) or any HTTP error: the warn itself still stands
                logger.info("[admin-cmds] warn recorded but timeout failed: %s", e)
                note = "Warned, but I couldn't time them out (check my role position)."
        fields = [("Member", target.mention, True), ("Reason", p.reason, False),
                  ("Total warnings", f"{rec['count']}/{limit}", True), ("Moderator", ctx.actor.mention, True),
                  ("Warning ID", f"#{rec['id']}", True)]
        return Result(True, "Warning issued", note, fields)
    return Plan(run=run, target_id=target.id)


def _warn_id(p: Parsed) -> Tuple[Optional[int], Optional[str]]:
    if p.warn_id is None:
        return None, None
    n = xa.parse_amount(p.warn_id.lstrip("#"))
    if n is None or n < 1:
        return None, "The warning ID must be a whole number, for example `unwarn @member 42`."
    return n, None


async def _plan_unwarn(ctx, p, target) -> Plan:
    wid, err = _warn_id(p)
    if err:
        return _fail(err)

    async def run() -> Result:
        gone = await mod.remove_warn(target.id, ctx.guild.id, wid)
        if gone is None:
            what = f"warning #{wid}" if wid else "a warning to remove"
            return Result(False, "Nothing removed", f"{target.mention} has no {what} in this server.")
        await modx.log_action(ctx.guild.id, "unwarn", ctx.actor.id, target_user_id=target.id,
                              reason=f"removed warning #{gone['id']}")
        return Result(True, "Warning removed", "", [
            ("Member", target.mention, True), ("Removed", f"#{gone['id']}: {gone['reason'] or NO_REASON}", False),
            ("Warnings left", str(gone["remaining"]), True), ("Moderator", ctx.actor.mention, True)])
    return Plan(run=run, target_id=target.id)


async def _plan_clearwarns(ctx, p, target) -> Plan:
    count = await mod.get_warn_count(target.id, ctx.guild.id)
    if not count:
        return _fail(f"{target.mention} has no warnings to clear.")

    async def run() -> Result:
        removed = await mod.clear_warns_count(target.id, ctx.guild.id)
        await modx.log_action(ctx.guild.id, "unwarn", ctx.actor.id, target_user_id=target.id,
                              reason=f"cleared all warnings ({removed})")
        return Result(True, "Warnings cleared", "", [
            ("Member", target.mention, True), ("Removed", str(removed), True), ("Moderator", ctx.actor.mention, True)])
    return Plan(confirm=f"Clear all **{count}** warning{'s' if count != 1 else ''} for {target.mention}? "
                        "This can't be undone.", run=run, target_id=target.id)


async def _plan_warns(ctx, p, target) -> Plan:
    async def run() -> Result:
        total = await mod.get_warn_count(target.id, ctx.guild.id)
        limit, _m = _warn_limits()
        rows = await mod.list_warns(target.id, ctx.guild.id, HISTORY_SHOWN)
        fields = [("Member", target.mention, True), ("Total warnings", f"{total}/{limit}", True)]
        if rows:
            lines = [f"`#{r['id']}` {_when(r['created_at'])} by <@{r['warned_by']}>: {(r['reason'] or NO_REASON)[:120]}"
                     for r in rows]
            more = f"\n…and {total - len(rows)} older" if total > len(rows) else ""
            fields.append(("History (newest first)", "\n".join(lines)[:1000] + more, False))
        return Result(True, "Warnings", "" if rows else "No warnings on record. ✅", fields)
    return Plan(run=run, target_id=target.id)


async def _plan_warninfo(ctx, p, target) -> Plan:
    wid, err = _warn_id(p)
    if err:
        return _fail(err)
    if wid is None:
        return await _plan_warns(ctx, p, target)

    async def run() -> Result:
        w = await mod.get_warn(target.id, ctx.guild.id, wid)
        if w is None:
            return Result(False, "Not found", f"{target.mention} has no warning #{wid} in this server.")
        return Result(True, f"Warning #{w['id']}", "", [
            ("Member", target.mention, True), ("Moderator", f"<@{w['warned_by']}>", True),
            ("Date", _when(w["created_at"]), True), ("Server ID", str(ctx.guild.id), True),
            ("Reason", w["reason"] or NO_REASON, False)])
    return Plan(run=run, target_id=target.id)


async def _plan_topwarns(ctx, p, target) -> Plan:
    async def run() -> Result:
        rows = await mod.top_warns(ctx.guild.id, 10)
        if not rows:
            return Result(True, "Most warned members", "Nobody has any warnings. ✅")
        return Result(True, "Most warned members", "\n".join(
            f"`{i}.` <@{r['user_id']}>: **{r['count']}** warning{'s' if r['count'] != 1 else ''}"
            for i, r in enumerate(rows, 1)))
    return Plan(run=run)


async def _plan_warnlist(ctx, p, target) -> Plan:
    async def run() -> Result:
        rows = await mod.recent_warns(ctx.guild.id, 10)
        if not rows:
            return Result(True, "Recent warnings", "No warnings yet. ✅")
        return Result(True, "Recent warnings", "\n".join(
            f"`#{r['id']}` <@{r['user_id']}> by <@{r['warned_by']}> {_when(r['created_at'])}: "
            f"{(r['reason'] or NO_REASON)[:80]}" for r in rows)[:3900])
    return Plan(run=run)


# XP and levels ----------------------------------------------------------------------------------------------------
async def sync_level_roles(guild, member, new_level: int, clone_id, reason: str) -> Tuple[int, int, int]:
    """Gives/removes the level-reward roles so the member holds exactly those for new_level (same diff the /xp panel
    uses). Returns (added, removed, failed). A role above the bot's own can't be changed and counts as failed."""
    import discord
    rows = await db.get_level_roles(guild.id, clone_id=clone_id)
    existing = {r.id for r in guild.roles}
    add_ids, remove_ids = xa.roles_to_change(rows, [r.id for r in member.roles], new_level, existing)
    added = removed = failed = 0
    for rid, adding in [(i, False) for i in remove_ids] + [(i, True) for i in add_ids]:
        role = guild.get_role(rid)
        if role is None:
            continue
        try:
            await (member.add_roles(role, reason=reason) if adding else member.remove_roles(role, reason=reason))
            added += adding
            removed += not adding
        except discord.HTTPException:
            failed += 1
    return added, removed, failed


async def _change_xp(ctx: Ctx, target, mode: str, amount: Optional[int], title: str, verb_field: Optional[str]) -> Result:
    """The single place that writes a member's XP/level. mode is an xp_admin mode (level/xp/reduce/add/reset)."""
    before = await db.get_xp(ctx.guild.id, target.id, clone_id=ctx.clone_id)
    old_xp = int(before["total_xp"])
    old_level = compute_level(old_xp)
    new_xp, new_level = xa.plan_change(old_xp, mode, amount or 0)
    if mode == "add":
        # Atomic increment: an XP award that lands while we work is kept, and level is recomputed from the true total.
        row = await db.add_xp(ctx.guild.id, target.id, int(amount), new_level, clone_id=ctx.clone_id, count_nice=False)
        new_xp = int(row["total_xp"])
        new_level = compute_level(new_xp)
        old_xp = new_xp - int(amount)
    else:
        await db.set_xp(ctx.guild.id, target.id, new_xp, new_level, clone_id=ctx.clone_id)
    roles_note = ""
    try:
        fresh = ctx.guild.get_member(target.id) or target
        a, r, f = await sync_level_roles(
            ctx.guild, fresh, new_level, ctx.clone_id,
            f"admin command by {ctx.actor} ({ctx.actor.id}): level {old_level} -> {new_level}")
        if a or r:
            roles_note = f"Level roles: {r} removed, {a} added."
        if f:
            roles_note += f" ⚠️ I couldn't change {f} role{'s' if f != 1 else ''}: they sit above my highest role."
    except Exception:
        logger.exception("[admin-cmds] role sync failed after the XP change was saved")
        roles_note = "⚠️ XP and level were saved, but I couldn't update the level roles."
    await modx.log_action(ctx.guild.id, "xp_adjust", ctx.actor.id, target_user_id=target.id,
                          reason=f"{mode} {amount}: xp {old_xp}->{new_xp}, level {old_level}->{new_level}")
    logger.info("[admin-cmds] guild=%s clone=%s by=%s target=%s %s %s: xp %s->%s level %s->%s", ctx.guild.id,
                ctx.clone_id, ctx.actor.id, target.id, mode, amount, old_xp, new_xp, old_level, new_level)
    fields = [("Member", target.mention, True), ("Previous XP", _fmt(old_xp), True)]
    if verb_field:
        fields.append((verb_field, _fmt(amount), True))
    fields += [("New XP", _fmt(new_xp), True), ("Previous level", str(old_level), True), ("New level", str(new_level), True)]
    return Result(True, title, roles_note, fields)


async def _plan_xp(ctx, p, target) -> Plan:
    n, err = _need_int(p.amount, "The XP amount")
    if err or (err := xa.validate_amount("add", n)):
        return _fail(err)
    if gate := await _premium_gate(ctx):
        return _fail(gate)
    cur = int((await db.get_xp(ctx.guild.id, target.id, clone_id=ctx.clone_id))["total_xp"])
    if cur + n > xa.MAX_XP:
        return _fail(f"That would put them over the maximum of {_fmt(xa.MAX_XP)} XP.")

    async def run() -> Result:
        return await _change_xp(ctx, target, "add", n, "XP updated", "XP added")
    return Plan(run=run, target_id=target.id)


async def _plan_removexp(ctx, p, target) -> Plan:
    n, err = _need_int(p.amount, "The XP amount")
    if err or (err := xa.validate_amount("reduce", n)):
        return _fail(err)
    if gate := await _premium_gate(ctx):
        return _fail(gate)

    async def run() -> Result:      # xp_admin.plan_change floors at 0, so XP can never go negative
        return await _change_xp(ctx, target, "reduce", n, "XP updated", "XP removed")
    return Plan(run=run, target_id=target.id)


async def _plan_setxp(ctx, p, target) -> Plan:
    n, err = _need_int(p.amount, "The XP amount")
    if err or (err := xa.validate_amount("xp", n)):
        return _fail(err)
    if gate := await _premium_gate(ctx):
        return _fail(gate)

    async def run() -> Result:
        return await _change_xp(ctx, target, "xp", n, "XP set", None)
    return Plan(run=run, target_id=target.id)


async def _plan_resetxp(ctx, p, target) -> Plan:
    if gate := await _premium_gate(ctx):
        return _fail(gate)

    async def run() -> Result:
        return await _change_xp(ctx, target, "reset", None, "XP reset", None)
    return Plan(confirm=f"Reset **all XP and the level** for {target.mention} back to 0? This can't be undone.",
                run=run, target_id=target.id)


async def _plan_setlevel(ctx, p, target) -> Plan:
    n, err = _need_int(p.amount, "The level")
    if err or (err := xa.validate_amount("level", n)):
        return _fail(err)
    if gate := await _premium_gate(ctx):
        return _fail(gate)

    async def run() -> Result:      # lands exactly on the first XP of that level (xp_for_level), so level == compute_level(xp)
        return await _change_xp(ctx, target, "level", n, "Level updated", None)
    return Plan(run=run, target_id=target.id)


async def _plan_removelevel(ctx, p, target) -> Plan:
    n, err = _need_int(p.amount, "The number of levels")
    if err:
        return _fail(err)
    if not 1 <= n <= xa.MAX_LEVEL:
        return _fail(f"Levels to remove must be between 1 and {xa.MAX_LEVEL}.")
    if gate := await _premium_gate(ctx):
        return _fail(gate)
    cur_level = compute_level(int((await db.get_xp(ctx.guild.id, target.id, clone_id=ctx.clone_id))["total_xp"]))
    if cur_level <= 0:
        return _fail(f"{target.mention} is already at level 0.")

    async def run() -> Result:
        # Recomputed at run time: they may have levelled since the plan. Never below level 0.
        now = compute_level(int((await db.get_xp(ctx.guild.id, target.id, clone_id=ctx.clone_id))["total_xp"]))
        return await _change_xp(ctx, target, "level", max(0, now - n), "Level updated", None)
    return Plan(run=run, target_id=target.id)


async def _plan_resetlevel(ctx, p, target) -> Plan:
    if gate := await _premium_gate(ctx):
        return _fail(gate)

    async def run() -> Result:      # a member's level is derived from XP, so resetting the level resets the XP too
        return await _change_xp(ctx, target, "reset", None, "Level reset", None)
    return Plan(confirm=f"Reset the **level and all XP** for {target.mention} back to level 0? This can't be undone.\n"
                        "-# To only take levels off, use `removelevel @member 5` instead.",
                run=run, target_id=target.id)


async def _info(ctx, target, title: str, lead: str) -> Result:
    row = await db.get_xp(ctx.guild.id, target.id, clone_id=ctx.clone_id)
    xp = int(row["total_xp"])
    prog = xp_progress(xp)
    rank = await db.get_xp_rank(ctx.guild.id, target.id, clone_id=ctx.clone_id)
    done, need = prog["current_xp_in_level"], prog["xp_needed_for_next_level"]
    filled = int(10 * done / need) if need else 0
    bar = "▰" * filled + "▱" * (10 - filled)
    level_f, xp_f = ("Level", str(prog["level"])), ("Total XP", _fmt(xp))
    head = [level_f, xp_f] if lead == "level" else [xp_f, level_f]
    fields = [("Member", target.mention, True)] + [(n, v, True) for n, v in head]
    fields += [("Progress to next level", f"{bar} {_fmt(done)}/{_fmt(need)} XP", False),
               ("Next level at", f"{_fmt(xp_for_level(prog['level'] + 1))} XP", True)]
    if rank:
        fields.append(("Rank", f"#{int(rank['rank'])} of {int(rank['total_players'])}", True))
    return Result(True, title, "", fields)


async def _plan_xpinfo(ctx, p, target) -> Plan:
    async def run() -> Result:
        return await _info(ctx, target, "XP info", "xp")
    return Plan(run=run, target_id=target.id)


async def _plan_levelinfo(ctx, p, target) -> Plan:
    async def run() -> Result:
        return await _info(ctx, target, "Level info", "level")
    return Plan(run=run, target_id=target.id)


async def _plan_leaderboard(ctx, p, target) -> Plan:
    async def run() -> Result:
        return Result(True, "Leaderboard", kind="leaderboard")
    return Plan(run=run)


def _top_plan(by_level: bool):
    async def planner(ctx, p, target) -> Plan:
        async def run() -> Result:
            rows = await db.get_xp_leaderboard(ctx.guild.id, 10, clone_id=ctx.clone_id)
            if not rows:
                return Result(True, "Top levels" if by_level else "Top XP", "No XP earned yet.")
            # Level is derived from total_xp, so ranking by XP is ranking by level (ties broken as /leaderboard does).
            lines = [(f"`{i}.` <@{r['user_id']}>: level **{compute_level(int(r['total_xp']))}** ({_fmt(r['total_xp'])} XP)"
                      if by_level else
                      f"`{i}.` <@{r['user_id']}>: **{_fmt(r['total_xp'])}** XP (level {compute_level(int(r['total_xp']))})")
                     for i, r in enumerate(rows, 1)]
            return Result(True, "Top levels" if by_level else "Top XP", "\n".join(lines))
        return Plan(run=run)
    return planner


_PLANNERS: Dict[str, Callable] = {
    "warn": _plan_warn, "unwarn": _plan_unwarn, "clearwarns": _plan_clearwarns, "warns": _plan_warns,
    "warninfo": _plan_warninfo, "topwarns": _plan_topwarns, "warnlist": _plan_warnlist,
    "xp": _plan_xp, "removexp": _plan_removexp, "setxp": _plan_setxp, "resetxp": _plan_resetxp,
    "setlevel": _plan_setlevel, "removelevel": _plan_removelevel, "resetlevel": _plan_resetlevel,
    "xpinfo": _plan_xpinfo, "levelinfo": _plan_levelinfo, "leaderboard": _plan_leaderboard,
    "topxp": _top_plan(False), "toplevels": _top_plan(True),
}
assert set(_PLANNERS) == ALL_ACTIONS, "every action needs a planner"


async def run_plan(plan: Plan) -> Result:
    """Runs a plan and turns ANY failure into a failed Result, so a caller can never report success for something
    that did not complete."""
    if plan.error:
        return Result(False, "Can't do that", plan.error)
    try:
        return await plan.run()
    except Exception:
        logger.exception("[admin-cmds] action failed")
        return Result(False, "Something went wrong", "I couldn't finish that and it may not have completed. "
                                                     "Check with the warn/XP view before trying again.")

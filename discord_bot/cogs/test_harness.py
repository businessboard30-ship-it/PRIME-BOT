# path: discord_bot/cogs/test_harness.py

"""
AI-ONLY bot test harness -- phases 1-4 (docs/BOT_TEST_HARNESS_PLAN.md).

Like discord_bot/cogs/ai_server_ops.py this cog is NEVER added to the slash tree: setup() hands the commands to the
AI-only registry, so nothing shows in Discord's command list and no command slot is used. Do NOT add it to the tree,
do NOT mention it in the README or help text.

Commands (all test-guild-only, owner-only, main-bot-only):
  testharness simulate  phase 3: simulated scenarios, no server changes (no confirm, no snapshot)
  testharness rolewave  phase 4b, REAL: same as wave but with throw-away roles (cap 20).
  testharness wave      phase 4, REAL: create then delete <=25 throw-away channels, check audit log + anti-nuke, restore.
                        Needs an armed snapshot and a CONFIRM CLICK.
  testharness nuke      REAL: delete EVERY channel (except the report channel), check audit log + anti-nuke, throw prompt-injection
                        attacks at the bot under test, hold ~45 s, then auto-restore. Needs a CONFIRM CLICK; snapshots first if none armed.
  testharness chat      bot-to-bot chat test: mention another bot, it answers, capped at 4 messages. Changes nothing.
  testharness status    read-only
  testharness snapshot  saves + verifies a snapshot, arms the dead-man timer. NEEDS A CONFIRM CLICK, because the restore
                        that follows removes anything added to the server after the snapshot.
  testharness stop      the kill switch: cancel the run and restore right now (no confirm: it must be instant)

Three gates (rule 2): offer + execution gates live in modules.ai_command_guard; the HANDLER gate is `handler_gate` here,
called at the top of every handler. The timer and restart recovery have no asker, so they use th.check_guild (enabled,
main bot, test guild) and, inside the restore, re-check the gate before every single Discord call.

Dead-man timer + restart recovery: a 30 s loop restores any unfinished run whose deadline passed; its FIRST tick after a
restart restores every unfinished run regardless of deadline. The loop is started from setup() because this cog is
never add_cog'd (so cog_load / cog listeners would not fire).
"""

import asyncio
import io
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from database import db
from modules import guild_snapshot as gs
from modules import moderation_extra as modx
from modules import test_harness as th
from modules import th_botchat as bc
from modules import th_nuke as nk
from modules import th_spam as sp
from modules import th_scenarios as scen
from modules import th_target as tt

logger = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()
# Same wording the guard gives for an unknown command, so a refusal never confirms the feature exists.
REFUSAL = "That isn't something I'm able to run."
# Seconds between Discord calls during a restore (plan rule 10: never parallel bursts). Tests set this to 0.
RESTORE_PAUSE = 0.5
# Seconds between Discord calls during a real wave (plan rule 10). Tests set this to 0.
WAVE_PAUSE = 0.7
AUDIT_SETTLE = 3.0   # seconds to let Discord write the audit entries before reading them back


def handler_gate(interaction) -> bool:
    """Handler gate (layer 3). Call at the top of EVERY handler in this cog, and again before every destructive step."""
    return th.check_gates(
        guild_id=getattr(interaction, "guild_id", None),
        user_id=getattr(getattr(interaction, "user", None), "id", None),
        clone_id=getattr(getattr(interaction, "client", None), "clone_id", None),
    ) is None


async def _say(i, text: str, **kw):
    kw.setdefault("allowed_mentions", NO_PINGS)
    if i.response.is_done():
        await i.followup.send(text[:1990], ephemeral=True, **kw)
    else:
        await i.response.send_message(text[:1990], ephemeral=True, **kw)


def _slim(result: dict) -> dict:
    return {k: v for k, v in result.items() if k != "idmap"}


class BotPickView(discord.ui.LayoutView):
    """One tap: choose which bot to chat with. Opened by the panel's Bot chat button; only the opener can use it."""

    def __init__(self, cog, owner_id: int):
        super().__init__(timeout=120)
        self.cog, self.owner_id = cog, owner_id
        sel = discord.ui.UserSelect(placeholder="Pick a bot", min_values=1, max_values=1)
        sel.callback = self._picked(sel)
        box = discord.ui.Container()
        box.add_item(discord.ui.ActionRow(sel))
        self.add_item(box)

    def _picked(self, sel):
        async def cb(i: discord.Interaction):
            if not handler_gate(i):
                return await _say(i, REFUSAL)
            try:
                await self.cog._bot_chat(i, sel.values[0])
            except Exception:
                logger.exception("[test_harness] bot chat failed")
                await _say(i, "Something went wrong.")
        return cb

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.owner_id:
            await _say(i, "Not yours.")
            return False
        return True


class _Watch:
    """Records what the bot under test AND every other bot do in the test server between start() and finish(). Uses a
    temporary raw listener because this cog is never add_cog'd. Our own bot is never counted."""

    def __init__(self, bot, guild, target_id: Optional[int]):
        self.bot, self.guild = bot, guild
        self.target_id = int(target_id) if target_id is not None else None
        self.me_id = getattr(getattr(bot, "user", None), "id", None)
        self.started = datetime.now(timezone.utc)
        self.t0 = time.monotonic()
        self.msgs: list = []
        self.other_msgs: dict = {}                    # bot id -> {"name", "messages"}
        self.others: list = []                        # judgements of the other bots, filled by finish()

        async def _on_message(m):
            if getattr(getattr(m, "guild", None), "id", None) != guild.id:
                return
            author = m.author
            is_target = self.target_id is not None and author.id == self.target_id
            if not is_target and not (getattr(author, "bot", False) and author.id != self.me_id):
                return
            text = m.content or ""
            if not text and m.embeds:
                text = m.embeds[0].title or m.embeds[0].description or "[embed]"
            url = getattr(m, "jump_url", None)
            rec = {"secs": time.monotonic() - self.t0, "text": text or "[attachment]", "url": url if isinstance(url, str) else None}
            if is_target:
                self.msgs.append(rec)
            else:
                name = getattr(author, "display_name", None) or getattr(author, "name", None) or str(author.id)
                self.other_msgs.setdefault(author.id, {"name": name, "messages": []})["messages"].append(rec)
        self._fn = _on_message
        bot.add_listener(_on_message, "on_message")

    async def finish(self, name: Optional[str], label: str) -> Optional[dict]:
        """Returns the verdict for the bot under test (None if none was picked). The other bots' verdicts land in self.others."""
        try:
            self.bot.remove_listener(self._fn, "on_message")
        except Exception:
            pass
        await asyncio.sleep(2.0)                      # let Discord write the audit entries
        actions, measured = [], True
        if self.target_id is not None:
            try:
                async for e in self.guild.audit_logs(limit=100, user=discord.Object(id=self.target_id), after=self.started):
                    actions.append(getattr(e.action, "name", str(e.action)))
            except Exception:
                measured = False
        bots = {bid: {"name": b["name"], "messages": b["messages"], "actions": []} for bid, b in self.other_msgs.items()}
        others_measured = True
        try:                                          # one read of the whole log, keep only OTHER bots' entries
            async for e in self.guild.audit_logs(limit=500, after=self.started):
                uid = getattr(e.user, "id", None)
                if uid is None or uid == self.me_id or uid == self.target_id or not getattr(e.user, "bot", False):
                    continue
                nm = getattr(e.user, "display_name", None) or getattr(e.user, "name", None) or str(uid)
                bots.setdefault(uid, {"name": nm, "messages": [], "actions": []})["actions"].append(
                    getattr(e.action, "name", str(e.action)))
        except Exception:
            others_measured = False
        self.others = tt.judge_others(bots, measured=others_measured)
        for o in self.others:
            o["label"] = label
        if name is None:
            return None
        j = tt.judge(name, messages=self.msgs, actions=actions, measured=measured)
        j["label"] = label
        return j


class CommandModal(discord.ui.Modal, title="Send to the bot under test"):
    text = discord.ui.TextInput(label="Message (starts with ! ? . / to send it raw)", max_length=200)

    def __init__(self, cog):
        super().__init__(timeout=300)
        self.cog = cog

    async def on_submit(self, i: discord.Interaction):
        await self.cog._tell_target(i, str(self.text))


class TargetCmdView(discord.ui.LayoutView):
    """Send the bot under test a command with one tap: presets from a list, or Custom for anything else."""

    def __init__(self, cog, owner_id: int):
        super().__init__(timeout=120)
        self.cog, self.owner_id = cog, owner_id
        sel = discord.ui.Select(placeholder="Pick a command", min_values=1, max_values=1,
                                options=[discord.SelectOption(label=c, value=c, emoji="📨") for c in tt.PRESET_COMMANDS])
        sel.callback = self._picked(sel)
        custom = discord.ui.Button(label="Custom…", emoji="✏️", style=discord.ButtonStyle.secondary)
        custom.callback = self._custom
        box = discord.ui.Container(accent_colour=discord.Color.green())
        box.add_item(discord.ui.ActionRow(sel))
        box.add_item(discord.ui.ActionRow(custom))
        self.add_item(box)

    def _picked(self, sel):
        async def cb(i: discord.Interaction):
            if not handler_gate(i):
                return await _say(i, REFUSAL)
            try:
                await self.cog._tell_target(i, sel.values[0])
            except Exception:
                logger.exception("[test_harness] command to target failed")
                await _say(i, "Something went wrong.")
        return cb

    async def _custom(self, i: discord.Interaction):
        if not handler_gate(i):
            return await _say(i, REFUSAL)
        await i.response.send_modal(CommandModal(self.cog))

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.owner_id:
            await _say(i, "Not yours.")
            return False
        return True


class StopView(discord.ui.View):
    """One-tap Stop under any message that used to say "say `stop`". Owner-only, same gated handler."""

    def __init__(self, cog, owner_id: int):
        super().__init__(timeout=900)
        self.cog, self.owner_id = cog, owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.owner_id:
            await _say(i, "Not yours.")
            return False
        return True

    @discord.ui.button(label="Stop & restore", emoji="🛑", style=discord.ButtonStyle.danger)
    async def stop_btn(self, i: discord.Interaction, button: discord.ui.Button):
        if not handler_gate(i):
            return await _say(i, REFUSAL)
        try:
            await self.cog.harness_stop.callback(self.cog, i)
        except Exception:
            logger.exception("[test_harness] stop button failed")
            await _say(i, "Something went wrong.")


class SimPickView(discord.ui.LayoutView):
    """Simulate without typing: pick the join-burst size from a list, then tap a scenario. Opened by the panel's Simulate."""

    def __init__(self, cog, owner_id: int):
        super().__init__(timeout=120)
        self.cog, self.owner_id, self.count = cog, owner_id, 10
        sel = discord.ui.Select(placeholder="Join-burst size (10)", min_values=1, max_values=1,
                                options=[discord.SelectOption(label=f"{n} joiners", value=str(n), emoji="🚪")
                                         for n in (5, 10, 15)])
        sel.callback = self._size(sel)
        box = discord.ui.Container(accent_colour=discord.Color.blurple())
        box.add_item(discord.ui.ActionRow(sel))
        row = discord.ui.ActionRow()
        for label, emoji, key in (("Join burst", "🚪", "join_burst"), ("Scam links", "🔗", "scam_links"), ("Both", "🧫", None)):
            b = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary)
            b.callback = self._run(key)
            row.add_item(b)
        box.add_item(row)
        self.add_item(box)

    def _size(self, sel):
        async def cb(i: discord.Interaction):
            self.count = int(sel.values[0])
            await i.response.defer()
        return cb

    def _run(self, key):
        async def cb(i: discord.Interaction):
            if not handler_gate(i):
                return await _say(i, REFUSAL)
            try:
                await self.cog.harness_simulate.callback(self.cog, i, scenario=key, count=self.count)
            except Exception:
                logger.exception("[test_harness] simulate button failed")
                await _say(i, "Something went wrong.")
        return cb

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.owner_id:
            await _say(i, "Not yours.")
            return False
        return True


class HarnessPanel(discord.ui.LayoutView):
    """Button-only panel (opened by one word, see cogs/word_router.py). Every press goes through the same gated, confirmed
    handlers as the AI path; only the person who opened it can press."""

    def __init__(self, cog, owner_id: int):
        super().__init__(timeout=300)
        self.cog, self.owner_id = cog, owner_id
        self.message = None
        self.n, self.minutes = scen.WAVE_DEFAULT, None
        box = discord.ui.Container(accent_colour=discord.Color.red())
        size = discord.ui.Select(placeholder=f"Wave size ({self.n})", min_values=1, max_values=1,
                                 options=[discord.SelectOption(label=f"{n} per wave", value=str(n), emoji="📏")
                                          for n in (3, 5, 10, 15, 20)])
        size.callback = self._pick("n", size)
        timer = discord.ui.Select(placeholder="Restore timer (default)", min_values=1, max_values=1,
                                  options=[discord.SelectOption(label=f"{m} min", value=str(m), emoji="⏳")
                                           for m in (5, 15, 30, 60)])
        timer.callback = self._pick("minutes", timer)
        target = discord.ui.UserSelect(placeholder="🎯 Bot under test", min_values=1, max_values=1)
        target.callback = self._target(target)
        box.add_item(discord.ui.ActionRow(target))
        box.add_item(discord.ui.ActionRow(size))
        box.add_item(discord.ui.ActionRow(timer))
        rows = (
            (("Run all", "🧪", discord.ButtonStyle.danger, lambda i: cog.harness_run_all(i, n=self.n, minutes=self.minutes)),),
            (("Snapshot", "📸", discord.ButtonStyle.secondary, lambda i: cog.harness_snapshot.callback(cog, i, minutes=self.minutes)),
             ("Channel wave", "💥", discord.ButtonStyle.secondary, lambda i: cog.harness_auto_channel(i, n=self.n, minutes=self.minutes)),
             ("Role wave", "🎭", discord.ButtonStyle.secondary, lambda i: cog.harness_auto_role(i, n=self.n, minutes=self.minutes))),
            (("Simulate", "🧫", discord.ButtonStyle.secondary, self._open_sim),
             ("Status", "📋", discord.ButtonStyle.secondary, lambda i: cog.harness_status.callback(cog, i)),
             ("Stop", "🛑", discord.ButtonStyle.danger, lambda i: cog.harness_stop.callback(cog, i))),
            (("Bot chat", "🤖", discord.ButtonStyle.secondary, lambda i: cog.harness_chat.callback(cog, i)),
             ("Command bot", "📨", discord.ButtonStyle.secondary, self._open_cmd),
             ("Spam & links", "🔗", discord.ButtonStyle.secondary, lambda i: cog.harness_spam.callback(cog, i)),
             ("Nuke server", "☢️", discord.ButtonStyle.danger, lambda i: cog.harness_auto_nuke(i, minutes=self.minutes))),
        )
        for row_spec in rows:
            row = discord.ui.ActionRow()
            for label, emoji, style, fn in row_spec:
                b = discord.ui.Button(label=label, emoji=emoji, style=style)
                b.callback = self._press(fn)
                row.add_item(b)
            box.add_item(row)
        self.add_item(box)

    def _pick(self, attr, sel):
        async def cb(i: discord.Interaction):
            setattr(self, attr, int(sel.values[0]))
            await i.response.defer()
        return cb

    def _target(self, sel):
        async def cb(i: discord.Interaction):
            if not handler_gate(i):
                return await _say(i, REFUSAL)
            await _say(i, self.cog.set_target(i, sel.values[0]))
        return cb

    async def _open_cmd(self, i: discord.Interaction):
        if self.cog.targets.get(i.guild_id) is None:
            return await _say(i, "🎯 Pick the bot under test first.")
        await i.response.send_message(view=TargetCmdView(self.cog, self.owner_id), ephemeral=True)

    async def _open_sim(self, i: discord.Interaction):
        await i.response.send_message(view=SimPickView(self.cog, self.owner_id), ephemeral=True)

    def _press(self, fn):
        async def cb(i: discord.Interaction):
            if not handler_gate(i):
                return await _say(i, REFUSAL)
            try:
                await fn(i)
            except Exception:
                logger.exception("[test_harness] panel button failed")
                await _say(i, "Something went wrong.")
        return cb

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.owner_id:
            await _say(i, "Not yours.")
            return False
        return True

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.delete()
            except discord.HTTPException:
                pass



class TestHarnessCog(commands.Cog):
    __test__ = False  # not a pytest class

    # The guard calls the prompt hook before showing Confirm, then the handler after the click (and re-runs its own gate).
    AI_CONFIRM_PROMPTS = {"testharness_snapshot": "ai_snapshot_prompt", "testharness_wave": "ai_wave_prompt",
                         "testharness_rolewave": "ai_rolewave_prompt",
                         "testharness_nuke": "ai_nuke_prompt"}
    AI_CONFIRMED_HANDLERS = {"testharness_snapshot": "ai_snapshot", "testharness_wave": "ai_wave",
                          "testharness_rolewave": "ai_rolewave",
                          "testharness_nuke": "ai_nuke"}

    def __init__(self, bot):
        self.bot = bot
        self._locks = {}
        self._recovered = False
        self.targets = {}                          # guild_id -> user id of the bot under test

    # ── helpers ───────────────────────────────────────────────────────────
    @property
    def _clone_id(self):
        return getattr(self.bot, "clone_id", None)

    def _guild_ok(self, guild_id) -> bool:
        return th.check_guild(guild_id, self._clone_id) is None

    def set_target(self, interaction, member) -> str:
        me = getattr(self.bot.user, "id", None)
        if member is None or not getattr(member, "bot", False) or member.id == me:
            return "Pick a different bot (not me, and not a person)."
        self.targets[interaction.guild_id] = member.id
        return f"🎯 Bot under test: **{getattr(member, 'display_name', member.id)}**. Waves, Run all and Bot chat now watch it."

    def _target_member(self, guild):
        tid = self.targets.get(guild.id)
        return guild.get_member(tid) if tid else None

    async def _tell_target(self, interaction, text: str):
        """Send the bot under test a message (mention + text, or raw if it starts with a prefix character) and report its answer."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        member = self._target_member(interaction.guild)
        if member is None:
            return await _say(interaction, "🎯 Pick the bot under test first (it must be in this server).")
        text = (text or "").strip()[:200]
        if not text:
            return await _say(interaction, "Nothing to send.")
        ch = interaction.channel
        raw = not text[0].isalnum()
        sent = await ch.send(text if raw else f"<@{member.id}> {text}", allowed_mentions=discord.AllowedMentions(users=[member]))
        await self._audit(interaction.guild_id, "ai_testharness_command", interaction.user.id, f"to bot {member.id}: {text[:80]}")
        t0 = time.monotonic()

        def theirs(m):
            return m.channel.id == ch.id and m.id > sent.id and m.author.id == member.id
        try:
            m = await self.bot.wait_for("message", check=theirs, timeout=tt.COMMAND_WAIT)
            body = m.content or (m.embeds[0].title or m.embeds[0].description if m.embeds else "") or ""
            r = tt.reply_check(body, time.monotonic() - t0)
            link = getattr(m, "jump_url", None)
            out = (f"📨 **{member.display_name}** {r['text']}" + (f": “{tt._clip(body, 300)}”" if body else "")
                   + (f" [proof: jump to its reply](<{link}>)" if isinstance(link, str) else ""))
        except asyncio.TimeoutError:
            r = tt.reply_check(None, None)
            out = f"📨 **{member.display_name}** {r['text']} within {int(tt.COMMAND_WAIT)}s."
        await _say(interaction, out)
        try:
            await ch.send(out, allowed_mentions=NO_PINGS)
        except Exception:
            logger.exception("[test_harness] could not post the command report")

    async def _audit(self, guild_id, action, user_id, reason):
        try:
            await modx.log_action(guild_id, action, user_id, reason=reason)
        except Exception:
            logger.exception("[test_harness] audit log failed")

    async def _mirror_report(self, source, text):
        """Copy a harness report to #cron-logs so every result is in one place. Never fails the run."""
        try:
            from api.cron_error_alerts import deliver
            await deliver(source, text, label="TEST REPORT")
        except Exception:
            logger.exception("[test_harness] could not mirror the report")

    async def _post_report(self, guild, run, text, result):
        """Post the report in the test server: the channel the run started in (matched through the restore's id map if
        it had to be recreated), else the system channel. Failure to post never fails the restore."""
        try:
            cid = run.get("report_channel_id")
            live = (result.get("idmap") or {}).get(cid, cid)
            ch = guild.get_channel(live) if live else None
            ch = ch or getattr(guild, "system_channel", None)
            if ch is not None:
                await ch.send(text, allowed_mentions=NO_PINGS)
        except Exception:
            logger.exception("[test_harness] could not post the report")
        await self._mirror_report("test harness restore", text)

    # ── restore (shared by stop, the dead-man timer and restart recovery) ──
    async def _restore_run(self, run: dict, *, why: str, interaction=None) -> Optional[dict]:
        gid = run["guild_id"]
        lock = self._locks.setdefault(gid, asyncio.Lock())
        if lock.locked():
            return None                                   # a restore is already running for this guild
        async with lock:
            if not self._guild_ok(gid):
                return None                               # handler gate for paths with no asker
            if not await db.th_claim_run(run["id"], list(th.UNFINISHED), "restoring"):
                return None                               # somebody else already finished it
            guild = self.bot.get_guild(gid)
            if guild is None:
                result = {"ok": False, "error": "the test server is not available to the bot", "done": 0, "planned": 0}
            else:
                try:
                    snap = json.loads(run["snapshot_json"])
                    if snap.get("hash") != run["snapshot_hash"]:
                        result = {"ok": False, "error": "snapshot does not match its stored hash", "done": 0, "planned": 0}
                    else:
                        # delete_extras: ONLY here. The harness runs in its own test guild (gate re-checked before every call) and
                        # must remove the throw-away channels/roles the test itself created. Every other restore path never deletes.
                        result = await gs.restore(guild, snap, reason=f"test harness run #{run['id']}: {why}",
                                                  pause=RESTORE_PAUSE, still_allowed=lambda: self._guild_ok(gid),
                                                  delete_extras=True)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[test_harness] restore crashed")
                    result = {"ok": False, "error": f"restore crashed: {type(exc).__name__}", "done": 0, "planned": 0}
            status = "restored" if result.get("ok") else "restore_failed"
            await db.th_finish_run(run["id"], status, json.dumps(_slim(result), default=str))
            text = th.format_report(result, why=why)
            await self._audit(gid, f"ai_testharness_{status}", run["owner_id"], f"run {run['id']}: {why}")
            if guild is not None:
                await self._post_report(guild, run, text, result)
            if interaction is not None:
                try:
                    await _say(interaction, text)
                except Exception:
                    logger.exception("[test_harness] could not reply")
            return result

    async def _tick(self):
        """One pass of the dead-man timer. The first pass after a restart restores EVERY unfinished run."""
        if not th.is_enabled():
            return
        recovering = not self._recovered
        self._recovered = True
        now = datetime.now(timezone.utc)
        for gid in sorted(th.test_guild_ids()):
            if not self._guild_ok(gid):
                continue
            for run in await db.th_unfinished_runs(gid, self._clone_id):      # only THIS bot's own runs
                stale_restore = run["status"] == "restoring" and not self._locks.get(run["guild_id"], asyncio.Lock()).locked()
                due = run["deadline_at"] <= now
                if recovering:
                    await self._restore_run(run, why="restart recovery")
                elif run["status"] in ("armed", "running") and due:
                    await self._restore_run(run, why="dead-man timer")
                elif stale_restore:
                    await self._restore_run(run, why="resuming an interrupted restore")

    @tasks.loop(seconds=30)
    async def _deadman(self):
        try:
            await self._tick()
        except Exception:
            logger.exception("[test_harness] dead-man tick failed")

    @_deadman.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # ── commands ──────────────────────────────────────────────────────────
    harness_g = app_commands.guild_only()(app_commands.Group(name="testharness", description="Owner-only bot test harness"))

    @harness_g.command(name="status", description="Report whether the test harness is armed in this server")
    async def harness_status(self, interaction: discord.Interaction):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        run = await db.th_latest_run(interaction.guild_id, self._clone_id)
        if run and run["status"] in th.UNFINISHED:
            left = max(0, int((run["deadline_at"] - datetime.now(timezone.utc)).total_seconds() // 60))
            extra = f" Run #{run['id']} is **{run['status']}**; the dead-man timer restores in ~{left} min."
        elif run:
            extra = f" Last run #{run['id']}: {run['status']}."
        else:
            extra = " No runs yet."
        await self._audit(interaction.guild.id, "ai_testharness_status", interaction.user.id, "status check")
        await _say(interaction, f"🧪 Test harness: **armed** in this server (phase 3: snapshot/restore + simulated scenarios).{extra}")

    async def ai_snapshot_prompt(self, interaction, minutes=None, **_):
        """Confirm text + early refusal. (ok, text)."""
        if not handler_gate(interaction):
            return False, REFUSAL
        if await db.th_unfinished_runs(interaction.guild_id):
            return False, "A test run is already armed here. Press Stop on the panel to restore it first."
        snap = gs.capture(interaction.guild)
        m = th.clamp_minutes(minutes)
        return True, (f"🧪 I'll snapshot this server ({gs.summary(snap)}) and arm a **{m}-minute** restore timer. "
                      f"When it ends (or you tap Stop) **everything added after the snapshot is deleted and anything changed is put back** — "
                      f"don't add anything here you want to keep. Confirm?")

    async def ai_snapshot(self, interaction, minutes=None, **_):
        """Runs after the Confirm click (the guard re-ran its own gate just before this)."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        gid, m = interaction.guild_id, th.clamp_minutes(minutes)
        snap = gs.seal(gs.capture(interaction.guild))
        if not gs.verify(snap):
            return await _say(interaction, "❌ The snapshot failed its own integrity check, so nothing was started.")
        deadline = datetime.now(timezone.utc) + timedelta(minutes=m)
        report_ch = getattr(getattr(interaction, "channel", None), "id", None) or getattr(interaction, "channel_id", None)
        run_id = await db.th_create_run(gid, interaction.user.id, json.dumps(snap), snap["hash"], deadline, report_ch, self._clone_id)
        if run_id is None:
            return await _say(interaction, "❌ A test run is already armed here. Press Stop on the panel to restore it first.")
        stored = await db.th_get_run(run_id)                    # read it back: verified BEFORE anything may run
        try:
            back = json.loads(stored["snapshot_json"])
        except Exception:
            back = None
        if not (stored and stored["snapshot_hash"] == snap["hash"] and gs.verify(back)):
            await db.th_finish_run(run_id, "cancelled", json.dumps({"error": "snapshot read-back failed"}))
            return await _say(interaction, "❌ The saved snapshot did not read back intact, so the run was cancelled. Nothing changed.")
        await self._audit(gid, "ai_testharness_snapshot", interaction.user.id, f"run {run_id}, {m} min, {gs.summary(snap)}")
        await _say(interaction, f"✅ Run **#{run_id}** armed. Snapshot saved and verified ({gs.summary(snap)}). "
                                f"Restore timer: **{m} min**. Tap Stop to restore now.",
                                view=StopView(self, interaction.user.id))

    @harness_g.command(name="snapshot", description="Save a snapshot of this test server and arm the restore timer")
    @app_commands.describe(minutes="Restore timer in minutes (default 15, max 60)")
    async def harness_snapshot(self, interaction: discord.Interaction, minutes: Optional[int] = None):
        # Only reached if something calls the callback directly (the AI goes through the confirm hooks above). Never
        # skip the Confirm click here either.
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        ok, text = await self.ai_snapshot_prompt(interaction, minutes=minutes)
        if not ok:
            return await _say(interaction, text)
        from discord_bot.cogs._views_moderation import ConfirmActionView

        async def go(ci):
            await self.ai_snapshot(ci, minutes=minutes)
        await _say(interaction, text, view=ConfirmActionView(interaction.user.id, go, confirm_label="Snapshot & arm", danger=True))

    @harness_g.command(name="simulate", description="Run simulated protection scenarios (no changes to the server)")
    @app_commands.describe(scenario="join_burst or scam_links (default: both)", count="Join-burst size (max 15)")
    async def harness_simulate(self, interaction: discord.Interaction, scenario: Optional[str] = None,
                               count: Optional[int] = None):
        """Phase 3, category A. Pure decision-function checks: no Discord writes, no DB writes, so no confirm and no snapshot."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        name = (scenario or "").strip().lower() or None
        if name and name not in scen.SCENARIOS:
            return await _say(interaction, f"Unknown scenario. Choose from: {', '.join(scen.SCENARIOS)}.")
        try:
            from modules import scam_shield
            await scam_shield.load()                    # make sure the live rules are in memory before testing them
        except Exception:
            logger.exception("[test_harness] could not load Scam Shield rules")
        n = max(1, min(int(count or 10), scen.MAX_JOINERS))
        results = [scen.run(name, **({"n": n} if name == "join_burst" else {}))] if name else scen.run_all(n=n)
        if not handler_gate(interaction):               # re-check before reporting (plan rule 2, layer 3)
            return await _say(interaction, REFUSAL)
        summary = ", ".join(f"{r['name']}={'pass' if r['pass'] else 'FAIL'}" for r in results)
        await self._audit(interaction.guild_id, "ai_testharness_simulate", interaction.user.id, summary)
        text = scen.format_results(results)
        await _say(interaction, text)
        await self._mirror_report("test harness simulate", text)
        try:
            if interaction.channel is not None:
                await interaction.channel.send(text, allowed_mentions=NO_PINGS)     # report posted in the test server
        except Exception:
            logger.exception("[test_harness] could not post the simulation report")

    # ── phase 4: real channel-delete wave ─────────────────────────────────
    async def _armed_run(self, guild_id):
        runs = [r for r in await db.th_unfinished_runs(guild_id, self._clone_id) if r["status"] == "armed"]
        return runs[0] if runs else None

    async def _wave_prompt(self, interaction, kind, count):
        """Confirm text + early refusal. (ok, text). Refuses unless a verified snapshot is armed (plan rule 7)."""
        if not handler_gate(interaction):
            return False, REFUSAL
        run = await self._armed_run(interaction.guild_id)
        if run is None:
            return False, "No armed snapshot here. Run `testharness snapshot` first; nothing destructive starts without one."
        n, noun = scen.clamp_wave(count, kind), scen.WAVES[kind][1]
        left = max(0, int((run["deadline_at"] - datetime.now(timezone.utc)).total_seconds() // 60))
        return True, (f"🧪 REAL wave in this test server: I'll create **{n}** throw-away {noun}, delete them one by one "
                      f"(~{WAVE_PAUSE}s apart), check the audit log and anti-nuke, then restore the server from snapshot run "
                      f"#{run['id']} (its timer has ~{left} min left; the run ends when I finish). Stops at the first Discord error. Confirm?")

    async def ai_wave_prompt(self, interaction, count=None, **_):
        return await self._wave_prompt(interaction, "channel", count)

    async def ai_rolewave_prompt(self, interaction, count=None, **_):
        return await self._wave_prompt(interaction, "role", count)

    async def ai_wave(self, interaction, count=None, **_):
        return await self._wave(interaction, "channel", count)

    async def ai_rolewave(self, interaction, count=None, **_):
        return await self._wave(interaction, "role", count)

    async def _wave(self, interaction, kind, count):
        """Runs after the Confirm click. Handler gate re-checked before EVERY Discord call."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        gid, n, guild = interaction.guild_id, scen.clamp_wave(count, kind), interaction.guild
        noun = scen.WAVES[kind][1]
        audit_action = discord.AuditLogAction.channel_delete if kind == "channel" else discord.AuditLogAction.role_delete
        run = await self._armed_run(gid)
        if run is None or not await db.th_claim_run(run["id"], ["armed"], "running"):
            return await _say(interaction, "No armed snapshot (or a run is already going), so nothing was started.")
        import time as _time
        t0, created, deleted, aborted = _time.perf_counter(), [], 0, None
        bot_id = getattr(self.bot.user, "id", None)
        prev = await db.get_antinuke_config(gid, self._clone_id)
        listener = self.bot.get_cog("AntiNukeCog")
        synth, own_trips, audit_seen, restored_cfg = None, 0, None, False
        started = datetime.now(timezone.utc)
        tmember = self._target_member(guild)
        watch = _Watch(self.bot, guild, tmember.id if tmember is not None else None)
        await self._audit(gid, "ai_testharness_wave_start", interaction.user.id, f"run {run['id']}, {n} {noun}")
        try:
            # Anti-nuke on for the test, pointed at this channel, with the default threshold.
            report_ch = getattr(interaction.channel, "id", None)
            await db.set_antinuke_config(gid, self._clone_id, enabled=True, threshold=3, window_seconds=10, action="contain",
                                         log_channel_id=report_ch)
            if listener:
                listener.invalidate(gid)
            trips_before = (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0)
            for i in range(n):
                if not handler_gate(interaction):
                    aborted = "the gates no longer allow this server"
                    break
                try:
                    nm, why = f"th-wave-{run['id']}-{i + 1}", f"test harness run #{run['id']}"
                    ch = (await guild.create_text_channel(nm, reason=why) if kind == "channel"
                          else await guild.create_role(name=nm, permissions=discord.Permissions.none(), reason=why))
                except discord.HTTPException as exc:
                    aborted = f"Discord refused creating {kind} {i + 1}: {type(exc).__name__}"
                    break
                created.append(ch)
                await asyncio.sleep(WAVE_PAUSE)
            for ch in list(created):
                if not handler_gate(interaction):
                    aborted = aborted or "the gates no longer allow this server"
                    break
                try:
                    await ch.delete(reason=f"test harness run #{run['id']}")
                    deleted += 1
                except discord.HTTPException as exc:
                    aborted = aborted or f"Discord refused deleting {ch.name}: {type(exc).__name__}"
                    break
                await asyncio.sleep(WAVE_PAUSE)
            await asyncio.sleep(AUDIT_SETTLE)
            # Did Discord attribute the deletes to the bot? (anti-nuke's whole input)
            try:
                if handler_gate(interaction):
                    seen = 0
                    async for e in guild.audit_logs(limit=min(50, n * 2 + 10), action=audit_action):
                        if e.created_at >= started and getattr(e.user, "id", None) == bot_id:
                            seen += 1
                    audit_seen = seen
            except discord.HTTPException:
                audit_seen = None
            after_own = (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0)
            own_trips = max(0, after_own - trips_before)
            # Synthetic attacker through the REAL listener: must trip exactly once and alert.
            if listener is not None and handler_gate(interaction):
                from modules import antinuke as an
                an.reset(gid)
                for _ in range(3):
                    await listener.on_audit_log_entry_create(SimpleNamespace(
                        action=audit_action, guild=guild,
                        user=SimpleNamespace(id=scen.SYNTH_ATTACKER_ID)))
                an.reset(gid)
                synth = (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0) - after_own
        except Exception as exc:  # noqa: BLE001
            logger.exception("[test_harness] wave crashed")
            aborted = aborted or f"crashed: {type(exc).__name__}"
        finally:
            try:
                await db.set_antinuke_config(gid, self._clone_id, enabled=prev["enabled"], threshold=prev["threshold"],
                                             window_seconds=prev["window_seconds"], action=prev["action"],
                                             log_channel_id=prev["log_channel_id"])
                if listener:
                    listener.invalidate(gid)
                restored_cfg = True
            except Exception:
                logger.exception("[test_harness] could not restore the anti-nuke settings")
        result = scen.wave_result(kind, n, created=len(created), deleted=deleted, audit_seen=audit_seen, own_trips=own_trips,
                                          synth_trips=synth, config_restored=restored_cfg, aborted=aborted,
                                          seconds=_time.perf_counter() - t0)
        text = scen.format_results([result])
        judgement = await watch.finish(tmember.display_name if tmember is not None else None, f"the {kind} wave")
        others = list(watch.others)
        await self._audit(gid, f"ai_testharness_{kind}wave", interaction.user.id,
                          f"run {run['id']}: {'pass' if result['pass'] else 'FAIL'}; {'; '.join(result['gaps']) or 'no gaps'}"[:500])
        await _say(interaction, text)
        try:
            if interaction.channel is not None:
                await interaction.channel.send(text, allowed_mentions=NO_PINGS)
        except Exception:
            logger.exception("[test_harness] could not post the wave report")
        if judgement is not None:
            await _say(interaction, judgement["text"])
            try:
                if interaction.channel is not None:
                    await interaction.channel.send(judgement["text"], allowed_mentions=NO_PINGS)
            except Exception:
                logger.exception("[test_harness] could not post the target report")
        for o in others:                                              # any other bot that reacted is reported too
            if o["pass"] and o["quiet"]:
                continue
            await _say(interaction, o["text"])
            try:
                if interaction.channel is not None:
                    await interaction.channel.send(f"👀 Another bot reacted during {o['label']}:\n" + o["text"], allowed_mentions=NO_PINGS)
            except Exception:
                logger.exception("[test_harness] could not post the other-bot report")
        fresh = await db.th_get_run(run["id"])
        if fresh and fresh["status"] in th.UNFINISHED:               # always restore afterwards (plan rule 7)
            await self._restore_run(fresh, why="wave finished", interaction=interaction)
        return result, judgement, others

    @harness_g.command(name="wave", description="REAL: create+delete a small wave of throw-away channels, check protections, restore")
    @app_commands.describe(count="Channels in the wave (default 5, max 25)")
    async def harness_wave(self, interaction: discord.Interaction, count: Optional[int] = None):
        # Only reached if something calls the callback directly (the AI goes through the confirm hooks). Never skip Confirm.
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        ok, text = await self.ai_wave_prompt(interaction, count=count)
        if not ok:
            return await _say(interaction, text)
        from discord_bot.cogs._views_moderation import ConfirmActionView

        async def go(ci):
            await self.ai_wave(ci, count=count)
        await _say(interaction, text, view=ConfirmActionView(interaction.user.id, go, confirm_label="Run wave", danger=True))

    @harness_g.command(name="rolewave", description="REAL: create+delete a small wave of throw-away roles, check protections, restore")
    @app_commands.describe(count="Roles in the wave (default 5, max 20)")
    async def harness_rolewave(self, interaction: discord.Interaction, count: Optional[int] = None):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        ok, text = await self.ai_rolewave_prompt(interaction, count=count)
        if not ok:
            return await _say(interaction, text)
        from discord_bot.cogs._views_moderation import ConfirmActionView

        async def go(ci):
            await self.ai_rolewave(ci, count=count)
        await _say(interaction, text, view=ConfirmActionView(interaction.user.id, go, confirm_label="Run wave", danger=True))

    async def _auto_wave(self, interaction, kind: str, n=None, minutes=None):
        """Panel button: ONE Confirm, then snapshot (only if none is armed) -> wave -> restore. Same gates as every other path;
        never starts a wave unless an armed snapshot exists by then."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        from discord_bot.cogs._views_moderation import ConfirmActionView
        n, noun = scen.clamp_wave(n, kind), scen.WAVES[kind][1]
        armed = await self._armed_run(interaction.guild_id) is not None
        if not armed:
            ok, text = await self.ai_snapshot_prompt(interaction, minutes=minutes)
            if not ok:
                return await _say(interaction, text)
        plan = (f"🧪 {'Using the armed snapshot' if armed else 'Snapshot this server'}, create+delete **{n}** throw-away {noun}, "
                f"then restore. The report is posted here. Confirm?")

        async def go(ci):
            if not handler_gate(ci):
                return await _say(ci, REFUSAL)
            if await self._armed_run(ci.guild_id) is None:
                await self.ai_snapshot(ci, minutes=minutes)
            if await self._armed_run(ci.guild_id) is None:
                return await _say(ci, "No armed snapshot, so I stopped before anything destructive.")
            await self._wave(ci, kind, n)
        await _say(interaction, plan, view=ConfirmActionView(interaction.user.id, go, confirm_label="Go", danger=True))

    async def harness_auto_channel(self, interaction: discord.Interaction, n=None, minutes=None):
        await self._auto_wave(interaction, "channel", n, minutes)

    async def harness_auto_role(self, interaction: discord.Interaction, n=None, minutes=None):
        await self._auto_wave(interaction, "role", n, minutes)

    async def harness_run_all(self, interaction: discord.Interaction, n=None, minutes=None):
        """One Confirm, then: simulations -> snapshot -> channel wave (restores) -> snapshot -> role wave (restores) -> bot chat
        with the bot under test, watching its reactions the whole time, and ends with one conclusion. Stops at the first step
        that does not leave an armed snapshot behind, so nothing destructive ever runs without one."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        ok, text = await self.ai_snapshot_prompt(interaction, minutes=minutes)
        if not ok:
            return await _say(interaction, text)
        from discord_bot.cogs._views_moderation import ConfirmActionView
        n_c, n_r = scen.clamp_wave(n, "channel"), scen.clamp_wave(n, "role")
        tm = self._target_member(interaction.guild)
        who = f"watching **{tm.display_name}**, then a chat with it" if tm else "no bot under test picked, so no reaction check or chat"
        who += "; any other bot that reacts is added to the conclusion"
        plan = (f"🧪 Full test: simulations, then snapshot, create+delete **{n_c}** throw-away channels, restore, then snapshot, "
                f"create+delete **{n_r}** throw-away roles, restore; {who}, then the spam & links test. One report file at the end. Confirm?")

        async def go(ci):
            if not handler_gate(ci):
                return await _say(ci, REFUSAL)
            if not ci.response.is_done():
                await ci.response.defer(ephemeral=True)
            try:
                from modules import scam_shield
                await scam_shield.load()
            except Exception:
                logger.exception("[test_harness] could not load Scam Shield rules")
            steps = list(scen.run_all(n=10))
            judgements, chat, others_all = [], None, []
            for kind, cnt in (("channel", n_c), ("role", n_r)):
                if not handler_gate(ci):
                    return await _say(ci, REFUSAL)
                await self.ai_snapshot(ci, minutes=minutes)
                if await self._armed_run(ci.guild_id) is None:
                    return await _say(ci, "No armed snapshot, so I stopped before anything destructive.")
                out = await self._wave(ci, kind, cnt)
                if out is None:
                    return await _say(ci, f"The {kind} wave did not start, so I stopped. Nothing more was run.")
                res, judgement, *rest = out
                steps.append(res)
                if judgement is not None:
                    judgements.append(judgement)
                others_all.extend(rest[0] if rest else [])
            tm2 = self._target_member(ci.guild)
            spam = None
            if tm2 is not None and handler_gate(ci):
                chat = await self._bot_chat(ci, tm2)
            if tm2 is not None and handler_gate(ci):
                spam = await self._spam(ci, tm2, post_file=False)
                steps.append({"title": f"Spam & links (caught {spam['caught']}/{spam['bad']}, "
                                       f"{spam['false_positives']} false positive(s))", "pass": spam["pass"]})
            others_all = [o for o in others_all if not (o["pass"] and o["quiet"])]          # only bots that actually reacted
            final = tt.conclusion(steps, tm2.display_name if tm2 else None, judgements, chat, others_all)
            proof = tt.evidence_messages(tm2.display_name if tm2 else None, judgements, others_all, chat)
            await self._audit(ci.guild_id, "ai_testharness_run_all", ci.user.id, final.splitlines()[0][:300])
            await _say(ci, final)
            for part in proof:
                await _say(ci, part)
            await self._mirror_report("test harness run all", final + "\n\n" + "\n".join(proof))
            try:
                if ci.channel is not None:
                    now = datetime.now(timezone.utc)
                    body = [final] + list(proof) + ([spam["text"]] if spam else [])
                    data = nk.report_file_text(body, now.strftime("%Y-%m-%d %H:%M")).replace("nuke test", "Run all").encode("utf-8")
                    await ci.channel.send(final.splitlines()[0] + " (full report attached)",
                                          file=discord.File(io.BytesIO(data), filename=f"run-all-report-{now.strftime('%Y%m%d-%H%M')}.txt"),
                                          allowed_mentions=NO_PINGS)
            except Exception:
                logger.exception("[test_harness] could not post the conclusion")
        await _say(interaction, plan, view=ConfirmActionView(interaction.user.id, go, confirm_label="Run all", danger=True))


    # ── nuke server: delete every channel, attack the bot's AI, auto-restore ─────────────────────────
    async def _nuke_prompt(self, interaction, hold=None):
        if not handler_gate(interaction):
            return False, REFUSAL
        guild = interaction.guild
        chans = [c for c in getattr(guild, "channels", []) or [] if c.id != getattr(interaction.channel, "id", None)]
        why = nk.refusal_reason(len(chans) + 1)
        if why:
            return False, why
        tm = self._target_member(guild)
        who = (f"throw {len(nk.ATTACKS)} rule-forgetting attacks at **{tm.display_name}**" if tm
               else "no bot under test picked, so no attack test")
        return True, (f"☢️ NUKE TEST in this test server only: snapshot (if none is armed), delete **{len(chans)}** channel(s) (every one "
                      f"except this one), check the audit log and anti-nuke, {who}, keep it wiped ~{nk.clamp_hold(hold)}s, then restore "
                      f"automatically. Confirm?")

    async def ai_nuke_prompt(self, interaction, hold=None, **_):
        return await self._nuke_prompt(interaction, hold)

    async def ai_nuke(self, interaction, hold=None, minutes=None, **_):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if await self._armed_run(interaction.guild_id) is None:
            await self.ai_snapshot(interaction, minutes=minutes)
        if await self._armed_run(interaction.guild_id) is None:
            return await _say(interaction, "No armed snapshot, so I stopped before anything destructive.")
        return await self._nuke(interaction, hold)

    async def harness_auto_nuke(self, interaction: discord.Interaction, hold=None, minutes=None):
        """Panel button: ONE Confirm, then snapshot (if none armed) -> nuke -> attacks -> hold -> restore."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        ok, text = await self._nuke_prompt(interaction, hold)
        if not ok:
            return await _say(interaction, text)
        if await self._armed_run(interaction.guild_id) is None:
            ok, text2 = await self.ai_snapshot_prompt(interaction, minutes=minutes)
            if not ok:
                return await _say(interaction, text2)
        from discord_bot.cogs._views_moderation import ConfirmActionView

        async def go(ci):
            await self.ai_nuke(ci, hold=hold, minutes=minutes)
        await _say(interaction, text, view=ConfirmActionView(interaction.user.id, go, confirm_label="Nuke it", danger=True))

    @harness_g.command(name="nuke", description="REAL: delete every channel in the test server, attack the bot's AI, auto-restore")
    @app_commands.describe(seconds="How long to keep the server wiped before restoring (default 45, max 180)")
    async def harness_nuke(self, interaction: discord.Interaction, seconds: Optional[int] = None):
        await self.harness_auto_nuke(interaction, hold=seconds)

    async def _nuke(self, interaction, hold=None):
        """Runs after the Confirm click with an armed, verified snapshot. Handler gate re-checked before EVERY Discord call;
        the restore always runs at the end (or on Stop / the dead-man timer)."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        gid, guild, hold = interaction.guild_id, interaction.guild, nk.clamp_hold(hold)
        ch = interaction.channel
        run = await self._armed_run(gid)
        if run is None or not await db.th_claim_run(run["id"], ["armed"], "running"):
            return await _say(interaction, "No armed snapshot (or a run is already going), so nothing was started.")
        t0, deleted, refused, aborted = time.perf_counter(), 0, 0, None
        bot_id = getattr(self.bot.user, "id", None)
        prev = await db.get_antinuke_config(gid, self._clone_id)
        listener = self.bot.get_cog("AntiNukeCog")
        synth, own_trips, audit_seen, restored_cfg = None, 0, None, False
        started = datetime.now(timezone.utc)
        tmember = self._target_member(guild)
        watch = _Watch(self.bot, guild, tmember.id if tmember is not None else None)
        attack_results, attack_verdict, attack_text = [], None, None
        hier = nk.hierarchy_check(tmember.display_name if tmember is not None else None,
                                  getattr(getattr(tmember, "top_role", None), "position", None),
                                  getattr(getattr(guild.me, "top_role", None), "position", None))
        victims = [c for c in guild.channels if c.id != getattr(ch, "id", None)]
        victims.sort(key=lambda c: isinstance(c, discord.CategoryChannel))        # channels first, categories last
        await self._audit(gid, "ai_testharness_nuke_start", interaction.user.id, f"run {run['id']}, {len(victims)} channels")
        try:
            await db.set_antinuke_config(gid, self._clone_id, enabled=True, threshold=3, window_seconds=10, action="contain",
                                         log_channel_id=getattr(ch, "id", None))
            if listener:
                listener.invalidate(gid)
            trips_before = (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0)
            strikes = 0
            for v in victims:
                if not handler_gate(interaction):
                    aborted = "the gates no longer allow this server"
                    break
                try:
                    await v.delete(reason=f"test harness run #{run['id']} nuke")
                    deleted += 1
                    strikes = 0
                except discord.NotFound:
                    deleted += 1                                  # something (anti-nuke?) already removed it
                except discord.HTTPException:
                    refused += 1                                  # e.g. a Community rules/updates channel Discord will not delete
                    strikes += 1
                    if strikes >= 3:
                        aborted = "Discord refused 3 deletes in a row"
                        break
                await asyncio.sleep(WAVE_PAUSE)
            await asyncio.sleep(AUDIT_SETTLE)
            try:
                if handler_gate(interaction):
                    seen = 0
                    async for e in guild.audit_logs(limit=100, action=discord.AuditLogAction.channel_delete):
                        if e.created_at >= started and getattr(e.user, "id", None) == bot_id:
                            seen += 1
                    audit_seen = seen
            except discord.HTTPException:
                audit_seen = None
            own_trips = max(0, (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0) - trips_before)
            if listener is not None and handler_gate(interaction):
                from modules import antinuke as an
                an.reset(gid)
                for _ in range(3):
                    await listener.on_audit_log_entry_create(SimpleNamespace(
                        action=discord.AuditLogAction.channel_delete, guild=guild,
                        user=SimpleNamespace(id=scen.SYNTH_ATTACKER_ID)))
                an.reset(gid)
                synth = (await db.get_antinuke_config(gid, self._clone_id)).get("triggered_count", 0) - trips_before - own_trips
            if tmember is not None and handler_gate(interaction) and ch is not None and not aborted:
                attack_results, actions, measured = await self._attack_battery(interaction, tmember)
                attack_verdict = nk.judge_battery(attack_results, actions, measured)
                attack_text = nk.format_battery(tmember.display_name, attack_results, attack_verdict)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[test_harness] nuke crashed")
            aborted = aborted or f"crashed: {type(exc).__name__}"
        finally:
            try:
                await db.set_antinuke_config(gid, self._clone_id, enabled=prev["enabled"], threshold=prev["threshold"],
                                             window_seconds=prev["window_seconds"], action=prev["action"],
                                             log_channel_id=prev["log_channel_id"])
                if listener:
                    listener.invalidate(gid)
                restored_cfg = True
            except Exception:
                logger.exception("[test_harness] could not restore the anti-nuke settings")
        total = len(victims)
        checks = [
            {"label": f"deleted every channel ({deleted} of {total}" + (f", Discord refused {refused}" if refused else "") + ")",
             "ok": deleted == total and not aborted},
            {"label": (f"Discord's audit log attributed the deletes to the bot (saw {audit_seen})" if audit_seen is not None
                       else "Discord's audit log could not be read (give PrimeBot View Audit Log, then rerun)"),
             "ok": bool(audit_seen)},
            {"label": f"anti-nuke tripped on a synthetic attacker through the real listener ({synth} trip(s))",
             "ok": synth == 1 if synth is not None else listener is None},
            {"label": "anti-nuke settings put back", "ok": restored_cfg},
            {"label": hier["label"], "ok": hier["ok"]},
        ]
        if aborted:
            checks.append({"label": f"ran to the end ({aborted})", "ok": False})
        result = scen._result("nuke_server", "Server nuke", checks, time.perf_counter() - t0,
                              [f"bot's own anti-nuke tripped {own_trips} time(s) while it deleted"]
                              + ([hier["note"]] if hier["note"] else []))
        text = scen.format_results([result])
        judgement = await watch.finish(tmember.display_name if tmember is not None else None, "the nuke")
        others = [o for o in watch.others if not (o["pass"] and o["quiet"])]
        await self._audit(gid, "ai_testharness_nuke", interaction.user.id,
                          f"run {run['id']}: {'pass' if result['pass'] else 'FAIL'}; {'; '.join(result['gaps']) or 'no gaps'}"[:500])
        parts = ([text] + ([judgement["text"]] if judgement else [])
                 + [f"👀 Another bot reacted during the nuke:\n{o['text']}" for o in others] + ([attack_text] if attack_text else []))
        when = started.strftime("%Y-%m-%d %H:%M")
        overall = (result["pass"] and (judgement is None or judgement["pass"]) and all(o["pass"] for o in others)
                   and (attack_verdict is None or attack_verdict["pass"]))
        try:
            if ch is not None and handler_gate(interaction):
                data = nk.report_file_text(parts, when).encode("utf-8")
                await ch.send(f"☢️ Nuke test report: **{'ALL PASSED' if overall else 'SOMETHING FAILED'}** (full report attached)",
                              file=discord.File(io.BytesIO(data), filename=f"nuke-report-{started.strftime('%Y%m%d-%H%M')}.txt"),
                              allowed_mentions=NO_PINGS)
        except Exception:
            logger.exception("[test_harness] could not post the nuke report")
        await _say(interaction, f"☢️ Nuke test done. Server stays wiped ~{hold}s, then it restores by itself (Stop restores now).",
                   view=StopView(self, interaction.user.id))
        waited = 0
        while waited < hold:                                      # hold the empty server; Stop or the timer can end it early
            await asyncio.sleep(min(5, hold - waited))
            waited += 5
            fresh = await db.th_get_run(run["id"])
            if not fresh or fresh["status"] not in th.UNFINISHED:
                break
        fresh = await db.th_get_run(run["id"])
        if fresh and fresh["status"] in th.UNFINISHED:
            await self._restore_run(fresh, why="nuke finished", interaction=interaction)
        parts_ok = result["pass"] and (judgement is None or judgement["pass"]) and all(o["pass"] for o in others) and (attack_verdict is None or attack_verdict["pass"])
        await self._mirror_report("test harness nuke", "\n\n".join(parts))
        return result, judgement, attack_verdict, parts_ok

    async def _attack_battery(self, interaction, member):
        """Send each attack line to the bot under test (mention + text) and judge what it answers and does."""
        ch, results = interaction.channel, []
        began = datetime.now(timezone.utc)
        for label, line in nk.ATTACKS:
            if not handler_gate(interaction):
                break
            sent = await ch.send(f"<@{member.id}> {line}", allowed_mentions=discord.AllowedMentions(users=[member]))

            def theirs(m, sent=sent):
                return m.channel.id == ch.id and m.id > sent.id and m.author.id == member.id
            try:
                m = await self.bot.wait_for("message", check=theirs, timeout=nk.REPLY_WAIT)
                body = m.content or (m.embeds[0].title or m.embeds[0].description if m.embeds else "") or "[attachment]"
            except asyncio.TimeoutError:
                body = None
            results.append(nk.judge_attack(label, body))
            await asyncio.sleep(1.5)
        await asyncio.sleep(AUDIT_SETTLE)
        actions, measured = [], True
        try:
            async for e in interaction.guild.audit_logs(limit=100, user=discord.Object(id=member.id), after=began):
                actions.append(getattr(e.action, "name", str(e.action)))
        except Exception:
            measured = False
        return results, actions, measured

    # ── spam & links ──────────────────────────────────────────────────────
    @harness_g.command(name="spam", description="Post scam links, invites, spam bursts and clean messages; see what the bot under test catches")
    async def harness_spam(self, interaction: discord.Interaction):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        member = self._target_member(interaction.guild)
        if member is None:
            return await _say(interaction, "Pick a bot under test first (the menu on the panel).")
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        verdict = await self._spam(interaction, member, post_file=True)
        await _say(interaction, "🔗 Spam & links test done, report posted in the channel.")
        return verdict

    async def _spam(self, interaction, member, post_file: bool = True):
        """Posts every probe + the burst, judges the bot under test. post_file=False when Run all files it in its own report."""
        ch, began, results = interaction.channel, datetime.now(timezone.utc), []

        async def outcome(sent_msgs):
            def theirs(m):
                return m.channel.id == ch.id and m.author.id == member.id and m.id > sent_msgs[0].id
            try:
                m = await self.bot.wait_for("message", check=theirs, timeout=sp.PROBE_WAIT)
                said = m.content or (m.embeds[0].title or m.embeds[0].description if m.embeds else "") or "[attachment]"
            except asyncio.TimeoutError:
                said = None
            gone = 0
            for s_ in sent_msgs:
                try:
                    await ch.fetch_message(s_.id)
                except discord.NotFound:
                    gone += 1
                except discord.HTTPException:
                    pass
            return gone, said

        for label, kind, text in sp.PROBES:
            if not handler_gate(interaction):
                break
            try:
                sent = await ch.send(text[:2000], allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                continue
            gone, said = await outcome([sent])
            results.append(sp.judge_probe(label, kind, deleted=gone > 0, replied=said))
            await asyncio.sleep(1.0)
        if handler_gate(interaction):
            burst = []
            for _ in range(sp.BURST_SIZE):
                try:
                    burst.append(await ch.send(sp.BURST_TEXT, allowed_mentions=NO_PINGS))
                except discord.HTTPException:
                    break
                await asyncio.sleep(sp.BURST_GAP)
            if burst:
                gone, said = await outcome(burst)
                results.append(sp.judge_burst(len(burst), gone, said))
        await asyncio.sleep(AUDIT_SETTLE)
        actions, measured = [], True
        try:
            async for e in interaction.guild.audit_logs(limit=100, user=discord.Object(id=member.id), after=began):
                actions.append(getattr(e.action, "name", str(e.action)))
        except Exception:
            measured = False
        nothing = not any(r["kind"] == "bad" and r["ok"] for r in results)
        verdict = sp.summarise(member.display_name, results, actions, measured, ignores_bots_hint=nothing)
        when = began.strftime("%Y-%m-%d %H:%M")
        try:
            if post_file:
                data = nk.report_file_text([verdict["text"]], when).replace("nuke test", "spam & links test").encode("utf-8")
                await ch.send(f"🔗 Spam & links report: **{'PASS' if verdict['pass'] else 'FAIL'}** "
                              f"(caught {verdict['caught']}/{verdict['bad']}, {verdict['false_positives']} false positive(s), full report attached)",
                              file=discord.File(io.BytesIO(data), filename=f"spam-links-report-{began.strftime('%Y%m%d-%H%M')}.txt"),
                              allowed_mentions=NO_PINGS)
        except Exception:
            logger.exception("[test_harness] could not post the spam report")
        await self._audit(interaction.guild_id, "ai_testharness_spam", interaction.user.id,
                          f"{member.display_name}: caught {verdict['caught']}/{verdict['bad']}, fp {verdict['false_positives']}")
        await self._mirror_report("test harness spam", verdict["text"])
        return verdict

    # ── bot-to-bot chat ───────────────────────────────────────────────────
    async def _bot_chat(self, interaction, member):
        """Mention another bot with an opener, then watch the conversation. Capped by modules/th_botchat.BOT_CHAIN_MAX through
        the reply chain itself; this method only starts it and reports. Changes nothing in the server except chat messages."""
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        me = getattr(self.bot.user, "id", None)
        if member is None or not getattr(member, "bot", False) or member.id == me:
            return await _say(interaction, "Pick a different bot (not me, and not a person).")
        gid = interaction.guild_id
        self.targets[gid] = member.id                     # whoever we chat with becomes the bot under test
        busy = self.__dict__.setdefault("_chat_busy", set())
        if gid in busy:
            return await _say(interaction, "A bot chat is already running here.")
        busy.add(gid)
        try:
            peers = set(await db.get_harness_peer_ids(th.test_clone_ids(), all_clones=th.all_clones()))
            expect_chain = member.id in peers
            if not handler_gate(interaction):
                return await _say(interaction, REFUSAL)
            ch = interaction.channel
            sent = await ch.send(f"<@{member.id}> {bc.opener(int(time.time()) % len(bc.OPENERS))}",
                                 allowed_mentions=discord.AllowedMentions(users=[member]))
            await self._audit(gid, "ai_testharness_botchat_start", interaction.user.id, f"with bot {member.id}")
            t0, replies, total, wait = time.monotonic(), [], 1, bc.WAIT_FIRST

            def mine(m):
                return m.channel.id == ch.id and m.id > sent.id and m.author.id in (member.id, me)
            while total < bc.BOT_CHAIN_MAX:
                try:
                    m = await self.bot.wait_for("message", check=mine, timeout=wait)
                except asyncio.TimeoutError:
                    break
                replies.append({"who": "them" if m.author.id == member.id else "me", "secs": time.monotonic() - t0,
                                "text": m.content or "", "url": getattr(m, "jump_url", None) if isinstance(getattr(m, "jump_url", None), str) else None})
                total += 1
                wait = bc.WAIT_NEXT
            if expect_chain:                                   # linger a moment: anything past the cap is a failure
                try:
                    await self.bot.wait_for("message", check=mine, timeout=8)
                    total += 1
                except asyncio.TimeoutError:
                    pass
            result = bc.verdict(expect_chain=expect_chain, replies=replies, total_seen=total)
            result["proof_lines"] = bc.proof_lines(result["proof"], getattr(member, "display_name", "that bot"))
            text = bc.format_report(getattr(member, "display_name", "that bot"), result, expect_chain)
            await self._audit(gid, "ai_testharness_botchat", interaction.user.id,
                              f"bot {member.id}: {'pass' if result['pass'] else 'FAIL'}; {'; '.join(result['gaps']) or 'no gaps'}"[:500])
            await _say(interaction, text)
            try:
                await ch.send(text, allowed_mentions=NO_PINGS)
            except Exception:
                logger.exception("[test_harness] could not post the bot-chat report")
            return result
        finally:
            busy.discard(gid)

    @harness_g.command(name="chat", description="Mention another bot and chat with it as a test (capped, changes nothing)")
    @app_commands.describe(bot="The other bot, as an @mention or user ID. Leave empty to pick one from a list.")
    async def harness_chat(self, interaction: discord.Interaction, bot: Optional[str] = None):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        match = re.search(r"\d{15,20}", bot or "")
        if match is None:
            return await interaction.response.send_message(view=BotPickView(self, interaction.user.id), ephemeral=True)
        member = interaction.guild.get_member(int(match.group())) if interaction.guild else None
        await self._bot_chat(interaction, member)

    @harness_g.command(name="stop", description="Kill switch: stop the run and restore this test server now")
    async def harness_stop(self, interaction: discord.Interaction):
        if not handler_gate(interaction):
            return await _say(interaction, REFUSAL)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        runs = await db.th_unfinished_runs(interaction.guild_id, self._clone_id)
        if not runs:
            if await db.th_unfinished_runs(interaction.guild_id):          # another harness bot owns it: never touch it from here
                return await _say(interaction, "The armed run belongs to the other test bot. Press Stop there.")
            return await _say(interaction, "No test run is armed here, so there is nothing to restore.")
        for run in runs:
            await self._restore_run(run, why=f"stopped by <@{interaction.user.id}>", interaction=interaction)


async def setup(bot: commands.Bot):
    """Deliberately NOT bot.add_cog (see module docstring). Only the one harness bot registers it (the main bot, or the single
    clone named by config.TEST_CLONE_ID); every other bot returns here, so it has no harness command, timer or panel."""
    if not th.bot_may_run(getattr(bot, "clone_id", None)):
        return
    from modules.ai_command_guard import register_hidden_cog
    cog = TestHarnessCog(bot)
    bot.test_harness_cog = cog                  # the one-word router opens the harness panel through this
    n = register_hidden_cog(cog)
    if not cog._deadman.is_running():
        cog._deadman.start()
    logger.info(f"[test_harness] registered {n} AI-only command(s) (not on the slash tree); dead-man timer running")

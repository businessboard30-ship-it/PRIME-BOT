"""Bot under test: verdicts, conclusion, target picker, command button."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from discord_bot.cogs.test_harness import HarnessPanel, TargetCmdView, TestHarnessCog
from modules import th_target as tt
from tests.unit.test_harness_panel import OWNER, armed, inter, _main_bot_is_the_harness_bot  # noqa: F401


def run(c):
    return asyncio.run(c)


def test_quiet_target_passes():
    j = tt.judge("Guard", messages=[], actions=[])
    assert j["pass"] and j["quiet"] and "stayed quiet" in j["headline"]


def test_alert_only_passes_but_is_not_quiet():
    j = tt.judge("Guard", messages=[{"secs": 1.2, "text": "raid alert"}], actions=[])
    assert j["pass"] and not j["quiet"] and "reacted" in j["headline"]


def test_punitive_action_and_flood_fail():
    assert not tt.judge("G", messages=[], actions=["ban"])["pass"]
    assert not tt.judge("G", messages=[{"secs": 0, "text": "x"}] * 7, actions=[])["pass"]
    assert not tt.judge("G", messages=[], actions=[], measured=False)["pass"]


def test_reply_check():
    assert tt.reply_check(None, None)["quiet"]
    assert not tt.reply_check("AI service error", 1.0)["pass"]
    assert tt.reply_check("hello!", 2.0)["pass"]


def test_conclusion_summarises_everything():
    steps = [{"title": "Join burst", "pass": True, "gaps": []}, {"title": "Channel wave", "pass": False, "gaps": ["x"]}]
    j = tt.judge("G", messages=[], actions=[]); j["label"] = "the channel wave"
    out = tt.conclusion(steps, "G", [j], {"pass": True, "gaps": []})
    assert "SOMETHING FAILED" in out and "stayed quiet" in out and "chat test" in out and "Channel wave: x" in out
    assert "No bot under test" in tt.conclusion(steps[:1], None, [], None)


def _panel_cog():
    return TestHarnessCog(MagicMock(clone_id=None, user=SimpleNamespace(id=777)))


def test_panel_target_picker_sets_the_target_and_rejects_people():
    cog = _panel_cog()
    panel = HarnessPanel(cog, OWNER)
    sel = [c for c in panel.walk_children() if isinstance(c, discord.ui.UserSelect)][0]
    i = inter()
    sel._values = [SimpleNamespace(id=555, bot=True, display_name="Guard")]
    run(sel.callback(i))
    assert cog.targets[i.guild_id] == 555
    sel._values = [SimpleNamespace(id=556, bot=False, display_name="Bob")]
    run(sel.callback(i))
    assert cog.targets[i.guild_id] == 555


def test_command_button_needs_a_target_then_opens_presets():
    cog = _panel_cog()
    panel = HarnessPanel(cog, OWNER)
    i = inter()
    run(panel._open_cmd(i))
    assert "Pick the bot under test first" in i.response.send_message.call_args.args[0]
    cog.targets[i.guild_id] = 555
    i2 = inter()
    run(panel._open_cmd(i2))
    assert isinstance(i2.response.send_message.call_args.kwargs["view"], TargetCmdView)


# ── other bots that react during a test, and the proof ───────────────────
def test_other_bot_that_reacts_is_added_to_the_conclusion():
    steps = [{"title": "Channel wave", "pass": True, "gaps": []}]
    others = tt.judge_others({5: {"name": "Clyde", "messages": [{"secs": 2.0, "text": "stop that", "url": None}], "actions": []}})
    others[0]["label"] = "the channel wave"
    out = tt.conclusion(steps, None, [], None, others)
    assert "Clyde" in out and "another bot" in out and "ALL PASSED" in out


def test_other_bot_doing_something_bad_fails_the_whole_run():
    others = tt.judge_others({5: {"name": "Clyde", "messages": [], "actions": ["ban"]}})
    others[0]["label"] = "the role wave"
    out = tt.conclusion([], None, [], None, others)
    assert "SOMETHING FAILED" in out and "Clyde" in out and "ban" in out


def test_no_other_bot_row_says_so_only_when_we_watched():
    assert "No other bot reacted" in tt.conclusion([], None, [], None, [])
    assert "No other bot reacted" not in tt.conclusion([], None, [], None)


def test_unreadable_audit_log_fails_instead_of_passing_for_other_bots():
    j = tt.judge_others({}, measured=False)
    assert len(j) == 1 and not j[0]["pass"] and "audit log" in j[0]["gaps"][0]
    seen = tt.judge_others({7: {"name": "X", "messages": [], "actions": []}}, measured=False)
    assert not seen[0]["pass"]


def test_evidence_has_words_links_and_says_when_a_bot_did_nothing():
    j = tt.judge("Guard", messages=[{"secs": 1.5, "text": "raid alert", "url": "https://discord.com/channels/1/2/3"}], actions=["ban"])
    j["label"] = "the channel wave"
    quiet = tt.judge("Guard", messages=[], actions=[]); quiet["label"] = "the role wave"
    other = tt.judge_others({5: {"name": "Clyde", "messages": [{"secs": 2.0, "text": "hi", "url": None}], "actions": []}})
    other[0]["label"] = "the role wave"
    text = "\n".join(tt.evidence_messages("Guard", [j, quiet], other, {"proof_lines": ["+3.0s Guard: “hello”"]}))
    assert "raid alert" in text and "discord.com/channels/1/2/3" in text and "ban×1" in text
    assert "nothing: no messages and no actions" in text and "Clyde" in text and "hello" in text


def test_evidence_messages_are_split_to_fit_discord():
    j = tt.judge("G", messages=[{"secs": 1.0, "text": "x" * 400, "url": "https://discord.com/channels/1/2/3"}] * 6, actions=[])
    j["label"] = "w"
    parts = tt.evidence_messages("G", [j] * 8, [], None)
    assert len(parts) > 1 and all(len(p) <= 1990 for p in parts)


def test_watch_records_other_bots_messages_and_actions_but_not_ours(monkeypatch):
    from datetime import datetime, timezone
    from discord_bot.cogs import test_harness as cogmod
    monkeypatch.setattr(cogmod.asyncio, "sleep", AsyncMock())
    ME, TARGET, CLYDE, HUMAN = 1, 2, 3, 4
    listeners = {}
    bot = SimpleNamespace(user=SimpleNamespace(id=ME), add_listener=lambda fn, ev: listeners.update({ev: fn}),
                          remove_listener=lambda fn, ev: None)

    async def audit_logs(limit=None, user=None, after=None, action=None):
        if user is not None:
            return
        for uid, act, is_bot in ((ME, "channel_create", True), (CLYDE, "ban", True), (HUMAN, "kick", False)):
            yield SimpleNamespace(user=SimpleNamespace(id=uid, bot=is_bot, display_name=f"u{uid}"), action=SimpleNamespace(name=act))
    guild = SimpleNamespace(id=9, audit_logs=audit_logs)
    w = cogmod._Watch(bot, guild, TARGET)

    def msg(uid, text, is_bot=True):
        return SimpleNamespace(guild=guild, author=SimpleNamespace(id=uid, bot=is_bot, display_name=f"u{uid}"), content=text,
                               embeds=[], jump_url=f"https://discord.com/channels/9/1/{uid}")
    for m in (msg(ME, "mine"), msg(TARGET, "guard here"), msg(CLYDE, "clyde here"), msg(HUMAN, "person", is_bot=False)):
        run(listeners["on_message"](m))
    j = run(w.finish("Guard", "the channel wave"))
    assert j["pass"] and [m["text"] for m in w.msgs] == ["guard here"] and w.msgs[0]["url"].endswith("/2")
    assert len(w.others) == 1 and w.others[0]["name"] == "u3" and not w.others[0]["pass"]      # Clyde banned someone
    assert w.others[0]["label"] == "the channel wave" and "clyde here" in w.others[0]["evidence"][0]


def test_watch_without_a_target_still_catches_other_bots(monkeypatch):
    from discord_bot.cogs import test_harness as cogmod
    monkeypatch.setattr(cogmod.asyncio, "sleep", AsyncMock())
    listeners = {}
    bot = SimpleNamespace(user=SimpleNamespace(id=1), add_listener=lambda fn, ev: listeners.update({ev: fn}),
                          remove_listener=lambda fn, ev: None)

    async def audit_logs(limit=None, user=None, after=None, action=None):
        raise discord.Forbidden(MagicMock(status=403, reason="x"), "no")
        yield
    guild = SimpleNamespace(id=9, audit_logs=audit_logs)
    w = cogmod._Watch(bot, guild, None)
    run(listeners["on_message"](SimpleNamespace(guild=guild, author=SimpleNamespace(id=3, bot=True, display_name="Clyde"),
                                                content="hey", embeds=[], jump_url=None)))
    assert run(w.finish(None, "the nuke")) is None
    assert w.others and not w.others[0]["pass"]            # audit log unreadable -> fails, never a silent pass

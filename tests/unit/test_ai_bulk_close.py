"""AI bulk close: tickets (ticketops list / close) and quiet threads (thread close-inactive).

Covers the pure selector + limits, the shared close routine (the Close button and the AI run the SAME function), the
planners (permissions of the asker AND the bot, filters, free vs Premium limits, stale records) and the background job.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import database
from discord_bot.cogs import ai_server_ops as cogmod
from discord_bot.cogs import ticket as ticket_mod
from discord_bot.cogs.ai_server_ops import AIServerOpsCog, PRIVATE_READS
from modules import ai_bulk, ai_plan
from modules.ai_command_allowlist import AI_COMMANDS_BY_NAME

NOW = datetime.now(timezone.utc)


def run(coro):
    return asyncio.run(coro)


def ago(days):
    return NOW - timedelta(days=days)


# ═════════════════════════ pure rules ═════════════════════════

def test_idle_days_never_negative_and_select_stale_is_quietest_first_with_a_cap():
    assert ai_bulk.idle_days(ago(3), NOW) == 3 and ai_bulk.idle_days(NOW + timedelta(days=2), NOW) == 0
    items = [("a", ago(2)), ("b", ago(30)), ("c", ago(10)), ("d", ago(1))]
    picked, over = ai_bulk.select_stale(items, 2, NOW, 2)
    assert [k for k, _t in picked] == ["b", "c"] and over == 1         # d too fresh; a fit by age but not by cap
    assert ai_bulk.select_stale(items, 0, NOW, 10) == (sorted(items, key=lambda x: x[1]), 0)
    assert ai_bulk.select_stale(items, 99, NOW, 10) == ([], 0)


def test_limits_premium_is_larger_and_caps_for_is_untouched():
    f, p = ai_bulk.close_caps(False), ai_bulk.close_caps(True)
    assert set(f) == set(p) == {"close_tickets", "archive_threads"}
    assert all(p[k] > f[k] for k in f)
    assert f["close_tickets"] < f["archive_threads"]                  # closing sends a transcript + locks a channel; archiving is reversible
    assert set(ai_bulk.caps_for(False)) == {"create", "delete_channels", "create_roles", "delete_roles"}
    assert ai_bulk.close_upsell(True, "close_tickets") == "" and str(p["close_tickets"]) in ai_bulk.close_upsell(False, "close_tickets")


def test_allowlist_entries_are_confirmed_permissioned_and_counted_as_destructive():
    for name, perm in (("ticketops_close", "manage_channels"), ("ticketops_list", "manage_channels"),
                       ("thread_close_inactive", "manage_threads")):
        spec = AI_COMMANDS_BY_NAME[name]
        assert spec.ai_only and spec.requires_confirmation and perm in spec.needs_perms
    assert "ticketops_list" in PRIVATE_READS
    assert ai_plan.is_destructive("ticketops close") and ai_plan.is_destructive("thread close-inactive")
    assert not ai_plan.is_destructive("ticketops list")


def test_open_ticket_query_is_scoped_to_the_server_and_open_status_only():
    import inspect
    src = inspect.getsource(database.Database.list_open_tickets)
    assert "status = 'open'" in src and "guild_id = $1" in src and "clone_id IS NOT DISTINCT FROM $2" in src


# ═════════════════════════ fake Discord world ═════════════════════════

class FakeChannel:
    """Just enough of a ticket TextChannel."""
    def __init__(self, cid, name, idle_days=0, bot_can=True):
        self.id, self.name = cid, name
        self.last_message_id = discord.utils.time_snowflake(ago(idle_days)) if idle_days is not None else None
        self.created_at = ago(100)
        self.bot_can = bot_can
        self.sent, self.edits, self.overwrites = [], [], []

    async def send(self, *a, **kw):
        self.sent.append((a, kw))

    async def edit(self, **kw):
        self.edits.append(kw)

    async def set_permissions(self, target, **kw):
        self.overwrites.append((target, kw))

    def history(self, limit=500, oldest_first=True):
        async def gen():
            yield SimpleNamespace(created_at=ago(1), author="opener", content="help me")
        return gen()

    def permissions_for(self, who):
        return discord.Permissions(manage_channels=self.bot_can, manage_threads=self.bot_can)


# MagicMock(spec=...) so isinstance(x, discord.TextChannel) holds, while keeping the behaviour of FakeChannel
def text_channel(cid, name, idle_days=0, bot_can=True):
    fc = FakeChannel(cid, name, idle_days, bot_can)
    m = MagicMock(spec=discord.TextChannel)
    for attr in ("id", "name", "last_message_id", "created_at", "sent", "edits", "overwrites"):
        setattr(m, attr, getattr(fc, attr))
    m.send, m.edit, m.set_permissions = AsyncMock(side_effect=fc.send), AsyncMock(side_effect=fc.edit), AsyncMock(side_effect=fc.set_permissions)
    m.history, m.permissions_for = fc.history, fc.permissions_for
    m.fake = fc
    return m


class Member:
    def __init__(self, mid, name="M", perms=None):
        self.id, self.display_name = mid, name
        self.guild_permissions = perms if perms is not None else discord.Permissions(manage_channels=True, manage_threads=True)
        self.send = AsyncMock()
        self.mention = f"<@{mid}>"

    def __str__(self):
        return self.display_name


class World:
    def __init__(self, actor_perms=None, bot_perms=None, premium=False):
        everyone = SimpleNamespace(id=1)
        self.me = Member(50, "PrimeBot", discord.Permissions(manage_channels=True, manage_threads=True) if bot_perms is None else bot_perms)
        self.actor = Member(60, "Asker", actor_perms)
        self.openers = {}
        self.channels = {}
        self.threads = []
        self.guild = SimpleNamespace(id=900, name="Test Guild", me=self.me, default_role=everyone, threads=self.threads)
        self.guild.get_channel = self.channels.get
        self.guild.get_thread = lambda tid: next((t for t in self.threads if t.id == tid), None)
        self.guild.get_member = lambda mid: self.openers.get(mid)
        self.guild.fetch_member = AsyncMock(side_effect=discord.NotFound(SimpleNamespace(status=404, reason="x"), "gone"))
        self.notify = SimpleNamespace(send=AsyncMock())
        self.sent = []
        self.i = SimpleNamespace(guild=self.guild, guild_id=900, user=self.actor, channel=self.notify, client=None,
                                 response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock(), send_message=AsyncMock()),
                                 followup=SimpleNamespace(send=AsyncMock(side_effect=lambda text, **kw: self.sent.append(text))))
        self.premium = premium

    def ticket(self, cid, name, idle=0, opener_id=7000, claimed_by=None, status="open", bot_can=True):
        ch = text_channel(cid, name, idle, bot_can)
        self.channels[cid] = ch
        self.openers.setdefault(opener_id, Member(opener_id, f"opener{opener_id}"))
        return ch, {"id": cid, "guild_id": 900, "channel_id": cid, "opener_id": opener_id, "claimed_by": claimed_by,
                    "status": status, "created_at": ago(50)}


@pytest.fixture()
def env(monkeypatch):
    """A cog + helpers. DB, premium lookup, mod log, sleeping and the one-job-at-a-time guard are all faked."""
    state = SimpleNamespace(rows=[], world=None, closed=[])
    cog = AIServerOpsCog(SimpleNamespace(clone_id=None))

    async def list_open(guild_id, clone_id=None, limit=1000):
        return [dict(r) for r in state.rows if r["status"] == "open"]

    async def get_ticket(cid):
        return next((dict(r) for r in state.rows if r["channel_id"] == cid), None)

    async def close_ticket(cid):
        state.closed.append(cid)
        for r in state.rows:
            if r["channel_id"] == cid:
                r["status"] = "closed"

    async def nosleep(_):
        return None

    monkeypatch.setattr(database.db, "list_open_tickets", list_open, raising=False)
    monkeypatch.setattr(database.db, "get_ticket", get_ticket, raising=False)
    monkeypatch.setattr(database.db, "close_ticket", close_ticket, raising=False)
    monkeypatch.setattr(cogmod.modx, "log_action", AsyncMock(return_value=True))
    monkeypatch.setattr(cogmod.asyncio, "sleep", nosleep)
    monkeypatch.setattr(ai_bulk, "JOBS", ai_bulk.JobGuard())
    prem = {"v": False}
    monkeypatch.setattr(cogmod._ai_bulk_ops, "guild_is_premium", AsyncMock(side_effect=lambda *a, **k: prem["v"]))
    state.cog, state.premium = cog, prem

    def world(**kw):
        w = World(**kw)
        state.world = w
        prem["v"] = w.premium
        return w

    def plan(key, w, **kw):
        return run(cog._plan(key, w.i, **kw))

    async def _execute_and_wait(key, w, p):
        out = await cog._execute(w.i, key, p)
        if cogmod.AIServerOpsCog._BULK_TASKS:
            await asyncio.gather(*list(cogmod.AIServerOpsCog._BULK_TASKS))
        return out

    def execute(key, w, p):
        return run(_execute_and_wait(key, w, p))

    state.world_factory, state.plan, state.execute = world, plan, execute
    return state


# ═════════════════════════ the shared close routine ═════════════════════════

def test_close_ticket_channel_does_everything_the_button_does_in_order(env, monkeypatch):
    w = env.world_factory()
    ch, row = w.ticket(11, "ticket-0001", idle=3)
    order = []
    monkeypatch.setattr(ticket_mod.db, "close_ticket", AsyncMock(side_effect=lambda cid: order.append("db")))
    opener = w.openers[7000]
    opener.send.side_effect = lambda *a, **k: order.append("dm")
    ch.send.side_effect = lambda *a, **k: order.append("post")
    ch.edit.side_effect = lambda **k: order.append("rename")
    res = run(ticket_mod.close_ticket_channel(w.guild, ch, row))
    assert order == ["db", "dm", "post", "rename"] and res == {"dm": True, "locked": True}
    assert ch.edit.await_args.kwargs["name"] == "closed-ticket-0001"
    targets = [c.args[0] for c in ch.set_permissions.await_args_list]
    assert w.guild.default_role in targets and opener in targets          # hidden from everyone AND the opener
    assert "transcript" in opener.send.await_args.kwargs["file"].filename


def test_close_ticket_channel_survives_closed_dms_and_a_missing_opener(env, monkeypatch):
    w = env.world_factory()
    ch, row = w.ticket(11, "ticket-0001")
    monkeypatch.setattr(ticket_mod.db, "close_ticket", AsyncMock())
    w.openers[7000].send.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "dm closed")
    assert run(ticket_mod.close_ticket_channel(w.guild, ch, row))["dm"] is False
    w2 = env.world_factory()
    ch2, row2 = w2.ticket(12, "ticket-0002")
    del w2.openers[7000]                                                   # not in the server any more (fetch_member says 404)
    res = run(ticket_mod.close_ticket_channel(w2.guild, ch2, row2))
    assert res == {"dm": False, "locked": True} and ch2.edit.await_count == 1


def test_the_close_button_uses_the_shared_routine():
    import inspect
    src = inspect.getsource(ticket_mod.TicketCog.handle_close)
    assert "close_ticket_channel(" in src and "build_transcript" not in src


# ═════════════════════════ ticketops list ═════════════════════════

def test_list_is_a_private_read_that_shows_quietest_first_and_flags_stale_records(env):
    w = env.world_factory()
    a, ra = w.ticket(1, "ticket-a", idle=2)
    b, rb = w.ticket(2, "ticket-b", idle=20, claimed_by=60)
    env.rows += [ra, rb, {"id": 3, "guild_id": 900, "channel_id": 999, "opener_id": 7000, "claimed_by": None, "status": "open", "created_at": ago(9)}]
    p = env.plan("ticketops_list", w)
    assert p.error is None and "only you will see it" in p.text
    out = env.execute("ticketops_list", w, p)
    assert out.index("ticket-b") < out.index("ticket-a") and "claimed by <@60>" in out and "unclaimed" in out
    assert "1 ticket record(s) point at a channel that no longer exists" in out


# ═════════════════════════ ticketops close: planning ═════════════════════════

def test_close_needs_manage_channels_from_the_asker_and_from_the_bot(env):
    w = env.world_factory(actor_perms=discord.Permissions(send_messages=True))
    assert "Manage Channels" in env.plan("ticketops_close", w).error
    w = env.world_factory(bot_perms=discord.Permissions(send_messages=True))
    assert "I don't have" in env.plan("ticketops_close", w).error


def test_close_with_nothing_to_close_says_so(env):
    w = env.world_factory()
    assert "No open tickets match" in env.plan("ticketops_close", w).error
    ch, row = w.ticket(1, "ticket-a", idle=1)
    env.rows.append(row)
    assert "quiet for 5+ days" in env.plan("ticketops_close", w, inactive_days=5).error


def test_close_filters_by_inactivity_and_opener_and_orders_quietest_first(env):
    w = env.world_factory()
    for cid, name, idle, op in ((1, "t-fresh", 1, 7000), (2, "t-old", 30, 7000), (3, "t-mid", 9, 7001), (4, "t-other", 40, 7002)):
        ch, row = w.ticket(cid, name, idle, opener_id=op)
        env.rows.append(row)
    p = env.plan("ticketops_close", w, inactive_days=7)
    assert p.error is None and "**3**" in p.text and "t-fresh" not in p.text
    assert p.text.index("t-other") < p.text.index("t-old") < p.text.index("t-mid")
    p = env.plan("ticketops_close", w, inactive_days=7, opener=w.openers[7001])
    assert "**1**" in p.text and "t-mid" in p.text and p.target_user_id == 7001
    assert "Nothing is deleted" in p.text and "transcript" in p.text


def test_free_servers_hit_the_limit_with_an_upsell_and_premium_gets_more(env):
    w = env.world_factory()
    cap_free, cap_prem = ai_bulk.close_caps(False)["close_tickets"], ai_bulk.close_caps(True)["close_tickets"]
    for n in range(cap_free + 4):
        ch, row = w.ticket(100 + n, f"t-{n:03}", idle=5 + n)
        env.rows.append(row)
    p = env.plan("ticketops_close", w)
    assert f"**{cap_free}**" in p.text and "4 more match" in p.text and f"Premium raises this to {cap_prem}" in p.text
    env.rows.clear()
    w = env.world_factory(premium=True)
    for n in range(cap_free + 4):
        ch, row = w.ticket(100 + n, f"t-{n:03}", idle=5 + n)
        env.rows.append(row)
    p = env.plan("ticketops_close", w)
    assert f"**{cap_free + 4}**" in p.text and "more match" not in p.text and "Premium raises" not in p.text
    p = env.plan("ticketops_close", w, limit=3)                            # a smaller limit from the asker always wins
    assert "**3**" in p.text


def test_channels_the_bot_cannot_manage_are_skipped_and_explained(env):
    w = env.world_factory()
    ch, row = w.ticket(1, "t-locked-out", idle=9, bot_can=False)
    env.rows.append(row)
    assert "can't manage" in env.plan("ticketops_close", w).error


# ═════════════════════════ ticketops close: running ═════════════════════════

def test_close_runs_in_the_background_closes_each_ticket_and_posts_a_summary(env, monkeypatch):
    w = env.world_factory()
    closed = []

    async def fake_close(guild, channel, row):
        closed.append(channel.id)
        return {"dm": True, "locked": True}
    monkeypatch.setattr(ticket_mod, "close_ticket_channel", fake_close)
    for cid, idle in ((1, 4), (2, 40)):
        ch, row = w.ticket(cid, f"t-{cid}", idle)
        env.rows.append(row)
    p = env.plan("ticketops_close", w)
    out = env.execute("ticketops_close", w, p)
    assert out.startswith("⏳ Started closing 2 tickets") and closed == [2, 1]          # quietest first
    summary = w.notify.send.await_args.args[0]
    assert "Closed **2** of 2 tickets" in summary and summary.startswith("<@60>")
    assert "Closed in bulk by" in w.channels[1].fake.sent[0][0][0]                         # a note inside the ticket itself
    assert cogmod.modx.log_action.await_args.args[1] == "ai_ticketops_close"             # written to the mod log
    assert not ai_bulk.JOBS.is_running(900)                                              # the one-job guard is released


def test_tickets_closed_meanwhile_are_skipped_and_a_refusal_stops_the_job(env, monkeypatch):
    w = env.world_factory()
    calls = []

    async def fake_close(guild, channel, row):
        calls.append(channel.id)
        if channel.id == 3:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")
        return {"dm": False, "locked": True}
    monkeypatch.setattr(ticket_mod, "close_ticket_channel", fake_close)
    for cid, idle in ((1, 40), (2, 30), (3, 20), (4, 10)):
        ch, row = w.ticket(cid, f"t-{cid}", idle)
        env.rows.append(row)
    p = env.plan("ticketops_close", w)
    for r in env.rows:                                                                   # someone closes #1 between Confirm and the run
        if r["channel_id"] == 1:
            r["status"] = "closed"
    out = env.execute("ticketops_close", w, p)
    assert out.startswith("⏳") and calls == [2, 3]                                       # #1 skipped; #3 refused so #4 is never touched
    summary = w.notify.send.await_args.args[0]
    assert "Closed **1** of 4" in summary and "1 had already changed" in summary and "Stopped early" in summary


def test_stale_records_are_cleared_and_a_second_job_waits_its_turn(env, monkeypatch):
    w = env.world_factory()
    env.rows.append({"id": 9, "guild_id": 900, "channel_id": 555, "opener_id": 7000, "claimed_by": None, "status": "open", "created_at": ago(8)})
    p = env.plan("ticketops_close", w)
    assert "record(s) whose channel no longer exists" in p.text
    assert "Cleared 1 ticket record" in env.execute("ticketops_close", w, p)
    assert env.closed == [555]
    ch, row = w.ticket(1, "t-1", idle=3)
    env.rows.append(row)
    monkeypatch.setattr(ticket_mod, "close_ticket_channel", AsyncMock(return_value={"dm": True, "locked": True}))
    busy = ai_bulk.JobGuard()
    busy.try_start(900)
    monkeypatch.setattr(ai_bulk, "JOBS", busy)
    assert "already running" in env.execute("ticketops_close", w, env.plan("ticketops_close", w))


# ═════════════════════════ thread close-inactive ═════════════════════════

def make_thread(w, tid, name, idle, parent, archived=False, locked=False):
    t = MagicMock(spec=discord.Thread)
    t.id, t.name, t.archived, t.locked, t.parent_id = tid, name, archived, locked, parent.id
    t.parent, t.created_at = parent, ago(200)
    t.last_message_id = discord.utils.time_snowflake(ago(idle))
    t.edit = AsyncMock()
    w.threads.append(t)
    return t


def parent_channel(cid=77, can=True):
    ch = MagicMock(spec=discord.TextChannel)
    ch.id, ch.mention = cid, f"<#{cid}>"
    ch.permissions_for = lambda who: discord.Permissions(manage_threads=can)
    return ch


def test_threads_need_manage_threads_and_only_quiet_active_ones_are_picked(env):
    w = env.world_factory(actor_perms=discord.Permissions(send_messages=True))
    assert "Manage Threads" in env.plan("thread_close_inactive", w).error
    w = env.world_factory()
    par = parent_channel()
    make_thread(w, 1, "fresh", 1, par)
    make_thread(w, 2, "quiet-old", 40, par)
    make_thread(w, 3, "quiet-mid", 9, par)
    make_thread(w, 4, "already", 50, par, archived=True)
    p = env.plan("thread_close_inactive", w)                                               # default 7 days
    assert p.error is None and "**2**" in p.text and "fresh" not in p.text and "already" not in p.text
    assert p.text.index("quiet-old") < p.text.index("quiet-mid") and "reversible" in p.text
    assert "No active threads" in env.plan("thread_close_inactive", w, inactive_days=90).error
    assert "**1**" in env.plan("thread_close_inactive", w, limit=1).text


def test_threads_in_channels_the_asker_or_bot_cannot_manage_are_left_alone(env):
    w = env.world_factory()
    make_thread(w, 1, "no-access", 30, parent_channel(70, can=False))
    assert "No active threads" in env.plan("thread_close_inactive", w).error


def test_thread_archive_runs_in_the_background_and_can_lock(env):
    w = env.world_factory()
    par = parent_channel()
    t1, t2 = make_thread(w, 1, "a", 20, par), make_thread(w, 2, "b", 30, par)
    p = env.plan("thread_close_inactive", w, lock=True)
    assert "Archive and lock **2**" in p.text
    out = env.execute("thread_close_inactive", w, p)
    assert out.startswith("⏳ Started archiving 2 threads")
    for t in (t1, t2):
        kw = t.edit.await_args.kwargs
        assert kw["archived"] is True and kw["locked"] is True and "Asker" in kw["reason"]
    assert "Archived and locked **2** of 2" in w.notify.send.await_args.args[0]


def test_thread_limit_for_free_servers_has_an_upsell(env):
    w = env.world_factory()
    par = parent_channel()
    cap = ai_bulk.close_caps(False)["archive_threads"]
    for n in range(cap + 3):
        make_thread(w, 100 + n, f"th-{n}", 10 + n, par)
    p = env.plan("thread_close_inactive", w)
    assert f"**{cap}**" in p.text and "3 more match" in p.text and "Premium raises this to" in p.text

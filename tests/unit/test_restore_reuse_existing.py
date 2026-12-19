"""Restore must REUSE what is already in the server and only create what is genuinely missing (modules/guild_snapshot.py).
Covers: saved-id match, name+type match with a new id, a truly missing channel, ambiguous matches, wrong permissions on an
existing channel, no Manage Channels, category/channel order, and repeated runs. Fake guild only: nothing touches Discord."""
import asyncio
from types import SimpleNamespace

import discord

from modules import guild_snapshot as gs
from tests.unit._fake_guild import FakeGuild, FakeMember

PERM = discord.Permissions


def run(coro):
    return asyncio.run(coro)


async def nosleep(_):
    return None


def ow(allow=0, deny=0):
    return discord.PermissionOverwrite.from_pair(PERM(allow), PERM(deny))


def build():
    g = FakeGuild()
    g.members[555] = FakeMember(555)
    mod = g.add_role("Mod", permissions=PERM(kick_members=True).value)
    info = g.add_channel("INFO", "category")
    chat = g.add_channel("CHAT", "category")
    g.add_channel("rules", "text", info, topic="be nice")
    g.add_channel("announcements", "news", info, topic="news")
    gen = g.add_channel("general", "text", chat, topic="hello", slowmode_delay=5)
    staff = g.add_channel("staff", "text", chat, topic="staff only", nsfw=True)
    g.add_channel("Lounge", "voice", chat, bitrate=64000, user_limit=10)
    gen.overwrites[g.roles[0]] = ow(deny=PERM(send_messages=True).value)
    gen.overwrites[mod] = ow(allow=PERM(send_messages=True).value)
    staff.overwrites[g.roles[0]] = ow(deny=PERM(view_channel=True).value)
    staff.overwrites[mod] = ow(allow=PERM(view_channel=True).value)
    return g


def snap_of(g):
    return gs.seal(gs.capture(g))


def restore(g, snap, **kw):
    return run(gs.restore(g, snap, reason="t", pause=0, sleep=nosleep, **kw))


def chan(g, name):
    return next(c for c in g.channels if c.name == name)


def chans(g, name):
    return [c for c in g.channels if c.name == name]


def creates(g):
    return [c for c in g.calls if c[0].startswith("create_")]


def row(res, name):
    return next(r for r in res["report"] if r["name"] == name)


# ── 1. existing channel, same saved id ───────────────────────────────────
def test_existing_channel_with_matching_id_is_updated_not_recreated():
    g = build()
    s = snap_of(g)
    gen = chan(g, "general")
    run(gen.edit(topic="hacked", slowmode_delay=0, nsfw=True))
    old_id = gen.id
    res = restore(g, s)
    assert res["ok"], res
    assert creates(g) == [] and [c.id for c in chans(g, "general")] == [old_id]
    assert (gen.topic, gen.slowmode_delay, gen.nsfw) == ("hello", 5, False)
    r = row(res, "general")
    assert r["status"] == "updated" and "Updated existing channel" in r["text"] and "settings" in r["text"]


# ── 2. existing channel, same name and type, different id ────────────────
def test_same_name_and_type_with_a_new_id_is_reused_and_fully_restored():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").delete())
    run(chan(g, "staff").delete())
    new_gen = g.add_channel("general", "text")                        # someone made a bare #general, in no category
    new_staff = g.add_channel("staff", "text", chan(g, "INFO"))       # and a #staff under the wrong category
    g.calls.clear()
    res = restore(g, s)
    assert res["ok"], res
    assert creates(g) == []
    assert [c.id for c in chans(g, "general")] == [new_gen.id] and [c.id for c in chans(g, "staff")] == [new_staff.id]
    chat = chan(g, "CHAT")
    assert new_gen.category_id == chat.id and new_staff.category_id == chat.id           # category placement restored
    assert (new_gen.topic, new_gen.slowmode_delay) == ("hello", 5)
    assert new_staff.topic == "staff only" and new_staff.nsfw
    assert len(new_gen.overwrites) == 2 and len(new_staff.overwrites) == 2               # permissions restored on the matched channel
    g_row, s_row = row(res, "general"), row(res, "staff")
    assert g_row["status"] == s_row["status"] == "reused"
    assert "Reused existing channel" in g_row["text"] and "permissions" in g_row["text"]
    assert "settings" in s_row["text"]


def test_name_comparison_is_normalised_but_does_not_rename_the_channel():
    g = build()
    s = snap_of(g)
    run(chan(g, "staff").delete())
    odd = g.add_channel("Staff", "text", chan(g, "CHAT"))
    res = restore(g, s)
    assert res["ok"], res
    assert creates(g) == [] and chans(g, "staff") == [] and odd.name == "Staff" and odd.topic == "staff only"


def test_a_different_type_with_the_same_name_is_not_a_match():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").delete())
    g.add_channel("general", "voice", chan(g, "CHAT"))
    res = restore(g, s)
    assert any(c[0] == "create_text" and c[1] == "general" for c in g.calls)          # the voice one was not mistaken for it
    assert res["ok"], res


# ── 3. genuinely missing channel ─────────────────────────────────────────
def test_missing_channel_is_created_with_its_settings_and_reported_as_created():
    g = build()
    s = snap_of(g)
    run(chan(g, "announcements").delete())
    g.calls.clear()
    res = restore(g, s)
    assert res["ok"], res
    assert [c[1] for c in creates(g)] == ["announcements"]
    new = chan(g, "announcements")
    assert new.type.name == "news" and new.topic == "news" and new.category_id == chan(g, "INFO").id
    r = row(res, "announcements")
    assert r["status"] == "created" and "Created because no matching channel existed" in r["text"]


# ── 4. several possible matches ──────────────────────────────────────────
def test_multiple_candidates_are_never_guessed_created_changed_or_deleted():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").delete())
    chat = chan(g, "CHAT")
    a, b = g.add_channel("general", "text", chat, topic="a"), g.add_channel("general", "text", chat, topic="b")
    g.calls.clear()
    for flags in ({}, {"delete_extras": True}):                      # even the opt-in cleanup must leave both alone
        res = restore(g, s, **flags)
        assert not res["ok"] and res["ambiguous"] == ["channel general"]
        assert creates(g) == [] and not any(c[0] == "channel.delete" for c in g.calls)
        assert (a.topic, b.topic) == ("a", "b") and a.overwrites == {} and b.overwrites == {}
        r = row(res, "general")
        assert r["status"] == "ambiguous" and "manual selection" in r["text"]
    assert len(chans(g, "general")) == 2


def test_two_live_matches_in_different_categories_are_told_apart_by_their_category():
    g = build()
    info = chan(g, "INFO")
    g.add_channel("general", "text", info, topic="info-general")       # two #general in the snapshot too
    s = snap_of(g)
    for c in chans(g, "general"):
        run(c.delete())
    g.add_channel("general", "text", info)
    g.add_channel("general", "text", chan(g, "CHAT"))
    res = restore(g, s)
    assert res["ok"] and creates(g) == []
    assert {(c.category_id, c.topic) for c in chans(g, "general")} == {(info.id, "info-general"), (chan(g, "CHAT").id, "hello")}


# ── 5. wrong permissions on an existing channel ──────────────────────────
def test_existing_channel_with_wrong_permissions_gets_them_back_without_recreating():
    g = build()
    s = snap_of(g)
    staff = chan(g, "staff")
    staff.overwrites.clear()
    staff.overwrites[g.roles[0]] = ow(allow=PERM(view_channel=True).value)       # @everyone can now see staff
    g.calls.clear()
    res = restore(g, s)
    assert res["ok"], res
    assert creates(g) == []
    assert staff.overwrites[g.roles[0]].pair()[1].view_channel and len(staff.overwrites) == 2
    r = row(res, "staff")
    assert r["status"] == "updated" and "permissions" in r["text"]


def test_permission_targets_that_cannot_be_found_are_reported_and_the_rest_still_applies():
    g = build()
    gen = chan(g, "general")
    gen.overwrites[g.members[555]] = ow(allow=PERM(view_channel=True).value)
    s = snap_of(g)
    del g.members[555]                                                  # the member left: cannot be resolved any more
    gen.overwrites.pop(next(t for t in gen.overwrites if getattr(t, "id", None) == 555), None)
    gen.overwrites.pop(next(t for t in gen.overwrites if t.name == "Mod"))
    res = restore(g, s)
    assert any(r.name == "Mod" for r in gen.overwrites) and len(gen.overwrites) == 2
    assert "not found" in row(res, "general")["text"] and "member 555" in row(res, "general")["text"]


# ── 6. no Manage Channels ────────────────────────────────────────────────
def test_missing_manage_channels_reports_the_creation_once_and_still_fixes_existing_channels():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").delete())
    run(chan(g, "announcements").delete())
    run(chan(g, "rules").edit(topic="vandalised"))
    g.me = SimpleNamespace(guild_permissions=PERM(manage_channels=False, manage_roles=True))
    g.calls.clear()
    res = restore(g, s)
    assert creates(g) == []                                             # nothing attempted, so nothing retried
    assert row(res, "general")["status"] == "failed_permissions" and "Manage" in row(res, "general")["text"]
    assert row(res, "announcements")["status"] == "failed_permissions"
    assert chan(g, "rules").topic == "be nice"                          # the existing channel was still restored
    assert not res["aborted"] and not res["ok"]
    assert all("create" in f[0] for f in res["failed"])                 # only creations failed, nothing unrelated


def test_a_403_on_create_is_not_retried_and_does_not_fail_unrelated_steps():
    g = build()
    s = snap_of(g)
    for n in ("general", "staff", "Lounge"):
        run(chan(g, n).delete())
    run(chan(g, "rules").edit(topic="vandalised"))
    g.fail["create_channel"] = -1                                       # every create is refused with a 403
    g.calls.clear()
    res = restore(g, s)
    assert len(creates(g)) == 1                                         # one attempt, then no more
    assert len(res["failed"]) == 1 and "Missing Permissions" in res["failed"][0][1]
    assert not res["aborted"] and chan(g, "rules").topic == "be nice"
    assert sum(1 for r in res["report"] if r["status"] == "failed_permissions") == 3      # each item says so, one attempt was made
    assert any("not retried" in why for _, why in res["skipped"])


# ── 7. ordering and category placement ───────────────────────────────────
def test_category_and_channel_order_and_placement_are_restored_on_existing_channels():
    g = build()
    s = snap_of(g)
    run(chan(g, "CHAT").edit(position=0))
    run(chan(g, "staff").edit(position=0))
    run(chan(g, "rules").edit(category=chan(g, "CHAT")))
    g.calls.clear()
    res = restore(g, s)
    assert res["ok"], res
    assert creates(g) == []
    assert gs.plan_restore(s, gs.capture(g))["ops"] == []
    assert [c.name for c in sorted(g.categories, key=lambda c: c.position)] == ["INFO", "CHAT"]
    assert chan(g, "rules").category_id == chan(g, "INFO").id
    assert [c.name for c in sorted(chans(g, "general") + chans(g, "staff") + chans(g, "Lounge"), key=lambda c: c.position)] == ["general", "staff", "Lounge"]
    assert any(r["name"] == "Category and channel order" and r["status"] == "updated" for r in res["report"])


def test_an_existing_category_with_a_new_id_is_reused_and_its_channels_follow():
    g = build()
    s = snap_of(g)
    for c in [c for c in g.channels if c.category_id == chan(g, "CHAT").id]:
        run(c.delete())
    run(chan(g, "CHAT").delete())
    new_chat = g.add_channel("CHAT", "category")
    res = restore(g, s)
    assert res["ok"], res
    assert [c.id for c in g.categories if c.name == "CHAT"] == [new_chat.id]
    assert chan(g, "general").category_id == new_chat.id
    assert "Reused existing category" in row(res, "CHAT")["text"]


# ── 8. repeated runs ─────────────────────────────────────────────────────
def test_repeating_a_restore_never_creates_duplicates():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").delete())
    run(chan(g, "staff").delete())
    first = restore(g, s)
    assert first["ok"], first
    n = len(g.channels)
    for _ in range(3):
        g.calls.clear()
        again = restore(g, s)
        assert again["ok"] and again["done"] == 0 and g.calls == []
        assert len(g.channels) == n and len(chans(g, "general")) == 1 and len(chans(g, "staff")) == 1
        assert row(again, "general")["status"] == "already_correct"


# ── safety: nothing is deleted or touched without being asked ────────────
def test_a_plain_restore_never_deletes_and_leaves_unrelated_channels_alone():
    g = build()
    s = snap_of(g)
    extra = g.add_channel("my-own-channel", "text", chan(g, "CHAT"), topic="keep me")
    odd = g.add_channel("not-the-same", "text", chan(g, "CHAT"))
    run(chan(g, "general").edit(topic="x"))
    g.calls.clear()
    res = restore(g, s)
    assert res["ok"], res
    assert not any("delete" in c[0] for c in g.calls)
    assert extra.topic == "keep me" and extra in g.channels and odd in g.channels
    assert not any(c[0] == "channel.edit" and c[1] in ("my-own-channel", "not-the-same") and c[2] != ["position"] for c in g.calls)
    assert any("left untouched" in n for n in res["notes"])


def test_a_channel_whose_name_differs_is_not_deleted_to_make_room():
    g = build()
    s = snap_of(g)
    run(chan(g, "general").edit(name="general-chat"))                  # same id: renamed back, never deleted or duplicated
    res = restore(g, s)
    assert res["ok"] and chan(g, "general") and chans(g, "general-chat") == [] and creates(g) == []


def test_unsupported_items_are_reported_not_claimed():
    g = build()
    g.add_channel("thread-hub", "private_thread_x")
    s = snap_of(g)
    res = restore(g, s)
    assert row(res, "thread-hub")["status"] == "unsupported"

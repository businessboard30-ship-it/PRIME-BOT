"""Premium clone lock: enforced BEFORE callbacks, against the INSTALLED discord.py ViewStore signatures."""
import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.state import ViewStore

import config
from modules import clone_redirect as cr

OWNER = next(iter(config.DISCORD_CLONE_ADMIN_IDS))
BUYER, GUILD, OTHER_GUILD = 424242, 777, 888
assert BUYER not in config.DISCORD_CLONE_ADMIN_IDS


def make_interaction(custom_id, user_id=BUYER, guild_id=GUILD):
    return SimpleNamespace(
        data={"custom_id": custom_id}, guild_id=guild_id, user=SimpleNamespace(id=user_id),
        response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()), message=None,
    )


@pytest.fixture
def lock(monkeypatch):
    """A clone whose lock state is loaded and ON; the real ViewStore methods are wrapped by install()."""
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True))
    monkeypatch.setattr(cr, "_paid", set())
    monkeypatch.setattr(cr, "_loaded", True)
    monkeypatch.setattr(cr, "_at", 1e12)
    monkeypatch.setattr(cr, "_loop", AsyncMock())
    import modules.clone_quiet as cq
    monkeypatch.setattr(cq, "silenced", lambda gid: False)
    store = MagicMock(spec=ViewStore)       # same attribute names as the installed class
    spies = {}
    for name in ("dispatch_view", "dispatch_dynamic_items", "dispatch_modal"):
        spies[name] = MagicMock(name=name)
        setattr(store, name, spies[name])
    bot = SimpleNamespace(clone_id=3, _connection=SimpleNamespace(_view_store=store))
    return bot, store, spies


async def install(lock):
    bot, store, spies = lock
    cr.install(bot)
    return store, spies


def call(store, name, interaction):
    if name == "dispatch_modal":
        return store.dispatch_modal(interaction.data["custom_id"], interaction, [], {})
    return getattr(store, name)(3, interaction.data["custom_id"], interaction)


def test_installed_discord_py_signatures_match_hook_assumptions():
    assert list(inspect.signature(ViewStore.dispatch_view).parameters)[1:] == ["component_type", "custom_id", "interaction"]
    assert list(inspect.signature(ViewStore.dispatch_dynamic_items).parameters)[1:] == ["component_type", "custom_id", "interaction"]
    assert list(inspect.signature(ViewStore.dispatch_modal).parameters)[1:] == ["custom_id", "interaction", "components", "resolved"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method,cid", [
    ("dispatch_view", "welcome_panel_toggle"),          # 2 / 3: persistent buttons and old pre-restart messages
    ("dispatch_dynamic_items", "gumpick:abc123"),       # 3: DynamicItem
    ("dispatch_modal", "some_feature_modal"),           # 4: modal submit
])
async def test_locked_clone_blocks_before_callback(lock, method, cid):
    store, spies = await install(lock)
    i = make_interaction(cid)
    call(store, method, i)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    spies[method].assert_not_called()
    i.response.send_message.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["dispatch_view", "dispatch_dynamic_items", "dispatch_modal"])
async def test_owner_is_locked_like_everyone_else(lock, method):
    store, spies = await install(lock)
    i = make_interaction("anything", user_id=OWNER)
    call(store, method, i)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    spies[method].assert_not_called()


@pytest.mark.asyncio
async def test_owner_pay_button_starts_a_checkout(lock, monkeypatch):
    store, spies = await install(lock)
    pay = AsyncMock()
    monkeypatch.setattr(cr, "pay", pay)
    call(store, "dispatch_view", make_interaction(f"{cr.PAY_PREFIX}{GUILD}", user_id=OWNER))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    pay.assert_called_once()


@pytest.mark.asyncio
async def test_normal_user_cannot_bypass_and_other_servers_stay_locked(lock):
    store, spies = await install(lock)
    cr._paid.add(GUILD)
    call(store, "dispatch_view", make_interaction("x", guild_id=OTHER_GUILD))   # unpaid server: blocked
    spies["dispatch_view"].assert_not_called()
    call(store, "dispatch_view", make_interaction("x", guild_id=GUILD))         # the paid server: runs
    spies["dispatch_view"].assert_called_once()


@pytest.mark.asyncio
async def test_checkout_starts_while_locked(lock, monkeypatch):
    store, spies = await install(lock)
    pay = AsyncMock()
    monkeypatch.setattr(cr, "pay", pay)
    call(store, "dispatch_view", make_interaction(f"{cr.PAY_PREFIX}{GUILD}"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    pay.assert_awaited_once()
    spies["dispatch_view"].assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,cid", [
    ("dispatch_view", "keepverify:777:abcdef123456"),                 # verification
    ("dispatch_dynamic_items", f"paystatus:{BUYER}:keep_clone:777"),  # check status
])
async def test_verify_and_check_status_work_while_locked(lock, method, cid):
    store, spies = await install(lock)
    call(store, method, make_interaction(cid))
    spies[method].assert_called_once()


@pytest.mark.asyncio
async def test_starting_checkout_does_not_unlock_unrelated_buttons(lock, monkeypatch):
    store, spies = await install(lock)
    monkeypatch.setattr(cr, "pay", AsyncMock())
    call(store, "dispatch_view", make_interaction(f"{cr.PAY_PREFIX}{GUILD}"))
    await asyncio.sleep(0)
    for cid in ("old_panel_button", "ai_store_topup_verify", "paystatus:424242:premium:777", "gumpick:ref1"):
        call(store, "dispatch_view", make_interaction(cid))
    spies["dispatch_view"].assert_not_called()


def test_label_lookalikes_are_not_payment_controls():
    assert not cr.is_keep_clone_payment_custom_id("ai_store_topup_verify")
    assert not cr.is_keep_clone_payment_custom_id("paystatus:1:premium:2")
    assert cr.is_keep_clone_payment_custom_id("paystatus:1:keep_clone:2")


def test_lock_never_expires_when_refresh_goes_stale(monkeypatch):
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True))
    monkeypatch.setattr(cr, "_paid", set())
    monkeypatch.setattr(cr, "_at", 0.0)           # stale
    assert cr.current("commands", GUILD, BUYER)
    assert cr.current("commands", GUILD, OWNER)      # the owner is not exempt


def test_gate_blocks_everything_before_first_load(monkeypatch):
    monkeypatch.setattr(cr, "_loaded", False)
    assert cr.gate(make_interaction("x"))
    assert cr.gate(make_interaction("keepverify:1:abc")) is None


def test_lock_buttons_and_free_invite_independent_of_support(monkeypatch):
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True))
    monkeypatch.setattr(cr, "_free_invite", "https://discord.com/oauth2/authorize?client_id=555&permissions=8&scope=bot+applications.commands")
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_INVITE", "https://discord.gg/support")
    items = {b.label: b for b in cr.choice_view(GUILD).children}
    assert set(items) == {"Keep This Bot — $10", "Upgrade to Premium", "Add This Bot — FREE", "Support Server"}
    assert "client_id=555" in items["Add This Bot — FREE"].url
    assert items["Keep This Bot — $10"].custom_id == f"{cr.PAY_PREFIX}{GUILD}"
    assert items["Support Server"].url == "https://discord.gg/support"
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_INVITE", "")       # support missing: free invite still there
    assert "Add This Bot — FREE" in {b.label for b in cr.choice_view(GUILD).children}
    monkeypatch.setattr(cr, "_free_invite", None)
    monkeypatch.setattr(config, "TOPGG_BOT_ID", ""); monkeypatch.setattr(config, "FREE_BOT_APPLICATION_ID", None)
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_INVITE", "https://discord.gg/support")
    labels = {b.label for b in cr.choice_view(GUILD).children}              # no invite known: never invent one
    assert "Add This Bot — FREE" not in labels and "Support Server" in labels


@pytest.mark.asyncio
async def test_free_invite_comes_from_clone_1_row(monkeypatch):
    from database import db
    monkeypatch.setattr(cr, "_free_invite", None)
    monkeypatch.setattr(db, "get_discord_clone_app_id", AsyncMock(return_value=99887766))
    await cr._resolve_free_invite()
    assert "client_id=99887766" in cr.free_bot_invite()


@pytest.mark.asyncio
async def test_mark_paid_unlocks_only_that_server_and_survives_restart(monkeypatch):
    disk = set()
    conn = MagicMock()
    async def execute(sql, *a):
        if sql.startswith("INSERT INTO clone_moved_guilds"):
            disk.add((a[0], a[1]))
    async def fetch(sql, clone_id, *rest):
        if "discord_guild_subscriptions" in sql:
            return []
        return [{"guild_id": g} for g, c in disk if c == clone_id]
    async def fetchval(sql, g, c):
        return (g, c) in disk
    conn.execute, conn.fetch, conn.fetchval = execute, fetch, fetchval
    from database import db as _db
    monkeypatch.setattr(_db, "activate_guild_premium", AsyncMock())
    class Acq:
        async def __aenter__(self): return conn
        async def __aexit__(self, *a): return False
    pool = SimpleNamespace(acquire=lambda: Acq())
    async def _pool(): return pool
    monkeypatch.setattr(cr.tk, "_pool", _pool)
    import modules.clone_server_takeover as sv
    monkeypatch.setattr(sv, "_ensure", AsyncMock())
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True)); monkeypatch.setattr(cr, "_at", 1e12)

    monkeypatch.setattr(cr, "_paid", set())
    await cr.mark_paid(GUILD, 3)
    assert cr.current("commands", GUILD, BUYER) is None
    assert cr.current("commands", OTHER_GUILD, BUYER)          # a different server stays locked

    monkeypatch.setattr(cr, "_paid", set())                    # simulate a restart: memory gone
    await cr.load_paid(3)
    assert cr.current("commands", GUILD, BUYER) is None
    assert cr.current("commands", OTHER_GUILD, BUYER)
    await cr.load_paid(4)                                      # another clone's table slice does not leak
    assert cr.current("commands", GUILD, BUYER)


@pytest.mark.asyncio
async def test_unpaid_or_incomplete_payment_never_marks_paid(monkeypatch):
    import payments_manual
    mp = AsyncMock()
    monkeypatch.setattr(cr, "mark_paid", mp)
    await payments_manual._unlock_keep_clone("ref", BUYER, None, 3)
    await payments_manual._unlock_keep_clone("ref", BUYER, GUILD, None)
    mp.assert_not_called()


@pytest.mark.asyncio
async def test_slash_commands_and_context_menus_blocked_via_tree_check(monkeypatch):
    from discord_bot.cogs._perm_guard import global_interaction_check, ControlBlocked
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True)); monkeypatch.setattr(cr, "_paid", set())
    import modules.clone_quiet as cq
    monkeypatch.setattr(cq, "silenced", lambda gid: False)
    i = SimpleNamespace(guild_id=GUILD, user=SimpleNamespace(id=BUYER), client=SimpleNamespace(clone_id=3),
                        command=SimpleNamespace(qualified_name="anything"))
    with pytest.raises(ControlBlocked):
        await global_interaction_check(i)


@pytest.mark.asyncio
async def test_active_premium_server_bypasses_lock_but_others_do_not(monkeypatch):
    calls = []
    conn = MagicMock()
    async def execute(*a): pass
    async def fetch(sql, *a):
        calls.append(sql)
        if "clone_moved_guilds" in sql:
            return []
        assert "expires_at" in sql and "clone_id IS NULL" in sql      # active + grace, this clone or main
        return [{"guild_id": GUILD}]
    conn.execute, conn.fetch = execute, fetch
    class Acq:
        async def __aenter__(self): return conn
        async def __aexit__(self, *a): return False
    async def _pool(): return SimpleNamespace(acquire=lambda: Acq())
    monkeypatch.setattr(cr.tk, "_pool", _pool)
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True)); monkeypatch.setattr(cr, "_at", 1e12)
    monkeypatch.setattr(cr, "_paid", set())
    await cr.load_paid(3)
    assert cr.current("commands", GUILD, BUYER) is None
    assert cr.current("commands", OTHER_GUILD, BUYER)
    assert not cr.locked_for_guild(GUILD, BUYER) and cr.locked_for_guild(OTHER_GUILD, BUYER)


@pytest.mark.asyncio
async def test_keep_clone_payment_grants_one_month_premium_once_and_stays_unlocked(monkeypatch):
    from database import db
    disk = set(); granted = []
    conn = MagicMock()
    async def execute(sql, *a):
        if sql.startswith("INSERT INTO clone_moved_guilds"):
            disk.add((a[0], a[1]))
    async def fetchval(sql, g, c):
        return (g, c) in disk
    conn.execute, conn.fetchval = execute, fetchval
    class Acq:
        async def __aenter__(self): return conn
        async def __aexit__(self, *a): return False
    async def _pool(): return SimpleNamespace(acquire=lambda: Acq())
    monkeypatch.setattr(cr.tk, "_pool", _pool)
    import modules.clone_server_takeover as sv
    monkeypatch.setattr(sv, "_ensure", AsyncMock())
    async def act(guild_id, by, days, clone_id=None): granted.append((guild_id, by, days, clone_id))
    monkeypatch.setattr(db, "activate_guild_premium", act)
    monkeypatch.setattr(cr, "_paid", set())
    await cr.mark_paid(GUILD, 3, BUYER)
    await cr.mark_paid(GUILD, 3, BUYER)          # webhook + Verify both fire: still one month only
    assert granted == [(GUILD, BUYER, 30, 3)]
    # Premium lapses after the month, but the one-time unlock keeps the clone unlocked.
    monkeypatch.setattr(cr, "_paid", set())
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True)); monkeypatch.setattr(cr, "_at", 1e12)
    assert ((GUILD, 3) in disk)


@pytest.mark.asyncio
async def test_tables_are_created_once_per_process_and_free_invite_read_once(monkeypatch):
    monkeypatch.setattr(cr, "_ready", set())
    conn = MagicMock(); conn.execute = AsyncMock()
    for _ in range(3):
        await cr._table(conn)
    assert conn.execute.await_count == 1
    from database import db
    reader = AsyncMock(return_value=4242)
    monkeypatch.setattr(db, "get_discord_clone_app_id", reader)
    monkeypatch.setattr(cr, "_free_invite", None)
    await cr._resolve_free_invite(); await cr._resolve_free_invite(); await cr._resolve_free_invite()
    assert reader.await_count == 1


def test_dashboard_cards_carry_the_lock_state():
    from modules import clone_takeover as tk
    rows = [{"clone_id": 2, "status": "active", "locked": True}, {"clone_id": 3, "status": "active", "locked": False},
            {"clone_id": 4, "status": "active"}]
    cards = {c["clone_id"]: c for c in tk.build_cards(rows, [], None)}
    assert cards[2]["locked"] is True and cards[3]["locked"] is False and cards[4]["locked"] is False


def test_lock_notice_has_a_premium_button_pointing_at_this_servers_billing_page(monkeypatch):
    monkeypatch.setattr(cr, "_state", dict(cr.OFF, locked=True))
    monkeypatch.setattr(cr, "_my_clone_id", 3)
    monkeypatch.setattr(config, "DASH_PAGES_URL", "https://dash.example")
    btn = {b.label: b for b in cr.choice_view(GUILD).children}["Upgrade to Premium"]
    assert btn.url == f"https://dash.example/#/c/3/g/{GUILD}/billing"
    monkeypatch.setattr(cr, "_my_clone_id", None)
    assert cr.premium_url(GUILD) == f"https://dash.example/#/g/{GUILD}/billing"
    assert "Premium" in cr.choice_text("This bot is locked", locked=True)


def test_notice_text_has_no_unformatted_placeholders():
    for locked in (True, False):
        text = cr.choice_text("This bot is locked", locked=locked)
        assert "{" not in text and "config." not in text, text
    assert f"${config.KEEP_CLONE_FEE_USD:g}" in cr.choice_text("This bot is locked", locked=True)

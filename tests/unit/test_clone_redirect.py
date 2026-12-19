"""Clone takeover phase 4: redirect only with the matching dashboard approval, never on main or the replacement."""
import asyncio

from modules import clone_redirect as cr


def A(clone):
    return {"enabled": True, "replacement_clone_id": clone}


ALL_ON = {"replacement_mode": A(12), "command_redirect": A(12), "interaction_redirect": A(12)}
APP = 1234567890123456


def st(me, sel=12, approvals=ALL_ON, paused=False, app=APP):
    return cr.compute_state(me, sel, approvals, paused, app)


def test_nothing_without_approval():
    assert st(5, approvals={}) == cr.OFF
    assert st(5, approvals={"replacement_mode": A(12)})["commands"] is False


def test_commands_and_interactions_are_separate_switches():
    only_cmd = {"replacement_mode": A(12), "command_redirect": A(12)}
    s = st(5, approvals=only_cmd)
    assert s["commands"] and not s["interactions"]
    only_btn = {"replacement_mode": A(12), "interaction_redirect": A(12)}
    s = st(5, approvals=only_btn)
    assert s["interactions"] and not s["commands"]


def test_main_bot_and_replacement_are_never_redirected():
    assert st(None) == cr.OFF
    assert st(12) == cr.OFF


def test_selection_change_pause_and_missing_invite_turn_it_off():
    assert st(5, sel=13) == cr.OFF or not st(5, sel=13)["commands"]   # approvals were for clone 12
    assert not st(5, paused=True)["commands"]
    assert st(5, app=None) == cr.OFF


def test_clone_11_12_13_each_get_their_own_invite():
    for chosen in (11, 12, 13):
        ap = {"replacement_mode": A(chosen), "command_redirect": A(chosen)}
        s = cr.compute_state(5, chosen, ap, False, 1000 + chosen)
        assert s["replacement"] == chosen and f"client_id={1000 + chosen}" in s["invite"]


def test_message_contains_invite():
    assert "https://discord.com/oauth2/authorize?client_id=1" in cr.message("https://discord.com/oauth2/authorize?client_id=1")


def test_current_is_off_when_state_is_stale(monkeypatch):
    cr._state, cr._at, cr._loaded = st(5), cr.time.monotonic(), True
    assert cr.current("commands") and cr.current("interactions")
    cr._at -= cr.STALE_SECONDS + 1
    assert cr.current("commands") is None
    cr._state, cr._at, cr._loaded = dict(cr.OFF), 0.0, False


def test_dispatch_wrapper_replies_instead_of_dispatching_when_enabled():
    class Resp:
        def __init__(self): self.sent = []
        def is_done(self): return bool(self.sent)
        async def send_message(self, t, ephemeral=False, **kw): self.sent.append((t, ephemeral))

    class It: response = Resp()

    class Store:
        def __init__(self): self.calls = 0
        def dispatch_view(self, *a): self.calls += 1
        def dispatch_modal(self, *a): self.calls += 1

    class Conn: _view_store = Store()

    class Bot:
        clone_id = 5
        _connection = Conn()

    async def run():
        bot, it = Bot(), It()
        cr._loop = lambda b: asyncio.sleep(0)       # no refresh loop in the test
        cr.install(bot)
        cr._state, cr._at, cr._loaded = st(5), cr.time.monotonic(), True
        bot._connection._view_store.dispatch_view(2, "x", it)
        await asyncio.sleep(0.05)
        assert bot._connection._view_store.calls == 0
        assert it.response.sent and it.response.sent[0][1] is True
        cr._state, cr._at = dict(cr.OFF), cr.time.monotonic()
        bot._connection._view_store.dispatch_view(2, "x", it)
        assert bot._connection._view_store.calls == 1
    asyncio.new_event_loop().run_until_complete(run())
    cr._state, cr._at, cr._loaded = dict(cr.OFF), 0.0, False


def test_install_skips_main_bot():
    class Bot: clone_id = None
    b = Bot()
    cr.install(b)
    assert not getattr(b, "_clone_redirect_installed", False)

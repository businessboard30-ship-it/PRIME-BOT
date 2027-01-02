"""Shared settings saved from the owner's DM form: registry limits, validation, encryption, boot-time loading, the
form's views and the owner gate. No real database or Discord connection is used."""
import asyncio
import os
import types

import pytest

from cryptography.fernet import Fernet

from modules import owner_env as oe


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(oe, "_FERNET", None)


# ── registry ────────────────────────────────────────────────────────────

def test_registry_is_sane():
    names = [s.name for s in oe.SPECS]
    assert len(names) == len(set(names))
    assert not (set(names) & oe.LOCKED)                       # DB url, encryption key, bot tokens, admin id stay on Railway
    assert len(oe.GROUPS) <= 25                               # one select menu
    for g in oe.GROUPS:
        assert 1 <= len(oe.pages(g)) <= 5
        assert all(len(p) <= 5 for p in oe.pages(g))          # a modal holds 5 fields
    assert all(len(s.label) <= 45 for s in oe.SPECS)          # modal label limit
    for must_stay in ("DATABASE_URL", "ENCRYPTION_KEY", "DISCORD_BOT_TOKEN", "ADMIN_ID"):
        assert must_stay not in oe.BY_NAME


def test_every_key_exists_in_config_or_is_read_somewhere():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    text = "".join(p.read_text(errors="ignore") for p in root.glob("*.py")) + \
           "".join(p.read_text(errors="ignore") for d in ("modules", "discord_bot", "api", "utils") for p in (root / d).rglob("*.py"))
    missing = [s.name for s in oe.SPECS if f'"{s.name}"' not in text and f"'{s.name}'" not in text
               and not text.count(s.name)]
    assert not missing, f"managed but never read: {missing}"


# ── validation ──────────────────────────────────────────────────────────

def test_clean_rules():
    url, num, flt, flag, txt = (oe.BY_NAME[n] for n in
                                ("WEBSITE_URL", "DISCORD_SUPPORT_SERVER_ID", "ANIME_PLUS_FEE_USD",
                                 "BOT_PROFILE_VOTE_GATE", "GROQ_API_KEY"))
    assert oe.clean(url, ' "https://x.dev/" ') == (True, "https://x.dev")
    assert not oe.clean(url, "x.dev")[0] and not oe.clean(url, "http://x.dev")[0]
    assert oe.clean(num, "123") == (True, "123") and not oe.clean(num, "12a")[0]
    assert oe.clean(flt, "2.5") == (True, "2.5") and not oe.clean(flt, "abc")[0]
    assert oe.clean(flag, "Off") == (True, "0") and oe.clean(flag, "yes") == (True, "1") and not oe.clean(flag, "2")[0]
    assert not oe.clean(txt, "a\nb")[0] and not oe.clean(txt, "")[0] and not oe.clean(txt, "x" * 500)[0]


def test_secrets_are_encrypted_and_never_shown():
    sec, plain = oe.BY_NAME["GROQ_API_KEY"], oe.BY_NAME["TOPGG_BOT_ID"]
    stored = oe.pack(sec, "gsk_secret_value")
    assert stored.startswith(oe.ENC) and "gsk_secret_value" not in stored
    assert oe.unpack(sec, stored) == "gsk_secret_value"
    assert oe.pack(plain, "123") == "123" and oe.unpack(plain, "123") == "123"
    assert "secret" not in oe.shown(sec, "gsk_secret_value") and oe.shown(sec, "gsk_secret_value") == "set (hidden)"
    assert oe.shown(plain, "123") == "123" and oe.shown(plain, None) == "empty"


# ── boot-time loading ───────────────────────────────────────────────────

def _boot(monkeypatch, rows=None, boom=False):
    monkeypatch.setattr(oe, "_done", False)
    monkeypatch.setattr(oe, "APPLIED", {})
    monkeypatch.setattr(oe, "RAILWAY_HAD", set())
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")

    async def fake(_url):
        if boom:
            raise OSError("db down")
        return rows or []
    monkeypatch.setattr(oe, "_fetch_rows", fake)
    return oe.bootstrap()


def test_bootstrap_db_wins_and_railway_is_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "railway")
    monkeypatch.setenv("TOPGG_BOT_ID", "railway-id")
    monkeypatch.delenv("WEBSITE_URL", raising=False)
    rows = [("env:GROQ_API_KEY", oe.pack(oe.BY_NAME["GROQ_API_KEY"], "from-db")),
            ("env:WEBSITE_URL", "https://site.example")]
    assert _boot(monkeypatch, rows) == 2
    assert os.environ["GROQ_API_KEY"] == "from-db" and os.environ["WEBSITE_URL"] == "https://site.example"
    assert os.environ["TOPGG_BOT_ID"] == "railway-id"          # nothing saved: Railway value untouched
    assert "GROQ_API_KEY" in oe.RAILWAY_HAD and "WEBSITE_URL" not in oe.RAILWAY_HAD


def test_bootstrap_never_touches_locked_or_unknown_keys(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://real")
    rows = [("env:DATABASE_URL", "postgresql://evil"), ("env:ENCRYPTION_KEY", "x"), ("env:NOT_A_KEY", "1")]
    _boot(monkeypatch, rows)
    monkeypatch.setenv("DATABASE_URL", "postgresql://real")
    assert os.environ["DATABASE_URL"] == "postgresql://real" and "NOT_A_KEY" not in os.environ


def test_bootstrap_survives_database_failure_and_bad_ciphertext(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "railway")
    assert _boot(monkeypatch, boom=True) == 0 and os.environ["GROQ_API_KEY"] == "railway"
    assert _boot(monkeypatch, [("env:GROQ_API_KEY", "enc:not-valid")]) == 0 and os.environ["GROQ_API_KEY"] == "railway"


def test_bootstrap_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("OWNER_ENV_DISABLE", "1")
    assert _boot(monkeypatch, [("env:WEBSITE_URL", "https://x.y")]) == 0


def test_status_text(monkeypatch):
    monkeypatch.setattr(oe, "APPLIED", {})
    monkeypatch.setattr(oe, "RAILWAY_HAD", set())
    monkeypatch.delenv("WEBSITE_URL", raising=False)
    assert oe.status("WEBSITE_URL", {}) == ("empty", False)
    assert oe.status("WEBSITE_URL", {"WEBSITE_URL": "https://a.b"})[1] is True      # saved, not running yet
    monkeypatch.setenv("WEBSITE_URL", "https://a.b")
    assert oe.status("WEBSITE_URL", {"WEBSITE_URL": "https://a.b"})[1] is False     # running what is saved
    text, _ = oe.status("GROQ_API_KEY", {"GROQ_API_KEY": "k"})
    assert "k" not in text.replace("hidden", "").replace("Railway", "").replace("saved", "").replace("set", "")


# ── the form ────────────────────────────────────────────────────────────

cog = pytest.importorskip("discord_bot.cogs.owner_env")


def _run(coro):
    return asyncio.run(coro)


def test_views_build_for_every_group():
    async def go():
        saved = {"GROQ_API_KEY": "k", "WEBSITE_URL": "https://a.b"}
        cog.build_home(saved)
        for g in oe.GROUPS:
            v = cog.build_group(g, saved, notice="Saved 1.")
            assert v is not None
    _run(go())


def test_owner_gate(monkeypatch):
    monkeypatch.setattr(cog, "ADMIN_ID", 111)
    monkeypatch.setattr(cog, "DISCORD_CLONE_ADMIN_IDS", {222})
    assert cog._owner_ids() == {111, 222}
    monkeypatch.setattr(cog, "ADMIN_ID", 0)
    assert 0 not in cog._owner_ids()


class _Resp:
    def __init__(self): self.done = False; self.sent = []
    def is_done(self): return self.done
    async def defer(self, **k): self.done = True
    async def send_message(self, *a, **k): self.done = True; self.sent.append((a, k))


class _Inter:
    def __init__(self, uid, clone_id=None):
        self.user = types.SimpleNamespace(id=uid)
        self.client = types.SimpleNamespace(clone_id=clone_id)
        self.response = _Resp()
        self.edits = []
        self.followups = []
        self.followup = types.SimpleNamespace(send=self._fu)
    async def _fu(self, *a, **k): self.followups.append((a, k))
    async def edit_original_response(self, **k): self.edits.append(k)


def test_modal_saves_resets_skips_and_reports_problems(monkeypatch):
    async def go():
        db = {"TOPGG_BOT_ID": "old-id"}
        calls = {"save": [], "reset": []}

        async def load_all(): return dict(db)
        async def save(n, v): calls["save"].append((n, v)); db[n] = v
        async def reset(n): calls["reset"].append(n); db.pop(n, None)
        monkeypatch.setattr(oe, "load_all", load_all)
        monkeypatch.setattr(oe, "save", save)
        monkeypatch.setattr(oe, "reset", reset)
        monkeypatch.setattr(cog, "ADMIN_ID", 111)
        monkeypatch.setenv("DTHINGS_BOT_ID", "from-railway")
        monkeypatch.delenv("TOPGG_TOKEN", raising=False)

        modal = cog.FillModal("Bot lists", 0, dict(db))
        modal.inputs["TOPGG_TOKEN"]._value = "tok_new"             # secret, new value
        modal.inputs["TOPGG_WEBHOOK_SECRET"]._value = ""           # blank: keep
        modal.inputs["TOPGG_BOT_ID"]._value = "-"                  # reset the saved one
        modal.inputs["DTHINGS_API_KEY"]._value = "bad\nvalue"      # rejected
        modal.inputs["DTHINGS_BOT_ID"]._value = "from-railway"     # prefilled, unchanged: not copied into the DB
        it = _Inter(111)
        await modal.on_submit(it)
        assert calls["save"] == [("TOPGG_TOKEN", "tok_new")]
        assert calls["reset"] == ["TOPGG_BOT_ID"]
        assert it.edits and it.edits[0].get("view") is not None

        stranger = _Inter(999)
        assert await modal.interaction_check(stranger) is False and stranger.response.sent
    _run(go())


def test_command_is_owner_only_and_main_bot_only(monkeypatch):
    async def go():
        c = cog.OwnerEnvCog(types.SimpleNamespace())
        monkeypatch.setattr(cog, "ADMIN_ID", 111)
        stranger = _Inter(999)
        await c.envsetup(stranger)
        assert "owner" in stranger.response.sent[0][0][0].lower()
        on_clone = _Inter(111, clone_id=3)
        await c.envsetup(on_clone)
        assert "main bot" in on_clone.response.sent[0][0][0]

        sent = {}

        class DM:
            async def send(self, **k): sent.update(k)

        async def create_dm(): return DM()
        async def load_all(): return {}
        monkeypatch.setattr(oe, "load_all", load_all)
        owner = _Inter(111)
        owner.user.create_dm = create_dm
        await c.envsetup(owner)
        assert sent.get("view") is not None and owner.followups[0][0][0] == "Sent to your DMs."
    _run(go())


# ── live keys, owner alert, restart ─────────────────────────────────────

def test_groq_pool_follows_environment(monkeypatch):
    from modules import groq_keys
    for k in ("GROQ_API_KEY", "GROQ_API_KEY_BACKUP", "GROQ_API_KEY_BACKUP2", "GROQ_API_KEYS"):
        monkeypatch.delenv(k, raising=False)
    pool = groq_keys.live_keys()
    assert not pool
    monkeypatch.setenv("GROQ_API_KEY", "abc")
    assert bool(pool) and list(pool) == ["abc"]
    monkeypatch.setenv("GROQ_API_KEY", "xyz")
    assert list(pool) == ["xyz"]


def test_live_keys_need_no_restart():
    assert "GROQ_API_KEY" in oe.LIVE
    state, restart = oe.status("GROQ_API_KEY", {"GROQ_API_KEY": "new"})
    assert restart is False


def test_alert_missing_skips_when_set_or_unknown(monkeypatch):
    import asyncio
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "sk")
    assert asyncio.run(oe.alert_missing("PAYSTACK_SECRET_KEY", "x")) is False
    assert asyncio.run(oe.alert_missing("NOT_A_KEY", "x")) is False


# ── v2: live config, feature map, missing keys, tests, undo ─────────────

def test_live_and_feature_keys_are_all_managed():
    assert oe.LIVE <= set(oe.BY_NAME)
    assert set(oe.FEATURE) <= set(oe.BY_NAME)
    assert oe.TESTABLE <= set(oe.BY_NAME)


def test_config_reads_live_keys_at_call_time(monkeypatch):
    import config
    # other tests monkeypatch these names, which can leave a plain attribute behind; clear it so __getattr__ is used
    for n in ("CAT_API_KEY", "PAYSTACK_PUBLIC_KEY"):
        config.__dict__.pop(n, None)
    monkeypatch.setenv("CAT_API_KEY", "one")
    assert config.CAT_API_KEY == "one"
    monkeypatch.setenv("CAT_API_KEY", "two")
    assert config.CAT_API_KEY == "two"
    monkeypatch.delenv("PAYSTACK_PUBLIC_KEY", raising=False)
    assert config.PAYSTACK_PUBLIC_KEY.startswith("pk_")


def test_paystack_follows_the_environment(monkeypatch):
    import config, payments
    config.__dict__.pop("PAYSTACK_SECRET_KEY", None)
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "sk_a")
    assert payments.paystack.secret_key == "sk_a"
    assert payments.paystack.headers["Authorization"] == "Bearer sk_a"
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "sk_b")
    assert payments.paystack.headers["Authorization"] == "Bearer sk_b"


def test_missing_keys_uses_saved_then_environment(monkeypatch):
    for n in oe.FEATURE:
        monkeypatch.delenv(n, raising=False)
    assert set(oe.missing_keys({})) == set(oe.FEATURE)
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert "GROQ_API_KEY" not in oe.missing_keys({})
    assert "GROQ_API_KEY" not in oe.missing_keys({"GROQ_API_KEY": "saved"})
    assert "GROQ_API_KEY" in oe.missing_keys({"GROQ_API_KEY": None})   # reset in the form: empty after restart


def test_cron_secret_test_compares_saved_value_to_active_backend_secret(monkeypatch):
    import asyncio
    import config
    monkeypatch.setattr(config, "CRON_SECRET", "active-cron-secret", raising=False)
    assert "CRON_SECRET" in oe.TESTABLE
    assert asyncio.run(oe.test_key("CRON_SECRET", "active-cron-secret")) == (
        "ok", "matches the backend's active cron secret; Cloudflare's secret must contain this same value"
    )
    state, message = asyncio.run(oe.test_key("CRON_SECRET", "different-secret"))
    assert state == "bad" and "HTTP 401" in message
    monkeypatch.setattr(config, "CRON_SECRET", "", raising=False)
    state, message = asyncio.run(oe.test_key("CRON_SECRET", "active-cron-secret"))
    assert state == "bad" and "no active CRON_SECRET" in message


def test_test_key_unknown_provider_never_raises():
    import asyncio
    assert asyncio.run(oe.test_key("DB_KEEPALIVE_CONNS", "3"))[0] == "ok"
    assert asyncio.run(oe.test_key("NOT_A_VARIABLE", "3"))[0] == "unknown"


def test_save_reset_undo_roundtrip(monkeypatch):
    import asyncio
    store = {}

    class FakeDB:
        async def get_global_setting(self, k): return store.get(k)
        async def set_global_setting(self, k, v): store[k] = v

    async def fake_drop(k): store.pop(k, None)

    import database
    monkeypatch.setattr(database, "db", FakeDB(), raising=False)
    monkeypatch.setattr(oe, "_drop", fake_drop)
    monkeypatch.setattr(oe, "pack", lambda spec, v: v)
    monkeypatch.setattr(oe, "unpack", lambda spec, v: v)

    async def run():
        await oe.save("WEBSITE_URL", "https://a.example")
        await oe.save("WEBSITE_URL", "https://b.example")
        assert store["env:WEBSITE_URL"] == "https://b.example"
        assert store["envprev:WEBSITE_URL"] == "https://a.example"
        assert await oe.undo("WEBSITE_URL") is True
        assert store["env:WEBSITE_URL"] == "https://a.example"
        assert store["envprev:WEBSITE_URL"] == "https://b.example"
        await oe.reset("WEBSITE_URL")
        assert "env:WEBSITE_URL" not in store
        assert await oe.undo("WEBSITE_URL") is True
        assert store["env:WEBSITE_URL"] == "https://a.example"
        assert await oe.undo("OTHER") is False
        hist = await oe.history()
        assert hist and all("value" not in e and "https" not in str(e) for e in hist)

    asyncio.run(run())


def test_gateway_keys_are_testable_and_errors_never_echo_secrets():
    import asyncio
    from modules import owner_env as oe
    assert {"GATEWAY_URL", "GATEWAY_REDIS_URL", "GATEWAY_ADMIN_TOKEN"} <= oe.TESTABLE
    secret = "redis://default:SUPERSECRETPW@127.0.0.1:1"
    state, text = asyncio.run(oe.test_key("GATEWAY_REDIS_URL", secret))
    assert state == "bad" and "SUPERSECRETPW" not in text
    state, text = asyncio.run(oe.test_key("GATEWAY_URL", "http://127.0.0.1:1"))
    assert state == "bad"


def test_redis_test_explains_failures_without_leaking_the_password():
    import asyncio
    from modules import owner_env as oe
    st, msg = asyncio.run(oe.test_key("GATEWAY_REDIS_URL", "redis://nopassword.example:1"))
    assert st == "bad" and "password" in msg
    st, msg = asyncio.run(oe.test_key("GATEWAY_REDIS_URL", "http://x"))
    assert st == "bad" and "redis://" in msg
    st, msg = asyncio.run(oe.test_key("GATEWAY_REDIS_URL", "redis://default:TOPSECRET@127.0.0.1:1"))
    assert st == "bad" and "TOPSECRET" not in msg


# ── address variables: "Test variable" opens the URL ────────────────────
def test_url_variables_are_testable():
    from modules import owner_env as oe
    for name in ("TURNSTILE_PAGES_URL", "PUBLIC_BASE_URL", "WEBSITE_URL", "DASHBOARD_BASE_URL", "UNLOCK_PAGES_BASE_URL"):
        assert name in oe.TESTABLE


def test_turnstile_pages_verdicts():
    from modules import owner_env as oe
    page = "<title>Human verification</title><script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script>"
    assert oe._url_verdict("TURNSTILE_PAGES_URL", 200, page)[0] == "ok"
    res, msg = oe._url_verdict("TURNSTILE_PAGES_URL", 404)
    assert res == "bad" and "Production deployment" in msg
    assert oe._url_verdict("TURNSTILE_PAGES_URL", 200, "<html>some other site</html>")[0] == "bad"


def test_generic_url_verdicts():
    from modules import owner_env as oe
    assert oe._url_verdict("WEBSITE_URL", 200)[0] == "ok"
    assert oe._url_verdict("WEBSITE_URL", 301, "", "https://example.com/x?y=1")[1].endswith("(HTTP 301)")
    assert oe._url_verdict("WEBSITE_URL", 404)[0] == "bad"
    assert oe._url_verdict("WEBSITE_URL", 502)[0] == "bad"
    assert oe._url_verdict("GOOGLE_REDIRECT_URI", 405)[0] == "ok"
    assert oe._url_verdict("WEBSITE_URL", 418)[0] == "unknown"


def test_url_test_refuses_internal_and_invalid_addresses():
    import asyncio
    from modules import owner_env as oe
    assert asyncio.run(oe.test_key("WEBSITE_URL", "http://127.0.0.1:8080/"))[0] == "unknown"
    assert asyncio.run(oe.test_key("WEBSITE_URL", "ftp://example.com"))[0] == "bad"
    assert asyncio.run(oe.test_key("WEBSITE_URL", "http://no-such-host.invalid/"))[0] == "bad"

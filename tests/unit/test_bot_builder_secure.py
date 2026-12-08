"""Secure step of Build Your Own Bot: signed link, token check that keeps nothing, the API flow, and the Continue button."""
import asyncio
import json
import logging

import config
from api import bot_builder_secure as api
from modules import bot_builder_secure as sec
from utils.bot_builder_link import parse_link, sign_link

SECRET = "s" * 40
GOOD_TOKEN = "A" * 24 + "." + "B" * 6 + "." + "C" * 30


def test_the_link_round_trips_and_cannot_be_forged_or_reused_after_expiry():
    t = sign_link(SECRET, 42, 7, now=1000)
    assert parse_link(SECRET, t, now=1001) == {"user_id": 42, "build_id": 7}
    assert parse_link("other-secret", t, now=1001) is None
    assert parse_link(SECRET, t, now=1000 + 31 * 60) is None
    head, body, sig = t.split(".")
    assert parse_link(SECRET, f"{head}.{body}.{'0' * len(sig)}", now=1001) is None
    assert parse_link(SECRET, "v1." + ".".join(t.split(".")[1:]), now=1001) is None      # a captcha-style prefix is not accepted
    assert parse_link("", t) is None and parse_link(SECRET, "") is None


def test_the_link_carries_no_token_and_no_secret():
    t = sign_link(SECRET, 42, 7)
    assert SECRET not in t and "token" not in t.lower()


def test_input_checks():
    assert sec.looks_like_token(GOOD_TOKEN) and not sec.looks_like_token("hello") and not sec.looks_like_token("")
    assert sec.clean_github("@octocat") == "octocat" and sec.clean_github("a-b") == "a-b"
    for bad in ("", "-x", "x-", "a--b", "a b", "a/b", "x" * 40):
        assert sec.clean_github(bad) is None
    assert sec.clean_db_mode("Managed") == "managed" and sec.clean_db_mode("own") == "own" and sec.clean_db_mode("x") is None


def test_a_malformed_token_is_refused_without_calling_discord():
    info, error = asyncio.run(sec.check_token("not a token"))
    assert info is None and "token" in error.lower()


class _Resp:
    def __init__(self, status, data):
        self.status, self._data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self):
        return self._data


def _fake_session(resp, seen):
    class S:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def get(self, url, headers=None):
            seen.append((url, headers))
            return resp
    return S


def test_a_real_bot_token_gives_only_the_application_id_and_name(monkeypatch):
    import aiohttp
    seen = []
    monkeypatch.setattr(aiohttp, "ClientSession", _fake_session(_Resp(200, {"id": "123456789012345678", "username": "MyBot", "bot": True}), seen))
    info, error = asyncio.run(sec.check_token(GOOD_TOKEN))
    assert error is None and info == {"application_id": 123456789012345678, "bot_name": "MyBot"}
    assert GOOD_TOKEN not in json.dumps(info)
    assert seen[0][0] == sec.DISCORD_ME_URL


def test_invalid_user_and_outage_cases(monkeypatch, caplog):
    import aiohttp
    for status, data, word in ((401, {}, "valid"), (200, {"id": "1", "username": "me"}, "normal account"), (500, {}, "right now")):
        monkeypatch.setattr(aiohttp, "ClientSession", _fake_session(_Resp(status, data), []))
        info, error = asyncio.run(sec.check_token(GOOD_TOKEN))
        assert info is None and word in error
    class Boom:
        def __init__(self, *a, **k):
            raise RuntimeError(GOOD_TOKEN)
    monkeypatch.setattr(aiohttp, "ClientSession", Boom)
    with caplog.at_level(logging.DEBUG):
        info, error = asyncio.run(sec.check_token(GOOD_TOKEN))
    assert info is None and GOOD_TOKEN not in caplog.text and GOOD_TOKEN not in (error or "")


def _run(monkeypatch, body, order=True, token_result=({"application_id": 5, "bot_name": "B"}, None), saved=True, checkout=None):
    from modules import bot_builder_checkout as co
    calls = {}
    monkeypatch.setattr(config, "VERIFY_SIGNING_SECRET", SECRET)

    async def count(build_id, user_id):
        calls["count"] = (build_id, user_id)
        return {"id": build_id} if order else None

    async def check(token):
        calls["token_checked"] = True
        return token_result

    async def save(*a):
        calls["save"] = a
        return saved

    async def start(user_id):
        return checkout or {"ok": True, "url": "https://x.gumroad.com/l/bbot?reference=r"}

    monkeypatch.setattr(sec, "count_attempt", count)
    monkeypatch.setattr(sec, "check_token", check)
    monkeypatch.setattr(sec, "save_details", save)
    monkeypatch.setattr(co, "start_checkout", start)
    status, payload = asyncio.run(api.process(body))
    return status, payload, calls


def _body(**kw):
    b = {"t": sign_link(SECRET, 42, 7), "token": GOOD_TOKEN, "github": "octocat", "db_mode": "managed"}
    b.update(kw)
    return b


def test_the_happy_path_stores_only_safe_details_and_returns_the_checkout_link(monkeypatch):
    status, payload, calls = _run(monkeypatch, _body())
    assert status == 200 and payload["ok"] and payload["url"].startswith("https://x.gumroad.com/")
    assert calls["count"] == (7, 42) and calls["save"] == (7, 42, 5, "B", "octocat", "managed")
    assert GOOD_TOKEN not in json.dumps(payload) and GOOD_TOKEN not in repr(calls["save"])


def test_bad_requests_are_refused_before_discord_is_asked(monkeypatch):
    for body, code in ((_body(t="junk"), 400), (_body(github="a b"), 400), (_body(db_mode="x"), 400)):
        status, payload, calls = _run(monkeypatch, body)
        assert status == code and not payload["ok"] and "token_checked" not in calls


def test_no_open_order_or_too_many_tries_stops_before_discord(monkeypatch):
    status, payload, calls = _run(monkeypatch, _body(), order=False)
    assert status == 409 and "token_checked" not in calls


def test_a_bad_token_is_reported_and_nothing_is_saved(monkeypatch):
    status, payload, calls = _run(monkeypatch, _body(), token_result=(None, "Discord says this token isn't valid."))
    assert status == 422 and "save" not in calls


def test_checkout_not_ready_is_a_clear_error(monkeypatch):
    status, payload, _ = _run(monkeypatch, _body(), checkout={"ok": False, "error": "Checkout isn't ready yet"})
    assert status == 503 and not payload["ok"]


def test_the_table_has_no_token_column_and_the_page_never_stores_it():
    import inspect
    from modules import bot_builder_store as store
    src = inspect.getsource(store.ensure_tables).lower()
    for word in ("token", "password", "secret"):
        assert word not in src
    page = (config.__file__.replace("config.py", "bot-builder-pages/index.html"))
    html = open(page, encoding="utf-8").read()
    assert "localStorage" not in html and "sessionStorage" not in html and "document.cookie" not in html
    assert "history.replaceState" in html


def test_the_endpoint_is_routed_and_cors_is_never_open():
    import inspect
    from pathlib import Path
    # Read the file instead of importing it: importing api_server replaces asyncio.run for the whole test process.
    server_src = (Path(__file__).resolve().parents[2] / "api_server.py").read_text(encoding="utf-8")
    assert "api.bot_builder_secure" in server_src
    assert 'Allow-Origin", "*"' not in inspect.getsource(api.handler._cors)


def test_the_continue_button_is_wired():
    from discord_bot.cogs import _views_bot_builder as v
    assert v.BuilderContinueButton in v.DYNAMIC_ITEMS


def test_the_order_form_and_site_say_non_refundable_with_the_two_day_wait():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    refund = (root / "website/refund/index.html").read_text(encoding="utf-8")
    block = refund[refund.index("Build your own bot ($20 one-time)"):refund.index("How to request one")]
    assert "non-refundable" in block and "up to 2 days" in block and "full refund" not in block
    page = (root / "website/build-your-own-bot/index.html").read_text(encoding="utf-8")
    assert "Is it refundable?" in page and "Can I get a refund?" not in page and "non-refundable" in page.lower()
    assert "Non-refundable" in (root / "dashboard/assets/dash.js").read_text(encoding="utf-8")

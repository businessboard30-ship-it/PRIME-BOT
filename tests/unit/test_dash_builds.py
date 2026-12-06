"""My bots (#/bots): scoped to the session user, no secrets listed, the credential route needs step-up + confirm."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from api import dash, dash_builds as B
from modules import bot_builder as bb


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def order(**kw):
    now = datetime.now(timezone.utc)
    base = {"id": 7, "owner_user_id": 6, "status": "active", "functions": ["leveling", "music"], "bot_name": "Mine", "db_mode": "managed",
            "paid_at": now, "expires_at": now + timedelta(days=100), "repo_url": "https://github.com/org/prime-bot-7",
            "github_username": "octo", "provider": "gumroad", "provider_ref": "SECRET-REF", "license_key": "LK", "database_url": "postgres://x"}
    base.update(kw)
    return base


@pytest.fixture
def store(monkeypatch):
    state = {"orders": [order()], "set": []}

    async def list_orders(uid): return [o for o in state["orders"] if o["owner_user_id"] == uid]
    async def get_order(uid, bid): return next((o for o in state["orders"] if o["id"] == bid and o["owner_user_id"] == uid), None)
    async def set_github(uid, bid, name): state["set"].append((uid, bid, name)); return True
    monkeypatch.setattr(B.store, "list_orders", list_orders)
    monkeypatch.setattr(B.store, "get_order", get_order)
    monkeypatch.setattr(B.store, "set_github", set_github)
    B._rotations.clear()
    return state


def test_list_shows_only_my_orders_and_no_secrets(store):
    store["orders"].append(order(id=8, owner_user_id=99))
    out = run(B.builds_list("6", {}, None))
    assert [b["id"] for b in out["builds"]] == [7]
    text = repr(out)
    for secret in ("SECRET-REF", "LK", "postgres://x", "provider"):
        assert secret not in text
    b = out["builds"][0]
    assert b["can_rotate_db"] and b["can_change_github"] and b["days_left"] in (99, 100)
    assert out["rules"]["price_usd"] == bb.PRICE_USD


def test_cancelled_orders_are_hidden_and_drafts_have_no_repo(store):
    store["orders"] = [order(id=1, status="cancelled"), order(id=2, status="draft", repo_url="https://github.com/org/x")]
    out = run(B.builds_list("6", {}, None))["builds"]
    assert [b["id"] for b in out] == [2] and out[0]["repo_url"] is None and not out[0]["can_change_github"]


def test_someone_elses_order_is_a_404(store):
    assert run(B.build_set_github("5", {"id": 7, "github": "octocat"}, None))["_status"] == 404
    assert run(B.build_rotate_db("5", {"id": 7, "confirm": True}, None))["_status"] == 404


def test_rotate_needs_confirm_and_a_running_managed_bot(store):
    assert run(B.build_rotate_db("6", {"id": 7}, None))["code"] == "confirm_required"
    store["orders"][0]["db_mode"] = "own"
    assert run(B.build_rotate_db("6", {"id": 7, "confirm": True}, None))["_status"] == 409
    store["orders"][0].update(db_mode="managed", status="expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1))
    assert run(B.build_rotate_db("6", {"id": 7, "confirm": True}, None))["_status"] == 409


def test_rotate_returns_the_new_url_once_and_is_rate_limited(store, monkeypatch):
    from modules import bot_builder_db as bdb

    class Conn:
        async def close(self): pass
    async def connect_admin(url=None): return Conn()
    async def rotate_password(conn, bid, password=None): return "newpw"
    monkeypatch.setattr(bdb, "connect_admin", connect_admin)
    monkeypatch.setattr(bdb, "rotate_password", rotate_password)
    monkeypatch.setattr(bdb, "public_endpoint", lambda *a, **k: ("db.example.com", 5432))
    out = run(B.build_rotate_db("6", {"id": 7, "confirm": True}, None))
    assert out["database_url"] == "postgresql://bb_7_app:newpw@db.example.com:5432/bb_7?sslmode=require"
    for _ in range(B.ROTATE_PER_HOUR - 1):
        run(B.build_rotate_db("6", {"id": 7, "confirm": True}, None))
    assert run(B.build_rotate_db("6", {"id": 7, "confirm": True}, None))["_status"] == 429


def test_github_username_is_validated_and_only_after_payment(store):
    assert run(B.build_set_github("6", {"id": 7, "github": "bad name!"}, None))["_status"] == 400
    store["orders"][0]["status"] = "draft"
    assert run(B.build_set_github("6", {"id": 7, "github": "octocat"}, None))["_status"] == 409
    store["orders"][0].update(status="paid", repo_url=None)
    out = run(B.build_set_github("6", {"id": 7, "github": "octocat"}, None))
    assert out == {"ok": True, "github_username": "octocat", "invited": False} and store["set"] == [(6, 7, "octocat")]


def test_routes_are_registered_and_the_credential_route_needs_step_up():
    assert "builds_list" in dash._member_routes()
    assert {"build_rotate_db", "build_set_github"} <= set(dash._member_writes())
    assert "build_rotate_db" in dash.MEMBER_FRESH_WRITES and "build_set_github" not in dash.MEMBER_FRESH_WRITES


# ───────────── the whole order on the web: picks, token check, checkout ─────────────

@pytest.fixture
def flow(monkeypatch):
    from modules import bot_builder_checkout as checkout
    from modules import bot_builder_secure as secure
    st = {"open": order(id=9, status="draft", functions=["music"]), "calls": []}

    async def get_open_order(uid): return st["open"]
    async def save_functions(uid, keys, guild_id=None, clone_id=None):
        clean, err = bb.validate_functions(keys)
        if err: raise ValueError(err)
        st["calls"].append(("save", uid, clean)); return order(id=9, status="draft", functions=clean)
    async def count_attempt(bid, uid): st["calls"].append("count"); return {"id": bid}
    async def check_token(token): st["calls"].append("check"); return ({"application_id": 5, "bot_name": "Mine"}, None)
    async def save_details(*a): st["calls"].append(("details", a[2:])); return True
    async def start_checkout(uid): st["calls"].append("checkout"); return {"ok": True, "url": "https://pay.example/x"}
    monkeypatch.setattr(B.store, "get_open_order", get_open_order)
    monkeypatch.setattr(B.store, "save_functions", save_functions)
    monkeypatch.setattr(secure, "count_attempt", count_attempt)
    monkeypatch.setattr(secure, "check_token", check_token)
    monkeypatch.setattr(secure, "save_details", save_details)
    monkeypatch.setattr(checkout, "start_checkout", start_checkout)
    return st


def test_picks_are_saved_for_the_session_user_and_limited(flow):
    out = run(B.build_save_functions("6", {"functions": ["music", "welcome"]}, None))
    assert out["ok"] and [f["key"] for f in out["build"]["functions"]] == ["music", "welcome"] and flow["calls"][0][1] == 6
    assert run(B.build_save_functions("6", {"functions": ["music", "welcome", "tickets", "automod"]}, None))["_status"] == 400
    assert run(B.build_save_functions("6", {"functions": "music"}, None))["_status"] == 400


def test_start_checks_the_token_keeps_only_id_and_name_and_returns_the_checkout_link(flow):
    out = run(B.build_start("6", {"token": "T" * 30, "github": "@octocat", "db_mode": "managed"}, None))
    assert out == {"ok": True, "bot_name": "Mine", "url": "https://pay.example/x"}
    assert flow["calls"][:2] == ["count", "check"] and flow["calls"][-1] == "checkout"
    assert flow["calls"][2] == ("details", (5, "Mine", "octocat", "managed"))
    assert "T" * 30 not in repr(out) and "T" * 30 not in repr(flow["calls"])           # the token goes nowhere but the Discord check


def test_start_rejects_bad_input_before_any_token_check(flow):
    assert run(B.build_start("6", {"token": "x", "github": "bad name!", "db_mode": "managed"}, None))["_status"] == 400
    assert run(B.build_start("6", {"token": "x", "github": "octocat", "db_mode": "weird"}, None))["_status"] == 400
    flow["open"] = None
    assert run(B.build_start("6", {"token": "x", "github": "octocat"}, None))["_status"] == 400
    assert "check" not in flow["calls"]


def test_start_reports_a_bad_token_and_a_closed_checkout(flow, monkeypatch):
    from modules import bot_builder_checkout as checkout
    from modules import bot_builder_secure as secure

    async def bad(token): return None, "Discord says this token isn't valid."
    monkeypatch.setattr(secure, "check_token", bad)
    r = run(B.build_start("6", {"token": "x", "github": "octocat"}, None))
    assert r["_status"] == 422 and "valid" in r["message"]

    async def good(token): return {"application_id": 5, "bot_name": "Mine"}, None
    async def closed(uid): return {"ok": False, "error": "Checkout isn't ready yet"}
    monkeypatch.setattr(secure, "check_token", good)
    monkeypatch.setattr(checkout, "start_checkout", closed)
    assert run(B.build_start("6", {"token": "x", "github": "octocat"}, None))["_status"] == 503


def test_the_new_routes_are_registered_and_rate_limited():
    assert {"build_save_functions", "build_start"} <= set(dash._member_writes())
    import inspect
    src = inspect.getsource(dash)
    assert '"build_start": (6, 300)' in src and '"build_save_functions": (20, 60)' in src

"""Leaderboard gate: sign-in AND current-Terms acceptance are enforced by the API, stored server-side, and re-asked when the Terms version changes."""
import asyncio
import re
from pathlib import Path

import pytest

import config
from api import dash, public_leaderboard as pl
from tests.unit.test_dash_api import env  # noqa: F401
from tests.unit.test_dash_leaderboard import board  # noqa: F401
from tests.unit.test_dash_member import mem  # noqa: F401

V = config.LEADERBOARD_TERMS_VERSION
AUTH = {"Authorization": "Bearer sid"}


@pytest.fixture
def gate(board, monkeypatch):
    """The board fixture plus an in-memory acceptance table (user_id, version) and a site session for user 9."""
    accepted = set()
    db = dash.db

    async def has(uid, version):
        return (str(uid), version) in accepted

    async def rec(uid, version):
        accepted.add((str(uid), version))
    async def many(uids, version):
        return {str(i) for i in uids if (str(i), version) in accepted}
    db.has_accepted_leaderboard_terms, db.record_leaderboard_terms_acceptance, db.accepted_leaderboard_terms_users = has, rec, many
    db.sessions["site9"] = {"kind": "site", "iat": 1, "user": {"id": "9", "username": "Nine", "avatar_url": "https://cdn.discordapp.com/n.png"}}
    monkeypatch.setattr(pl, "_initialized", True)
    pl._hits.clear()
    return accepted, board


def run(method="GET", query=None, headers=None, body=None):
    q = {k: [v] for k, v in (query or {}).items()}
    return asyncio.run(pl.build(method, q, headers or {}, body))


# ---- sign-in enforcement ----
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer plain"}, {"Authorization": "Basic sid"}])
def test_signed_out_gets_401_and_no_ranking_query_runs(gate, headers):
    _, board = gate
    st, p = run(query={"page": "0"}, headers=headers)
    assert st == 401 and p["code"] == "signin_required" and "entries" not in p
    assert board["pages"] == []                                   # the ranking was never even queried


def test_status_reports_signed_out_without_error(gate):
    st, p = run(query={"action": "status"})
    assert st == 200 and p["signed_in"] is False and p["accepted"] is False and p["terms_version"] == V and "user" not in p


# ---- Terms enforcement ----
def test_signed_in_without_acceptance_gets_403_and_no_data(gate):
    _, board = gate
    st, p = run(query={"page": "0"}, headers=AUTH)
    assert st == 403 and p["code"] == "terms_required" and p["terms_version"] == V and "entries" not in p
    assert board["pages"] == []


def test_invalid_page_does_not_bypass_the_checks(gate):
    assert run(query={"page": "abc"}, headers={})[0] == 401
    assert run(query={"page": "abc"}, headers=AUTH)[0] == 403


def test_accept_then_view_and_acceptance_is_remembered_server_side(gate):
    accepted, board = gate
    st, p = run("POST", headers=AUTH, body={"action": "accept", "version": V, "agree": True})
    assert st == 200 and p["accepted"] is True and ("6", V) in accepted
    st, p = run(query={"page": "0"}, headers=AUTH)               # a later visit: no new acceptance needed
    assert st == 200 and [e["rank"] for e in p["entries"]] == [1, 2, 3] and board["pages"] == [(10, 0)]
    assert run(query={"action": "status"}, headers=AUTH)[1]["accepted"] is True


def test_acceptance_is_per_user_and_a_site_session_works_too(gate):
    accepted, _ = gate
    accepted.add(("6", V))
    assert run(query={"page": "0"}, headers={"Authorization": "Bearer site9"})[0] == 403    # user 9 never accepted
    run("POST", headers={"Authorization": "Bearer site9"}, body={"action": "accept", "version": V, "agree": True})
    assert run(query={"page": "0"}, headers={"Authorization": "Bearer site9"})[0] == 200
    st, p = run(query={"action": "status"}, headers={"Authorization": "Bearer site9"})
    assert p["user"] == {"name": "Nine", "avatar": "https://cdn.discordapp.com/n.png"}


# ---- declined / not agreed ----
@pytest.mark.parametrize("agree", [False, None, "true", 1, "yes"])
def test_accept_without_the_checkbox_is_refused_and_stores_nothing(gate, agree):
    accepted, _ = gate
    body = {"action": "accept", "version": V}
    if agree is not None:
        body["agree"] = agree
    st, p = run("POST", headers=AUTH, body=body)
    assert st == 422 and p["code"] == "agree_required" and accepted == set()
    assert run(query={"page": "0"}, headers=AUTH)[0] == 403       # declining / not agreeing never unlocks anything


def test_accept_requires_sign_in(gate):
    accepted, _ = gate
    st, p = run("POST", body={"action": "accept", "version": V, "agree": True})
    assert st == 401 and accepted == set()


def test_the_user_id_comes_from_the_session_never_the_client(gate):
    accepted, _ = gate
    run("POST", headers=AUTH, body={"action": "accept", "version": V, "agree": True, "user_id": "999", "uid": "999"})
    assert accepted == {("6", V)}


# ---- updated Terms version ----
def test_old_acceptance_does_not_unlock_a_new_version(gate, monkeypatch):
    accepted, board = gate
    accepted.add(("6", V))
    assert run(query={"page": "0"}, headers=AUTH)[0] == 200
    monkeypatch.setattr(config, "LEADERBOARD_TERMS_VERSION", "2099-01-01")
    st, p = run(query={"page": "0"}, headers=AUTH)
    assert st == 403 and p["code"] == "terms_required" and p["terms_version"] == "2099-01-01"
    assert run(query={"action": "status"}, headers=AUTH)[1]["accepted"] is False
    st, p = run("POST", headers=AUTH, body={"action": "accept", "version": V, "agree": True})   # accepting the OLD text is refused
    assert st == 409 and p["code"] == "terms_changed" and p["terms_version"] == "2099-01-01"
    assert run("POST", headers=AUTH, body={"action": "accept", "version": "2099-01-01", "agree": True})[0] == 200
    assert run(query={"page": "0"}, headers=AUTH)[0] == 200 and ("6", "2099-01-01") in accepted and ("6", V) in accepted


def test_configured_version_matches_the_published_terms_page():
    html = Path("website/terms/index.html").read_text(encoding="utf-8")
    y, m, d = (int(x) for x in V.split("-"))
    month = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"][m - 1]
    assert f"Effective date: {d} {month} {y}" in html, "Terms changed (or LEADERBOARD_TERMS_VERSION did): keep them in step so everyone is asked again"


# ---- visibility needs acceptance too ----
def test_visible_players_who_have_not_accepted_show_as_hidden(gate):
    accepted, _ = gate
    accepted.add(("6", V))                                   # the viewer; Ann (111) is visible by privacy setting but has NOT accepted
    _, p = run(query={"page": "0"}, headers=AUTH)
    assert p["entries"][0]["hidden"] is True and p["entries"][0]["name"] == "Hidden player" and p["entries"][0]["avatar"] is None
    assert "Ann" not in str(p)
    accepted.add(("111", V))                                 # once Ann accepts she shows again
    assert run(query={"page": "0"}, headers=AUTH)[1]["entries"][0]["name"] == "Ann"


def test_accepting_never_unhides_an_opted_out_player(gate):
    accepted, board = gate
    board["profiles"].pop("6")                               # user 6 opted out (board_profiles no longer returns them)
    accepted.update({("6", V), ("111", V), ("333", V)})
    es = run(query={"page": "0"}, headers=AUTH)[1]["entries"]
    assert es[1]["hidden"] is True and es[1]["name"] == "Hidden player" and es[0]["name"] == "Ann"


def test_old_terms_acceptance_does_not_make_a_player_visible(gate, monkeypatch):
    accepted, _ = gate
    accepted.update({("6", V), ("111", V)})
    monkeypatch.setattr(config, "LEADERBOARD_TERMS_VERSION", "2099-01-01")
    accepted.add(("6", "2099-01-01"))
    assert run(query={"page": "0"}, headers=AUTH)[1]["entries"][0]["hidden"] is True


# ---- other actions, privacy, protocol ----
def test_logout_drops_the_session_and_unknown_actions_404(gate):
    st, _ = run("POST", headers={"Authorization": "Bearer site9"}, body={"action": "logout"})
    assert st == 200 and "site9" not in dash.db.sessions
    assert run(query={"page": "0"}, headers={"Authorization": "Bearer site9"})[0] == 401
    assert run("POST", headers=AUTH, body={"action": "nope"})[0] == 404
    assert run(query={"action": "nope"}, headers=AUTH)[0] == 404


def test_privacy_rules_still_apply_behind_the_gate(gate):
    accepted, _ = gate
    accepted.add(("6", V))
    _, p = run(query={"page": "0"}, headers=AUTH)
    assert p["entries"][2]["hidden"] is True and p["entries"][2]["name"] == "Hidden player" and p["entries"][2]["avatar"] is None
    assert set(p) == {"ok", "entries", "page", "page_size", "total", "pages"}


def test_a_site_session_cannot_call_the_dashboard_api(gate):
    from tests.unit.test_dash_api import call
    assert call("GET", {"action": "me"}, token="site9")[0] == 401
    assert call("GET", {"action": "member_leaderboard"}, token="site9")[0] == 401


# ---- website sign-in (OAuth) ----
def test_site_login_starts_discord_oauth_for_identify_only_and_returns_to_the_site(gate, monkeypatch):
    monkeypatch.setattr(config, "DISCORD_OAUTH_CLIENT_SECRET", "x")
    states = {}

    async def create(state, return_to=None):
        states[state] = return_to
    dash.db.create_login_oauth_state = create
    from tests.unit.test_dash_api import call
    st, _, loc = call("GET", {"action": "login", "return": "site"}, token=None)
    assert st == 302 and "scope=identify&" in loc + "&" and "guilds" not in loc.split("scope=")[1].split("&")[0]
    assert list(states.values()) == ["site"]
    call("GET", {"action": "login"}, token=None)                  # the dashboard's own login is unchanged
    assert list(states.values()) == ["site", "dash"]


def test_site_callback_makes_a_minimal_site_session_and_redirects_to_the_leaderboard(gate, monkeypatch):
    created = []

    async def pop(state):
        return {"return_to": "site"} if state == "good" else None

    async def create_session(payload):
        created.append(payload)
        return "newsid"
    dash.db.pop_login_oauth_state, dash.db.create_login_session = pop, create_session

    class R:
        def __init__(self, data):
            self.data = data
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        def raise_for_status(self):
            pass
        async def json(self):
            return self.data

    class S:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        def post(self, url, **k):
            return R({"access_token": "t"})
        def get(self, url, **k):
            assert url.endswith("/users/@me")                      # never reads the server list
            return R({"id": "4242", "username": "bob", "avatar": None})
    monkeypatch.setattr(dash.aiohttp, "ClientSession", S)
    from tests.unit.test_dash_api import call
    st, _, loc = call("GET", {"code": "c", "state": "good"}, token=None)
    assert st == 302 and loc == f"{config.GLOBAL_LEADERBOARD_URL}#session=newsid"
    assert created[0]["kind"] == "site" and created[0]["user"]["id"] == "4242" and "guilds" not in created[0]
    st, _, loc = call("GET", {"error": "access_denied", "state": "good"}, token=None)
    assert st == 302 and loc == f"{config.GLOBAL_LEADERBOARD_URL}#error=cancelled"


# ---- UI contract (static) ----
PAGE = Path("website/leaderboard/index.html").read_text(encoding="utf-8")
JS = Path("website/assets/leaderboard.js").read_text(encoding="utf-8")


def test_popup_has_the_required_wording_controls_and_links():
    assert "<strong>YOU MUST ACCEPT THE TERMS AND CONDITIONS TO VIEW THE LEADERBOARD.</strong>" in PAGE
    assert 'href="/terms/"' in PAGE and 'href="/privacy/"' in PAGE
    assert re.search(r'<input type="checkbox" id="tc-agree">(?!.*checked)', PAGE)               # starts unchecked
    assert "I have read and agree to the Terms and Conditions and Privacy Policy." in PAGE
    assert re.search(r'id="tc-accept" disabled>Accept &amp; Continue</button>', PAGE)           # disabled until the box is ticked
    assert 'id="tc-decline">Decline</button>' in PAGE and 'role="dialog"' in PAGE and 'aria-modal="true"' in PAGE


def test_script_gates_the_ui_but_the_api_is_the_real_check():
    assert "Authorization" in JS and 'credentials:"omit"' in JS and "action=login&return=site" in JS
    assert "if(!agree.checked)" in JS and "agree:true" in JS and "accept.disabled=!agree.checked" in JS
    assert 'location.replace("/")' in JS                                                       # Decline leaves the leaderboard
    assert "innerHTML" not in JS and "document.cookie" not in JS and "alert(" not in JS and "confirm(" not in JS
    assert "terms_required" in JS and "kind:\"signin\"" in JS
    assert JS.count("setItem(") == 1 and "localStorage.setItem(KEY,v)" in JS            # only the session id is kept in the browser, never the acceptance


def test_nothing_ranked_is_in_the_static_page():
    assert re.search(r'<ol class="lb-list" id="lb-list"[^>]*></ol>', PAGE) and 'aria-label="Top three players"></div>' in PAGE
    assert "Open to everyone" not in PAGE and "no sign-in needed" not in PAGE


def test_terms_and_privacy_describe_what_the_leaderboard_shows():
    terms = Path("website/terms/index.html").read_text(encoding="utf-8")
    priv = Path("website/privacy/index.html").read_text(encoding="utf-8")
    for needle in ("Global leaderboard", "rank, level and total XP", "Hidden player", "No Discord user ID", "accept the new version"):
        assert needle in terms, needle
    for needle in ("Global XP leaderboard", "rank, level and total XP", "which version of the Terms you accepted", "never shown"):
        assert needle in priv, needle
    assert "10 December 2026" in priv


def test_boost_and_upgrade_buttons_are_on_the_page_and_only_shown_when_unlocked():
    assert 'id="lb-shop"' in PAGE and "hidden>" in PAGE.split('id="lb-shop"')[1].split(">")[0] + ">"
    for needle in ("Buy an XP boost", "Plans &amp; billing", "Go Premium", "All prices &amp; unlocks", 'data-dash-hash="#/me/plans"', 'href="/premium/"', 'href="/pricing/"'):
        assert needle in PAGE, needle
    assert "shop.hidden=on" in JS                                   # hidden while locked, shown once both checks pass

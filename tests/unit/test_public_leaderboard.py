"""Website global XP leaderboard API (signed-in + Terms accepted): same data/rules as the member leaderboard, no ids, no viewer data, bounded, cached, rate limited."""
import asyncio
import io
import json

import pytest

import api_server
import config
from api import dash, dash_member, public_leaderboard as pl
from tests.unit.test_dash_api import env  # noqa: F401
from tests.unit.test_dash_leaderboard import ROWS, board  # noqa: F401
from tests.unit.test_dash_member import mem  # noqa: F401

PUBLIC_KEYS = {"rank", "xp", "level", "hidden", "name", "avatar"}


@pytest.fixture(autouse=True)
def _public(monkeypatch):
    monkeypatch.setattr(pl, "_initialized", True)
    pl._hits.clear()
    ACCEPTED.clear()
    yield
    pl._hits.clear()
    ACCEPTED.clear()


ACCEPTED = set()


def _wire():
    db = dash.db

    async def has(uid, version):
        return (str(uid), version) in ACCEPTED

    async def rec(uid, version):
        ACCEPTED.add((str(uid), version))
    async def many(uids, version):
        return {str(i) for i in uids if (str(i), version) in ACCEPTED}
    db.has_accepted_leaderboard_terms, db.record_leaderboard_terms_acceptance, db.accepted_leaderboard_terms_users = has, rec, many


def get(page=None, token="sid", accepted=True):
    """A request from the fixture's signed-in user 6, who has accepted the current Terms unless told otherwise."""
    _wire()
    ACCEPTED.clear()
    if accepted:
        ACCEPTED.update({("6", config.LEADERBOARD_TERMS_VERSION), ("111", config.LEADERBOARD_TERMS_VERSION)})
    q = {} if page is None else {"page": [str(page)]}
    return asyncio.run(pl.build("GET", q, {"Authorization": f"Bearer {token}"} if token else {}))


def test_signed_in_accepted_viewer_gets_the_member_ranking(board):
    from modules.leveling import compute_level
    st, p = get()
    assert st == 200 and p["ok"] is True
    assert [e["rank"] for e in p["entries"]] == [1, 2, 3]
    assert [e["xp"] for e in p["entries"]] == [5000, 900, 400]
    assert p["entries"][0]["level"] == compute_level(5000)
    assert (p["page"], p["page_size"], p["total"], p["pages"]) == (0, 10, 3, 1)
    assert board["pages"] == [(10, 0)]          # the one existing leaderboard query


def test_only_the_allowed_fields_are_returned(board):
    _, p = get()
    assert set(p) == {"ok", "entries", "page", "page_size", "total", "pages"}
    assert all(set(e) == PUBLIC_KEYS for e in p["entries"])
    for k in ("you", "me", "show_me", "_uid", "user_id"):
        assert f'"{k}"' not in json.dumps(p)


def test_hidden_players_have_no_name_avatar_or_id(board):
    _, p = get()
    third = p["entries"][2]
    assert third == {"rank": 3, "xp": 400, "level": third["level"], "hidden": True, "name": "Hidden player", "avatar": None}
    assert p["entries"][0]["name"] == "Ann" and p["entries"][0]["avatar"] == "https://cdn.discordapp.com/a.png"
    blob = json.dumps(p)
    for leaked in ("333", "111", '"6"', "user_id"):
        assert leaked not in blob.replace("5000", "").replace("900", "").replace("400", "")


def test_a_hidden_profile_never_reaches_the_response_even_if_the_cache_holds_a_name(board):
    # Defence in depth: a "hidden" entry is blanked by the serializer itself, whatever the cached row says.
    hit = {"entries": [{"_uid": "5", "rank": 1, "xp": 10, "level": 1, "name": "Secret", "avatar": "https://cdn.discordapp.com/x.png", "hidden": True}], "total": 1}
    out = pl.public_view(hit, 0, {"5"})["entries"][0]
    assert out["name"] == "Hidden player" and out["avatar"] is None and "_uid" not in out


@pytest.mark.parametrize("url,ok", [("https://cdn.discordapp.com/a.png", True), ("https://media.discordapp.net/a.png", True),
                                    ("http://cdn.discordapp.com/a.png", False), ("https://evil.example/a.png", False),
                                    ("https://cdn.discordapp.com.evil.example/a.png", False), ("javascript:alert(1)", False), (None, False)])
def test_only_discord_cdn_avatars_pass(url, ok):
    assert pl.safe_avatar(url) == (url if ok else None)


@pytest.mark.parametrize("page,ok", [("0", True), ("49", True), ("50", False), ("-1", False), ("abc", False), ("999999", False)])
def test_pagination_bounds_match_the_member_leaderboard(board, page, ok):
    st, _ = get(page)
    assert (st == 200) is ok
    if not ok:
        assert board["pages"] == []


def test_offset_uses_the_shared_page_size(board):
    get(3)
    assert board["pages"] == [(10, 30)]


def test_cache_is_shared_with_the_member_leaderboard_and_has_no_viewer_data(board):
    from tests.unit.test_dash_api import call
    get()
    st, p, _ = call("GET", {"action": "member_leaderboard"})       # signed in as user 6: own row is flagged...
    assert [e["you"] for e in p["entries"]] == [False, True, False]
    assert len(board["pages"]) == 1                                # ...from the same cached page (one query in total)
    _, pub = get()                                                 # ...and the public answer afterwards carries no marker
    assert all("you" not in e for e in pub["entries"]) and "me" not in pub


def test_visibility_change_clears_the_public_cache_too(board):
    from tests.unit.test_dash_api import call
    get()
    call("POST", body={"action": "member_board_pref", "show": False})
    get()
    assert len(board["pages"]) == 2


def test_empty_board(board, monkeypatch):
    async def none(limit=10, offset=0):
        return [], 0
    monkeypatch.setattr(dash.db, "get_global_xp_leaderboard_page", none, raising=False)
    st, p = get()
    assert st == 200 and p["entries"] == [] and p["total"] == 0 and p["pages"] == 1


def test_rate_limit_per_ip():
    codes = [pl.rate_limited("1.1.1.1", now=100.0) for _ in range(pl.RATE_LIMIT + 1)]
    assert codes[:-1] == [False] * pl.RATE_LIMIT and codes[-1] is True
    assert pl.rate_limited("2.2.2.2", now=100.0) is False             # another visitor is unaffected
    assert pl.rate_limited("1.1.1.1", now=100.0 + pl.RATE_WINDOW + 1) is False


def test_client_ip_uses_the_proxy_added_hop():
    assert pl.client_ip({"X-Forwarded-For": "6.6.6.6, 9.9.9.9"}, "10.0.0.1") == "9.9.9.9"
    assert pl.client_ip({}, "10.0.0.1") == "10.0.0.1"


def _req(path, ip="3.3.3.3"):
    h = pl.handler.__new__(pl.handler)
    h.headers, h.path, h.client_address, h.wfile = {"X-Forwarded-For": ip}, path, (ip, 1), io.BytesIO()
    h.sent = []
    h.send_response = lambda c: h.sent.append(("status", c))
    h.send_header = lambda k, v: h.sent.append((k, v))
    h.end_headers = lambda: None
    return h


def test_http_get_is_site_only_cors_never_shared_cached_and_429s_when_flooded(board):
    _wire()
    ACCEPTED.add(("6", config.LEADERBOARD_TERMS_VERSION))
    h = _req("/api/public_leaderboard?page=0")
    h.headers["Authorization"] = "Bearer sid"
    h.do_GET()
    sent = dict(h.sent)
    assert sent["status"] == 200 and sent["Access-Control-Allow-Origin"] == config.WEBSITE_URL and sent["Cache-Control"] == "private, no-store"
    assert "Authorization" in sent["Access-Control-Allow-Headers"] and "Authorization" in sent["Vary"]
    assert json.loads(h.wfile.getvalue())["entries"][0]["rank"] == 1
    assert "Access-Control-Allow-Credentials" not in sent and "Set-Cookie" not in sent
    for _ in range(pl.RATE_LIMIT):
        flood = _req("/api/public_leaderboard")
        flood.do_GET()
    assert dict(flood.sent)["status"] == 429 and dict(flood.sent)["Cache-Control"] == "private, no-store"


def test_http_errors_are_generic_and_uncached(board, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("secret db detail postgres://user:pw@host")
    monkeypatch.setattr(pl, "build", boom)
    h = _req("/api/public_leaderboard")
    h.do_GET()
    body = h.wfile.getvalue().decode()
    assert dict(h.sent)["status"] == 500 and "postgres" not in body and "secret" not in body and dict(h.sent)["Cache-Control"] == "private, no-store"


def test_only_get_and_post_and_routed():
    assert hasattr(pl.handler, "do_GET") and hasattr(pl.handler, "do_POST") and not hasattr(pl.handler, "do_PUT") and not hasattr(pl.handler, "do_DELETE")
    assert api_server.ROUTES["/api/public_leaderboard"] == "api.public_leaderboard"
    assert "member_leaderboard" not in dash._owner_routes()            # the signed-in route is unchanged and still requires a session
    from tests.unit.test_dash_api import call
    assert call("GET", {"action": "member_leaderboard"}, token=None)[0] == 401


def test_endpoint_takes_no_user_id(board):
    import inspect
    assert "user_id" not in inspect.getsource(pl.build) and "uid" not in inspect.getsource(pl.build)
    _, b = get()                                       # wires the fake db and marks users 6 and 111 as accepted
    _, a = asyncio.run(pl.build("GET", {"page": ["0"], "user_id": ["333"], "uid": ["6"]}, {"Authorization": "Bearer sid"}))
    assert a == b

"""Website visit counter: counts once per POST, never for bots, rate limited, read-only GET, nothing personal stored, shown in the footer."""
import asyncio
import io
import json
from pathlib import Path

import pytest

import api_server
import config
from api import dash, site_visits as sv

UA = "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36"


class DB:
    def __init__(self):
        self.n = 41

    async def record_site_visit(self):
        self.n += 1
        return self.n

    async def get_site_visit_count(self):
        return self.n


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    db = DB()
    monkeypatch.setattr(dash, "db", db)
    monkeypatch.setattr(sv, "_initialized", True)
    sv._hits.clear()
    sv._cache.update(at=0.0, count=None)
    return db


def call(method, ip="1.1.1.1", ua=UA):
    return asyncio.run(sv.build(method, ip, ua))


def test_post_counts_one_visit_and_returns_the_total(_env):
    assert call("POST") == (200, {"status": "ok", "count": 42})
    assert call("POST", ip="2.2.2.2")[1]["count"] == 43


def test_get_is_read_only(_env):
    assert call("GET")[1]["count"] == 41 and call("GET")[1]["count"] == 41 and _env.n == 41


@pytest.mark.parametrize("ua", ["", None, "Googlebot/2.1", "curl/8.0", "Mozilla/5.0 HeadlessChrome/120", "python-requests/2.31", "Slackbot-LinkExpanding"])
def test_bots_are_not_counted(_env, ua):
    st, p = call("POST", ua=ua)
    assert st == 200 and p["count"] == 41 and _env.n == 41


def test_one_ip_cannot_pump_the_counter(_env):
    for _ in range(sv.RATE_LIMIT):
        call("POST", ip="9.9.9.9")
    before = _env.n
    assert call("POST", ip="9.9.9.9")[1]["count"] == before and _env.n == before
    assert call("POST", ip="8.8.8.8")[1]["count"] == before + 1          # other visitors still count


def test_client_ip_uses_the_proxy_added_hop():
    assert sv.client_ip({"X-Forwarded-For": "6.6.6.6, 9.9.9.9"}, "10.0.0.1") == "9.9.9.9"


def _req(method, ip="3.3.3.3", ua=UA):
    h = sv.handler.__new__(sv.handler)
    h.headers, h.client_address, h.wfile, h.sent = {"X-Forwarded-For": ip, "User-Agent": ua}, (ip, 1), io.BytesIO(), []
    h.send_response = lambda c: h.sent.append(("status", c))
    h.send_header = lambda k, v: h.sent.append((k, v))
    h.end_headers = lambda: None
    getattr(h, "do_" + method)()
    return dict(h.sent), json.loads(h.wfile.getvalue())


def test_http_is_site_only_cors_uncached_cookie_free_and_errors_are_generic(monkeypatch):
    sent, body = _req("POST")
    assert sent["status"] == 200 and body["count"] == 42 and sent["Access-Control-Allow-Origin"] == config.WEBSITE_URL
    assert sent["Cache-Control"] == "no-store" and "Set-Cookie" not in sent

    async def boom(*a, **k):
        raise RuntimeError("postgres://user:pw@host")
    monkeypatch.setattr(sv, "build", boom)
    sent, body = _req("GET")
    assert sent["status"] == 500 and body == {"status": "error"}


def test_routed_and_only_a_counter_is_stored():
    assert api_server.ROUTES["/api/site_visits"] == "api.site_visits"
    src = Path("api/site_visits.py").read_text(encoding="utf-8")
    assert "record_site_visit" in src and "INSERT" not in src and "user_id" not in src


def test_footer_script_counts_once_per_tab_session_and_is_xss_safe():
    js = Path("website/assets/site.js").read_text(encoding="utf-8")
    cfg = Path("website/assets/config.js").read_text(encoding="utf-8")
    assert 'VISITS_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/site_visits"' in cfg
    assert 'sessionStorage.getItem("primeVisitCounted")' in js and 'method:counted?"GET":"POST"' in js and 'credentials:"omit"' in js
    assert "textContent=d.count.toLocaleString" in js and "innerHTML" not in js[js.index("visit counter"):]

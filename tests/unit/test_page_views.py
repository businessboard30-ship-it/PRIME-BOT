"""Per-page view counter: counts once per POST, never bots, rate limited, plain site paths only, read-only GET, only a number per page is stored."""
import asyncio
import io
import json
from pathlib import Path

import pytest

import api_server
import config
from api import dash, page_views as pv

UA = "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36"


class DB:
    def __init__(self):
        self.n = {"/blog/post": 9}

    async def record_page_view(self, path):
        self.n[path] = self.n.get(path, 0) + 1
        return self.n[path]

    async def get_page_view_count(self, path):
        return self.n.get(path, 0)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    db = DB()
    monkeypatch.setattr(dash, "db", db)
    pv._hits.clear()
    pv._cache.clear()
    return db


def call(method, path="/blog/post", ip="1.1.1.1", ua=UA):
    return asyncio.run(pv.build(method, path, ip, ua))


@pytest.mark.parametrize("raw,want", [
    ("/Blog/Post/?x=1#top", "/blog/post"), ("/blog/post/index.html", "/blog/post"), ("/", "/"), ("", None),
    ("blog", None), ("/a//b", None), ("/../etc/passwd", None), ("/x y", None), ("/" + "a" * 130, None),
    ("https://evil.example/x", None), ("/<script>", None),
])
def test_only_plain_site_paths_are_accepted(raw, want):
    assert pv.normalize_path(raw) == want


def test_post_counts_one_view_per_page_and_returns_the_total(_env):
    assert call("POST") == (200, {"status": "ok", "count": 10})
    assert call("POST", ip="2.2.2.2")[1]["count"] == 11
    assert call("POST", path="/blog/other")[1]["count"] == 1


def test_get_is_read_only(_env):
    assert call("GET")[1]["count"] == 9 and _env.n["/blog/post"] == 9


def test_bad_path_is_a_400_and_touches_nothing(_env):
    assert call("POST", path="/../x")[0] == 400 and _env.n == {"/blog/post": 9}


@pytest.mark.parametrize("ua", ["", None, "Googlebot/2.1", "curl/8.0", "Mozilla/5.0 HeadlessChrome/120"])
def test_bots_are_not_counted(_env, ua):
    st, p = call("POST", ua=ua)
    assert st == 200 and p["count"] == 9 and _env.n["/blog/post"] == 9


def test_one_ip_cannot_pump_a_page(_env):
    for _ in range(pv.RATE_LIMIT):
        call("POST", ip="9.9.9.9")
    before = _env.n["/blog/post"]
    assert call("POST", ip="9.9.9.9")[1]["count"] == before and _env.n["/blog/post"] == before


def _req(method, path="/blog/post", ip="3.3.3.3", ua=UA):
    h = pv.handler.__new__(pv.handler)
    body = json.dumps({"path": path}).encode()
    h.headers = {"X-Forwarded-For": ip, "User-Agent": ua, "Content-Length": str(len(body))}
    h.client_address, h.wfile, h.sent = (ip, 1), io.BytesIO(), []
    h.path = "/api/page_views?path=" + path
    h.rfile = io.BytesIO(body)
    h.send_response = lambda c: h.sent.append(("status", c))
    h.send_header = lambda k, v: h.sent.append((k, v))
    h.end_headers = lambda: None
    getattr(h, "do_" + method)()
    return dict(h.sent), json.loads(h.wfile.getvalue())


def test_http_post_and_get_are_site_only_cors_uncached_and_cookie_free():
    sent, body = _req("POST")
    assert sent["status"] == 200 and body["count"] == 10 and sent["Access-Control-Allow-Origin"] == config.WEBSITE_URL
    assert sent["Cache-Control"] == "no-store" and "Set-Cookie" not in sent
    sent, body = _req("GET")
    assert body["count"] == 10


def test_errors_are_generic(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("postgres://user:pw@host")
    monkeypatch.setattr(pv, "build", boom)
    sent, body = _req("GET")
    assert sent["status"] == 500 and body == {"status": "error"}


def test_routed_and_only_a_number_per_page_is_stored():
    assert api_server.ROUTES["/api/page_views"] == "api.page_views"
    src = Path("api/page_views.py").read_text(encoding="utf-8")
    assert "record_page_view" in src and "INSERT" not in src and "user_id" not in src
    db = Path("database.py").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS site_page_views (\n                    path TEXT PRIMARY KEY,\n                    views BIGINT NOT NULL DEFAULT 0\n                )" in db


def test_page_script_counts_once_per_page_per_session_and_is_xss_safe():
    js = Path("website/assets/site.js").read_text(encoding="utf-8")
    cfg = Path("website/assets/config.js").read_text(encoding="utf-8")
    assert 'PAGE_VIEWS_API_URL: "https://dashboard-api-production-480b6183.up.railway.app/api/page_views"' in cfg
    block = js[js.index("page views box"):]
    assert "sessionStorage" in block and "textContent" in block and 'name="page-views"' in block
    assert "innerHTML" not in block


def test_every_normal_page_loads_the_script_and_only_non_pages_opt_out():
    pages = [p for p in Path("website").rglob("*.html") if p.name != "listing-description.html"]
    assert pages
    for p in pages:
        t = p.read_text(encoding="utf-8")
        assert "assets/site.js" in t, p
    assert 'name="page-views" content="off"' in Path("website/404.html").read_text(encoding="utf-8")
    assert "blog articles" in Path("website/privacy/index.html").read_text(encoding="utf-8")

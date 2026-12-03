import asyncio
import datetime
import pathlib

import pytest

from modules import server_pages as sp

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ── slugs ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,expected", [
    ("Café du Monde!!", "cafe-du-monde"),
    ("  My   Cool  Server  ", "my-cool-server"),
    ("UPPER_case--mix", "upper-case-mix"),
])
def test_slugify(name, expected):
    assert sp.slugify(name) == expected


def test_slugify_never_empty_short_or_reserved():
    for name in ("", "!!!", "日本語", "ab", "admin", "API", "s"):
        slug = sp.slugify(name)
        assert sp.valid_slug(slug), (name, slug)
    assert len(sp.slugify("x" * 200)) <= sp.SLUG_MAX


def test_slug_candidates_are_unique_and_valid():
    cands = list(sp.slug_candidates("my-server", 1234567890123456))
    assert len(cands) == len(set(cands)) and all(sp.valid_slug(c) for c in cands)
    assert cands[0] == "my-server" and cands[1] == "my-server-2" and cands[-1].endswith("123456")
    long = list(sp.slug_candidates("x" * 32, 99999999))
    assert all(len(c) <= sp.SLUG_MAX for c in long)


@pytest.mark.parametrize("slug,ok", [("my-server", True), ("a1b", True), ("ab", False), ("-bad", False), ("bad-", False),
                                     ("Bad", False), ("has space", False), ("admin", False), ("x" * 33, False), ("a--b", False)])
def test_valid_slug(slug, ok):
    assert sp.valid_slug(slug) is ok


# ── themes ───────────────────────────────────────────────────────────────

def test_every_theme_is_readable():
    assert len(sp.THEMES) == 9
    for tid, t in sp.THEMES.items():
        assert sp.contrast(t["text"], t["bg"]) >= 7, tid
        assert sp.contrast(t["text"], t["surface"]) >= 7, tid
        assert sp.accent_ok(t["accent"], tid), tid


def test_accent_rules():
    assert sp.normalize_accent("AABBCC") == "#aabbcc" and sp.normalize_accent("#AABBCC") == "#aabbcc"
    for bad in ("", "red", "#fff", "#gggggg", "javascript:1"):
        assert sp.normalize_accent(bad) is None
    assert sp.effective_accent("midnight", "#ff00ff") == "#ff00ff"
    assert sp.effective_accent("midnight", "#141b33") == sp.THEMES["midnight"]["accent"]      # invisible on the surface: ignored
    assert sp.effective_accent("nonsense", None) == sp.THEMES["midnight"]["accent"]
    assert sp.on_accent("#ffffff") == "#000000" and sp.on_accent("#000000") == "#ffffff"


# ── text and links ───────────────────────────────────────────────────────

def test_clean_text_strips_invisible_and_caps():
    assert sp.clean_text("a\u202eb\u200bc\x00d", 50) == "abcd"
    assert sp.clean_text("  many   spaces \n here ", 50) == "many spaces here"
    assert len(sp.clean_text("x" * 500, 20)) == 20
    assert sp.clean_text("line1\n\n\n\nline2", 50, multiline=True) == "line1\n\nline2"
    assert sp.clean_text("<script>alert(1)</script>", 50) == "<script>alert(1)</script>"       # shown as text by the page, never run


@pytest.mark.parametrize("url", ["https://example.com", "https://sub.example.com/path?q=1", "https://example.com:443/x"])
def test_clean_link_accepts(url):
    assert sp.clean_link(url) == url


@pytest.mark.parametrize("url", ["http://example.com", "javascript:alert(1)", "data:text/html,x", "https://user:pw@example.com",
                                 "https://127.0.0.1/", "https://localhost/", "https://example.com:8080/", "https://nodot",
                                 "https://exa mple.com", "ftp://example.com", "", None, "https://" + "a" * 300 + ".com",
                                 "https://foo.local/", "https://[::1]/"])
def test_clean_link_rejects(url):
    assert sp.clean_link(url) is None


def test_clean_links_limits_and_dedupes():
    items = [{"label": f"L{i}", "url": f"https://example.com/{i}"} for i in range(10)]
    items.insert(1, {"label": "dup", "url": "https://example.com/0"})
    items.append("not a dict")
    out = sp.clean_links(items)
    assert len(out) == sp.MAX_LINKS and out[0] == {"label": "L0", "url": "https://example.com/0"}
    assert sp.clean_links([{"label": "", "url": "https://example.com"}, {"label": "x", "url": "http://bad.com"}]) == []
    assert sp.clean_links(None) == []


@pytest.mark.parametrize("raw,code", [("abc123", "abc123"), ("discord.gg/abc123", "abc123"), ("https://discord.gg/abc-123/", "abc-123"),
                                      ("https://discord.com/invite/Xyz9", "Xyz9"), ("https://evil.com/abc123", None),
                                      ("abc 123", None), ("", None), ("a", None)])
def test_clean_invite_input(raw, code):
    assert sp.clean_invite_input(raw) == code


# ── public payload ───────────────────────────────────────────────────────

PAGE = {"guild_id": 111, "clone_id": 3, "slug": "my-server", "published": True, "bot_present": True, "taken_down": False,
        "theme": "aurora", "accent": None, "title": "My Server", "tagline": "Hello", "about": "About\n\nus",
        "invite_code": "abc123", "links": [{"label": "Site", "url": "https://example.com"}],
        "guild_name": "Secret Name", "icon_url": "https://cdn.discordapp.com/icons/1/a.png", "member_count": 1234,
        "takedown_reason": "internal note"}


def test_is_public_needs_all_three():
    assert sp.is_public(PAGE)
    assert not sp.is_public({**PAGE, "published": False})
    assert not sp.is_public({**PAGE, "bot_present": False})
    assert not sp.is_public({**PAGE, "taken_down": True})
    assert not sp.is_public(None)


def test_public_payload_is_a_whitelist():
    posts = [{"id": 9, "title": "News", "body": "Body", "pinned": True, "created_at": datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc),
              "author_id": 42}]
    out = sp.public_payload(PAGE, posts)
    flat = repr(out)
    for secret in ("111", "takedown", "internal note", "Secret Name", "author", "42", "clone"):
        assert secret not in flat, secret
    assert out["name"] == "My Server" and out["join_url"] == "https://discord.gg/abc123" and out["members"] == 1234
    assert out["theme"]["id"] == "aurora" and out["posts"][0]["pinned"] is True and out["posts"][0]["at"].startswith("2026-01-02")
    assert set(out) == {"slug", "premium", "branding", "name", "tagline", "about", "icon", "members", "theme", "animation", "join_url", "links", "socials", "terms",
                        "extra_title", "extra_body", "posts"}


def test_public_payload_drops_bad_values():
    out = sp.public_payload({**PAGE, "icon_url": "https://evil.com/x.png", "invite_code": "bad code!", "title": None,
                             "links": [{"label": "x", "url": "javascript:alert(1)"}], "member_count": None}, [])
    assert out["icon"] == "" and out["join_url"] == "" and out["links"] == [] and out["members"] == 0
    assert out["name"] == "Secret Name"                       # falls back to the server name when no title is set


# ── migration ────────────────────────────────────────────────────────────

def test_migration_is_additive_and_idempotent():
    sql = (ROOT / "database/migrations/099_server_pages.sql").read_text()
    code = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--")).upper()
    for banned in ("DROP ", "DELETE ", "TRUNCATE", "UPDATE "):
        assert banned not in code
    assert code.count("CREATE TABLE") == code.count("CREATE TABLE IF NOT EXISTS") == 3
    assert code.count("CREATE INDEX") == code.count("CREATE INDEX IF NOT EXISTS")
    assert code.count("CREATE UNIQUE INDEX") == code.count("CREATE UNIQUE INDEX IF NOT EXISTS")
    import pglast
    pglast.parse_sql(sql)
    assert "099_server_pages.sql" in (ROOT / "database.py").read_text()


def test_every_table_has_guild_and_clone_columns_so_the_purge_covers_it():
    sql = (ROOT / "database/migrations/099_server_pages.sql").read_text()
    for table in ("server_pages", "server_page_posts", "server_page_reports"):
        block = sql.split(f"CREATE TABLE IF NOT EXISTS {table} (")[1].split(");")[0]
        assert "guild_id BIGINT NOT NULL" in block and "clone_id INTEGER" in block, table


# ── store + API (fake database) ──────────────────────────────────────────

class _Conn:
    def __init__(self, log, rows=None):
        self.log, self.rows = log, rows or {}
    async def fetchrow(self, sql, *args):
        self.log.append((sql, args))
        return self.rows.get("fetchrow")
    async def execute(self, sql, *args):
        self.log.append((sql, args))
    async def fetch(self, sql, *args):
        self.log.append((sql, args))
        return self.rows.get("fetch", [])
    async def fetchval(self, sql, *args):
        self.log.append((sql, args))
        return 1


class _Pool:
    def __init__(self, conn): self.conn = conn
    def acquire(self):
        conn = self.conn
        class _Ctx:
            async def __aenter__(s): return conn
            async def __aexit__(s, *a): return False
        return _Ctx()


def _store(monkeypatch, rows=None):
    from modules import server_pages_store as st
    log = []
    async def pool(): return _Pool(_Conn(log, rows))
    monkeypatch.setattr(st, "_pool", pool)
    return st, log


def test_update_page_cleans_and_ignores_unknown_fields(monkeypatch):
    st, log = _store(monkeypatch, {"fetchrow": {"slug": "x", "links": "[]"}})
    asyncio.run(st.update_page(1, None, theme="nope", accent="zzz", title="  Hi  ", slug="hacked", taken_down=True,
                               links=[{"label": "a", "url": "http://bad"}], invite_code="bad code"))
    sql, args = log[-1]
    assert "slug" not in sql and "taken_down" not in sql and "guild_id" not in sql.split("SET")[1].split("WHERE")[0]
    assert args[0] == 1 and args[1] is None
    assert "midnight" in args and None in args and "Hi" in args and "[]" in args                 # cleaned values, not the raw ones
    import pglast
    pglast.parse_sql(sql.replace("$3", "1").replace("$4", "1").replace("$5", "1").replace("$6", "1").replace("$7", "1")
                     .replace("$1", "1").replace("$2", "1"))


def test_update_page_with_nothing_valid_changes_nothing(monkeypatch):
    st, log = _store(monkeypatch, {"fetchrow": None})
    assert asyncio.run(st.update_page(1, None, slug="x", published_by="y")) is None
    assert all("UPDATE" not in sql for sql, _ in log)


def test_api_serves_only_public_pages(monkeypatch):
    from api import server_page as api
    from modules import server_pages_store as st

    async def by_slug(slug):
        return {"my-server": PAGE, "draft": {**PAGE, "slug": "draft", "published": False},
                "gone": {**PAGE, "slug": "gone", "bot_present": False}, "banned": {**PAGE, "slug": "banned", "taken_down": True}}.get(slug)
    async def posts(*a, **k): return []
    monkeypatch.setattr(st, "get_by_slug", by_slug)
    monkeypatch.setattr(st, "list_posts", posts)
    code, body = asyncio.run(api.lookup("my-server"))
    assert code == 200 and body["page"]["slug"] == "my-server"
    for slug in ("draft", "gone", "banned", "missing"):
        code, body = asyncio.run(api.lookup(slug))
        assert code == 404 and body == api.NOT_FOUND            # same answer for all: no hint which pages exist


def test_api_route_is_registered_and_cog_loaded():
    assert '"/api/server_page": "api.server_page"' in (ROOT / "api_server.py").read_text()
    assert "discord_bot.cogs.server_pages" in (ROOT / "discord_bot/bot.py").read_text()


# ── My Server Site: animations, panel screens, static site ───────────────

def test_clean_animation_only_allows_known_values():
    assert sp.clean_animation(None) == sp.DEFAULT_ANIMATION
    out = sp.clean_animation({"effect": "url(x)", "motion": ["a"], "speed": 99, "amount": "nope", "symbol": " \n", "css": "x"})
    assert out == {**sp.DEFAULT_ANIMATION, "speed": 5}
    out = sp.clean_animation({"effect": "custom", "symbol": "🔥", "motion": "rise", "speed": "2"})
    assert (out["effect"], out["symbol"], out["motion"], out["speed"]) == ("custom", "🔥", "rise", 2)


def test_site_screens_build_within_discord_limits():
    from discord_bot.cogs import _views_server_site as vs
    posts = [{"id": 1, "title": "News", "pinned": True}]
    page = {**PAGE, "animation": {"effect": "custom"}}

    async def build():
        for cls in (vs.SiteView, vs.AnimationView, vs.PostsView, vs.JoinView, vs.SocialsView):
            view = cls(1, None, 2, {"page": page, "posts": posts})
            assert len(list(view.walk_children())) <= 40, cls.__name__
            view.to_components()
    asyncio.run(build())
    assert vs.parse_links("Site | https://example.com\nbad line\nX | http://no.com") == [{"label": "Site", "url": "https://example.com"}]


def test_static_site_never_renders_html_and_matches_api_base():
    site = ROOT / "server-pages"
    js = (site / "app.js").read_text()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js
    import json
    base = json.loads((site / "config.json").read_text())["api_base"]
    assert base in (site / "_headers").read_text()


@pytest.mark.parametrize("platform,raw,expected", [
    ("youtube", "@my.channel", "https://youtube.com/@my.channel"),
    ("telegram", "mygroup", "https://t.me/mygroup"),
    ("instagram", "www.instagram.com/me", "https://www.instagram.com/me"),
    ("tiktok", "https://www.tiktok.com/@me", "https://www.tiktok.com/@me"),
    ("youtube", "https://evil.com/youtube.com", None),
    ("youtube", "https://notyoutube.com/x", None),
    ("x", "javascript:alert(1)", None),
    ("whatsapp", "mynumber", None),
    ("website", "example.com", "https://example.com"),
    ("myspace", "me", None),
])
def test_clean_social(platform, raw, expected):
    assert sp.clean_social(platform, raw) == expected


# ── custom URL + premium ─────────────────────────────────────────────────

def test_normalize_custom_slug():
    assert sp.normalize_custom_slug("  My Cool_Server!! ") == "my-cool-server"
    assert sp.normalize_custom_slug("Café -- du   Monde") == "cafe-du-monde"
    assert sp.normalize_custom_slug("a\u202eb/../x") == "abx"
    assert sp.normalize_custom_slug(None) == "" and sp.normalize_custom_slug("---") == ""


def test_slug_problem_rules():
    assert sp.slug_problem("my-server", False) is None
    assert sp.slug_problem("ab", True) == "length" and sp.slug_problem("", True) == "length"
    assert sp.slug_problem("x" * 33, True) == "length"
    assert sp.slug_problem("admin", True) == "reserved" and sp.slug_problem("api", False) == "reserved"
    assert sp.slug_problem("abcd", False) == "premium_short" and sp.slug_problem("abcd", True) is None
    assert sp.slug_problem("a--b-c", True) == "format" and sp.slug_problem("-abc", True) == "format"


def test_slug_cooldown():
    now = datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc)
    assert sp.slug_cooldown_left(None, False, now) == datetime.timedelta(0)
    ten_days_ago = now - datetime.timedelta(days=10)
    assert sp.slug_cooldown_left(ten_days_ago, False, now) == datetime.timedelta(days=20)
    assert sp.slug_cooldown_left(ten_days_ago, True, now) == datetime.timedelta(0)
    assert sp.slug_cooldown_left(now - datetime.timedelta(hours=1), True, now) == datetime.timedelta(hours=23)
    assert sp.slug_cooldown_left(ten_days_ago.replace(tzinfo=None), False, now) == datetime.timedelta(days=20)   # naive = UTC


def test_premium_themes_are_readable_and_gated():
    assert len(sp.THEMES) == 9 and "showcase" in sp.THEMES and set(sp.PREMIUM_THEMES) == {"ocean", "gold", "crimson", "paper"}
    for tid, t in sp.PREMIUM_THEMES.items():
        assert sp.contrast(t["text"], t["bg"]) >= 7 and sp.contrast(t["text"], t["surface"]) >= 7, tid
        assert sp.accent_ok(t["accent"], tid), tid
    assert sp.usable_theme("ocean", True) == "ocean" and sp.usable_theme("ocean", False) == "midnight"
    assert sp.usable_theme("aurora", False) == "aurora" and sp.usable_theme("nope", True) == "midnight"


def test_premium_limits_in_payload():
    links = [{"label": f"L{i}", "url": f"https://example.com/{i}"} for i in range(20)]
    free = sp.public_payload({**PAGE, "links": links, "theme": "gold"}, [])
    paid = sp.public_payload({**PAGE, "links": links, "theme": "gold"}, [], premium=True)
    assert len(free["links"]) == sp.MAX_LINKS and free["theme"]["id"] == "midnight" and free["branding"] is True and free["premium"] is False
    assert len(paid["links"]) == sp.PREMIUM_MAX_LINKS and paid["theme"]["id"] == "gold" and paid["branding"] is False and paid["premium"] is True
    assert len(sp.clean_links(links, 3)) == 3


class _SlugConn:
    """Scripted connection for set_slug: answers by SQL text."""
    def __init__(self, cur, taken=False, holder=None):
        self.cur, self.taken, self.holder, self.writes = cur, taken, holder, []
    def transaction(self):
        class _T:
            async def __aenter__(s): return None
            async def __aexit__(s, *a): return False
        return _T()
    async def fetchrow(self, sql, *args):
        return self.holder if "server_page_redirects" in sql else self.cur
    async def fetchval(self, sql, *args):
        return 1 if self.taken else None
    async def execute(self, sql, *args):
        self.writes.append((sql, args))


def _slug_store(monkeypatch, conn):
    from modules import server_pages_store as st
    async def pool(): return _Pool(conn)
    monkeypatch.setattr(st, "_pool", pool)
    return st


def test_set_slug_changes_address_and_keeps_the_old_one_as_redirect(monkeypatch):
    conn = _SlugConn({"slug": "old-name", "slug_changed_at": None})
    st = _slug_store(monkeypatch, conn)
    assert asyncio.run(st.set_slug(1, None, "  New Name ", False)) == ("ok", "new-name")
    sql = " ".join(q for q, _ in conn.writes)
    assert "INSERT INTO server_page_redirects" in sql and "UPDATE server_pages SET slug" in sql
    insert_args = [a for q, a in conn.writes if "INSERT INTO server_page_redirects" in q][0]
    assert insert_args[0] == "old-name" and insert_args[3] == sp.REDIRECT_DAYS


def test_set_slug_refusals(monkeypatch):
    now = datetime.datetime.now(datetime.timezone.utc)
    st = _slug_store(monkeypatch, _SlugConn({"slug": "old-name", "slug_changed_at": now - datetime.timedelta(days=3)}))
    status, left = asyncio.run(st.set_slug(1, None, "fresh-name", False))
    assert status == "cooldown" and datetime.timedelta(days=26) < left < datetime.timedelta(days=28)
    assert asyncio.run(st.set_slug(1, None, "fresh-name", True)) == ("ok", "fresh-name")           # premium: daily
    assert asyncio.run(st.set_slug(1, None, "old-name", True)) == ("same", "old-name")
    assert asyncio.run(st.set_slug(1, None, "admin", True)) == ("invalid", "reserved")
    assert asyncio.run(st.set_slug(1, None, "abcd", False)) == ("invalid", "premium_short")
    st = _slug_store(monkeypatch, _SlugConn({"slug": "old-name", "slug_changed_at": None}, taken=True))
    assert asyncio.run(st.set_slug(1, None, "someone-else", False)) == ("taken", None)
    st = _slug_store(monkeypatch, _SlugConn({"slug": "old-name", "slug_changed_at": None}, holder={"guild_id": 2, "clone_id": None}))
    assert asyncio.run(st.set_slug(1, None, "reserved-for-2", False)) == ("taken", None)           # another server's 90-day hold
    st = _slug_store(monkeypatch, _SlugConn(None))
    assert asyncio.run(st.set_slug(1, None, "whatever", False)) == ("missing", None)


def test_api_follows_old_addresses_only_to_public_pages(monkeypatch):
    from api import server_page as api
    from modules import server_pages_store as st
    async def by_slug(slug): return {"new-name": PAGE}.get(slug)
    async def redirect(slug): return {"old-name": {"guild_id": 1, "clone_id": None}, "to-draft": {"guild_id": 2, "clone_id": None}}.get(slug)
    async def by_guild(g, c): return {1: {**PAGE, "slug": "new-name"}, 2: {**PAGE, "slug": "draft", "published": False}}.get(g)
    async def posts(*a, **k): return []
    monkeypatch.setattr(st, "get_by_slug", by_slug)
    monkeypatch.setattr(st, "get_redirect", redirect)
    monkeypatch.setattr(st, "get_by_guild", by_guild)
    monkeypatch.setattr(st, "list_posts", posts)
    assert asyncio.run(api.lookup("old-name")) == (200, {"status": "moved", "slug": "new-name"})
    assert asyncio.run(api.lookup("to-draft")) == (404, api.NOT_FOUND)
    assert asyncio.run(api.lookup("unknown")) == (404, api.NOT_FOUND)


def test_api_premium_page_gets_premium_payload(monkeypatch):
    from api import server_page as api
    from modules import server_pages_store as st, server_panel as panel
    seen = {}
    async def by_slug(slug): return {**PAGE, "links": [{"label": f"L{i}", "url": f"https://example.com/{i}"} for i in range(9)]}
    async def posts(g, c, limit): seen["limit"] = limit; return []
    async def status(g, c): return {"active": True}
    monkeypatch.setattr(st, "get_by_slug", by_slug)
    monkeypatch.setattr(st, "list_posts", posts)
    monkeypatch.setattr(panel, "premium_status", status)
    code, body = asyncio.run(api.lookup("my-server"))
    assert code == 200 and body["page"]["premium"] is True and len(body["page"]["links"]) == 9 and seen["limit"] == sp.PREMIUM_POSTS_SHOWN


def test_url_messages_and_migration_102():
    from discord_bot.cogs import _views_server_site as vs
    assert "now at" in vs.url_result_message("ok", "new-name") and "90 days" in vs.url_result_message("ok", "x")
    assert "30" not in vs.url_result_message("cooldown", datetime.timedelta(days=2, hours=3)) and "2 days" in vs.url_result_message("cooldown", datetime.timedelta(days=2))
    assert "Premium" in vs.url_result_message("invalid", "premium_short")
    sql = (ROOT / "database/migrations/102_server_page_custom_url.sql").read_text()
    code = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--")).upper()
    for banned in ("DROP ", "DELETE ", "TRUNCATE", "UPDATE "):
        assert banned not in code
    assert "GUILD_ID BIGINT NOT NULL" in code and "CLONE_ID INTEGER" in code
    import pglast
    pglast.parse_sql(sql)
    assert "102_server_page_custom_url.sql" in (ROOT / "database.py").read_text()


def test_static_site_has_redirect_branding_and_copy_link():
    js = (ROOT / "server-pages" / "app.js").read_text()
    assert '"moved"' in js and "replaceState" in js and "d.branding !== false" in js and "clipboard" in js
    assert "innerHTML" not in js


def test_new_pages_start_on_the_light_showcase_theme():
    t = sp.THEMES["showcase"]
    assert sp.NEW_PAGE_THEME == "showcase" and list(sp.ALL_THEMES)[0] == "showcase"
    assert sp.contrast(t["text"], t["bg"]) >= 7 and sp.contrast(t["text"], t["surface"]) >= 7 and sp.accent_ok(t["accent"], "showcase")
    assert (ROOT / "server-pages" / "fonts" / "inter.woff2").stat().st_size > 10_000      # Inter, self-hosted (CSP allows only 'self')
    css = (ROOT / "server-pages" / "style.css").read_text()
    assert "/fonts/inter.woff2" in css and "http" not in css and "style=" not in (ROOT / "server-pages" / "index.html").read_text()

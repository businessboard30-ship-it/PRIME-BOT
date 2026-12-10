"""Public /leaderboard/ page: canonical route, navigation everywhere, strict-CSP safe, and wired to the public API."""
import glob
import re
from pathlib import Path

SITE = Path("website")
PAGE = (SITE / "leaderboard" / "index.html").read_text(encoding="utf-8")
JS = (SITE / "assets" / "leaderboard.js").read_text(encoding="utf-8")
CSS = (SITE / "assets" / "site.css").read_text(encoding="utf-8")
HEADERS = (SITE / "_headers").read_text(encoding="utf-8")
CANON = "https://prime-bot-site.pages.dev/leaderboard/"


def test_canonical_route_metadata_and_sitemap():
    assert f'<link rel="canonical" href="{CANON}">' in PAGE
    assert "<title>Global XP Leaderboard" in PAGE and 'name="description"' in PAGE and 'property="og:url"' in PAGE and CANON in PAGE
    assert "<h1" in PAGE and 'id="rankings"' in PAGE                      # shareable #rankings anchor
    assert f"<loc>{CANON}</loc>" in (SITE / "sitemap.xml").read_text(encoding="utf-8")


def test_every_page_has_the_leaderboard_nav_link_and_none_is_broken():
    pages = [p for p in glob.glob("website/**/*.html", recursive=True) if not p.endswith("listing-description.html")]
    assert len(pages) >= 19
    for p in pages:
        html = Path(p).read_text(encoding="utf-8")
        nav = re.search(r'<nav class="nav".*?</nav>', html, re.S)
        assert nav and '<a href="/leaderboard/"' in nav.group(0), p


def test_current_page_is_marked_in_the_nav():
    nav = re.search(r'<nav class="nav".*?</nav>', PAGE, re.S).group(0)
    assert nav.count('aria-current="page"') == 1 and '<a href="/leaderboard/" aria-current="page">' in nav


def test_csp_allows_discord_avatars_and_the_api_host_only():
    csp = re.search(r"Content-Security-Policy: (.*)", HEADERS).group(1)
    img = re.search(r"img-src ([^;]*)", csp).group(1)
    assert "https://cdn.discordapp.com" in img and "https://media.discordapp.net" in img and "*" not in img and "http:" not in img
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    cfg = (SITE / "assets" / "config.js").read_text(encoding="utf-8")
    host = re.search(r'LEADERBOARD_API_URL: "(https://[^/"]+)/api/public_leaderboard"', cfg).group(1)
    assert host in csp                                                     # connect-src already covers it


def test_page_is_csp_clean_and_uses_the_site_scripts():
    assert " style=" not in PAGE and "<style" not in PAGE and "onclick=" not in PAGE.lower()
    assert "/assets/leaderboard.js" in PAGE and "/assets/config.js" in PAGE and "/assets/site.js" in PAGE


def test_script_is_xss_safe_and_cookie_free():
    assert "innerHTML" not in JS and "outerHTML" not in JS and "insertAdjacentHTML" not in JS and "document.write" not in JS
    assert 'credentials:"omit"' in JS and "document.cookie" not in JS      # Bearer session id only; no cookies
    assert JS.count("setItem(") == 1                                       # the browser keeps only the session id, never the acceptance
    assert "textContent" in JS and "okAvatar" in JS and "discordapp" in JS
    assert "user_id" not in JS and "_uid" not in JS


def test_page_covers_the_required_ui_states_and_controls():
    for needle in ("lb-podium", "lb-pager", "lb-prev", "lb-next", "lb-total", 'role="status"'):
        assert needle in PAGE
    for needle in ("Hidden player", "Retry", "popstate", "AbortController", "skel", "Level "):
        assert needle in JS
    assert "data-dash-hash=\"#/me/leaderboard\"" in PAGE                   # the signed-in page is linked, not replaced


def test_styles_are_responsive_and_respect_reduced_motion():
    block = CSS[CSS.index("Global XP leaderboard"):]
    assert "@media (max-width:560px)" in block and "prefers-reduced-motion" in block
    assert ".pod-1" in block and ".pod-2" in block and ".pod-3" in block and ".lb-row" in block


def test_home_and_features_link_to_the_leaderboard_from_the_leveling_cards():
    for f in ("index.html", "features/index.html"):
        assert 'href="/leaderboard/">See the global leaderboard' in (SITE / f).read_text(encoding="utf-8")


def test_signed_in_dashboard_copy_says_the_board_is_public_now():
    js = Path("dashboard/assets/dash.js").read_text(encoding="utf-8")
    assert "public website" in js and "Hidden player" in js

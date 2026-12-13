"""Marketing site static checks (the hero used to be an animated ring; it is now a plain heading in the catalogue-site style)."""
import glob
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "website"
INDEX = (ROOT / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "assets/site.css").read_text(encoding="utf-8")
HEADERS = (ROOT / "_headers").read_text(encoding="utf-8")


def test_no_inline_style_attributes_because_the_csp_blocks_them():
    assert "style-src 'self'" in HEADERS and "unsafe-inline" not in HEADERS
    assert ' style="' not in INDEX


def test_hero_is_a_plain_visible_heading_with_no_decorative_canvas():
    assert '<h1>Discord bots. <span>Built to grow.</span></h1>' in INDEX     # the homepage hero heading (a plain <h1>, no canvas)
    for gone in ("hud-tag", 'class="orb"', 'class="tele"', "bgfx"):
        assert gone not in INDEX


def test_fonts_are_self_hosted_so_the_csp_holds():
    assert "font-src 'self'" in HEADERS and "fonts.googleapis" not in CSS
    for w in (400, 500, 600, 700):
        assert (ROOT / "assets" / "fonts" / f"figtree-latin-{w}-normal.woff2").exists()
    assert "@font-face" in CSS and 'font-family:"Figtree"' in CSS


def test_brand_marks_use_currentcolor_so_they_show_on_white():
    for page in glob.glob(str(ROOT / "*.html")) + glob.glob(str(ROOT / "*/index.html")):
        html = Path(page).read_text(encoding="utf-8")
        assert "#e1f3ff" not in html and "#f2faff" not in html, page


def test_css_and_js_always_revalidate_so_a_new_page_never_gets_an_old_stylesheet():
    assert "stale-while-revalidate" not in HEADERS and "/assets/*\n" not in HEADERS
    for name in ("site.css", "site.js", "boot.js", "config.js", "theme.js"):
        block = re.search(rf"^/assets/{re.escape(name)}\n  Cache-Control: ([^\n]+)", HEADERS, re.M)
        assert block and "must-revalidate" in block.group(1) and "max-age=0" in block.group(1), name


def test_every_page_links_the_same_versioned_assets():
    pages = glob.glob(str(ROOT / "*.html")) + glob.glob(str(ROOT / "*/index.html"))
    assert len(pages) >= 14
    versions = set()
    for page in pages:
        html = Path(page).read_text(encoding="utf-8")
        for name in ("site.css", "site.js", "boot.js", "config.js", "theme.js"):
            for q in re.findall(rf'/assets/{re.escape(name)}([^"]*)"', html):
                assert re.fullmatch(r"\?v=\d+", q), (page, name, q)
                versions.add(q)
    assert len(versions) == 1

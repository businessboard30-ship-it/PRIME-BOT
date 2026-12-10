"""Dashboard colour styles: every style in theme.js has CSS, and the colours stay readable (WCAG AA)."""
import json
import pathlib
import re

ASSETS = pathlib.Path(__file__).resolve().parents[2] / "dashboard" / "assets"
CSS = (ASSETS / "dash.css").read_text(encoding="utf-8")
JS = (ASSETS / "theme.js").read_text(encoding="utf-8")


def _looks():
    block = re.search(r"var LOOKS = \[(.*?)\n  \];", JS, re.S).group(1)
    out = []
    for m in re.finditer(r"\{ id: \"([\w-]+)\"(.*?)\}", block):
        d = {"id": m.group(1)}
        for k, v in re.findall(r"(\w+): \"([^\"]*)\"", m.group(2)):
            d[k] = v
        out.append(d)
    return out


def _vars(selector_regex):
    """All custom properties set by rules whose selector matches, merged in file order."""
    found = {}
    for sel, body in re.findall(r"^([^{}\n]+)\{([^{}]*)\}$", CSS, re.M):
        if re.search(selector_regex, sel):
            found.update(dict(re.findall(r"(--[\w-]+):\s*([^;]+)", body)))
    return found


def _lum(hex_):
    h = hex_.strip().lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_every_style_is_defined_once_and_the_default_comes_first():
    ids = [l["id"] for l in _looks()]
    assert ids[0] == "classic" and len(ids) == len(set(ids)) and len(ids) >= 10
    assert any(l.get("content") for l in _looks()), "there must be mixed styles"


def test_every_non_default_style_has_css_and_css_names_no_unknown_style():
    ids = {l["id"] for l in _looks()}
    used = set(re.findall(r'data-look="([\w-]+)"', CSS))
    assert used <= ids, used - ids
    assert ids - {"classic"} <= used, ids - used - {"classic"}


def test_mixed_styles_declare_both_schemes_and_the_page_scheme_differs_from_the_bars():
    for l in (x for x in _looks() if x["id"].startswith("mix-")):
        assert {l["content"], l["chrome"]} == {"light", "dark"} and re.fullmatch(r"#[0-9a-f]{6}", l["bar"]), l


def test_palette_colours_are_readable_in_light_and_dark():
    for l in _looks():
        if l["id"] in ("classic",) or l.get("content"):
            continue
        for scheme, page in (("light", "#ffffff"), ("dark", "#121212")):
            sel = rf'data-look="{l["id"]}"\]$' if scheme == "light" else rf'data-look="{l["id"]}"\]\[data-theme="dark"\]$'
            v = _vars(sel)
            assert ratio(v["--pbg"], v["--pfg"]) >= 4.5, (l["id"], scheme, "button text")
            assert ratio(v["--accent-hover"], page) >= 4.5, (l["id"], scheme, "links")
            assert ratio(v["--accent"], page) >= 3.0, (l["id"], scheme, "accent")


def test_mixed_styles_keep_text_readable_on_the_bars_and_the_page():
    for l in (x for x in _looks() if x.get("content")):
        chrome = _vars(r'data-chrome="%s"\] \.hdr' % l["chrome"])
        chrome.update(_vars(r'data-look="%s"\] \.hdr' % l["id"]))
        for fg in ("--text", "--muted", "--group"):
            assert ratio(chrome[fg], chrome["--bg"]) >= 4.5, (l["id"], fg)
        assert ratio(chrome["--pbg"], chrome["--pfg"]) >= 4.5, (l["id"], "bar button")
        assert ratio(chrome["--accent-hover"], chrome["--bg"]) >= 4.5, (l["id"], "bar links")
        assert chrome["--bg"].lower() == l["bar"].lower(), (l["id"], "browser toolbar colour must match the bar")
        page = _vars(rf'data-look="{l["id"]}"\]$')
        base = "#ffffff" if l["content"] == "light" else "#121212"
        assert ratio(page["--pbg"], page["--pfg"]) >= 4.5, (l["id"], "page button")
        assert ratio(page["--accent-hover"], base) >= 4.5, (l["id"], "page links")


def test_the_header_has_the_picker_and_pages_stay_csp_safe():
    html = (ASSETS.parent / "index.html").read_text(encoding="utf-8")
    assert 'id="lookSel"' in html and "<style" not in html and "style=" not in html
    assert "innerHTML" not in JS and "eval(" not in JS

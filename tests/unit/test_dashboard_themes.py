"""Dashboard palettes must recolour the entire dashboard in light and dark modes."""
import pathlib
import re

ASSETS = pathlib.Path(__file__).resolve().parents[2] / "dashboard" / "assets"
CSS = (ASSETS / "dash.css").read_text(encoding="utf-8")
JS = (ASSETS / "theme.js").read_text(encoding="utf-8")


def _looks():
    block = re.search(r"var LOOKS = \[(.*?)\n  \];", JS, re.S).group(1)
    return re.findall(r'\{ id: "([\w-]+)"', block)


def _vars(selector):
    found = {}
    for selectors, body in re.findall(r"^([^{}\n]+)\{([^{}]*)\}$", CSS, re.M):
        if selector in [part.strip() for part in selectors.split(",")]:
            found.update(dict(re.findall(r"(--[\w-]+):\s*([^;]+)", body)))
    return found


def _lum(value):
    h = value.strip().lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(a, b):
    high, low = sorted((_lum(a), _lum(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_all_picker_palettes_have_complete_page_and_chrome_tokens():
    ids = _looks()
    assert ids[0] == "classic" and len(ids) == len(set(ids)) == 11
    required = {"--bg", "--surface", "--surface-2", "--border", "--text", "--strong",
                "--muted", "--accent", "--accent-hover", "--accent-soft", "--pbg",
                "--pfg", "--field", "--nav", "--lede", "--group"}
    for look in ids[1:]:
        for mode in ("light", "dark"):
            suffix = "" if mode == "light" else '[data-theme="dark"]'
            selector = f':root[data-look="{look}"]{suffix}'
            tokens = _vars(selector)
            assert required <= tokens.keys(), (look, mode, required - tokens.keys())
            chrome = _vars(selector + " .hdr")
            assert required <= chrome.keys(), (look, mode, "header/sidebar do not receive full palette")


def test_palette_button_and_link_contrast_meets_wcag():
    for look in _looks()[1:]:
        for mode in ("light", "dark"):
            suffix = "" if mode == "light" else '[data-theme="dark"]'
            v = _vars(f':root[data-look="{look}"]{suffix}')
            assert _contrast(v["--pbg"], v["--pfg"]) >= 4.5, (look, mode, "button")
            assert _contrast(v["--accent-hover"], v["--bg"]) >= 4.5, (look, mode, "link")
            assert _contrast(v["--text"], v["--bg"]) >= 4.5, (look, mode, "body text")


def test_picker_persists_selection_and_theme_script_stays_csp_safe():
    html = (ASSETS.parent / "index.html").read_text(encoding="utf-8")
    assert 'id="lookSel"' in html
    assert 'var LOOK_KEY = "primebot.dash.look"' in JS
    assert 'var KEY = "primebot.dash.theme"' in JS
    assert "innerHTML" not in JS and "eval(" not in JS
    assert "data-chrome" not in JS and "mixed" not in JS

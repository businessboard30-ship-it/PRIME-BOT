"""Takeover, retirement and main-bot actions must be typed by the owner; the page never fills the phrase in."""
import re
from pathlib import Path

JS = Path("dashboard/assets/owner.js").read_text(encoding="utf-8")


def test_protected_phrases_are_typed_not_auto_filled():
    for word in ("APPROVE", "MAIN BOT", "RETIRE", "THE MAIN BOT IS LIVE"):
        assert f'typedTakeover("{word}"' in JS
        assert f'typed("{word}"' not in JS
    assert "typedTakeover(word, label" in JS
    assert not re.search(r'acknowledge:\s*"', JS)


def test_typed_panel_only_accepts_the_exact_phrase():
    fn = JS[JS.index("function typedTakeover"):JS.index("function fail")]
    assert "input.value !== phrase" in fn and "input.value === phrase" in fn and "done(null)" in fn

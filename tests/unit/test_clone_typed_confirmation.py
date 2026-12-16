"""Takeover, retirement and main-bot actions ask for a one-click confirmation."""
import re
from pathlib import Path

JS = Path("dashboard/assets/owner.js").read_text(encoding="utf-8")


def test_protected_phrases_are_typed_not_auto_filled():
    for word in ("APPROVE", "MAIN BOT", "RETIRE", "THE MAIN BOT IS LIVE"):
        assert f'typedTakeover("{word}"' in JS
        assert f'typed("{word}"' not in JS
    assert "typedTakeover(word, label" in JS
    assert not re.search(r'acknowledge:\s*"', JS)


def test_panel_confirms_with_a_click_and_can_cancel():
    fn = JS[JS.index("function typedTakeover"):JS.index("function fail")]
    assert "done(phrase)" in fn and "done(null)" in fn and "input" not in fn

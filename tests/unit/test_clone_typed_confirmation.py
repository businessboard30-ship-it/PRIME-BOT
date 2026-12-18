"""Clone takeover actions do not interrupt the owner with confirmation popups."""
from pathlib import Path

JS = Path("dashboard/assets/owner.js").read_text(encoding="utf-8")


def test_takeover_confirmation_values_are_sent_without_a_popup():
    for word in ("APPROVE", "MAIN BOT", "RETIRE", "THE MAIN BOT IS LIVE"):
        assert f'typedTakeover("{word}"' in JS
        assert f'typed("{word}"' not in JS
    assert "typedTakeover(word, label" in JS
    assert 'function typedTakeover(phrase) { return Promise.resolve(phrase); }' in JS


def test_takeover_helper_renders_no_confirmation_dialog():
    fn = JS[JS.index("function typedTakeover"):JS.index("function fail")]
    assert "role: \"dialog\"" not in fn
    assert "document.body.appendChild" not in fn


def test_resume_all_is_prominent_and_uses_bulk_resume_endpoint():
    assert 'text: "Resume all held transfers"' in JS
    assert 'api("owner_clone_resume_all", {}, {})' in JS
    header = JS[JS.index('class: "cm-head-actions"'):JS.index('class: "cm-tabs"')]
    assert 'text: "Resume all held transfers"' in header

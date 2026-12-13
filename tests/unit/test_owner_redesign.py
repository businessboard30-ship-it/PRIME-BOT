"""Redesigned owner pages: kill switches show what each switch covers, confirmations are in-page (not window.prompt), forms are labelled."""
from pathlib import Path
import asyncio

JS = Path("dashboard/assets/owner.js").read_text(encoding="utf-8")


def test_controls_api_lists_the_commands_each_feature_switch_covers(monkeypatch):
    from api import dash_owner
    from modules import admin_controls as ac

    async def engaged():
        return {"cats"}
    monkeypatch.setattr(ac, "get_engaged_switches", engaged)
    out = asyncio.run(dash_owner.controls(lambda k: None))
    rows = {r["key"]: r for r in out["switches"]}
    assert rows["cats"]["engaged"] is True and rows["cats"]["commands"] == ["cat", "catsetup"]
    assert rows[ac.MAINTENANCE]["kind"] == "maintenance" and "commands" not in rows[ac.MAINTENANCE]


def test_redesigned_pages_use_the_in_page_dialog_not_window_prompt():
    for name in ("function controls()", "function blacklist()", "function premium()"):
        body = JS[JS.index(name):]
        body = body[:body.index("\n  function ", 10)]
        assert "askConfirm(" in body and "typed(" not in body and "window.prompt" not in body, name


def test_dialog_and_switch_markup_is_accessible_and_built_without_innerhtml():
    d = JS[JS.index("function askConfirm"):JS.index("function pill")]
    assert 'role: "dialog"' in d and '"aria-modal": "true"' in d and "Escape" in d and "innerHTML" not in d
    c = JS[JS.index("function controls()"):JS.index("function blacklist()")]
    assert 'role: "switch"' in c and '"aria-checked"' in c and "innerHTML" not in c


def test_destructive_confirmations_still_demand_the_same_typed_words():
    assert 'word: "MAINTENANCE"' in JS and 'word: "OPEN"' in JS and 'word: "BLOCK"' in JS
    assert 'word: "GRANT"' in JS and 'word: "REVOKE"' in JS

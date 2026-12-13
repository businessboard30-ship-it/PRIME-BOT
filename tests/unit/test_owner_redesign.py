"""Redesigned owner pages: kill switches show what each switch covers, there are no confirmation boxes, forms are labelled."""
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


def test_no_confirmation_boxes_in_the_owner_panel():
    """The owner asked for no confirmations: nothing pops up, the page just sends the confirm word the server wants."""
    assert "function askConfirm(o) { return Promise.resolve(o.word || \"ok\"); }" in JS
    assert "function typed(word) { return word; }" in JS
    assert "window.confirm" not in JS and "confirm(" not in JS.replace("askConfirm(", "").replace("confirm: ", "")
    assert JS.count("window.prompt") == 1            # only the optional 'Reason' for rejecting a listing


def test_switches_are_accessible_and_built_without_innerhtml():
    c = JS[JS.index("function controls()"):JS.index("function blacklist()")]
    assert 'role: "switch"' in c and '"aria-checked"' in c and "innerHTML" not in c


def test_destructive_confirmations_still_demand_the_same_typed_words():
    assert 'word: "MAINTENANCE"' in JS and 'word: "OPEN"' in JS and 'word: "BLOCK"' in JS
    assert 'word: "GRANT"' in JS and 'word: "REVOKE"' in JS

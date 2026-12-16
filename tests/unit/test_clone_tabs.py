from pathlib import Path

JS = Path("dashboard/assets/owner.js").read_text(encoding="utf-8")


def test_every_panel_has_its_own_tab():
    for label in ("Clones", "Server moves", "Permissions", "Backups", "History", "Add or relink"):
        assert f'"{label}"]' in JS
    for call in ("approvalsPanel(panes.allow", "mainBotPanel(panes.allow", "transferMonitor(panes.moves",
                 "backupsPanel(panes.backups", "timelinePanel(panes.history", "panes.setup.appendChild(out)"):
        assert call in JS


def test_tabs_are_keyboard_accessible():
    assert 'role: "tablist"' in JS and "aria-selected" in JS and "ArrowRight" in JS

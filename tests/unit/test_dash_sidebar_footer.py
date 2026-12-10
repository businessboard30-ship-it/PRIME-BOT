"""Dashboard sidebar: only the menu scrolls; the account/Sign out footer stays pinned at the bottom."""
from pathlib import Path

CSS = Path("dashboard/assets/dash.css").read_text(encoding="utf-8")


def test_menu_scrolls_inside_a_fixed_sidebar_so_the_footer_never_overlaps_it():
    assert ".side{display:flex;flex-direction:column;min-height:0;overflow:hidden}" in CSS
    assert ".side .nav{flex:1 1 auto;min-height:0;overflow-y:auto" in CSS
    assert ".side-footer{flex:none;" in CSS

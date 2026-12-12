from modules import admin_controls as ac


def test_cats_switch_covers_the_cat_commands():
    label, roots = ac.FEATURES["cats"]
    assert label and roots == {"cat", "catsetup"}
    assert ac._ROOT_TO_FEATURE["cat"] == "cats" and ac._ROOT_TO_FEATURE["catsetup"] == "cats"


def test_cats_is_a_normal_off_switch():
    assert "cats" not in ac.OPT_IN and "cats" not in ac.WEBSITE_ONLY and "cats" not in ac.WEB_ONLY_FEATURES

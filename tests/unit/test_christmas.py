import random
from datetime import datetime, timezone
import config
from modules import christmas as xm


def test_advent_window():
    d = lambda m, day: datetime(2026, m, day, 12, tzinfo=timezone.utc)
    assert xm.advent_day(d(11, 30)) is None
    assert xm.advent_day(d(12, 1)) == 1
    assert xm.advent_day(d(12, 25)) == 25
    assert xm.advent_day(d(12, 26)) is None


def test_every_door_has_a_free_grant_prize():
    for day in range(1, 26):
        p = xm.prize_for_day(day)
        assert p["xp"] > 0 and p["label"]
    assert xm.prize_for_day(25)["levels"] == 3
    assert xm.prize_for_day(12)["boost"] == (1.5, 1)


def test_derangement_never_self_and_is_a_cycle():
    for seed in range(50):
        ids = list(range(1, 8))
        pairs = xm.derangement(ids, random.Random(seed))
        assert all(a != b for a, b in pairs.items())
        assert sorted(pairs.values()) == ids


def test_templates_point_to_real_presets():
    for _, _, hours, preset in xm.GIVEAWAY_TEMPLATES.values():
        assert preset in config.GIFT_GIVEAWAY_PRESETS and hours > 0


def test_cog_and_dynamic_item_import():
    from discord_bot.cogs import christmas
    assert christmas.SantaButton.__discord_ui_compiled_template__.match("santa:draw:12")


def test_card_renders_with_and_without_badge():
    from modules import level_card_design as l
    a = l.placeholder_avatar()
    plain = l.render_custom_level_card(a, "T", 3, 10, 100, {"background": "christmas"})
    badged = l.render_custom_level_card(a, "T", 3, 10, 100, {"background": "snowfall"}, badge="Nice List")
    assert plain[:4] == b"\x89PNG" and badged[:4] == b"\x89PNG"
    assert l.render_custom_level_card(a, "T", 3, 10, 100, {"background": "christmas"}, badge="Nice List") != plain

import json
import config
from modules import premium_gifts as pg


def _v(kind, amount, days=0, giver=1, rec=2, bot=False, owner=1, source="owner"):
    return pg.validate_request(kind, amount, days, giver_id=giver, recipient_id=rec,
                               recipient_is_bot=bot, owner_id=owner, source=source)


def test_owner_only_and_basic_rules():
    assert _v("levels", 1) is None
    assert "owner" in _v("levels", 1, giver=9)
    assert "yourself" in _v("levels", 1, rec=1)
    assert "Bots" in _v("levels", 1, bot=True)
    assert _v("levels", 1, giver=9, source="giveaway") is None  # giveaway host path
    assert _v("nonsense", 1)


def test_per_gift_caps():
    assert _v("levels", config.GIFT_MAX_LEVELS_PER_GIFT) is None
    assert _v("levels", config.GIFT_MAX_LEVELS_PER_GIFT + 1)
    assert _v("levels", 0) and _v("levels", 1.5)
    assert _v("boost", 5.0, 30) is None
    assert _v("boost", 5.5, 1) and _v("boost", 1.0, 1) and _v("boost", 2.0, 31) and _v("boost", 2.0, 0)


def test_quota_rules():
    ok = dict(guild_levels=0, guild_boosts=0, recipient_levels=0, recipient_recent_same_kind=0)
    assert pg.check_limits("levels", 3, **ok) is None
    assert pg.check_limits("levels", 3, **{**ok, "guild_levels": config.GIFT_GUILD_LEVELS_PER_30D - 2})
    assert pg.check_limits("levels", 3, **{**ok, "recipient_levels": config.GIFT_RECIPIENT_LEVELS_PER_30D - 2})
    assert pg.check_limits("boost", 2.0, **{**ok, "guild_boosts": config.GIFT_GUILD_BOOSTS_PER_30D})
    cd = pg.config.GIFT_RECIPIENT_COOLDOWN_DAYS
    blocked = pg.check_limits("levels", 1, **{**ok, "recipient_recent_same_kind": 1})
    assert (blocked is not None) == (cd > 0)
    assert pg.check_limits("levels", 1, **{**ok, "recipient_recent_same_kind": 1}, source="giveaway") is None


def test_giveaway_presets_respect_owner_caps():
    for kind, amt, days in config.GIFT_GIVEAWAY_PRESETS.values():
        assert _v(kind, amt, days) is None


def test_labels():
    assert pg.label_for("levels", 1) == "+1 level"
    assert pg.label_for("boost", 2.0, 3) == "2x XP boost for 3 days"


def test_wizard_registers_gift_select_and_buttons():
    from discord_bot.cogs import _views_giveaway_wizard as w, _views_leveling_leaderboard as lb
    assert w.GiveawayGiftSelect in w.DYNAMIC_ITEMS
    assert lb.LeaderboardGiftButton in lb.DYNAMIC_ITEMS
    assert "premium" in w._gift_label(json.dumps({"kind": "levels", "amount": 1, "days": 0})).lower() or \
        "level" in w._gift_label(json.dumps({"kind": "levels", "amount": 1, "days": 0}))

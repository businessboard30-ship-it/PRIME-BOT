"""Premium Yearly is the recommended plan wherever the bot asks for payment."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import config
from modules import premium_perks as pp
from discord_bot.cogs import _views_premium as vp
from discord_bot.cogs import _views_premium_v2 as v2


def test_exactly_one_plan_is_recommended_and_it_is_yearly():
    assert pp.RECOMMENDED_PLAN == "premium_yearly"
    plans = [p for p, *_ in v2._premium_plans()] + [p for p, *_ in v2._plus_plans()]
    assert [p for p in plans if pp.is_recommended(p)] == ["premium_yearly"]


def test_the_plan_picker_marks_the_yearly_button_only():
    labels = {plan: label for plan, label, *_ in v2._premium_plans()}
    assert labels["premium_yearly"].startswith("⭐")
    assert not labels["premium"].startswith("⭐") and not labels["premium_lifetime"].startswith("⭐")
    assert all(not label.startswith("⭐") for _, label, *_ in v2._plus_plans())


def test_recommended_line_states_price_per_month_and_saving():
    line = pp.recommended_line()
    assert pp.RECOMMENDED_TAG in line and f"${config.PREMIUM_YEARLY_FEE_USD:g}/year" in line
    assert f"${pp.yearly_per_month():.2f}/month" in line and f"{pp.yearly_savings_pct()}%" in line


def test_old_pitch_text_recommends_yearly_and_still_fits_a_message():
    text = vp._pitch_text(config.PREMIUM_FEE_USD, "Not active on this server yet.")
    assert f"{pp.RECOMMENDED_TAG}: Yearly" in text and len(text) <= 1990


def test_the_upsell_next_to_other_payments_offers_yearly():
    view = MagicMock()
    interaction = SimpleNamespace(client=SimpleNamespace(clone_id=None))
    vp.add_go_premium_option(view, interaction, "welcome_card_pack", 123)
    btn = view.add_item.call_args.args[0]
    assert "Yearly" in btn.item.label and btn.item.label.startswith("⭐")
    assert f"${config.PREMIUM_YEARLY_FEE_USD:g}/year" in btn.item.label and len(btn.item.label) <= 80


def test_wizard_home_shows_the_recommendation_unless_lifetime():
    for status, expect in ((v2.PremiumStatus(), True),
                           (v2.PremiumStatus(active=True, lifetime=True, expires_ts=1), False)):
        view = v2.PremiumWizardView(MagicMock(), None, 1, status)
        texts = " ".join(c.content for box in view.children for c in box.children if hasattr(c, "content"))
        assert (pp.RECOMMENDED_TAG in texts) is expect

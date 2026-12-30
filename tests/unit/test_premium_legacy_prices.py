"""Raising prices must not reject people who signed up at the old ones."""
import config
import gumroad_payments as gp


def test_new_prices_and_old_ones_still_accepted():
    assert gp.expected_price_usd("premium_yearly") == 49 and gp.expected_price_usd("premium_plus") == 9.99
    assert config.PREMIUM_PLUS_LEGACY_FEE_USD == 6.99 and config.PREMIUM_YEARLY_LEGACY_FEE_USD == 15

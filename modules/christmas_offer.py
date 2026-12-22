# path: modules/christmas_offer.py
"""Christmas offer on Lifetime Premium: one place for the price and the end date.

Set CHRISTMAS_OFFER_ENDS (ISO date-time) to move the end; a past date switches the offer off.
"""

import os
from datetime import datetime, timedelta, timezone

REGULAR_USD = 99.99
OFFER_USD = 35.0
DEFAULT_ENDS = "2027-01-01T00:00:00+00:00"
LATE_PAYMENT_GRACE = timedelta(days=1)   # a sale made just before the end can be confirmed after it


def ends_at() -> datetime:
    for raw in (os.getenv("CHRISTMAS_OFFER_ENDS", ""), DEFAULT_ENDS):
        try:
            when = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def active(now: datetime = None) -> bool:
    return (now or datetime.now(timezone.utc)) < ends_at()


def price(now: datetime = None) -> float:
    return OFFER_USD if active(now) else REGULAR_USD


def lowest_accepted(now: datetime = None) -> float:
    return price((now or datetime.now(timezone.utc)) - LATE_PAYMENT_GRACE)


def info():
    """For the dashboard banner; None when there is no offer."""
    if not active():
        return None
    return {"price_usd": OFFER_USD, "regular_usd": REGULAR_USD, "ends_at": ends_at().isoformat()}

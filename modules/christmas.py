"""Christmas season helpers (pure, no Discord/DB): advent prizes, Secret Santa pairing, season rules."""
from __future__ import annotations

import random
from datetime import date, datetime, timezone
from typing import Optional

ADVENT_START_DAY = 1      # December 1
ADVENT_LAST_DAY = 25


def today_utc(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).date()


def advent_day(now: Optional[datetime] = None) -> Optional[int]:
    """Today's door number (1-25), or None outside December 1-25."""
    d = today_utc(now)
    if d.month == 12 and ADVENT_START_DAY <= d.day <= ADVENT_LAST_DAY:
        return d.day
    return None


def prize_for_day(day: int) -> dict:
    """Deterministic prize for a door. Every prize is a free grant (no balance, nothing to sell)."""
    if not ADVENT_START_DAY <= day <= ADVENT_LAST_DAY:
        raise ValueError("day out of range")
    if day == 25:
        return {"xp": 1000, "levels": 3, "boost": (2.0, 3), "label": "🎅 Christmas Day: +3 levels and a 2x XP boost for 3 days!"}
    if day in (6, 12, 18, 24):
        return {"xp": 150, "boost": (1.5, 1), "label": "⚡ A 1.5x XP boost for 1 day"}
    xp = 50 + 20 * ((day * 7) % 13)          # 50..290, varied but fixed per day
    return {"xp": xp, "label": f"✨ {xp} bonus XP"}


def derangement(ids: list, rng: Optional[random.Random] = None) -> dict:
    """Secret Santa pairing: everyone gives to exactly one other person, nobody to themselves.
    A single shuffled cycle guarantees that (needs at least 2 people)."""
    if len(ids) < 2:
        raise ValueError("need at least 2 participants")
    r = rng or random.Random()
    order = list(ids)
    r.shuffle(order)
    return {order[i]: order[(i + 1) % len(order)] for i in range(len(order))}


XP_EVENT_MAX_MULT = 5.0
XP_EVENT_MAX_HOURS = 168
SANTA_MIN, SANTA_MAX = 3, 50

# Giveaway templates: key -> (title, winners, duration hours, gift preset key from config.GIFT_GIVEAWAY_PRESETS)
GIVEAWAY_TEMPLATES = {
    "sleigh": ("🎄 Santa's Sleigh", 3, 48, "lvl10"),
    "snowday": ("⛄ Snow Day", 5, 24, "lvl3"),
    "present": ("🎁 Golden Present", 1, 72, "b5_7"),
    "twelve": ("🔔 12 Days of Gifts", 12, 72, "b2_1"),
}

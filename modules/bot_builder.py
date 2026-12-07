# path: modules/bot_builder.py

"""
Rules for "Build your own bot": what an owner can pick, what it costs, how long it lasts. Pure logic, no Discord and no database,
so every number lives in one place and is easy to test.

The built bot is NOT hosted by us: the owner gets a GitHub repo made from PRIME-BOT's own modules and deploys it on their host.
The bot token never goes through Discord and is never stored in an order or in the repo (it goes into the owner's own
environment variables). The $20 is the only money we take. Owners can also sell their bot's functions to their own users: they connect their OWN
payment accounts (Stripe, PayPal, Paystack and more) and buyers pay the owner directly, so we never hold or move that money
(modules/owner_payments.py, modules/owner_checkout.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, List, Optional, Tuple

PRICE_USD = 20            # one time
MAX_FUNCTIONS = 3
ACTIVATION_HOURS = 6      # the bot is ready to deploy within this long after payment
MAX_DELIVERY_DAYS = 2     # a late delivery can take up to this long; the purchase is non-refundable, so a late one is waited for, not refunded
LICENSE_YEARS = 5         # what the one-time price covers


@dataclass(frozen=True)
class Function:
    key: str
    label: str
    emoji: str
    blurb: str
    cogs: Tuple[str, ...]     # discord_bot/cogs/<name>.py files the built bot loads for this function


FUNCTIONS = {f.key: f for f in (
    Function("leveling", "Leveling", "📈", "XP, levels, rank cards and leaderboards", ("leveling", "voice_xp")),
    Function("welcome", "Welcome", "👋", "Welcome cards and messages for new members", ("welcome", "welcome_extras")),
    Function("tickets", "Tickets", "🎫", "Support tickets with panels and transcripts", ("ticket",)),
    Function("automod", "AutoMod", "🛡️", "Spam, link and word filters with punishments and logs", ("automod", "server_logs")),
    Function("confessions", "Confessions", "🤫", "Anonymous confessions, pulls and a cross-server network", ("confessions",)),
    Function("music", "Music", "🎵", "Play music in voice channels", ("music",)),
)}

# Order lifecycle. Payment moves draft/awaiting_payment -> paid; the repo hand-over moves paid -> provisioning -> active.
DRAFT, AWAITING_PAYMENT, PAID, PROVISIONING, ACTIVE, EXPIRED, CANCELLED = (
    "draft", "awaiting_payment", "paid", "provisioning", "active", "expired", "cancelled")
STATUSES = (DRAFT, AWAITING_PAYMENT, PAID, PROVISIONING, ACTIVE, EXPIRED, CANCELLED)
OPEN_STATUSES = (DRAFT, AWAITING_PAYMENT)

_NEXT = {
    DRAFT: {AWAITING_PAYMENT, PAID, CANCELLED},
    AWAITING_PAYMENT: {PAID, DRAFT, CANCELLED},
    PAID: {PROVISIONING, ACTIVE, EXPIRED},
    PROVISIONING: {ACTIVE, EXPIRED},
    ACTIVE: {EXPIRED},
    EXPIRED: set(),
    CANCELLED: set(),
}


def can_move(current: str, new: str) -> bool:
    return new in _NEXT.get(current, set())


def validate_functions(keys: Iterable[str]) -> Tuple[List[str], Optional[str]]:
    """(clean list in the order given, error message or None). Duplicates are dropped."""
    clean: List[str] = []
    for k in keys or ():
        k = str(k).strip().lower()
        if k not in FUNCTIONS:
            return [], f"“{k}” isn't one of the functions you can pick."
        if k not in clean:
            clean.append(k)
    if not clean:
        return [], "Pick at least one function."
    if len(clean) > MAX_FUNCTIONS:
        return [], f"You can pick up to {MAX_FUNCTIONS} functions."
    return clean, None


def cogs_for(keys: Iterable[str]) -> List[str]:
    """The cog files a built bot loads for these functions (no duplicates, stable order)."""
    out: List[str] = []
    for k in keys:
        for cog in FUNCTIONS[k].cogs:
            if cog not in out:
                out.append(cog)
    return out


def _add_years(moment: datetime, years: int) -> datetime:
    try:
        return moment.replace(year=moment.year + years)
    except ValueError:                      # 29 February
        return moment.replace(year=moment.year + years, day=28)


def license_window(paid_at: datetime) -> Tuple[datetime, datetime]:
    """(ready-by, expires): the bot is ready within ACTIVATION_HOURS of payment; the licence runs LICENSE_YEARS from payment."""
    return paid_at + timedelta(hours=ACTIVATION_HOURS), _add_years(paid_at, LICENSE_YEARS)


def is_live(status: str, expires_at: Optional[datetime], now: datetime) -> bool:
    return status == ACTIVE and (expires_at is None or now < expires_at)


def terms_text() -> str:
    """The plain-language terms shown to the owner before they pay."""
    return (
        f"• Pick up to **{MAX_FUNCTIONS}** functions\n"
        f"• **${PRICE_USD}** once, covers **{LICENSE_YEARS} years**\n"
        f"• Ready within **{ACTIVATION_HOURS} hours** of payment; if it runs late, delivery can take up to **{MAX_DELIVERY_DAYS} days**\n"
        "• **Non-refundable**, including if delivery is late\n"
        "• We don't host it: you get a **GitHub repo** to deploy on your own host\n"
        "• You can sell your bot's functions to your own users with **your own** payment accounts; they pay you directly and we never hold that money\n"
        "• Your bot token never goes through Discord: you enter it on the web dashboard (signed in with Discord), never in the repo"
    )


def summary_text(keys: Iterable[str]) -> str:
    keys = list(keys)
    if not keys:
        return "No functions picked yet."
    return "Your picks: " + ", ".join(f"{FUNCTIONS[k].emoji} {FUNCTIONS[k].label}" for k in keys if k in FUNCTIONS)

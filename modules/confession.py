# path: modules/confession.py

"""
Confession rules: pure functions and constants, no Discord and no database, so they are easy to test.

Free: anonymous confessions in a channel, anonymous replies, report + delete buttons, a review queue, bans by confession
number, the network (send to / receive from other servers) with a small daily limit.
💎 Premium (applied only while the server has Premium, settings are kept if it lapses): no daily network limit for the
server's members, a custom title and colour, a role ping on every new confession and an auto-opened discussion thread.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional, Tuple

MIN_LEN = 5
MAX_LEN = 1500
REPLY_MAX = 500
TITLE_MAX = 40
COOLDOWN_SECONDS = 60            # per person per server, for confessions and replies alike
FREE_NETWORK_DAILY = 3           # network confessions a person can send per UTC day; Premium servers have no limit
REPORTS_TO_HIDE = 3              # this many different reporters hide a post everywhere until staff look
DEFAULT_TITLE = "Anonymous Confession"
DEFAULT_COLOR = 0xB388FF

PULL_COOLDOWN_SECONDS = 20       # per person per server for the Pull buttons
PULL_GUILD_COOLDOWN_SECONDS = 5  # per server, so a button mash can't flood the channel
PULL_MEMORY = 12                 # a server doesn't get the same confession again within this many pulls
PANEL_VERSION = 2                # bump when the public panel gains or loses buttons: posted panels are edited in place

SPAWN_INTERVALS = (30, 60, 120, 180, 360, 720, 1440)      # minutes between throwback spawns
DEFAULT_SPAWN_INTERVAL = 360

PREMIUM_PERKS = (
    "🖼️ Up to 5 pictures per confession (free: 1)\n"
    "🎨 Custom title and colour\n"
    "🔔 Ping a role on every new confession\n"
    "🧵 A discussion thread opens under each confession\n"
    "🌐 No daily limit on network confessions for your members"
)

_INVITE_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite|dsc\.gg)/\S+", re.I)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_MENTION_RE = re.compile(r"@(everyone|here)|<@[!&]?\d+>|<#\d+>", re.I)
_NUMBER_RE = re.compile(r"^\s*#?\s*(\d{1,9})\s*$")
_COLOR_RE = re.compile(r"^\s*#?([0-9a-fA-F]{6})\s*$")


def clean_text(text: Optional[str]) -> str:
    """Trim, drop control characters and squash long runs of blank lines."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ch >= " ")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def scrub(text: str, network: bool) -> str:
    """Invites and mentions are removed from every confession; every link is removed from network ones (they go to
    servers that never agreed to host that link)."""
    out = _INVITE_RE.sub("[invite removed]", text)
    out = _MENTION_RE.sub("[mention removed]", out)
    if network:
        out = _URL_RE.sub("[link removed]", out)
    return out


def validate(text: Optional[str], limit: int = MAX_LEN) -> Tuple[str, Optional[str]]:
    """Returns (cleaned text, error sentence or None)."""
    cleaned = clean_text(text)
    if len(cleaned) < MIN_LEN:
        return cleaned, f"Write at least {MIN_LEN} characters."
    if len(cleaned) > limit:
        return cleaned, f"That is {len(cleaned)} characters. The limit is {limit}."
    return cleaned, None


def parse_number(text: Optional[str]) -> Optional[int]:
    """'12' or '#12' -> 12. Anything else -> None."""
    m = _NUMBER_RE.match(text or "")
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def parse_color(text: Optional[str]) -> Optional[int]:
    """'#B388FF' or 'b388ff' -> an int colour. Anything else -> None."""
    m = _COLOR_RE.match(text or "")
    return int(m.group(1), 16) if m else None


def clean_title(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()[:TITLE_MAX]


def utc_day(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%d")


def network_left(used: int, premium: bool) -> Optional[int]:
    """How many network confessions a person can still send today. None means no limit (Premium)."""
    if premium:
        return None
    return max(0, FREE_NETWORK_DAILY - int(used))


def cooldown_left(last: Optional[float], now: float, seconds: int = COOLDOWN_SECONDS) -> int:
    """Whole seconds still to wait (0 = go ahead). `last` and `now` come from the same clock."""
    if last is None:
        return 0
    return max(0, int(seconds - (now - last) + 0.999))


def post_text(number: int, content: str, title: Optional[str], network: bool) -> str:
    head = f"## 💬 {title or DEFAULT_TITLE} #{number}"
    foot = "-# 🌐 Sent through the confession network" if network else ""
    return "\n".join(p for p in (head, content, foot) if p)


def removed_text(number: int, why: str) -> str:
    return f"## 🗑️ Confession #{number}\n-# {why}"


def reply_text(content: str) -> str:
    return f"💬 **Anonymous reply**\n{content}"


def clean_interval(raw) -> int:
    """Any stored or submitted value -> an allowed spawn interval in minutes."""
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_SPAWN_INTERVAL
    return v if v in SPAWN_INTERVALS else DEFAULT_SPAWN_INTERVAL


def interval_label(minutes) -> str:
    m = clean_interval(minutes)
    if m < 60:
        return f"every {m} minutes"
    h = m // 60
    return "every hour" if h == 1 else f"every {h} hours"


def spawn_text(number: int, content: str, title: Optional[str]) -> str:
    return "\n".join((f"## 🎲 {title or DEFAULT_TITLE} #{number}", content, "-# 🕰️ A throwback from the archive"))


def pull_text(number: int, content: str, title: Optional[str], network: bool) -> str:
    foot = "-# 🌐 Pulled from the confession network" if network else "-# 🎲 Pulled from this server's archive"
    return "\n".join((f"## 🎲 {title or DEFAULT_TITLE} #{number}", content, foot))

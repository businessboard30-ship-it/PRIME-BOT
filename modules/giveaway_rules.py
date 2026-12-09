"""Pure giveaway rules shared by the /giveaway start command and the web dashboard's Start form (no I/O, no discord)."""
import re
from typing import Optional

DURATION_RE = re.compile(r"(\d+)\s*([smhdw])", re.IGNORECASE)
UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
PRIZE_MAX = 200
WINNERS_MIN, WINNERS_MAX = 1, 20
MIN_SECONDS = 10
DASH_MAX_SECONDS = 30 * 86400      # the web form caps a giveaway at 30 days


def parse_duration(text: str) -> Optional[int]:
    """'1h', '30m', '2d12h' -> seconds (units are summed). None when nothing matched."""
    matches = DURATION_RE.findall((text or "").strip())
    if not matches:
        return None
    total = sum(int(a) * UNIT_SECONDS[u.lower()] for a, u in matches)
    return total or None

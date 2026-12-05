"""Pure logic for Discord rate-limit alerts: recognise a rate-limit log line, turn it into a stable key, batch repeats
and decide what is worth posting. No Discord objects here so it is easy to test."""

from __future__ import annotations

import re
import time
from typing import Dict, List, Optional, Tuple

CHANNEL_NAME = "rate-limit-alerts"
CHANNEL_TOPIC = "Automatic alerts when the bot or a clone is rate limited by Discord. Private to staff."
FLUSH_EVERY = 60.0          # seconds between digests (at most one post per window)
REPEAT_COOLDOWN = 600.0     # the same kind of limit is re-announced at most this often
MAX_LINES = 10
_MARKERS = ("rate limited", "ratelimited", "rate-limited")
_ID = re.compile(r"\d{6,}")
_SECONDS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s\b|seconds?)", re.I)


def is_rate_limit(message: str) -> bool:
    low = (message or "").lower()
    return any(m in low for m in _MARKERS)


def key_of(message: str) -> str:
    """Stable key: ids collapsed, retry numbers dropped, so the same route groups together."""
    m = _ID.sub("N", message or "")
    m = re.sub(r"\d+(?:\.\d+)?", "#", m)
    return re.sub(r"\s+", " ", m).strip()[:200]


def retry_seconds(message: str) -> Optional[float]:
    m = _SECONDS.search(message or "")
    return float(m.group(1)) if m else None


class Batcher:
    """Collects rate-limit lines, then hands back a digest worth posting."""

    def __init__(self, cooldown: float = REPEAT_COOLDOWN, clock=time.monotonic):
        self.cooldown = cooldown
        self._clock = clock
        self._pending: Dict[str, dict] = {}
        self._last_posted: Dict[str, float] = {}

    def add(self, source: str, message: str) -> None:
        if not is_rate_limit(message):
            return
        k = key_of(message)
        row = self._pending.setdefault(k, {"count": 0, "source": source, "sample": message.strip()[:300], "max_retry": 0.0})
        row["count"] += 1
        r = retry_seconds(message)
        if r:
            row["max_retry"] = max(row["max_retry"], r)

    def take(self) -> List[dict]:
        """Rows to announce now (not announced within the cooldown); everything pending is cleared."""
        now = self._clock()
        out = []
        for k, row in sorted(self._pending.items(), key=lambda kv: -kv[1]["count"]):
            if now - self._last_posted.get(k, -1e9) < self.cooldown:
                continue
            self._last_posted[k] = now
            out.append(row)
        self._pending.clear()
        return out[:MAX_LINES]


def render(rows: List[dict]) -> str:
    lines = ["## ⚠️ Discord rate limit hit"]
    for r in rows:
        retry = f" · up to `{r['max_retry']:g}s` wait" if r["max_retry"] else ""
        lines.append(f"• `{r['source']}` ×{r['count']}{retry}\n  -# {r['sample']}")
    return "\n".join(lines)[:1900]

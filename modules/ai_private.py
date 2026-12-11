# path: modules/ai_private.py
"""AI private mode: mention or reply to the bot and say "private mode".

The answer is shown only to the asker (a lock button -> ephemeral message in servers, the DM itself in DMs),
the exchange text is not stored in ai_chat_usage, and command tools are never offered, so nothing the AI
does can post publicly. The turn still counts against the daily cap.
"""
from __future__ import annotations

import re
from typing import Tuple

_PRIVATE_RE = re.compile(r"\b(?:in\s+)?private[\s\-_]*mode\b[\s,.:;!?\-]*", re.IGNORECASE)

PRIVATE_NOTE = "🔒 Private answer ready. Tap below and I'll show it just to you."
PRIVATE_EMPTY = "🔒 Say it together with your question, e.g. `private mode what's a good study plan?`"


def detect(content: str) -> Tuple[bool, str]:
    """(is_private, content with the trigger phrase removed)."""
    if not content or not _PRIVATE_RE.search(content):
        return False, content
    cleaned = _PRIVATE_RE.sub(" ", content)
    return True, re.sub(r"\s{2,}", " ", cleaned).strip()

# path: modules/ai_owner_warns.py
"""Owner shortcut in AI chat: mention the bot (or reply to it) and say "remove my warns".

For the bot owner this clears every warn recorded against them in every server at once. Nobody else can use it: anyone
else who says it is told so and nothing changes (the AI is not called, so it costs no daily cap). Only the exact
"my warns" phrasing counts: "remove his warns", "remove warns from @x" or "how many warns do I have" are ordinary chat.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_VERB = r"(?:remove|clear|delete|wipe|reset|erase|get\s+rid\s+of)"
_MINE = r"(?:all\s+(?:of\s+)?)?my(?:\s+(?:old|current|existing|active))?\s+(?:all\s+)?(?:warns?|warnings?)"
_TAIL = r"(?:\s+(?:in|from|on|across)\s+(?:every|any|all|each)(?:\s+of\s+the)?\s+(?:server|guild)s?)?"
_REQUEST = re.compile(
    rf"\b{_VERB}\s+(?:all\s+(?:of\s+)?)?(?:the\s+)?(?:{_MINE}|(?:warns?|warnings?)\s+(?:on|from|for|against)\s+me)\b{_TAIL}",
    re.IGNORECASE,
)

NOT_OWNER = "Only the bot owner can do that. If a moderator warned you, ask them to remove it."
NOTHING = "You don't have any warns in any server, so there's nothing to remove. ✅"


_FILLER = re.compile(r"[\s,.!?:;~\-]*(?:(?:please|pls|plz|thanks|thank you|thx|ty|now|asap|for me|ok|okay|lol)[\s,.!?]*)*", re.IGNORECASE)


def detect(text: str) -> bool:
    """True when the message asks to remove the speaker's own warns. The request has to end there (apart from
    politeness like "please"), so "remove my warnings from the wall" is just chat."""
    m = _REQUEST.search(text or "")
    return bool(m and _FILLER.fullmatch(text[m.end():]))


def is_owner(user_id) -> bool:
    try:
        from config import DISCORD_CLONE_ADMIN_IDS
        return int(user_id) in {int(x) for x in DISCORD_CLONE_ADMIN_IDS}
    except Exception:
        return False


async def quick_answer(text: str, user_id: int):
    """(reply_text, None) when `text` is a "remove my warns" request, else None. Never raises."""
    if not detect(text):
        return None
    if not is_owner(user_id):
        return NOT_OWNER, None
    try:
        from modules import moderation_adapter
        removed = await moderation_adapter.clear_all_warns_for_user(int(user_id))
    except Exception:
        logger.exception("[ai] couldn't remove the owner's warns")
        return "I couldn't remove your warns just now. Try again in a moment.", None
    if not removed:
        return NOTHING, None
    logger.info("[ai] owner %s removed all of their warns (%s rows) via chat", user_id, removed)
    return f"✅ Removed {removed} warn{'s' if removed != 1 else ''} from you, in every server.", None

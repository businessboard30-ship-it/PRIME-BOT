# path: utils/bot_builder_link.py

"""Signed, short-lived link that opens the secure "Build your own bot" page. It carries only the buyer's Discord id and order id,
signed so nobody can open another buyer's order. The bot token is typed on the page and never appears in this link."""

import hmac
import json
import logging
import secrets
import time
from typing import Optional

from utils.verify_captcha import _b64d, _b64e, _sig

logger = logging.getLogger(__name__)

LINK_TTL_SECONDS = 30 * 60


def sign_link(secret: str, user_id: int, build_id: int, now: Optional[float] = None, ttl: int = LINK_TTL_SECONDS) -> str:
    payload = {"u": str(user_id), "b": str(build_id), "n": secrets.token_hex(8), "e": int((now if now is not None else time.time()) + ttl)}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    return f"bb1.{body}.{_sig(secret, body)}"


def parse_link(secret: str, token: str, now: Optional[float] = None) -> Optional[dict]:
    """{'user_id', 'build_id'} or None if forged, expired or garbled."""
    if not secret or not token:
        return None
    try:
        version, body, sig = token.split(".")
        if version != "bb1" or not hmac.compare_digest(sig, _sig(secret, body)):
            return None
        data = json.loads(_b64d(body))
        if int(data["e"]) < (now if now is not None else time.time()):
            return None
        return {"user_id": int(data["u"]), "build_id": int(data["b"])}
    except Exception:
        logger.debug("swallowed exception in parse_link", exc_info=True)
        return None

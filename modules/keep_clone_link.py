"""Signed web checkout links (Gumroad) for "Keep this bot", usable while the clone process is parked.

The link is served by the API service (api/keep_clone_checkout.py), never by the clone. The signature only proves
the link was issued by this bot for that (server, clone) pair; it grants nothing by itself. A server is unlocked only
by the verified Gumroad ping (gumroad_payments.process_gumroad_ping) -> clone_redirect.mark_paid, exactly as for the in-Discord button.
"""
import hashlib
import hmac
import os
from typing import Optional


def _secret() -> bytes:
    raw = os.environ.get("KEEP_CLONE_LINK_SECRET") or os.environ.get("ENCRYPTION_KEY") or ""
    return raw.encode()


def sign(guild_id: int, clone_id: int) -> str:
    return hmac.new(_secret(), f"keepclone:{int(guild_id)}:{int(clone_id)}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(guild_id: int, clone_id: int, sig: Optional[str]) -> bool:
    if not _secret() or not sig:
        return False
    try:
        return hmac.compare_digest(sign(guild_id, clone_id), str(sig))
    except Exception:
        return False


def checkout_url(guild_id: int, clone_id: int) -> Optional[str]:
    """None when it can't be built safely (no secret configured): callers then simply omit the button."""
    if not _secret() or not guild_id or not clone_id:
        return None
    import config
    return f"{config.PUBLIC_BASE_URL}/api/keep_clone_checkout?g={int(guild_id)}&c={int(clone_id)}&s={sign(guild_id, clone_id)}"

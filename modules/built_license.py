# path: modules/built_license.py

"""
Licence check that SHIPS inside every built bot. It only verifies; it cannot make a key. Keys are signed by PRIME BOT with a private
key (Ed25519) that never leaves the owner's settings; the matching public key is written into this file when the repo is built.
So a buyer can read this file and still cannot forge or extend a key. They could delete the check from their own copy, which is why
the managed database (switched off at expiry) is the hard lock and this is the honest-customer lock.

Key format: PB1.<payload>.<signature>, both base64url. Payload is JSON: {v, b: order id, app: Discord application id, f: functions, exp: unix}.
"""
import base64
import json
import time
from typing import Dict, Optional, Tuple

PUBLIC_KEY = ""   # base64url Ed25519 public key, filled in when the repo is built


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify(key: str, public_key: Optional[str] = None, now: Optional[float] = None,
           application_id: Optional[int] = None) -> Tuple[bool, str, Dict]:
    """(ok, reason, claims). Never raises."""
    pub = public_key or PUBLIC_KEY
    if not (key or "").strip():
        return False, "LICENSE_KEY is empty", {}
    if not pub:
        return False, "this build has no licence key embedded", {}
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        tag, payload, sig = key.strip().split(".")
        if tag != "PB1":
            return False, "LICENSE_KEY has an unknown format", {}
        try:
            Ed25519PublicKey.from_public_bytes(_b64d(pub)).verify(_b64d(sig), payload.encode())
        except InvalidSignature:
            return False, "LICENSE_KEY is not valid", {}
        claims = json.loads(_b64d(payload))
    except Exception:                                           # noqa: BLE001 - any malformed key is simply invalid
        return False, "LICENSE_KEY is not valid", {}
    if (now if now is not None else time.time()) >= float(claims.get("exp", 0)):
        return False, "your licence has ended", claims
    if application_id and claims.get("app") and int(claims["app"]) != int(application_id):
        return False, "this LICENSE_KEY belongs to a different Discord application", claims
    return True, "ok", claims

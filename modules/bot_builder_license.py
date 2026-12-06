# path: modules/bot_builder_license.py

"""Signs licence keys for built bots (owner side; never shipped). The private key is a saved setting, encrypted like the other secrets
(/admin envsetup, group "Build your own bot"); it is created once, automatically, the first time a bot is built."""

from __future__ import annotations

import base64
import json
import os
from typing import Dict, Optional, Tuple

from modules import owner_env

PRIVATE, PUBLIC = "BOT_BUILDER_LICENSE_PRIVATE_KEY", "BOT_BUILDER_LICENSE_PUBLIC_KEY"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_keypair() -> Tuple[str, str]:
    """(private, public) as base64url strings."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    sk = Ed25519PrivateKey.generate()
    raw = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return _b64(raw), _b64(pub)


def public_from_private(private: str) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    sk = Ed25519PrivateKey.from_private_bytes(_b64d(private))
    return _b64(sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def sign(private: str, claims: Dict) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    payload = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    sig = Ed25519PrivateKey.from_private_bytes(_b64d(private)).sign(payload.encode())
    return f"PB1.{payload}.{_b64(sig)}"


def claims_for(order: Dict) -> Dict:
    return {"v": 1, "b": int(order["id"]), "app": int(order.get("application_id") or 0),
            "f": list(order.get("functions") or []), "exp": int(order["expires_at"].timestamp())}


async def ensure_keys() -> Tuple[str, str]:
    """(private, public). Creates and saves a pair the first time. Never replaces an existing private key (that would invalidate every
    issued licence); a public key saved without its private one is a setup mistake and raises."""
    await owner_env.refresh_live(force=True)
    private, public = owner_env.env(PRIVATE).strip(), owner_env.env(PUBLIC).strip()
    if not private:
        if public:
            raise RuntimeError("BOT_BUILDER_LICENSE_PUBLIC_KEY is saved but the private key is not; fix it in /admin envsetup")
        private, public = new_keypair()
        await owner_env.save(PRIVATE, private)
        await owner_env.save(PUBLIC, public)
        os.environ[PRIVATE], os.environ[PUBLIC] = private, public
    elif not public:
        public = public_from_private(private)
        await owner_env.save(PUBLIC, public)
        os.environ[PUBLIC] = public
    return private, public


async def key_for(order: Dict) -> Tuple[str, str]:
    """(licence key, public key to embed in the repo)."""
    private, public = await ensure_keys()
    return sign(private, claims_for(order)), public

"""Per-clone request signing (HMAC-SHA256) with key rotation and replay protection.

Config: env GATEWAY_CLONE_KEYS = JSON, e.g.
  {"main": {"keys": {"k1": "<secret>", "k2": "<secret>"}, "guilds": "*"},
   "12":   {"keys": {"k1": "<secret>"}, "guilds": [111, 222]}}
Several keys per clone let you rotate: add k2, move the clone to k2, then delete k1.
Secrets are never logged and never returned.
"""
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

from .keys import DERIVED_KEY_ID, derive_key, valid_clone_id

MAX_SKEW_SECONDS = 60
NONCE_TTL_SECONDS = 120


class AuthError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Identity:
    clone_id: str
    guilds: object  # "*" or frozenset[int]

    def may_access(self, guild_id: int) -> bool:
        return self.guilds == "*" or guild_id in self.guilds


def load_clone_config(raw: str = None) -> dict:
    raw = os.environ.get("GATEWAY_CLONE_KEYS", "") if raw is None else raw
    if not raw.strip():
        return {}
    data = json.loads(raw)
    out = {}
    for cid, cfg in data.items():
        guilds = cfg.get("guilds", [])
        out[str(cid)] = {
            "keys": {str(k): str(v) for k, v in (cfg.get("keys") or {}).items()},
            "guilds": "*" if guilds == "*" else frozenset(int(g) for g in guilds),
        }
    return out


def canonical(ts: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    return "\n".join([ts, nonce, method.upper(), path, hashlib.sha256(body).hexdigest()]).encode()


def sign(secret: str, ts: str, nonce: str, method: str, path: str, body: bytes) -> str:
    return hmac.new(secret.encode(), canonical(ts, nonce, method, path, body), hashlib.sha256).hexdigest()


class Authenticator:
    def __init__(self, clones: dict, nonce_store, now=time.time, master: str = None):
        self.clones = clones
        self.master = master
        self.nonces = nonce_store  # needs: async seen_or_add(key, ttl) -> bool (True if already seen)
        self.now = now

    async def authenticate(self, headers, method: str, path: str, body: bytes) -> Identity:
        get = lambda k: headers.get(k) or headers.get(k.lower()) or ""
        clone_id, key_id = get("X-Clone-Id"), get("X-Key-Id")
        ts, nonce, sig = get("X-Timestamp"), get("X-Nonce"), get("X-Signature")
        cfg = self.clones.get(clone_id)
        secret = (cfg or {}).get("keys", {}).get(key_id)
        if cfg is None and self.master and key_id == DERIVED_KEY_ID and valid_clone_id(clone_id):
            # No hand-written entry: derive this clone's key from the master secret. Clone-scoped SQL keeps each
            # clone to its own rows; add an explicit GATEWAY_CLONE_KEYS entry to also pin a clone to a guild list.
            cfg = {"keys": {}, "guilds": "*"}
            secret = derive_key(self.master, clone_id)
        if not (cfg and secret and ts and nonce and sig):
            raise AuthError(401, "unauthorized")
        try:
            skew = abs(self.now() - float(ts))
        except ValueError:
            raise AuthError(401, "unauthorized")
        if skew > MAX_SKEW_SECONDS or len(nonce) > 64:
            raise AuthError(401, "unauthorized")
        expected = sign(secret, ts, nonce, method, path, body)
        if not hmac.compare_digest(expected, sig):
            raise AuthError(401, "unauthorized")
        if await self.nonces.seen_or_add(f"{clone_id}:{nonce}", NONCE_TTL_SECONDS):
            raise AuthError(401, "replay")
        return Identity(clone_id=clone_id, guilds=cfg["guilds"])

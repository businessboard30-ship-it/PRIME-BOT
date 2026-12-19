"""Per-clone keys derived from one master secret, so nothing has to be typed per clone.

key(clone) = HMAC-SHA256(master, "gateway-clone:<clone_id>"). The master lives in the database settings
(GATEWAY_MASTER_SECRET, auto-created by the API on first start). While clones still hold DATABASE_URL they can read it,
which is no more access than they have today; when a clone loses its database credentials, give it only its own
derived key as GATEWAY_KEY_SECRET (print it with: python -m gateway.keys <clone_id>)."""
import hashlib
import hmac
import secrets
import sys

DERIVED_KEY_ID = "d1"


def valid_clone_id(clone_id: str) -> bool:
    return clone_id == "main" or (clone_id.isdigit() and len(clone_id) <= 12)


def derive_key(master: str, clone_id: str) -> str:
    return hmac.new(master.encode(), f"gateway-clone:{clone_id}".encode(), hashlib.sha256).hexdigest()


def new_master() -> str:
    return secrets.token_urlsafe(48)


async def ensure_master() -> str:
    """Returns the master secret, creating and saving one the first time. Empty string if the database is unreachable."""
    import os
    if os.environ.get("GATEWAY_MASTER_SECRET"):
        return os.environ["GATEWAY_MASTER_SECRET"]
    try:
        from modules import owner_env
        spec = owner_env.BY_NAME["GATEWAY_MASTER_SECRET"]
        stored = await owner_env._raw(owner_env.PREFIX + spec.name)
        if not stored:
            await owner_env.save(spec.name, new_master())
            stored = await owner_env._raw(owner_env.PREFIX + spec.name)  # re-read: if two starts raced, both use the stored one
        value = owner_env.unpack(spec, stored) or ""
        if value:
            os.environ["GATEWAY_MASTER_SECRET"] = value
        return value
    except Exception:
        return ""


if __name__ == "__main__":
    import asyncio
    cid = sys.argv[1] if len(sys.argv) > 1 else "main"
    if not valid_clone_id(cid):
        sys.exit("clone id must be 'main' or a number")
    m = asyncio.run(ensure_master())
    print(derive_key(m, cid) if m else "master secret unavailable (check DATABASE_URL)")

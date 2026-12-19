"""Opt-in bridge between database.py and the gateway.

Active only when GATEWAY_URL is set. GATEWAY_STRICT=1 (use in production once a clone is migrated) means a gateway
failure raises instead of touching the database. Without it, a failure logs a WARNING and falls back to the direct
database path, so a half-finished rollout never takes a feature down. The fallback is never silent."""
import logging
import os

from .client import GatewayClient, GatewayUnavailable

logger = logging.getLogger(__name__)
_client = None


def enabled() -> bool:
    return bool(os.environ.get("GATEWAY_URL"))


def strict() -> bool:
    return os.environ.get("GATEWAY_STRICT", "").strip().lower() in ("1", "true", "yes")


def get_client() -> GatewayClient:
    global _client
    if _client is None:
        _client = GatewayClient()
    return _client


async def fetch(op: str, guild_id: int):
    """Returns the gateway's row (dict or None). Raises GatewayUnavailable only in strict mode; returns the
    sentinel FALLBACK when the caller should use the database."""
    try:
        res = await get_client().call(op, guild_id)
        return res.get("data")
    except GatewayUnavailable as exc:
        if strict():
            raise
        logger.warning("gateway unavailable for %s (%s); using direct database this time", op, exc)
        return FALLBACK


async def invalidate(namespace: str, guild_id: int) -> None:
    """Best-effort: a missed invalidation only lets the cached value live until its TTL."""
    if not enabled():
        return
    try:
        await get_client().call("cache.invalidate", guild_id, namespace=namespace)
    except Exception as exc:
        logger.warning("gateway invalidate failed for %s/%s (%s); entry expires by TTL", namespace, guild_id, exc)


FALLBACK = object()

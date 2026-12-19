"""Gateway core: authorize -> cache -> narrow query -> meter. Transport-independent so it is easy to test."""
import json
import time

from .auth import AuthError, Identity
from .ops import OPS


class GatewayService:
    def __init__(self, get_pool, cache, meter):
        self.get_pool = get_pool
        self.cache = cache
        self.meter = meter

    @staticmethod
    def _clone_scope(identity: Identity):
        """The DB clone_id is derived from who authenticated, never from the request body."""
        return None if identity.clone_id == "main" else int(identity.clone_id)

    async def call(self, identity: Identity, body: dict, req_bytes: int = 0):
        op_name = str(body.get("op", ""))
        if op_name == "cache.invalidate":
            return await self._invalidate(identity, body, req_bytes)
        op = OPS.get(op_name)
        if op is None:
            raise AuthError(400, "unknown_op")
        try:
            guild_id = int(body.get("guild_id"))
        except (TypeError, ValueError):
            raise AuthError(400, "bad_guild_id")
        if not identity.may_access(guild_id):
            self.meter.record(identity.clone_id, op_name, error=True, req_bytes=req_bytes)
            raise AuthError(403, "forbidden_guild")
        clone_scope = self._clone_scope(identity)
        stats = {"q": 0, "ms": 0}

        async def load():
            pool = await self.get_pool()
            t = time.monotonic()
            async with pool.acquire() as conn:
                if op.kind == "rows":
                    rows = await conn.fetch(op.sql, guild_id, clone_scope)
                else:
                    row = await conn.fetchrow(op.sql, guild_id, clone_scope)
            stats["q"] += 1
            stats["ms"] += (time.monotonic() - t) * 1000
            if op.kind == "rows":
                return [dict(r) for r in rows]
            return dict(row) if row else None

        try:
            value, hit = await self.cache.get_or_load(op.namespace, op.ttl_cat, guild_id, clone_scope, {"op": op_name}, load)
        except Exception:
            self.meter.record(identity.clone_id, op_name, guild_id, error=True, req_bytes=req_bytes)
            raise
        resp_bytes = len(json.dumps(value, default=str, separators=(",", ":")).encode())  # bytes handed to the clone
        self.meter.record(identity.clone_id, op_name, guild_id, req_bytes=req_bytes, resp_bytes=resp_bytes, hit=hit,
                          db_queries=stats["q"], db_ms=stats["ms"])
        return {"ok": True, "data": value, "cached": hit}

    async def _invalidate(self, identity, body, req_bytes):
        ns = str(body.get("namespace", ""))
        try:
            guild_id = int(body.get("guild_id"))
        except (TypeError, ValueError):
            raise AuthError(400, "bad_guild_id")
        if ns not in {o.namespace for o in OPS.values()}:
            raise AuthError(400, "unknown_namespace")
        if not identity.may_access(guild_id):
            raise AuthError(403, "forbidden_guild")
        await self.cache.invalidate(ns, guild_id, self._clone_scope(identity))
        self.meter.record(identity.clone_id, "cache.invalidate", guild_id, req_bytes=req_bytes)
        return {"ok": True}

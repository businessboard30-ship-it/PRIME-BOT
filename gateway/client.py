"""Gateway client for bot clones: signed HTTPS requests, timeouts, bounded retries with backoff, circuit breaker.

Env (per clone): GATEWAY_URL, GATEWAY_CLONE_ID, GATEWAY_KEY_ID, GATEWAY_KEY_SECRET. No database credentials needed.
Never falls back to direct database access: on failure it raises GatewayUnavailable and the caller decides."""
import asyncio
import json
import os
import random
import time
import uuid

import httpx

from .auth import sign

PATH = "/api/gateway"


def _clone_id_from_argv() -> str:
    """The clone id this process was started with (`--clone-id 3` or `--clone-id=3`), else "main"."""
    import sys
    a = sys.argv
    for i, tok in enumerate(a):
        if tok == "--clone-id" and i + 1 < len(a) and a[i + 1].isdigit():
            return a[i + 1]
        if tok.startswith("--clone-id=") and tok.split("=", 1)[1].isdigit():
            return tok.split("=", 1)[1]
    return "main"


class GatewayUnavailable(Exception):
    pass


class CircuitBreaker:
    def __init__(self, threshold=5, cooldown=30.0, now=time.monotonic):
        self.threshold, self.cooldown, self.now = threshold, cooldown, now
        self.failures, self.opened_at = 0, None

    def allow(self):
        if self.opened_at is None:
            return True
        if self.now() - self.opened_at >= self.cooldown:
            return True  # half-open: let one probe through
        return False

    def ok(self):
        self.failures, self.opened_at = 0, None

    def fail(self):
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.now()


class GatewayClient:
    def __init__(self, url=None, clone_id=None, key_id=None, secret=None, *, timeout=5.0, max_retries=2, transport=None):
        e = os.environ
        self.url = (url or e.get("GATEWAY_URL", "")).rstrip("/")
        self.clone_id = str(clone_id or e.get("GATEWAY_CLONE_ID", "") or _clone_id_from_argv())
        self.key_id = key_id or e.get("GATEWAY_KEY_ID", "")
        self._secret = secret or e.get("GATEWAY_KEY_SECRET", "")
        if not self._secret and e.get("GATEWAY_MASTER_SECRET"):  # nothing typed per clone: derive from the master
            from .keys import DERIVED_KEY_ID, derive_key
            self.key_id, self._secret = DERIVED_KEY_ID, derive_key(e["GATEWAY_MASTER_SECRET"], self.clone_id)
        self.max_retries = max(0, min(max_retries, 3))  # never unlimited
        self.breaker = CircuitBreaker()
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def call(self, op: str, guild_id: int, **extra):
        if not self.breaker.allow():
            raise GatewayUnavailable("circuit_open")
        body = json.dumps({"op": op, "guild_id": int(guild_id), **extra}, separators=(",", ":")).encode()
        last = None
        for attempt in range(self.max_retries + 1):
            ts, nonce = str(time.time()), uuid.uuid4().hex  # fresh nonce per attempt
            headers = {"Content-Type": "application/json", "Accept-Encoding": "gzip", "X-Clone-Id": self.clone_id,
                       "X-Key-Id": self.key_id, "X-Timestamp": ts, "X-Nonce": nonce,
                       "X-Signature": sign(self._secret, ts, nonce, "POST", PATH, body)}
            try:
                r = await self._http.post(self.url + PATH, content=body, headers=headers)
                if r.status_code < 500 and r.status_code != 429:
                    self.breaker.ok()
                    if r.status_code != 200:
                        raise GatewayUnavailable(f"rejected_{r.status_code}")  # 4xx: retrying will not help
                    return r.json()
                last = f"http_{r.status_code}"
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = type(exc).__name__
            self.breaker.fail()
            if attempt < self.max_retries:
                await asyncio.sleep(min(2.0, 0.2 * 2 ** attempt) * (0.5 + random.random()))
        raise GatewayUnavailable(last or "failed")

    async def aclose(self):
        await self._http.aclose()

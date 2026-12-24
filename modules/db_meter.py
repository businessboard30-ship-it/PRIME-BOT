"""Measures which database queries run most and how much data they return, so egress work targets real numbers.

Counts only: normalized SQL text (parameters are never captured), call count, rows, an estimated byte size, and time.
Each process (main bot, each clone, API) keeps its own totals and saves its top queries to bot_global_settings under
`dbmeter:<label>` every 10 minutes. Read them all with `python -m modules.db_meter` or the gateway usage page.
Turn off with DBMETER=0. Bytes are an estimate (rows x the size of the first row), not network-exact: use the database
provider's usage page for billable totals and this for *which queries* cause them."""
import asyncio
import json
import logging
import os
import re
import sys
import time

import asyncpg

logger = logging.getLogger(__name__)
FLUSH_SECONDS = 600
MAX_KEYS = 400
_stats = {}  # sql -> [calls, rows, bytes_est, ms]
_started = time.time()
_flusher = None


def enabled() -> bool:
    return os.environ.get("DBMETER", "1").strip().lower() not in ("0", "false", "no")


def norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()[:160]


def _size(rec) -> int:
    try:
        return sum(len(str(v)) for v in rec.values()) + 8 * len(rec)
    except Exception:
        return 0


def record(sql: str, rows: int, nbytes: int, ms: float) -> None:
    key = norm(sql)
    s = _stats.get(key)
    if s is None:
        if len(_stats) >= MAX_KEYS:
            key = "(other queries)"
        s = _stats.setdefault(key, [0, 0, 0, 0.0])
    s[0] += 1
    s[1] += rows
    s[2] += nbytes
    s[3] += ms


def label() -> str:
    a = sys.argv
    for i, t in enumerate(a):
        if t == "--clone-id" and i + 1 < len(a):
            return f"clone-{a[i + 1]}"
        if t.startswith("--clone-id="):
            return "clone-" + t.split("=", 1)[1]
    name = "/".join(filter(None, (os.environ.get("RAILWAY_PROJECT_NAME"), os.environ.get("RAILWAY_SERVICE_NAME"))))
    return name[:60] or "main"


def snapshot(top: int = 25) -> dict:
    rows = sorted(_stats.items(), key=lambda kv: kv[1][2], reverse=True)[:top]
    return {"label": label(), "since": int(_started), "at": int(time.time()),
            "queries": [{"sql": k, "calls": v[0], "rows": v[1], "est_bytes": v[2], "ms": int(v[3])} for k, v in rows]}


class MeteredConnection(asyncpg.Connection):
    async def fetch(self, query, *args, **kw):
        t = time.monotonic()
        res = await super().fetch(query, *args, **kw)
        record(query, len(res), (_size(res[0]) * len(res)) if res else 0, (time.monotonic() - t) * 1000)
        return res

    async def fetchrow(self, query, *args, **kw):
        t = time.monotonic()
        res = await super().fetchrow(query, *args, **kw)
        record(query, 1 if res else 0, _size(res) if res else 0, (time.monotonic() - t) * 1000)
        return res

    async def fetchval(self, query, *args, **kw):
        t = time.monotonic()
        res = await super().fetchval(query, *args, **kw)
        record(query, 1 if res is not None else 0, len(str(res)) if res is not None else 0, (time.monotonic() - t) * 1000)
        return res

    async def execute(self, query, *args, **kw):
        t = time.monotonic()
        res = await super().execute(query, *args, **kw)
        record(query, 0, 0, (time.monotonic() - t) * 1000)
        return res


def pool_kwargs() -> dict:
    return {"connection_class": MeteredConnection} if enabled() else {}


async def _flush_loop():
    from database import db
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        try:
            snap = snapshot()
            if snap["queries"]:
                await db.set_global_setting("dbmeter:" + snap["label"], json.dumps(snap))
        except Exception:
            logger.debug("dbmeter flush failed", exc_info=True)


def start_flusher() -> None:
    """Called once per process after the pool exists. Safe to call repeatedly."""
    global _flusher
    if enabled() and (_flusher is None or _flusher.done()):
        _flusher = asyncio.ensure_future(_flush_loop())


async def load_all() -> list:
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM bot_global_settings WHERE key LIKE 'dbmeter:%'")
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["value"]))
        except Exception:
            pass
    return out


def report(snaps: list, top: int = 20) -> str:
    merged = {}
    for s in snaps:
        for q in s["queries"]:
            m = merged.setdefault(q["sql"], [0, 0, 0, 0, set()])
            m[0] += q["calls"]; m[1] += q["rows"]; m[2] += q["est_bytes"]; m[3] += q["ms"]; m[4].add(s["label"])
    lines = ["est. MB | calls | rows | where | query"]
    for sql, m in sorted(merged.items(), key=lambda kv: kv[1][2], reverse=True)[:top]:
        lines.append(f"{m[2] / 1e6:8.2f} | {m[0]:6d} | {m[1]:7d} | {len(m[4])} proc | {sql}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(report(asyncio.run(load_all())))

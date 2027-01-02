# path: modules/api_url.py
"""The API service records its own public address in the database; every other process reads it at startup."""
import asyncio
import logging
import os
import sys
import threading

logger = logging.getLogger(__name__)
_DDL = ("CREATE TABLE IF NOT EXISTS api_url_current (id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1), "
        "url TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")


def own_url() -> str:
    """This process's public address, only if it is the one serving the API; otherwise ''."""
    serves_api = (os.getenv("SERVICE_ROLE", "") in ("api", "all")
                  or os.path.basename(sys.argv[0] if sys.argv else "") == "api_server.py")
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip().rstrip("/")
    return f"https://{domain}" if serves_api and domain else ""


async def _sync(database_url: str, mine: str) -> str:
    import asyncpg
    conn = await asyncpg.connect(database_url, timeout=6, statement_cache_size=0, command_timeout=8)
    try:
        await conn.execute(_DDL)
        if mine:
            await conn.execute("INSERT INTO api_url_current (id, url) VALUES (1, $1) ON CONFLICT (id) "
                               "DO UPDATE SET url = EXCLUDED.url, updated_at = NOW()", mine)
            return mine
        return await conn.fetchval("SELECT url FROM api_url_current WHERE id = 1") or ""
    finally:
        await conn.close()


def resolve(database_url: str, fallback: str) -> str:
    """Never raises. Own address, else the saved one, else the fallback."""
    mine = own_url()
    found = []

    def run():   # own thread and loop: config can be imported while a loop is running
        try:
            found.append(asyncio.run(_sync(database_url, mine)))
        except Exception as exc:
            logger.warning("[api url] database unavailable: %s", type(exc).__name__)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(10)
    return mine or (found[0] if found else "") or fallback

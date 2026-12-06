# path: modules/bot_builder_db.py

"""
Phase 2 of "Build your own bot": one isolated Postgres database per built bot, with its own login role.

Why: the built bots run the same database.py as PRIME BOT (128 cogs call it directly), so each one needs a real Postgres. Giving every
bot its own database and a role that can connect to that database ONLY means a buyer can never read another server's data, and expiry
is enforced at the database: `disable()` turns the role off and kicks its connections, which the owner cannot undo from their repo.

Rules this module enforces:
- It must run against a SEPARATE Postgres instance used only for built bots (that instance has to be reachable from owners' hosts, so
  the main PRIME BOT database must never be it). `connect_admin()` refuses to run if the admin URL points at the main database server.
- Every name is built from an integer order id (`bb_<id>`, `bb_<id>_app`) and quoted, so nothing a user typed ever reaches SQL.
- A new role is NOSUPERUSER / NOCREATEDB / NOCREATEROLE / NOREPLICATION, has a connection limit and a statement timeout.
- Postgres lets every role connect to every database by default: `harden_instance()` removes that from `postgres` and `template1`
  and `provision()` removes it from each new database.
- The bot's password is shown once (returned by `provision`), never stored by us. `rotate_password()` issues a new one.

Functions take an open admin connection (asyncpg) so they are easy to test against a real server.
"""

from __future__ import annotations

import os
import re
import secrets
from typing import Dict, Optional
from urllib.parse import quote, urlparse

CONNECTION_LIMIT = 10          # simultaneous connections per built bot
STATEMENT_TIMEOUT = "120s"     # a runaway query is cancelled after this long
SIZE_ALERT_BYTES = 2 * 1024 ** 3


def _check_id(build_id) -> int:
    if isinstance(build_id, bool) or not isinstance(build_id, int) or build_id <= 0:
        raise ValueError("build_id must be a positive integer")
    return build_id


def db_name(build_id: int) -> str:
    return f"bb_{_check_id(build_id)}"


def role_name(build_id: int) -> str:
    return f"bb_{_check_id(build_id)}_app"


def ident(name: str) -> str:
    """Quote an identifier. Only lowercase letters, digits and underscores are ever allowed."""
    if not re.fullmatch(r"[a-z0-9_]+", name or ""):
        raise ValueError("unsafe identifier")
    return f'"{name}"'


def literal(value: str) -> str:
    """Quote a string literal (used only for the generated password, which CREATE ROLE can't take as a parameter)."""
    return "'" + value.replace("'", "''") + "'"


def new_password() -> str:
    return secrets.token_urlsafe(32)


def database_url(host: str, port: int, build_id: int, password: str, sslmode: str = "require") -> str:
    """The DATABASE_URL the owner puts in their host's environment variables."""
    return f"postgresql://{role_name(build_id)}:{quote(password, safe='')}@{host}:{int(port)}/{db_name(build_id)}?sslmode={sslmode}"


def same_server(url_a: str, url_b: str) -> bool:
    a, b = urlparse(url_a), urlparse(url_b)
    return (a.hostname or "").lower() == (b.hostname or "").lower() and (a.port or 5432) == (b.port or 5432)


async def connect_admin(url: Optional[str] = None):
    """Opens the admin connection to the built-bots Postgres (setting BUILT_BOTS_ADMIN_DATABASE_URL, saved with /admin envsetup). Refuses the main bot's database server."""
    import asyncpg
    from modules import owner_env
    url = url or owner_env.env("BUILT_BOTS_ADMIN_DATABASE_URL")
    if not url:
        raise RuntimeError("BUILT_BOTS_ADMIN_DATABASE_URL is not set")
    main = os.environ.get("DATABASE_URL", "")
    if main and same_server(url, main):
        raise RuntimeError("Refusing to provision built bots on the main PRIME BOT database server. Use a separate Postgres instance.")
    return await asyncpg.connect(url)


async def harden_instance(conn) -> None:
    """One-off per instance: no role may connect to the maintenance databases just because it is PUBLIC."""
    for name in ("postgres", "template1"):
        await conn.execute(f"REVOKE CONNECT ON DATABASE {ident(name)} FROM PUBLIC")


async def provision(conn, build_id: int, password: Optional[str] = None) -> Dict:
    """Creates the bot's role and database (safe to run again). Returns {database, role, password, created}.
    `password` is only set on the call that created the role; on a retry it is None (use rotate_password for a new one)."""
    role, db = role_name(build_id), db_name(build_id)
    pw = password or new_password()
    created = False
    if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role):
        await conn.execute(
            f"CREATE ROLE {ident(role)} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS "
            f"CONNECTION LIMIT {int(CONNECTION_LIMIT)} PASSWORD {literal(pw)}")
        created = True
    if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", db):
        await conn.execute(f"CREATE DATABASE {ident(db)} OWNER {ident(role)}")
    await conn.execute(f"REVOKE ALL ON DATABASE {ident(db)} FROM PUBLIC")
    await conn.execute(f"GRANT CONNECT ON DATABASE {ident(db)} TO {ident(role)}")
    await conn.execute(f"ALTER ROLE {ident(role)} SET statement_timeout = '{STATEMENT_TIMEOUT}'")
    return {"database": db, "role": role, "password": pw if created else None, "created": created}


async def rotate_password(conn, build_id: int, password: Optional[str] = None) -> str:
    pw = password or new_password()
    await conn.execute(f"ALTER ROLE {ident(role_name(build_id))} PASSWORD {literal(pw)}")
    return pw


async def _terminate(conn, role: str) -> int:
    rows = await conn.fetch(
        "SELECT pg_terminate_backend(pid) AS ok FROM pg_stat_activity WHERE usename = $1 AND pid <> pg_backend_pid()", role)
    return len(rows)


async def disable(conn, build_id: int) -> int:
    """Expiry switch: the role can no longer log in and its open connections are killed. Returns how many were killed."""
    role = role_name(build_id)
    await conn.execute(f"ALTER ROLE {ident(role)} NOLOGIN")
    return await _terminate(conn, role)


async def enable(conn, build_id: int) -> None:
    await conn.execute(f"ALTER ROLE {ident(role_name(build_id))} LOGIN")


async def drop(conn, build_id: int) -> None:
    """End of the grace period: the database and the role are removed for good."""
    role, db = role_name(build_id), db_name(build_id)
    if await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role):
        await conn.execute(f"ALTER ROLE {ident(role)} NOLOGIN")
    await _terminate(conn, role)
    await conn.execute(f"DROP DATABASE IF EXISTS {ident(db)} WITH (FORCE)")
    await conn.execute(f"DROP ROLE IF EXISTS {ident(role)}")


async def usage(conn, build_id: int) -> Optional[Dict]:
    """For monitoring: size, open connections, whether login is on. None if the bot has no database."""
    role, db = role_name(build_id), db_name(build_id)
    row = await conn.fetchrow(
        "SELECT pg_database_size(d.datname) AS size_bytes, r.rolcanlogin AS can_login, "
        "(SELECT count(*) FROM pg_stat_activity WHERE datname = d.datname) AS connections "
        "FROM pg_database d JOIN pg_roles r ON r.rolname = $2 WHERE d.datname = $1", db, role)
    if not row:
        return None
    out = dict(row)
    out["over_size_alert"] = out["size_bytes"] > SIZE_ALERT_BYTES
    return out

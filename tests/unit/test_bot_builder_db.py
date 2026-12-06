"""Phase 2 provisioner: the parts that need no server (names, quoting, guards, the SQL it sends)."""
import asyncio

import pytest

from modules import bot_builder_db as bdb


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_names_come_from_the_integer_id_only():
    assert bdb.db_name(42) == "bb_42" and bdb.role_name(42) == "bb_42_app"
    for bad in ("1; DROP DATABASE x", "42", 0, -3, 1.5, None, True):
        with pytest.raises(ValueError):
            bdb.db_name(bad)
        with pytest.raises(ValueError):
            bdb.role_name(bad)


def test_ident_and_literal_quote_safely():
    assert bdb.ident("bb_7_app") == '"bb_7_app"'
    for bad in ('x"; DROP', "Bad", "a b", "", None, "x-y"):
        with pytest.raises(ValueError):
            bdb.ident(bad)
    assert bdb.literal("it's") == "'it''s'"


def test_database_url_escapes_the_password_and_requires_tls():
    url = bdb.database_url("db.example.com", 5432, 9, "p@ss/w:rd#?")
    assert url == "postgresql://bb_9_app:p%40ss%2Fw%3Ard%23%3F@db.example.com:5432/bb_9?sslmode=require"


def test_passwords_are_random_and_long():
    a, b = bdb.new_password(), bdb.new_password()
    assert a != b and len(a) >= 40


def test_same_server_compares_host_and_port():
    assert bdb.same_server("postgresql://a:b@Host:5432/x", "postgresql://c:d@host/y")          # default port 5432
    assert not bdb.same_server("postgresql://a:b@host:5432/x", "postgresql://a:b@host:5433/x")
    assert not bdb.same_server("postgresql://a:b@one/x", "postgresql://a:b@two/x")


def test_admin_connection_refuses_the_main_database_server(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://main:pw@db.internal:5432/prime")
    with pytest.raises(RuntimeError, match="separate Postgres"):
        run(bdb.connect_admin("postgresql://admin:pw@DB.internal:5432/postgres"))
    monkeypatch.delenv("BUILT_BOTS_ADMIN_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="not set"):
        run(bdb.connect_admin())


class Rec:
    """A stand-in admin connection that records SQL; the role and database do not exist yet."""
    def __init__(self):
        self.sql = []

    async def fetchval(self, sql, *a): return None
    async def execute(self, sql, *a): self.sql.append(sql)
    async def fetch(self, sql, *a): return []


def test_provision_creates_a_locked_down_role_and_closes_public_access():
    rec = Rec()
    out = run(bdb.provision(rec, 7, password="pw"))
    assert out == {"database": "bb_7", "role": "bb_7_app", "password": "pw", "created": True}
    role_sql = rec.sql[0]
    for part in ("NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOREPLICATION", "CONNECTION LIMIT 10", "LOGIN"):
        assert part in role_sql
    joined = " ".join(rec.sql)
    assert 'CREATE DATABASE "bb_7" OWNER "bb_7_app"' in joined
    assert 'REVOKE ALL ON DATABASE "bb_7" FROM PUBLIC' in joined
    assert "statement_timeout" in joined


def test_a_bad_id_never_reaches_the_server():
    rec = Rec()
    with pytest.raises(ValueError):
        run(bdb.provision(rec, "7; DROP"))
    assert rec.sql == []


def test_disable_turns_login_off_before_killing_connections():
    rec = Rec()
    run(bdb.disable(rec, 7))
    assert rec.sql == ['ALTER ROLE "bb_7_app" NOLOGIN']

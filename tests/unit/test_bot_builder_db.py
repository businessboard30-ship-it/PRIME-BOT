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


def test_admin_url_falls_back_to_the_bots_own_database(monkeypatch):
    monkeypatch.delenv("BUILT_BOTS_ADMIN_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://main:pw@db.example.com:5432/prime")
    assert bdb.admin_url() == "postgresql://main:pw@db.example.com:5432/prime"
    assert bdb.admin_url("postgresql://x:y@other/z") == "postgresql://x:y@other/z"
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        run(bdb.connect_admin())


def test_public_endpoint_needs_no_setting_when_the_url_is_public(monkeypatch):
    for k in ("BUILT_BOTS_ADMIN_DATABASE_URL", "RAILWAY_TCP_PROXY_DOMAIN", "RAILWAY_TCP_PROXY_PORT", "DATABASE_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    env = {}.get
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@roundhouse.proxy.rlwy.net:41234/railway")
    assert bdb.public_endpoint(env=env) == ("roundhouse.proxy.rlwy.net", 41234)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@postgres.railway.internal:5432/railway")
    monkeypatch.setenv("RAILWAY_TCP_PROXY_DOMAIN", "x.proxy.rlwy.net"); monkeypatch.setenv("RAILWAY_TCP_PROXY_PORT", "999")
    assert bdb.public_endpoint(env=env) == ("x.proxy.rlwy.net", 999)
    monkeypatch.delenv("RAILWAY_TCP_PROXY_DOMAIN")
    monkeypatch.setenv("DATABASE_PUBLIC_URL", "postgresql://u:p@pub.rlwy.net:7777/railway")
    assert bdb.public_endpoint(env=env) == ("pub.rlwy.net", 7777)
    monkeypatch.delenv("DATABASE_PUBLIC_URL")
    with pytest.raises(RuntimeError, match="public address"):
        bdb.public_endpoint(env=env)
    assert bdb.public_endpoint(env={"BUILT_BOTS_PUBLIC_HOST": "h.example", "BUILT_BOTS_PUBLIC_PORT": "6543"}.get) == ("h.example", 6543)


def test_harden_instance_grants_the_admin_then_closes_public_connect_everywhere_else():
    class H(Rec):
        async def fetch(self, sql, *a): return [{"datname": "railway"}, {"datname": "app db"}]
    h = H()
    run(bdb.harden_instance(h))
    joined = "\n".join(h.sql)
    for name in ("railway", "app db", "postgres", "template1"):
        assert f'GRANT CONNECT ON DATABASE "{name}" TO CURRENT_USER' in joined
        assert f'REVOKE CONNECT ON DATABASE "{name}" FROM PUBLIC' in joined
        assert joined.index(f'GRANT CONNECT ON DATABASE "{name}"') < joined.index(f'REVOKE CONNECT ON DATABASE "{name}"')
    assert "bb_" not in joined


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

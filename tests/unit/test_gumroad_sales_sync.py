"""Gumroad sales ledger (modules/gumroad_sales_sync.py): normalising, paging/retries, matching rules, refund safety.
The DB is faked (no Postgres here); the SQL itself is exercised in production on first run."""
import asyncio
import logging
from types import SimpleNamespace

import pytest

from modules import gumroad_sales_sync as gss

SECRET = "tok_SECRET_123"


def run(c):
    return asyncio.run(c)


async def nosleep(_):
    return None


API_SALE = {"id": "S1", "email": "Buyer@Example.com ", "product_id": "P1", "product_name": "Premium", "price": 500, "currency": "usd",
            "created_at": "2025-03-01T10:00:00Z", "refunded": False, "partially_refunded": False, "chargedback": False,
            "url_params": {"reference": "REF1"}, "test": False}


# ── normalising ──────────────────────────────────────────────────────────
def test_api_sale_is_normalised_with_all_the_wanted_fields():
    r = gss.normalise_sale(API_SALE, verified=True)
    assert (r["sale_id"], r["reference"], r["email"], r["amount_cents"], r["currency"]) == ("S1", "REF1", "buyer@example.com", 500, "USD")
    assert r["product_name"] == "Premium" and r["sold_at"].year == 2025 and r["verified"] and not r["refunded"]


def test_webhook_fields_and_refund_flags_are_understood():
    r = gss.normalise_sale({"sale_id": "S2", "price": "1000", "refunded": "true", "url_params[reference]": "R2", "test": "false"}, verified=False)
    assert r["sale_id"] == "S2" and r["reference"] == "R2" and r["refunded"] and not r["verified"] and r["amount_cents"] == 1000
    assert gss.normalise_sale({"price": 5}, verified=True) is None                       # no sale id: unusable
    assert gss.normalise_sale({"id": "S3", "chargedback": True}, verified=True)["chargebacked"]


def test_only_an_api_verified_real_refund_can_revoke():
    base = dict(refunded=True, chargebacked=False, is_test=False, verified=True)
    assert gss.should_revoke(base) and gss.should_revoke({**base, "refunded": False, "chargebacked": True})
    assert not gss.should_revoke({**base, "verified": False})            # a ping alone never revokes
    assert not gss.should_revoke({**base, "is_test": True})
    assert not gss.should_revoke({**base, "refunded": False})


# ── API paging / retries ─────────────────────────────────────────────────
class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status, self._b, self.headers = status, body, headers or {}

    async def json(self, content_type=None):
        return self._b

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None):
        self.calls.append((url, dict(params or {})))
        return self.responses.pop(0)

    async def close(self):
        pass


def with_token(monkeypatch):
    monkeypatch.setattr(gss.config, "GUMROAD_ACCESS_TOKEN", SECRET, raising=False)


def test_all_pages_are_followed_and_a_429_is_retried(monkeypatch):
    with_token(monkeypatch)
    s = FakeSession([Resp(200, {"success": True, "sales": [{"id": "1"}], "next_page_key": "k2"}),
                     Resp(429, headers={"Retry-After": "1"}),
                     Resp(200, {"success": True, "sales": [{"id": "2"}], "next_page_key": "k3"}),
                     Resp(200, {"success": True, "sales": [{"id": "3"}]})])
    sales, complete = run(gss.fetch_sales(session=s, sleep=nosleep))
    assert [x["id"] for x in sales] == ["1", "2", "3"] and complete
    assert [c[1].get("page_key") for c in s.calls] == [None, "k2", "k2", "k3"]
    assert all("after" not in c[1] for c in s.calls)                      # whole history: no date filter


def test_a_page_that_keeps_failing_marks_the_import_incomplete(monkeypatch):
    with_token(monkeypatch)
    s = FakeSession([Resp(200, {"success": True, "sales": [{"id": "1"}], "next_page_key": "k2"})] + [Resp(500)] * gss.MAX_RETRIES)
    sales, complete = run(gss.fetch_sales(session=s, sleep=nosleep))
    assert [x["id"] for x in sales] == ["1"] and not complete


def test_a_bad_token_is_not_retried_and_nothing_is_fetched_without_one(monkeypatch):
    with_token(monkeypatch)
    s = FakeSession([Resp(401)])
    assert run(gss.fetch_sales(session=s, sleep=nosleep)) == ([], False) and len(s.calls) == 1
    monkeypatch.setattr(gss.config, "GUMROAD_ACCESS_TOKEN", "", raising=False)
    assert run(gss.fetch_sales(session=FakeSession([]), sleep=nosleep)) == ([], False)


def test_the_token_never_reaches_the_logs(monkeypatch, caplog):
    with_token(monkeypatch)
    caplog.set_level(logging.DEBUG)
    run(gss.fetch_sales(session=FakeSession([Resp(401)]), sleep=nosleep))
    run(gss.fetch_sales(session=FakeSession([Resp(500)] * gss.MAX_RETRIES), sleep=nosleep))
    assert SECRET not in caplog.text


def test_incremental_fetch_sends_the_date_filter(monkeypatch):
    with_token(monkeypatch)
    s = FakeSession([Resp(200, {"success": True, "sales": []})])
    run(gss.fetch_sales("2026-01-01", session=s, sleep=nosleep))
    assert s.calls[0][1]["after"] == "2026-01-01"


# ── apply_sale: dedupe, matching, refunds ────────────────────────────────
class FakeConn:
    def __init__(self):
        self.rows = {}
        self.updates = []

    async def fetchrow(self, sql, *a):
        return self.rows.get(a[0])

    async def execute(self, sql, *a):
        self.updates.append((sql.split("SET")[1].split("=")[0].strip(), a))
        r = self.rows[a[0]]
        if "matched_user_id" in sql:
            r.update(matched_user_id=a[1], matched_payment_id=a[2], match_method=a[3])
        elif "action=$2" in sql:
            r["action"] = a[1]
            if a[1] == "premium_revoked":
                r["revoked_at"] = "now"


@pytest.fixture
def env(monkeypatch):
    conn = FakeConn()
    gss._ready = True
    state = SimpleNamespace(match=(None, None, None), revokes=[])

    async def upsert(c, row):
        new = row["sale_id"] not in c.rows
        old = c.rows.get(row["sale_id"], {"matched_user_id": None, "matched_payment_id": None, "match_method": None, "action": None, "revoked_at": None})
        merged = {**row, **{k: old[k] for k in ("matched_user_id", "matched_payment_id", "match_method", "action", "revoked_at")}}
        for k in ("refunded", "chargebacked", "verified"):
            merged[k] = bool(old.get(k)) or row[k]                          # forward only, like the SQL
        c.rows[row["sale_id"]] = merged
        return {"inserted": new}

    async def match(c, sale):
        return state.match

    async def revoke(c, sale):
        state.revokes.append(sale["sale_id"])
        return "premium_revoked"
    monkeypatch.setattr(gss, "upsert_sale", upsert)
    monkeypatch.setattr(gss, "match_sale", match)
    monkeypatch.setattr(gss, "_revoke_for", revoke)
    return conn, state


def test_the_same_sale_twice_is_one_row_and_one_import(env):
    conn, _ = env
    row = gss.normalise_sale(API_SALE, verified=True)
    first, second = run(gss.apply_sale(conn, row)), run(gss.apply_sale(conn, row))
    assert first["inserted"] and not second["inserted"] and len(conn.rows) == 1


def test_a_matched_sale_records_user_and_method_and_is_not_rematched(env):
    conn, st = env
    st.match = (42, 7, "reference")
    r = run(gss.apply_sale(conn, gss.normalise_sale(API_SALE, verified=True)))
    assert r["matched"] and conn.rows["S1"]["matched_user_id"] == 42 and conn.rows["S1"]["match_method"] == "reference"
    st.match = (99, None, "email_history")                                     # a later guess must not overwrite it
    run(gss.apply_sale(conn, gss.normalise_sale(API_SALE, verified=True)))
    assert conn.rows["S1"]["matched_user_id"] == 42


def test_an_unmatched_sale_is_stored_and_reported_unmatched(env):
    conn, _ = env
    r = run(gss.apply_sale(conn, gss.normalise_sale(API_SALE, verified=True)))
    assert not r["matched"] and conn.rows["S1"]["matched_user_id"] is None


def test_refund_revokes_once_and_only_when_verified(env):
    conn, st = env
    st.match = (42, 7, "reference")
    paid = dict(API_SALE)
    run(gss.apply_sale(conn, gss.normalise_sale(paid, verified=True)))
    refunded = {**paid, "refunded": True}
    run(gss.apply_sale(conn, gss.normalise_sale(refunded, verified=True)))
    run(gss.apply_sale(conn, gss.normalise_sale(refunded, verified=True)))
    assert st.revokes == ["S1"] and conn.rows["S1"]["action"] == "premium_revoked"


def test_an_unverified_refund_ping_never_revokes(env):
    conn, st = env
    st.match = (42, 7, "reference")
    run(gss.apply_sale(conn, gss.normalise_sale({**API_SALE, "refunded": True}, verified=False)))
    assert st.revokes == []


def test_a_refund_can_never_be_undone_by_a_stale_import(env):
    conn, _ = env
    run(gss.apply_sale(conn, gss.normalise_sale({**API_SALE, "refunded": True}, verified=True)))
    run(gss.apply_sale(conn, gss.normalise_sale(API_SALE, verified=True)))     # older, un-refunded copy arrives later
    assert conn.rows["S1"]["refunded"]


def test_test_sales_are_never_matched_or_revoked(env):
    conn, st = env
    st.match = (42, 7, "reference")
    r = run(gss.apply_sale(conn, gss.normalise_sale({**API_SALE, "test": True, "refunded": True}, verified=True)))
    assert r["is_test"] and not r["matched"] and st.revokes == []


# ── sync_sales counts ────────────────────────────────────────────────────
def test_sync_reports_imported_matched_unmatched_and_survives_a_bad_row(monkeypatch):
    class Pool:
        def acquire(self):
            return self

        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False

    async def pool():
        return Pool()

    async def apply(conn, row):
        if row["sale_id"] == "boom":
            raise RuntimeError("db down")
        return {"inserted": row["sale_id"] != "old", "matched": row["sale_id"] in ("a", "old"), "action": None, "is_test": row["sale_id"] == "t"}
    monkeypatch.setattr(gss, "_pool", pool)
    monkeypatch.setattr(gss, "apply_sale", apply)
    sales = [{"id": i} for i in ("a", "b", "old", "t", "boom")] + [{"price": 1}]
    out = run(gss.sync_sales(sales=sales, complete=True))
    assert out["fetched"] == 6 and out["imported_new"] == 3 and out["already_had"] == 1
    assert (out["matched"], out["unmatched"], out["test_skipped"], out["bad_rows"]) == (2, 1, 1, 2)

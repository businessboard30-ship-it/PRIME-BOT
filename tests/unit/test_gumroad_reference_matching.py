"""Historical Gumroad sales matching by the Discord id inside the checkout reference.
The DB is faked in memory; the rules (and the 'never activates anything' guarantee) are what is under test."""
import asyncio

import pytest

from modules import gumroad_sales_sync as gss

U1, U2 = 123456789012345678, 223456789012345678
REF1 = f"gum_premium_{U1}_a1b2c3d4"


def run(c):
    return asyncio.run(c)


# ── parsing: valid ───────────────────────────────────────────────────────
@pytest.mark.parametrize("ref,ptype", [
    (REF1, "premium"),
    (f"gum_premium_plus_{U1}_0123abcd", "premium_plus"),
    (f"gum_premium_yearly_{U1}_ffffffff", "premium_yearly"),
    (f"gum_ad_placement_{U1}_a1b2c3d4_ad42", "ad_placement"),
    (f"  {REF1}\n", "premium"),                       # surrounding whitespace from a form field is harmless
])
def test_valid_references_yield_type_and_discord_id(ref, ptype):
    assert gss.parse_reference(ref) == (ptype, U1)


# ── parsing: malformed ───────────────────────────────────────────────────
@pytest.mark.parametrize("ref", [
    None, "", 12345, b"gum_premium_1", "REF1", "gum_premium", "gum_premium_x_a1b2c3d4",
    f"premium_{U1}_a1b2c3d4",                          # no gum_ prefix
    f"gum_premium_{U1}",                               # no random code
    f"gum_premium_{U1}_a1b2c3d",                       # code too short
    f"gum_premium_{U1}_a1b2c3d4e",                     # code too long
    f"gum_premium_{U1}_A1B2C3D4",                      # bot only makes lowercase hex
    f"gum_premium_{U1}_zzzzzzzz",                      # not hex
    f"gum_premium_{U1}_a1b2c3d4_extra",                # unexpected tail
    f"gum_premium_{U1}_a1b2c3d4_ad9",                  # ad tail is only valid for ad_placement
    f"gum_premium_{U1}_{U2}_a1b2c3d4",                 # two ids: ambiguous
    f"gum_Premium_{U1}_a1b2c3d4",                      # type must be lowercase letters
    f"gum_pre1mium_{U1}_a1b2c3d4",
    f"gum_renew_{U1}_a1b2c3d4",                        # renewals carry a Gumroad id, never a Discord id
])
def test_malformed_references_are_rejected(ref):
    assert gss.parse_reference(ref) is None


# ── invalid Discord ids ──────────────────────────────────────────────────
@pytest.mark.parametrize("bad", [
    "1234567890123456",                                # 16 digits
    "123456789012345678901",                           # 21 digits
    "9223372036854775807",                             # fits int64 but its timestamp is in the year 2084
    "99999999999999999999",                            # larger than a signed 64-bit id
    "0000000000000000000",                             # zero
    "１２３４５６７８９０１２３４５６７８",                       # non-ASCII digits
    "12345678901234567a",
])
def test_invalid_discord_ids_are_rejected(bad):
    assert not gss.is_valid_discord_id(bad)
    assert gss.parse_reference(f"gum_premium_{bad}_a1b2c3d4") is None


def test_valid_discord_ids_are_accepted():
    assert gss.is_valid_discord_id(U1) and gss.is_valid_discord_id(str(U2)) and gss.is_valid_discord_id(1559241668518088758)


# ── fake database ────────────────────────────────────────────────────────
class Db:
    def __init__(self, sales=(), logs=()):
        self.sales = {s["sale_id"]: {"matched_user_id": None, "matched_payment_id": None, "match_method": None, "is_test": False,
                                     "refunded": False, "chargebacked": False, "action": None, "reference": None, "email": None, **s}
                      for s in sales}
        self.logs = list(logs)
        self.executed = []

    async def fetchrow(self, sql, *a):
        if "FROM payment_logs WHERE paystack_reference" in sql:
            return next((l for l in self.logs if l["paystack_reference"] == a[0] and l.get("provider", "gumroad") == "gumroad"), None)
        raise AssertionError("unexpected fetchrow: " + sql)

    async def fetch(self, sql, *a):
        if "WHERE reference = $1 AND matched_user_id IS NOT NULL" in sql:
            ids = {r["matched_user_id"] for r in self.sales.values()
                   if r["reference"] == a[0] and r["matched_user_id"] is not None and r["sale_id"] != a[1]}
            return [{"matched_user_id": i} for i in ids]
        if "lower(email) = $1" in sql:
            ids = {r["matched_user_id"] for r in self.sales.values()
                   if (r["email"] or "").lower() == a[0] and r["matched_user_id"] is not None and r["match_method"] == "reference"}
            return [{"matched_user_id": i} for i in ids]
        if "matched_user_id IS NULL AND NOT is_test" in sql:
            return [dict(r) for r in self.sales.values() if r["matched_user_id"] is None and not r["is_test"]][: a[0]]
        raise AssertionError("unexpected fetch: " + sql)

    async def execute(self, sql, *a):
        self.executed.append(sql)
        assert sql.lstrip().startswith("UPDATE gumroad_sales"), "rematch may only write to gumroad_sales"
        assert "refunded" not in sql and "action" not in sql and "is_test" not in sql.split("WHERE")[0]
        r = self.sales[a[0]]
        if r["matched_user_id"] is not None:           # the SQL guard: never overwrite an owner
            return "UPDATE 0"
        r.update(matched_user_id=a[1], matched_payment_id=a[2], match_method=a[3])
        return "UPDATE 1"


class Pool:
    def __init__(self, db):
        self.db = db

    def acquire(self):
        return self

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def mk(monkeypatch):
    gss._ready = True

    def make(sales=(), logs=()):
        db = Db(sales, logs)

        async def pool():
            return Pool(db)
        monkeypatch.setattr(gss, "_pool", pool)
        return db
    return make


# ── matching rules ───────────────────────────────────────────────────────
def test_exact_payment_log_match_is_preserved(mk):
    db = mk(logs=[{"payment_id": 7, "user_id": U1, "paystack_reference": REF1, "provider": "gumroad"}])
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": REF1})) == (U1, 7, "reference")


def test_exact_match_works_for_old_reference_formats_with_no_embedded_id(mk):
    db = mk(logs=[{"payment_id": 9, "user_id": U2, "paystack_reference": "gum_renew_ABC123", "provider": "gumroad"}])
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": "gum_renew_ABC123"})) == (U2, 9, "reference")


def test_missing_payment_log_uses_the_id_in_the_reference(mk):
    db = mk()
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": REF1, "email": "x@y.z"})) == (U1, None, "reference_user_id")


def test_payment_log_disagreeing_with_the_embedded_id_is_a_conflict_and_stays_unmatched(mk):
    db = mk(logs=[{"payment_id": 7, "user_id": U2, "paystack_reference": REF1, "provider": "gumroad"}])
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": REF1})) == (None, None, None)


def test_same_reference_already_owned_by_another_user_is_a_conflict(mk):
    db = mk(sales=[{"sale_id": "OLD", "reference": REF1, "matched_user_id": U2, "match_method": "reference"}])
    assert run(gss.match_sale(db, {"sale_id": "NEW", "reference": REF1})) == (None, None, None)


def test_same_reference_already_owned_by_the_same_user_is_fine(mk):
    db = mk(sales=[{"sale_id": "OLD", "reference": REF1, "matched_user_id": U1, "match_method": "reference"}])
    assert run(gss.match_sale(db, {"sale_id": "NEW", "reference": REF1})) == (U1, None, "reference_user_id")


@pytest.mark.parametrize("ref", ["garbage", f"gum_premium_1234_a1b2c3d4", f"gum_premium_{U1}_NOTHEX00", f"gum_renew_{U1}_a1b2c3d4"])
def test_a_bad_reference_never_falls_back_to_email(mk, ref):
    db = mk(sales=[{"sale_id": "H", "reference": REF1, "email": "buyer@x.com", "matched_user_id": U1, "match_method": "reference"}])
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": ref, "email": "buyer@x.com"})) == (None, None, None)


def test_email_history_still_works_only_when_there_is_no_reference_at_all(mk):
    db = mk(sales=[{"sale_id": "H", "reference": REF1, "email": "buyer@x.com", "matched_user_id": U1, "match_method": "reference"}])
    assert run(gss.match_sale(db, {"sale_id": "S", "reference": None, "email": "buyer@x.com"})) == (U1, None, "email_history")


# ── reconciliation of previously unmatched sales ─────────────────────────
def _unmatched(n):
    return [{"sale_id": f"S{i}", "reference": f"gum_premium_{U1 + i}_a1b2c3d{i % 10}"} for i in range(n)]


def test_previously_unmatched_sales_become_matched(mk):
    db = mk(sales=_unmatched(23))
    out = run(gss.rematch_unmatched())
    assert out["checked"] == 23 and out["matched"] == 23 and out["by_reference_user_id"] == 23 and out["still_unmatched"] == 0
    assert all(r["match_method"] == "reference_user_id" and r["matched_payment_id"] is None for r in db.sales.values())
    assert db.sales["S3"]["matched_user_id"] == U1 + 3


def test_rematch_is_idempotent_and_duplicate_runs_change_nothing(mk):
    db = mk(sales=_unmatched(5))
    run(gss.rematch_unmatched())
    first = {k: dict(v) for k, v in db.sales.items()}
    n_exec = len(db.executed)
    again = run(gss.rematch_unmatched())
    assert again["checked"] == 0 and again["matched"] == 0 and len(db.executed) == n_exec and db.sales == first


def test_existing_owner_is_never_overwritten(mk):
    db = mk(sales=[{"sale_id": "S", "reference": REF1, "matched_user_id": U2, "match_method": "reference", "matched_payment_id": 3}])
    out = run(gss.rematch_unmatched())
    assert out["checked"] == 0 and db.sales["S"]["matched_user_id"] == U2 and db.sales["S"]["matched_payment_id"] == 3


def test_a_lost_race_is_left_alone(mk):
    db = mk(sales=[{"sale_id": "S", "reference": REF1}])
    real_fetch = db.fetch

    async def fetch(sql, *a):
        rows = await real_fetch(sql, *a)
        if "NOT is_test" in sql:                      # another worker matches it between our read and our write
            db.sales["S"].update(matched_user_id=U2, match_method="reference")
        return rows
    db.fetch = fetch
    out = run(gss.rematch_unmatched())
    assert out["matched"] == 0 and db.sales["S"]["matched_user_id"] == U2


def test_conflicting_and_malformed_rows_stay_unmatched_while_good_ones_match(mk):
    db = mk(sales=[
        {"sale_id": "good", "reference": REF1},
        {"sale_id": "bad_id", "reference": "gum_premium_1234_a1b2c3d4"},
        {"sale_id": "no_ref", "reference": None},
        {"sale_id": "owned", "reference": f"gum_premium_{U2}_a1b2c3d4", "matched_user_id": U1, "match_method": "reference"},
        {"sale_id": "dup", "reference": f"gum_premium_{U2}_a1b2c3d4"},          # same reference owned by another user
    ])
    out = run(gss.rematch_unmatched())
    assert db.sales["good"]["matched_user_id"] == U1
    assert db.sales["bad_id"]["matched_user_id"] is None and db.sales["no_ref"]["matched_user_id"] is None
    assert db.sales["dup"]["matched_user_id"] is None and db.sales["owned"]["matched_user_id"] == U1
    assert out["matched"] == 1 and out["still_unmatched"] == 3


def test_refunded_disputed_and_test_classifications_are_preserved(mk):
    db = mk(sales=[
        {"sale_id": "ref", "reference": REF1, "refunded": True, "action": "refund_unmatched"},
        {"sale_id": "cb", "reference": f"gum_premium_{U2}_a1b2c3d4", "chargebacked": True},
        {"sale_id": "t", "reference": f"gum_premium_{U2}_b1b2c3d4", "is_test": True},
    ])
    run(gss.rematch_unmatched())
    assert db.sales["ref"]["matched_user_id"] == U1 and db.sales["ref"]["refunded"] and db.sales["ref"]["action"] == "refund_unmatched"
    assert db.sales["cb"]["matched_user_id"] == U2 and db.sales["cb"]["chargebacked"]
    assert db.sales["t"]["matched_user_id"] is None and db.sales["t"]["is_test"]        # test sales are never matched


# ── no activation, ever ──────────────────────────────────────────────────
def test_matching_old_sales_never_activates_or_revokes_anything(mk, monkeypatch):
    import gumroad_payments
    from modules import admin_controls
    called = []
    monkeypatch.setattr(admin_controls, "revoke_premium", lambda *a, **k: called.append(("revoke", a)), raising=False)
    for name in ("process_gumroad_ping", "_process_gumroad_ping_inner", "_try_auto_apply", "_hold_for_server_choice"):
        if hasattr(gumroad_payments, name):
            monkeypatch.setattr(gumroad_payments, name, lambda *a, **k: called.append(name))
    db = mk(sales=_unmatched(3) + [{"sale_id": "rf", "reference": REF1, "refunded": True}])
    run(gss.rematch_unmatched())
    assert called == []
    assert all(sql.lstrip().startswith("UPDATE gumroad_sales") for sql in db.executed)      # nothing written to payment_logs or settings


def test_apply_sale_matching_by_reference_never_revokes_or_activates_a_refunded_sale(mk, monkeypatch):
    """A refunded sale matched only by reference has no payment id, so the revoke path ends in a manual-review label."""
    db = mk()
    revokes = []

    async def revoke(*a, **k):
        revokes.append(a)
    from modules import admin_controls
    monkeypatch.setattr(admin_controls, "revoke_premium", revoke, raising=False)

    class C(Db):
        async def fetchrow(self, sql, *a):
            if "FROM gumroad_sales WHERE sale_id" in sql:
                return self.sales.get(a[0])
            return await super().fetchrow(sql, *a)
    c = C()
    c.sales["S"] = {"sale_id": "S", "reference": REF1, "email": None, "matched_user_id": None, "matched_payment_id": None,
                    "match_method": None, "is_test": False, "refunded": True, "chargebacked": False, "verified": True,
                    "action": None, "revoked_at": None}

    async def upsert(conn, row):
        return {"inserted": False}
    monkeypatch.setattr(gss, "upsert_sale", upsert)
    row = gss.normalise_sale({"id": "S", "refunded": True, "url_params": {"reference": REF1}}, verified=True)

    async def execute(sql, *a):
        if "action=$2" in sql:
            c.sales["S"]["action"] = a[1]
            return "UPDATE 1"
        return await Db.execute(c, sql, *a)
    c.execute = execute
    res = run(gss.apply_sale(c, row))
    assert res["matched"] and c.sales["S"]["match_method"] == "reference_user_id"
    assert c.sales["S"]["action"] == "refund_unmatched" and revokes == []

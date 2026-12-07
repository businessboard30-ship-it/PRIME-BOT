"""Owner Built bots screen: flags, no secrets listed, the writes go through the owner contract (typed confirm + step-up)."""
import asyncio
from datetime import datetime, timedelta, timezone

from api import dash, dash_owner_builds as OB
from modules import bot_builder as bb

NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)


def row(**kw):
    base = {"id": 3, "owner_user_id": 6, "status": "paid", "functions": ["music"], "bot_name": "X", "db_mode": "managed", "provider": "gumroad",
            "provider_ref": "REF1", "paid_at": NOW - timedelta(hours=9), "activate_by": NOW - timedelta(hours=3), "expires_at": NOW + timedelta(days=700),
            "activation_attempts": 1, "last_error": None, "license_key": "LK", "database_url": "postgres://secret"}
    base.update(kw)
    return base


def test_flags_say_what_needs_the_owner():
    assert OB.flags(row(), NOW) == ["Late: past the 6-hour target"]
    assert OB.flags(row(activation_attempts=8), NOW) == ["Gave up: fix the cause, then press Retry"]
    assert "refund" not in " ".join(OB.flags(row(activation_attempts=8), NOW)).lower()
    assert OB.flags(row(paid_at=NOW - timedelta(days=3)), NOW) == ["Past 2 days: deliver this one first"]
    assert OB.flags(row(status="active", expires_at=NOW + timedelta(days=10)), NOW) == ["Expires within 30 days"]
    assert OB.flags(row(status="active", activate_by=None), NOW) == []
    assert OB.flags(row(activate_by=NOW + timedelta(hours=1)), NOW) == []


def test_rows_carry_the_payment_reference_but_no_secrets():
    r = OB._row(row(status="active", repo_url="https://github.com/o/r"), NOW)
    text = repr(r)
    assert "REF1" in text and "LK" not in text and "postgres://secret" not in text
    assert r["can_switch_db"] and not r["can_retry"]
    assert OB._row(row(db_mode="own", status="active"), NOW)["can_switch_db"] is False
    assert OB._row(row(), NOW)["can_retry"] is True


def test_writes_need_a_valid_order_and_typed_confirmation():
    loop = asyncio.new_event_loop()
    assert "_error" in loop.run_until_complete(OB.prep_build_retry({}, {"order": "x"}))
    p = loop.run_until_complete(OB.prep_build_retry({}, {"order": "3"}))
    assert p["confirm"] == "RETRY" and p["fresh"] and p["target"] == "build:3"
    off = loop.run_until_complete(OB.prep_build_db({}, {"order": "3", "enable": False}))
    on = loop.run_until_complete(OB.prep_build_db({}, {"order": "3", "enable": True}))
    assert off["confirm"] == "DISABLE" and on["confirm"] == "ENABLE" and off["fresh"]


def test_registered_in_the_owner_merge_under_servers():
    routes, writes = dash._merged("ROUTES"), dash._merged("WRITES")
    assert routes["owner_builds"][0] == "servers"
    assert writes["owner_build_retry"][0] == writes["owner_build_db"][0] == "servers"

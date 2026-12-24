from datetime import datetime, timedelta, timezone

from modules import payment_restore as pr

UID = 123456789012345678
NOW = datetime(2026, 12, 24, tzinfo=timezone.utc)


def sale(sid, days_ago, ptype="premium", sub=None, ref=True, **kw):
    return {"sale_id": sid, "reference": f"gum_{ptype}_{UID}_0000000a" if ref else None, "subscription_id": sub,
            "sold_at": NOW - timedelta(days=days_ago), "amount_cents": 299, "verified": True, "is_test": False,
            "refunded": False, "chargebacked": False, "partially_refunded": False, **kw}


def run(sales, owned, assigned=None):
    return pr.plan(pr.purchases(sales)[0], {UID: owned}, assigned or {}, NOW)


def test_expiry_counts_from_the_original_date():
    item, = run([sale("a", 20)], [(1, None)])
    assert item["status"] == "ready" and item["expires"] == NOW + timedelta(days=pr.config.PREMIUM_DAYS - 20)


def test_renewal_without_reference_extends_and_old_sale_expires():
    item, = run([sale("a", 40, sub="s"), sale("b", 7, sub="s", ref=False)], [(1, None)])
    assert item["status"] == "ready" and len(item["buys"]) == 2
    assert len({b["log_reference"] for b in item["buys"]}) == 2
    assert run([sale("a", 90)], [(1, None)])[0]["status"] == "expired"


def test_several_servers_wait_for_the_owner():
    assert run([sale("a", 1)], [(1, None), (2, None)])[0]["status"] == "needs_server"
    ref = sale("a", 1)["reference"]
    assert run([sale("a", 1)], [(1, None), (2, None)], {ref: (2, None)})[0]["target"] == (2, None)


def test_refunds_are_ignored():
    assert run([sale("a", 1, refunded=True)], [(1, None)]) == []


def test_level_pass_gives_the_card_without_a_server_and_the_boost_with_one():
    items = {i["kind"]: i for i in run([sale("a", 1, "level_pass")], [])}
    assert items["user"]["status"] == "ready" and items["xp"]["status"] == "needs_server"
    assert items["user"]["expires"] == NOW + timedelta(days=pr.config.LEVEL_PASS_CARD_DAYS - 1)


def test_user_plan_needs_no_server_and_ads_are_listed():
    assert run([sale("a", 1, "dev_monthly")], [])[0]["status"] == "ready"
    assert run([sale("a", 1, "bot_builder")], [])[0]["status"] == "follow_up"


def test_done_payments_are_not_granted_again():
    s = [sale("a", 1)]
    ref = s[0]["reference"]
    assert pr.mark_done(run(s, [(1, None)]), {(ref, "premium")}, {ref})[0]["status"] == "restored"
    assert pr.mark_done(run(s, [(1, None)]), set(), {ref})[0]["status"] == "restored"   # the webhook handled it
    assert pr.mark_done(run(s, [(1, None)]), set(), set())[0]["status"] == "ready"


def test_same_server_on_main_and_clone_is_not_two_servers():
    assert run([sale("a", 1)], [(1, 3), (1, None)])[0]["target"] == (1, None)

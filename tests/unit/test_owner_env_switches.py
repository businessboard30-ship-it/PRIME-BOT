import asyncio

from modules import owner_env as oe
from api import dash_owner_env as de


def test_every_yes_no_switch_has_a_default_and_lives_in_a_switch_group():
    bools = [x for x in oe.SPECS if x.kind == "bool"]
    assert len(bools) >= 15
    for x in bools:
        assert x.name in oe.BOOL_DEFAULTS, x.name
    in_group = {x.name for g in ("Switches (yes/no)", "Switches (safety and data)") for x in oe.group_specs(g)}
    assert {x.name for x in bools if x.name != "GATEWAY_STRICT"} == in_group
    assert oe.GROUPS[0] == "Switches (yes/no)"
    assert len({x.name for x in oe.SPECS}) == len(oe.SPECS)          # no variable listed twice


def test_yes_no_words_are_saved_as_1_or_0():
    spec = oe.BY_NAME["LEVELUP_PAYMENTS_ENABLED"]
    assert oe.clean(spec, "Yes") == (True, "1") and oe.clean(spec, "off") == (True, "0")
    assert oe.clean(spec, "maybe")[0] is False


def test_switches_that_are_read_when_used_apply_without_a_restart():
    assert {"DUPLICATE_ALERT_DM", "OWNER_ENV_AUTO_RESTART"} <= oe.LIVE
    assert "CHIEF_SEAT_PURCHASE_ENABLED" not in oe.LIVE


def test_env_list_reports_on_off_and_default(monkeypatch):
    async def load_all(): return {"LEVELUP_PAYMENTS_ENABLED": "1", "SLEEP_LOG": "0"}
    monkeypatch.setattr(oe, "load_all", load_all)
    async def history(n): return []
    monkeypatch.setattr(oe, "history", history)
    monkeypatch.delenv("CHIEF_SEAT_PURCHASE_ENABLED", raising=False)
    out = asyncio.new_event_loop().run_until_complete(de.env_list(lambda k: None))
    items = {i["name"]: i for g in out["groups"] for i in g["items"]}
    assert items["LEVELUP_PAYMENTS_ENABLED"]["on"] is True and items["LEVELUP_PAYMENTS_ENABLED"]["default_on"] is False
    assert items["SLEEP_LOG"]["on"] is False and items["SLEEP_LOG"]["default_on"] is True
    assert items["CHIEF_SEAT_PURCHASE_ENABLED"]["on"] is True          # nothing set: the default applies

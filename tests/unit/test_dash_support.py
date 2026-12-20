"""Owner Support Access: rules that need no database. The route-classification test is the important one: support mode is
deny-by-default, and this fails the moment someone adds a dashboard route without deciding whether support mode may use it."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from api import dash, dash_support as ds
from modules import support_access_store as st

NOW = datetime.now(timezone.utc)


def _literal_actions():
    src = Path(dash.__file__).read_text()
    core = src[src.index("async def _route_core"):src.index("async def _route(")]
    found = set(re.findall(r'action == "([a-z_]+)"', core))
    for grp in re.findall(r'action (?:in|not in) \(([^)]*)\)', core):
        found |= set(re.findall(r'"([a-z_]+)"', grp))
    return found


def test_every_dashboard_route_is_classified_for_support_mode():
    from api import dash_server
    known = (ds.SUPPORT_GET | ds.SUPPORT_POST | ds.SUPPORT_REVIEWED_DENIED | ds.CUSTOMER_ACTIONS | ds.OWNER_GET | ds.OWNER_POST
             | set(dash_server.HANDLERS)
             | {"login", "schema", "me", "logout", "dev_stepup", "owner_stepup", "owner_signout_all", "owner_audit", "member_stepup"})
    unclassified = {a for a in _literal_actions() | set(dash_server.HANDLERS) if a not in known}
    assert not unclassified, f"decide whether owner support mode may use these routes (api/dash_support.py): {sorted(unclassified)}"


def test_member_owner_and_dev_routes_are_never_allowed_in_support_mode():
    allowed = ds.SUPPORT_GET | ds.SUPPORT_POST
    every = set(dash._member_routes()) | set(dash._member_writes()) | set(dash._owner_routes()) | set(dash._owner_writes())
    assert not (allowed & every), sorted(allowed & every)
    assert not any(a.startswith(("owner_", "member_", "dev_", "friend_", "message_", "support_status", "support_request", "support_consent", "support_revoke")) for a in allowed)


def test_allowlist_excludes_member_data_money_and_punishments():
    for bad in ("tickets", "ticket_messages", "moderation", "application_submissions", "raid_action", "warn_remove", "warn_add", "timeout_set",
                "checkout", "billing", "audit", "dropbox", "xp_change", "xp_member", "giveaway_start", "analytics"):
        assert bad not in ds.SUPPORT_GET | ds.SUPPORT_POST
    for needed in ("save", "reset", "config", "meta", "guild", "welcome_preview", "autoresponder_add"):
        assert needed in ds.SUPPORT_GET | ds.SUPPORT_POST


def test_support_actions_all_exist_in_the_router():
    lit = _literal_actions() | {"level_roles", "server_health", "level_role_add", "level_role_remove", "rr_panels", "rr_create", "rr_delete"}
    assert (ds.SUPPORT_GET | ds.SUPPORT_POST) - {"support_exit"} <= lit


def test_owner_is_only_the_real_owner_and_never_a_support_session(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {5})
    monkeypatch.setattr(config, "DASH_OWNER_IDS", {5, 6})
    assert ds.is_support_owner({"user": {"id": "5"}})
    assert not ds.is_support_owner({"user": {"id": "6"}})                       # extra DASH_OWNER_IDS entry
    assert not ds.is_support_owner({"user": {"id": "5"}, "support": {"id": "x"}})
    assert not ds.is_support_owner({"user": {}}) and not ds.is_support_owner({})
    assert not ds.is_support_owner({"user": {"id": "five"}})
    assert dash._owner_sections({"user": {"id": "5"}, "support": {"id": "x"}}) == set()
    assert dash._is_owner({"user": {"id": "5"}, "support": {"id": "x"}}) is False


def test_consent_states():
    r = {"status": "open", "consent_granted_at": None, "consent_expires_at": None, "consent_revoked_at": None}
    assert st.consent_state(r, NOW) == "none"
    r.update(consent_granted_at=NOW, consent_expires_at=NOW + timedelta(hours=1))
    assert st.consent_state(r, NOW) == "active"
    assert st.consent_state(dict(r, consent_expires_at=NOW - timedelta(seconds=1)), NOW) == "expired"
    assert st.consent_state(dict(r, consent_revoked_at=NOW), NOW) == "revoked"
    for done in ("resolved", "closed"):
        assert st.consent_state(dict(r, status=done), NOW) == "closed"


def _row(**kw):
    base = {"ended_at": None, "now": NOW, "expires_at": NOW + timedelta(minutes=5), "req_status": "in_progress", "consent_granted_at": NOW,
            "consent_expires_at": NOW + timedelta(hours=1), "consent_revoked_at": None}
    return {**base, **kw}


def test_session_problem_reasons():
    assert st.session_problem(_row()) is None
    assert st.session_problem(_row(ended_at=NOW)) == "ended"
    assert st.session_problem(_row(expires_at=NOW)) == "expired"
    assert st.session_problem(_row(consent_revoked_at=NOW)) == "revoked_by_customer"
    assert st.session_problem(_row(consent_expires_at=NOW)) == "consent_ended"
    assert st.session_problem(_row(req_status="closed")) == "consent_ended"
    assert st.session_problem(_row(consent_granted_at=None)) == "consent_ended"


def test_description_cleaning_and_audit_args_hide_secrets():
    assert ds.clean_description("  hi\x00 there\r\n\r\n\r\n\r\nbye\x07 ") == "hi there\n\nbye"
    args = ds.safe_args({"action": "x", "guild_id": "1", "clone_id": 2, "api_key": "sk-1", "Token": "t", "password": "p", "trigger": "hi",
                         "values": {"a": 1}, "long": "z" * 500})
    assert set(args) == {"trigger", "values", "long"} and len(args["long"]) == 200 and args["values"] == "<dict of 1>"


def test_context_view_uses_database_clock_and_clone_zero_is_main_bot():
    row = {"id": "s", "request_id": 4, "guild_id": 9, "guild_name": "G", "clone_id": 0, "bot_name": "", "customer_id": "1", "customer_name": "c",
           "owner_name": "o", "started_at": NOW, "expires_at": NOW + timedelta(seconds=90), "now": NOW}
    v = ds.context_view(row)
    assert v["clone_id"] is None and v["bot_name"] == "PRIME BOT" and v["seconds_left"] == 90 and v["guild_id"] == "9"
    assert ds.context_view(dict(row, clone_id=7, bot_name="Cloney"))["clone_id"] == 7


def test_settings_are_bounded():
    assert 5 <= config.SUPPORT_SESSION_MINUTES <= 240
    assert 1 <= config.SUPPORT_CONSENT_DEFAULT_HOURS <= config.SUPPORT_CONSENT_MAX_HOURS <= 168


def test_owner_test_server_route_is_owner_only_and_stepup_protected():
    assert "owner_support_test_start" in ds.OWNER_POST

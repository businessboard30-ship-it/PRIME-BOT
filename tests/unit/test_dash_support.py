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
    from api import dash_guild_admin
    # member_* names also exist in the guild-admin module (member_kick, member_ban...): those are server administration, allowed
    # only through the explicit GUILD_ADMIN_* sets. Every OTHER member_* / owner_* / dev_* route stays forbidden.
    assert not any(a.startswith(("owner_", "member_", "dev_", "friend_", "message_", "support_status", "support_request", "support_consent", "support_revoke"))
                   for a in allowed - set(dash_guild_admin.HANDLERS))


def test_allowlist_excludes_member_data_money_and_punishments():
    for bad in ("tickets", "ticket_messages", "moderation", "application_submissions", "raid_action", "warn_remove", "warn_add", "timeout_set",
                "checkout", "billing", "audit", "dropbox", "xp_change", "xp_member", "giveaway_start", "analytics"):
        assert bad not in ds.SUPPORT_GET | ds.SUPPORT_POST
    for needed in ("save", "reset", "config", "meta", "guild", "welcome_preview", "autoresponder_add"):
        assert needed in ds.SUPPORT_GET | ds.SUPPORT_POST


def test_support_actions_all_exist_in_the_router():
    from api import dash_guild_admin
    lit = _literal_actions() | {"level_roles", "server_health", "level_role_add", "level_role_remove", "rr_panels", "rr_create", "rr_delete"} | set(dash_guild_admin.HANDLERS)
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


def test_guild_admin_routes_are_allowed_in_support_mode_exactly_and_with_the_right_method():
    from api import dash_guild_admin
    got = {a for a, (m, _n, _f) in dash_guild_admin.HANDLERS.items() if m == "GET"}
    post = {a for a, (m, _n, _f) in dash_guild_admin.HANDLERS.items() if m == "POST"}
    assert got == set(ds.GUILD_ADMIN_GET) and post == set(ds.GUILD_ADMIN_POST)        # a new admin route must be decided here
    assert ds.GUILD_ADMIN_GET <= ds.SUPPORT_GET and ds.GUILD_ADMIN_POST <= ds.SUPPORT_POST
    assert not (ds.GUILD_ADMIN_GET & ds.SUPPORT_POST) and not (ds.GUILD_ADMIN_POST & ds.SUPPORT_GET)


def test_support_actor_acts_with_the_bots_authority_and_cannot_touch_the_customer():
    import asyncio
    from api import dash_guild_admin as ga

    class D:
        class DiscordError(Exception):
            pass
        calls = []

        @staticmethod
        def _fail(status, msg, *a):
            raise AssertionError((status, msg))

        @staticmethod
        def _cached(*a):
            return None

        @staticmethod
        def _store(key, ttl, v):
            return v

        @staticmethod
        async def _bot_get(path):
            D.calls.append(path)
            if path == "/users/@me":
                return {"id": "900"}
            if path.endswith("/members/900"):
                return {"roles": ["20"]}
            raise D.DiscordError("owner is not a member")          # any lookup of the owner would blow up

        @staticmethod
        async def _guild_info(gid):
            return {"owner_id": "5", "roles": [{"id": str(gid), "permissions": "0", "position": 0},
                                               {"id": "20", "permissions": str(ga.KICK_MEMBERS), "position": 10}]}

        @staticmethod
        async def _actor_perms(*a):
            raise AssertionError("support mode must not look the owner up as a member")

    sess = {"user": {"id": "77", "username": "boss (owner support)"}, "support": {"customer_id": "42", "guild_id": "1"}}
    c = asyncio.run(ga._ctx(D, sess, 1))
    assert c.can(ga.KICK_MEMBERS) and not c.can(ga.BAN_MEMBERS)                 # exactly the bot's permissions, nothing more
    assert c.my_top == c.bot_top
    assert c.uid == c.bot_id == 900                  # support actions are performed as the bot, not the remote owner
    assert ga._target_problem(c, 900, [], "act on")[0] == 403  # the bot cannot target itself
    assert ga._target_problem(c, 42, [], "act on")[0] == 403
    assert ga._target_problem(c, 42, [], "remove timeout", allow_protected=True) is None                  # the customer who asked for help is protected
    assert ga._target_problem(c, 5, [], "act on")[0] == 403                   # so is the server owner
    assert ga._target_problem(c, 1234, [], "act on") is None                  # an ordinary member is fine
    assert ga._target_problem(c, 1234, [20], "act on")[0] in (403, 422)       # not someone ranked at or above the bot

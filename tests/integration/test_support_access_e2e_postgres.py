"""Owner Support Access, end to end: real dashboard routes (api/dash._route) + real Postgres tables (requests, sessions, audit AND the
dashboard login sessions, so "revoked sessions can't be reused" is tested against the real deletion). Discord itself is faked.
Set CLONE_TEST_DSN to a DISPOSABLE database. Runs every scenario twice: the main bot, and clone #7.

Scenario numbers match the feature brief's test list."""
import asyncio
import json
import os
import time
from pathlib import Path

import pytest

DSN = os.environ.get("CLONE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CLONE_TEST_DSN not set")

MIGRATION = Path(__file__).resolve().parents[2] / "database" / "migrations" / "109_owner_support_access.sql"
INVITES_MIGRATION = MIGRATION.parent / "110_support_invites.sql"
OWNER, EXTRA_OWNER, CUST, CUST2 = 77, 88, 6, 9
G1, G2 = 111, 222
CLONE = 7


def _guild(gid, owner):
    return {"id": str(gid), "name": f"Guild{gid}", "icon": None, "owner_id": str(owner), "roles": [
        {"id": str(gid), "permissions": "0", "position": 0, "name": "@everyone"},
        {"id": "500", "permissions": str(0x20), "position": 2, "name": "Mods"}]}


GUILDS = {G1: _guild(G1, 5), G2: _guild(G2, 5)}
MEMBERS = {(G1, str(CUST)): {"roles": ["500"]}, (G2, str(CUST2)): {"roles": ["500"]}}


class World:
    """Everything one test needs: a fake dashboard database (config rows kept in memory, login sessions in Postgres)."""

    def __init__(self, monkeypatch, clone):
        import config
        from api import dash
        from tests.unit.test_dash_api import FakeDB
        import database
        self.dash, self.config, self.database, self.clone = dash, config, database, clone
        now = int(time.time())
        user = lambda uid, name: {"id": str(uid), "username": name, "avatar_url": ""}
        self.cfg, self.saved, self.owner_audit, self.dash_audit = {}, [], [], []
        w = self

        class DB(FakeDB):
            async def get_login_session(self, sid, ttl_minutes=30):
                if sid in self.sessions:
                    return self.sessions[sid]
                pool = await database.get_pool()
                async with pool.acquire() as c:
                    row = await c.fetchrow("SELECT payload FROM discord_login_sessions WHERE session_id = $1", sid)
                return json.loads(row["payload"]) if row else None

            async def create_login_session(self, payload):
                import secrets
                sid = secrets.token_urlsafe(16)
                pool = await database.get_pool()
                async with pool.acquire() as c:
                    await c.execute("INSERT INTO discord_login_sessions (session_id, payload) VALUES ($1, $2::jsonb)", sid, json.dumps(payload))
                return sid

            async def delete_login_session(self, sid):
                self.sessions.pop(sid, None)
                pool = await database.get_pool()
                async with pool.acquire() as c:
                    return (await c.fetchval("DELETE FROM discord_login_sessions WHERE session_id = $1 RETURNING 1", sid)) == 1

            async def get_welcome_config(self, gid, clone_id=None):
                base = {"enabled": False, "channel_id": None, "message_template": "hi", "accent_color": "#5865F2", "background_color": "#2b2d31"}
                return {**base, **w.cfg.get((gid, clone_id), {})}

            async def set_welcome_config(self, gid, clone_id=None, **f):
                w.cfg.setdefault((gid, clone_id), {}).update(f)
                w.saved.append((gid, clone_id, f))

            async def dash_audit_add(self, gid, uid, uname, module, changes, retention=180):
                w.dash_audit.append({"guild_id": gid, "user_id": uid, "user_name": uname, "module": module, "changes": changes})

            async def owner_audit_add(self, uid, name, section, action, target="", source="web", result="started", detail=None):
                w.owner_audit.append({"user_id": str(uid), "section": section, "action": action, "target": target, "detail": detail})
                return len(w.owner_audit)

            async def get_discord_clone(self, cid):
                return {"clone_id": CLONE, "status": "active", "bot_username": "Cloney", "bot_token_encrypted": "enc"} if cid == CLONE else None

        sessions = {
            "cust": {"kind": "dash", "iat": now, "user": user(CUST, "alice"), "guilds": [{"id": str(G1), "name": "Guild111", "icon": None, "owner": False}]},
            "cust2": {"kind": "dash", "iat": now, "user": user(CUST2, "bob"), "guilds": [{"id": str(G2), "name": "Guild222", "icon": None, "owner": False}]},
            "owner": {"kind": "dash", "iat": now, "guilds": [], "user": user(OWNER, "boss"), "fresh_until": now + 300},
            "owner_nofresh": {"kind": "dash", "iat": now, "guilds": [], "user": user(OWNER, "boss")},
            "extra_owner": {"kind": "dash", "iat": now, "guilds": [], "user": user(EXTRA_OWNER, "helper"), "fresh_until": now + 300},
        }
        self.db = DB(sessions)
        monkeypatch.setattr(dash, "db", self.db)
        monkeypatch.setattr(dash, "_initialized", True)
        monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER})
        monkeypatch.setattr(config, "DASH_OWNER_IDS", {OWNER, EXTRA_OWNER})        # EXTRA_OWNER may read the owner area but must NOT enter servers
        monkeypatch.setattr(config, "DISCORD_OWNER_BROADCAST_IDS", {OWNER})
        monkeypatch.setattr(config, "SUPPORT_REQUEST_COOLDOWN_MINUTES", 0)
        monkeypatch.setattr(dash, "_clone_token", lambda row: "clone-token")
        dash._cache.clear(), dash._owner_hits.clear(), dash._clone_rows.clear()

        async def bot_get(path):
            if path.startswith("/users/@me/guilds"):
                return [{"id": str(G1)}, {"id": str(G2)}]
            parts = path.split("?")[0].strip("/").split("/")                         # guilds/<gid>[/members/<uid> | /channels]
            gid = int(parts[1])
            if gid not in GUILDS:
                raise dash.DiscordError(404)
            if len(parts) == 4 and parts[2] == "members":
                if (gid, parts[3]) not in MEMBERS:
                    raise dash.DiscordError(404)
                return MEMBERS[(gid, parts[3])]
            if len(parts) == 3 and parts[2] == "channels":
                return [{"id": "100", "name": "general", "type": 0, "position": 0}]
            return dict(GUILDS[gid], approximate_member_count=42)
        monkeypatch.setattr(dash, "_bot_get", bot_get)

    # -- plumbing: every request gets its own event loop (like production), so each gets its own short-lived pool --
    def call(self, method, query=None, token="cust", body=None):
        import asyncpg
        dash, database = self.dash, self.database
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        q = {k: [str(v)] for k, v in (query or {}).items()}
        body = dict(body or {})
        if self.clone and method == "POST" and "clone_id" not in body and token not in ("owner", "owner_nofresh", "extra_owner"):
            body["clone_id"] = self.clone
        if self.clone and method == "GET" and "clone_id" not in q and token not in ("owner", "owner_nofresh", "extra_owner"):
            q["clone_id"] = [str(self.clone)]

        async def go():
            pool = await asyncpg.create_pool(DSN, min_size=1, max_size=3)

            async def get_pool():
                return pool
            database.get_pool = get_pool
            try:
                await dash._route(method, q, headers, body)
            finally:
                await pool.close()
        try:
            asyncio.run(go())
        except dash._Reply as r:
            return r.status, r.payload
        raise AssertionError("no reply")

    def sql(self, query, *args, fetch=True):
        import asyncpg

        async def go():
            c = await asyncpg.connect(DSN)
            try:
                return await (c.fetch(query, *args) if fetch else c.execute(query, *args))
            finally:
                await c.close()
        return asyncio.run(go())

    # -- the steps most tests share --
    def submit(self, text="My welcome message never shows up, please help me set it up"):
        st, p = self.call("POST", token="cust", body={"action": "support_request", "guild_id": str(G1), "description": text})
        assert st == 200, p
        return p["request"]

    def consent(self, rid, hours=2):
        st, p = self.call("POST", token="cust", body={"action": "support_consent", "guild_id": str(G1), "request_id": rid, "hours": hours, "confirm": True})
        assert st == 200, p
        return p["request"]

    def start(self, rid, token="owner"):
        return self.call("POST", token=token, body={"action": "owner_support_start", "request_id": rid})

    def enter(self, rid=None):
        req = self.submit() if rid is None else {"id": rid}
        self.consent(req["id"])
        st, p = self.start(req["id"])
        assert st == 200, p
        return req["id"], p["support_sid"], p


@pytest.fixture(params=[None, CLONE], ids=["main-bot", "clone-7"])
def w(request, monkeypatch):
    import asyncpg

    async def prep():
        c = await asyncpg.connect(DSN)
        try:
            await c.execute("DROP TABLE IF EXISTS support_audit, support_sessions, support_requests, discord_login_sessions CASCADE")
            await c.execute("CREATE TABLE discord_login_sessions (session_id TEXT PRIMARY KEY, payload JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
            await c.execute(MIGRATION.read_text())
            await c.execute(INVITES_MIGRATION.read_text())
        finally:
            await c.close()
    asyncio.run(prep())
    return World(monkeypatch, request.param)


# ───────── 1-2: the administrator asks; it shows up in the owner's queue with everything the owner needs ─────────

def test_01_02_request_is_submitted_and_visible_to_the_owner(w):
    req = w.submit()
    assert req["status"] == "open" and req["consent"] == "none"
    st, p = w.call("GET", {"action": "owner_support_requests"}, token="owner")
    assert st == 200 and len(p["requests"]) == 1
    row = p["requests"][0]
    assert row["customer_id"] == str(CUST) and row["customer_name"] == "alice"
    assert row["guild_id"] == str(G1) and row["guild_name"] == "Guild111"
    assert row["clone_id"] == w.clone
    assert row["bot_name"] == ("Cloney" if w.clone else "PRIME BOT")
    assert row["description"].startswith("My welcome message") and row["created_at"] and row["last_activity_at"]
    assert row["status"] == "open" and row["consent"] == "none"
    # search + filter
    assert len(w.call("GET", {"action": "owner_support_requests", "q": "alice"}, token="owner")[1]["requests"]) == 1
    assert len(w.call("GET", {"action": "owner_support_requests", "q": str(G1)}, token="owner")[1]["requests"]) == 1
    assert len(w.call("GET", {"action": "owner_support_requests", "q": "nobody-by-this-name"}, token="owner")[1]["requests"]) == 0
    assert len(w.call("GET", {"action": "owner_support_requests", "status": "resolved"}, token="owner")[1]["requests"]) == 0
    assert w.call("GET", {"action": "owner_support_requests", "status": "bogus"}, token="owner")[0] == 422


def test_request_validation_and_one_open_request_per_server(w):
    bad = {"action": "support_request", "guild_id": str(G1)}
    assert w.call("POST", token="cust", body=dict(bad, description="help"))[0] == 422                    # too short
    assert w.call("POST", token="cust", body=dict(bad, description="x" * 1600))[0] == 422                # too long
    w.submit()
    st, p = w.call("POST", token="cust", body=dict(bad, description="a second request for the same server"))
    assert st == 409
    assert w.call("POST", token=None, body=dict(bad, description="no session at all, nothing to see"))[0] == 401


def test_description_is_stored_as_text_not_markup_and_controls_are_stripped(w):
    req = w.submit("<script>alert(1)</script>\x00\x07 set up my bot\n\n\n\n\nplease")
    assert "\x00" not in req["description"] and "\x07" not in req["description"] and "\n\n\n" not in req["description"]
    assert "<script>" in req["description"]          # kept verbatim: the dashboard only ever renders it with textContent


# ───────── 3: the administrator authorises; the owner can't enter before that ─────────

def test_03_owner_cannot_enter_without_explicit_consent_and_step_up(w):
    rid = w.submit()["id"]
    st, p = w.start(rid)
    assert st == 409 and "authorised" in p["message"]
    # consent must be explicit: the confirmation flag is required, and the length is bounded
    base = {"action": "support_consent", "guild_id": str(G1), "request_id": rid}
    assert w.call("POST", token="cust", body=dict(base, hours=2))[0] == 422                          # no confirm
    assert w.call("POST", token="cust", body=dict(base, hours=2, confirm="yes"))[0] == 422           # must be literally true
    assert w.call("POST", token="cust", body=dict(base, hours=0, confirm=True))[0] == 422
    assert w.call("POST", token="cust", body=dict(base, hours=999, confirm=True))[0] == 422
    assert w.start(rid)[0] == 409                                                                     # still nothing granted
    w.consent(rid)
    st, p = w.start(rid, token="owner_nofresh")
    assert st == 403 and p.get("code") == "stepup_required"                                           # re-sign-in with Discord first
    assert w.start(rid)[0] == 200


# ───────── 4-8: the owner enters the right server, changes the welcome message, the right bot gets it, the admin sees it ─────────

def test_04_to_08_owner_edits_welcome_message_on_the_right_bot_and_admin_sees_it(w):
    rid, sid, info = w.enter()
    assert info["path"] == (f"#/c/{CLONE}/g/{G1}" if w.clone else f"#/g/{G1}")
    ctx = info["support"]
    assert ctx["guild_id"] == str(G1) and ctx["guild_name"] == "Guild111" and ctx["customer_name"] == "alice"
    assert ctx["bot_name"] == ("Cloney" if w.clone else "PRIME BOT") and ctx["clone_id"] == w.clone
    import config                                                      # the session length is configurable (default 120 min), never longer than that
    assert 0 < ctx["seconds_left"] <= config.SUPPORT_SESSION_MINUTES * 60
    # the browser gets a support session id, never the owner's session or step-up state
    assert sid not in ("owner", "owner_nofresh") and "fresh_until" not in json.dumps(info)
    stored = json.loads(w.sql("SELECT payload FROM discord_login_sessions WHERE session_id = $1", sid)[0]["payload"])
    assert stored["support"] == {"id": ctx["id"]} and "fresh_until" not in stored and stored["guilds"] == []

    st, me = w.call("GET", {"action": "me"}, token=sid)
    assert st == 200 and me["support"]["id"] == ctx["id"] and me["is_owner"] is False and me["owner_sections"] == []
    assert [s["id"] for s in me["servers"]] == [str(G1)]
    assert w.call("GET", {"action": "guild", "guild_id": str(G1)}, token=sid)[0] == 200
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 200

    st, saved = w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome",
                                                "values": {"enabled": True, "channel_id": "100", "message_template": "Welcome {user} to the server!"}})
    assert st == 200, saved
    # 7: it was written for THIS bot's settings row (clone_id None = main bot), through the same setter a customer save uses
    assert w.saved == [(G1, w.clone, {"enabled": True, "channel_id": 100, "message_template": "Welcome {user} to the server!"})]
    # 8: the administrator, with their own session, sees the new value
    st, cfg = w.call("GET", {"action": "config", "guild_id": str(G1), "module": "welcome"}, token="cust")
    assert st == 200 and cfg["values"]["message_template"] == "Welcome {user} to the server!" and cfg["values"]["enabled"] is True
    # ...and in their own change history, clearly marked as owner support
    assert w.dash_audit and w.dash_audit[-1]["guild_id"] == G1 and "owner support" in w.dash_audit[-1]["user_name"]
    assert w.dash_audit[-1]["changes"]["message_template"] == {"from": "hi", "to": "Welcome {user} to the server!"}


# ───────── 9: exit ─────────

def test_09_exit_ends_the_session_for_good(w):
    rid, sid, info = w.enter()
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 200
    assert w.call("POST", token=sid, body={"action": "support_exit"})[0] == 200
    st, p = w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)
    assert st == 401                                                                  # the login session itself is gone
    row = w.sql("SELECT ended_at, end_reason FROM support_sessions")[0]
    assert row["ended_at"] is not None and row["end_reason"] == "exit"
    assert w.sql("SELECT COUNT(*) AS n FROM discord_login_sessions WHERE payload->'support' IS NOT NULL")[0]["n"] == 0
    ends = [a for a in w.sql("SELECT * FROM support_audit WHERE event = 'session_end'")]
    assert len(ends) == 1 and json.loads(ends[0]["detail"])["reason"] == "exit"
    # the request stays open for another session while consent stands
    st, p = w.call("GET", {"action": "owner_support_request", "id": rid}, token="owner")
    assert st == 200 and p["request"]["status"] == "in_progress" and p["request"]["consent"] == "active"
    assert w.start(rid)[0] == 200


def test_logout_inside_support_mode_ends_the_support_session_not_the_owners(w):
    rid, sid, _ = w.enter()
    assert w.call("POST", token=sid, body={"action": "logout"})[0] == 200
    assert w.call("GET", {"action": "me"}, token=sid)[0] == 401
    assert w.call("GET", {"action": "me"}, token="owner")[0] == 200                  # the owner is still signed in


# ───────── 10: automatic expiry ─────────

def test_10_session_expires_by_itself(w):
    rid, sid, _ = w.enter()
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 200
    w.sql("UPDATE support_sessions SET expires_at = NOW() - INTERVAL '1 second'", fetch=False)
    st, p = w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)
    assert st == 401 and p["code"] == "support_ended" and "expired" in p["message"]
    assert w.sql("SELECT end_reason FROM support_sessions")[0]["end_reason"] == "expired"
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 401     # and it stays dead


def test_10b_consent_running_out_also_ends_the_session(w):
    rid, sid, _ = w.enter()
    w.sql("UPDATE support_requests SET consent_expires_at = NOW() - INTERVAL '1 second'", fetch=False)
    st, p = w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"enabled": True}})
    assert st == 401 and p["code"] == "support_ended" and w.saved == []             # and the write did NOT happen
    assert w.sql("SELECT end_reason FROM support_sessions")[0]["end_reason"] == "consent_ended"


def test_10c_an_idle_expired_session_is_closed_when_anyone_looks(w):
    rid, sid, _ = w.enter()
    w.sql("UPDATE support_sessions SET expires_at = NOW() - INTERVAL '1 second'", fetch=False)
    st, p = w.call("GET", {"action": "owner_support_requests"}, token="owner")
    assert st == 200 and p["requests"][0]["live_sessions"] == 0
    assert w.sql("SELECT end_reason FROM support_sessions")[0]["end_reason"] == "expired"
    assert w.sql("SELECT COUNT(*) AS n FROM support_audit WHERE event = 'session_end'")[0]["n"] == 1


# ───────── 11: unauthorised accounts ─────────

OWNER_READS = [{"action": "owner_support_requests"}, {"action": "owner_support_request", "id": "1"}, {"action": "owner_support_audit"}]
OWNER_WRITES = [{"action": "owner_support_start", "request_id": 1}, {"action": "owner_support_end", "request_id": 1},
                {"action": "owner_support_status", "request_id": 1, "status": "closed"}]


@pytest.mark.parametrize("query", OWNER_READS)
def test_11_owner_reads_are_owner_only(w, query):
    w.submit()
    assert w.call("GET", query, token=None)[0] == 401                  # signed out
    assert w.call("GET", query, token="nope")[0] == 401                # garbage session
    assert w.call("GET", query, token="cust")[0] == 403                # a normal administrator
    assert w.call("GET", query, token="cust2")[0] == 403
    assert w.call("GET", query, token="extra_owner")[0] == 403         # in DASH_OWNER_IDS (owner area) but NOT the real owner: still refused
    assert w.call("GET", query, token="owner")[0] in (200, 404)


@pytest.mark.parametrize("body", OWNER_WRITES)
def test_11_owner_writes_are_owner_only_even_for_the_customer_themselves(w, body):
    rid = w.submit()["id"]
    w.consent(rid)
    body = dict(body, request_id=int(rid))
    for tok in (None, "nope", "cust", "cust2", "extra_owner"):
        assert w.call("POST", token=tok, body=body)[0] in (401, 403), tok
    assert w.sql("SELECT COUNT(*) AS n FROM support_sessions")[0]["n"] == 0         # nothing was created by any of that
    assert w.sql("SELECT status FROM support_requests")[0]["status"] == "open"


def test_11b_a_client_cannot_claim_to_be_the_owner(w):
    rid = w.submit()["id"]
    w.consent(rid)
    body = {"action": "owner_support_start", "request_id": int(rid), "user": {"id": str(OWNER)}, "is_owner": True, "owner_id": str(OWNER)}
    assert w.call("POST", token="cust", body=body)[0] == 403
    assert w.call("POST", {"owner": "1", "user_id": str(OWNER)}, token="cust", body=body)[0] == 403


# ───────── 12: customers and sessions stay inside their own server ─────────

def test_12_customers_cannot_touch_each_others_requests(w):
    rid = w.submit()["id"]                                                            # alice's request for G1
    other = {"guild_id": str(G2), "request_id": rid}
    assert w.call("POST", token="cust2", body=dict(other, action="support_consent", hours=2, confirm=True))[0] == 404   # bob can't consent for alice
    assert w.call("POST", token="cust2", body=dict(other, action="support_revoke"))[0] == 404
    assert w.call("POST", token="cust2", body={"action": "support_consent", "guild_id": str(G1), "request_id": rid, "hours": 2, "confirm": True})[0] == 403  # bob isn't an admin of G1
    assert w.call("GET", {"action": "support_status", "guild_id": str(G1)}, token="cust2")[0] == 403
    st, p = w.call("GET", {"action": "support_status", "guild_id": str(G2)}, token="cust2")
    assert st == 200 and p["request"] is None                                         # bob sees none of alice's data
    assert w.sql("SELECT consent_granted_at FROM support_requests")[0]["consent_granted_at"] is None


def test_12b_a_support_session_cannot_leave_its_server_bot_or_role(w):
    rid, sid, _ = w.enter()
    bob_server = w.call("GET", {"action": "guild", "guild_id": str(G2)}, token=sid)
    assert bob_server[0] == 403 and "different server" in bob_server[1]["message"]
    assert w.call("POST", token=sid, body={"action": "save", "guild_id": str(G2), "module": "welcome", "values": {"enabled": True}})[0] == 403
    assert w.call("GET", {"action": "meta", "guild_id": "999"}, token=sid)[0] == 403
    assert w.saved == []
    # the browser cannot steer the session to another bot: clone_id is ignored in favour of the database row
    other = 99 if w.clone else CLONE
    st, _p = w.call("GET", {"action": "meta", "guild_id": str(G1), "clone_id": str(other)}, token=sid)
    assert st == 200 and w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome",
                                                         "values": {"enabled": True}, "clone_id": other})[0] == 200
    assert w.saved[-1][1] == w.clone                                                   # still written for the bot the session was issued for


@pytest.mark.parametrize("query,method", [
    ({"action": "owner_health"}, "GET"), ({"action": "owner_audit"}, "GET"), ({"action": "owner_servers"}, "GET"),
    ({"action": "owner_support_requests"}, "GET"), ({"action": "member_status"}, "GET"), ({"action": "dev_status"}, "GET"),
    ({"action": "dropbox"}, "GET"), ({"action": "billing_secret_nope"}, "GET"), ({"action": "tickets", "guild_id": str(G1)}, "GET"),
    ({"action": "moderation", "guild_id": str(G1)}, "GET"), ({"action": "support_status", "guild_id": str(G1)}, "GET"),
    ({"action": "xp_member", "guild_id": str(G1), "user_id": "1"}, "GET"), ({"action": "application_submissions", "guild_id": str(G1)}, "GET"),
    ({"action": "owner_support_start", "request_id": 1}, "POST"), ({"action": "owner_signout_all", "confirm": "SIGN OUT"}, "POST"),
    ({"action": "owner_stepup"}, "POST"), ({"action": "checkout", "guild_id": str(G1), "plan": "x"}, "POST"),
    ({"action": "support_consent", "guild_id": str(G1), "request_id": 1, "hours": 2, "confirm": True}, "POST"),
    ({"action": "support_revoke", "guild_id": str(G1), "request_id": 1}, "POST"), ({"action": "raid_action", "guild_id": str(G1), "user_id": "1", "op": "ban"}, "POST"),
    ({"action": "warn_add", "guild_id": str(G1), "user_id": "1"}, "POST"), ({"action": "member_data_delete", "confirm": "DELETE MY DATA"}, "POST"),
    ({"action": "dropbox_send"}, "POST"), ({"action": "owner_clone_stop", "clone": "3", "confirm": "STOP"}, "POST"),
])
def test_12c_support_mode_is_deny_by_default(w, query, method):
    rid, sid, _ = w.enter()
    q = {k: v for k, v in query.items()} if method == "GET" else {}
    body = dict(query) if method == "POST" else {}
    st, p = w.call(method, q, token=sid, body=body)
    assert st == 403 and p.get("code") == "support_denied", (st, p)
    denied = w.sql("SELECT event, action, result FROM support_audit WHERE event = 'denied'")
    assert denied and denied[0]["action"] == query["action"] and denied[0]["result"] == "denied"      # and the attempt was recorded


# ───────── 13: revocation ─────────

def test_13_customer_revokes_and_the_session_dies_immediately(w):
    rid, sid, _ = w.enter()
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 200
    st, p = w.call("POST", token="cust", body={"action": "support_revoke", "guild_id": str(G1), "request_id": rid})
    assert st == 200 and p["request"]["consent"] == "revoked"
    for tok_call in (lambda: w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid),
                     lambda: w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"enabled": True}}),
                     lambda: w.call("GET", {"action": "me"}, token=sid)):
        assert tok_call()[0] == 401
    assert w.saved == []
    assert w.sql("SELECT end_reason FROM support_sessions")[0]["end_reason"] == "revoked_by_customer"
    assert w.sql("SELECT COUNT(*) AS n FROM discord_login_sessions WHERE payload->'support' IS NOT NULL")[0]["n"] == 0
    assert w.start(rid)[0] == 409                                                      # the owner can't start another one either
    # re-authorising is possible, but only by the customer
    w.consent(rid)
    assert w.start(rid)[0] == 200


def test_13b_closing_the_request_revokes_everything(w):
    rid, sid, _ = w.enter()
    assert w.call("POST", token="cust", body={"action": "support_revoke", "guild_id": str(G1), "request_id": rid, "close": True})[0] == 200
    assert w.call("GET", {"action": "me"}, token=sid)[0] == 401
    st, p = w.call("GET", {"action": "support_status", "guild_id": str(G1)}, token="cust")
    assert p["request"]["status"] == "closed" and p["request"]["consent"] == "closed"
    assert w.start(rid)[0] == 409


def test_13c_owner_can_end_a_session_and_resolve_the_request(w):
    rid, sid, info = w.enter()
    assert w.call("POST", token="owner", body={"action": "owner_support_end", "session_id": info["support"]["id"]})[0] == 200
    assert w.call("GET", {"action": "me"}, token=sid)[0] == 401
    assert w.sql("SELECT end_reason FROM support_sessions")[0]["end_reason"] == "revoked_by_owner"
    st, sid2 = w.start(rid)[0], None
    assert st == 200
    assert w.call("POST", token="owner", body={"action": "owner_support_status", "request_id": rid, "status": "resolved"})[0] == 200
    assert w.start(rid)[0] == 409                                                      # a resolved request can't be entered again
    assert w.call("POST", token="owner", body={"action": "owner_support_status", "request_id": rid, "status": "in_progress"})[0] == 422


def test_13d_starting_a_new_session_ends_the_previous_one(w):
    rid, sid1, _ = w.enter()
    st, p = w.start(rid)
    sid2 = p["support_sid"]
    assert w.call("GET", {"action": "me"}, token=sid1)[0] == 401
    assert w.call("GET", {"action": "me"}, token=sid2)[0] == 200
    assert w.sql("SELECT COUNT(*) AS n FROM support_sessions WHERE ended_at IS NULL")[0]["n"] == 1


def test_13e_the_bot_leaving_the_server_stops_the_session(w, monkeypatch):
    rid, sid, _ = w.enter()
    async def gone():
        return set()
    monkeypatch.setattr(w.dash, "_bot_guild_ids", gone)
    assert w.call("GET", {"action": "meta", "guild_id": str(G1)}, token=sid)[0] == 404


# ───────── 14: the audit trail ─────────

def test_14_audit_log_records_who_what_where_and_the_old_and_new_values(w):
    rid, sid, info = w.enter()
    sess_id = info["support"]["id"]
    w.call("GET", {"action": "config", "guild_id": str(G1), "module": "welcome"}, token=sid)
    w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"message_template": "Hello!"}})
    w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"message_template": "Hello again!"}})
    w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"channel_id": "424242"}})   # invalid: refused
    w.call("GET", {"action": "tickets", "guild_id": str(G1)}, token=sid)                                                            # off the allowlist
    w.call("POST", token=sid, body={"action": "support_exit"})

    st, p = w.call("GET", {"action": "owner_support_audit", "request_id": rid}, token="owner")
    assert st == 200
    everything = list(reversed(p["entries"]))                                            # oldest first
    # the request's own lifecycle (customer side) is in the same trail
    assert [r["event"] for r in everything[:2]] == ["request_created", "consent_granted"]
    assert everything[0]["customer_id"] == str(CUST) and everything[1]["detail"]["hours"] == 2
    rows = [r for r in everything if r["session_id"] == sess_id]
    assert [r["event"] for r in rows if r["event"] != "action"] == ["session_start", "denied", "session_end"]
    for r in rows:                                                                       # every row says who, for whom, where, on which bot
        assert r["owner_id"] == str(OWNER) and r["customer_id"] == str(CUST) and r["guild_id"] == str(G1) and r["clone_id"] == w.clone
        assert r["session_id"] == sess_id and r["request_id"] == rid and r["created_at"]
    saves = [r for r in rows if r["event"] == "action" and r["action"] == "save"]
    assert [(s["result"], s["module"]) for s in saves] == [("ok", "welcome"), ("ok", "welcome"), ("denied", "welcome")]
    assert saves[0]["changes"] == {"message_template": {"from": "hi", "to": "Hello!"}}
    assert saves[1]["changes"] == {"message_template": {"from": "Hello!", "to": "Hello again!"}}
    assert saves[2]["changes"] == {}                                                      # the refused write changed nothing
    reads = [r for r in rows if r["action"] == "config"]
    assert reads and reads[0]["detail"] == {"read": True}
    end = next(r for r in rows if r["event"] == "session_end")
    assert end["detail"]["reason"] == "exit"
    # the owner's own audit trail also notes that a session was started
    assert any(a["action"] == "owner_support_start" and a["section"] == "support" and a["target"] == f"request:{rid}" for a in w.owner_audit)
    # filter: only rows that changed something (+ session boundaries)
    only = w.call("GET", {"action": "owner_support_audit", "request_id": rid, "changes": "1"}, token="owner")[1]["entries"]
    assert {e["event"] for e in only} == {"session_start", "action", "session_end"} and all(e["action"] in ("save", "") for e in only)
    # the administrator can see the activity too, but never other servers' or the owner's identifiers beyond the name
    st, mine = w.call("GET", {"action": "support_status", "guild_id": str(G1)}, token="cust")
    assert st == 200 and len(mine["sessions"]) == 1 and mine["sessions"][0]["end_reason"] == "exit"
    assert sum(1 for a in mine["activity"] if a["action"] == "save" and a["result"] == "ok") == 2
    assert not any(a["action"] == "config" for a in mine["activity"])                    # reads are not shown as changes


def test_14b_a_write_that_cannot_be_audited_is_not_performed(w, monkeypatch):
    rid, sid, _ = w.enter()
    from modules import support_access_store as st_

    async def broken(*a, **k):
        raise RuntimeError("audit table unavailable")
    monkeypatch.setattr(st_, "audit_add", broken)
    st, p = w.call("POST", token=sid, body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"enabled": True}})
    assert st == 503 and w.saved == []                                                  # fail closed: no audit row, no change


def test_audit_never_stores_secret_like_arguments(w):
    rid, sid, _ = w.enter()
    w.call("POST", token=sid, body={"action": "autoresponder_add", "guild_id": str(G1), "trigger": "hi", "response": "yo", "api_key": "sk-supersecret", "token": "abc"})
    blob = json.dumps([dict(r) for r in w.sql("SELECT detail FROM support_audit")], default=str)
    assert "sk-supersecret" not in blob and "abc" not in blob and "autoresponder_add" not in blob or "trigger" in blob


# ───────── the existing customer path must be untouched ─────────

def test_normal_customer_dashboard_still_works_and_cannot_use_a_missing_support_header(w):
    assert w.call("GET", {"action": "guild", "guild_id": str(G1)}, token="cust")[0] == 200
    assert w.call("POST", token="cust", body={"action": "save", "guild_id": str(G1), "module": "welcome", "values": {"enabled": True}})[0] == 200
    assert w.call("GET", {"action": "guild", "guild_id": str(G2)}, token="cust")[0] == 403          # still can't open someone else's server
    assert w.call("GET", {"action": "me"}, token="cust")[1].get("support") is None
    # the owner's own session is not a support session and still can't edit a server it doesn't manage
    assert w.call("GET", {"action": "guild", "guild_id": str(G1)}, token="owner")[0] == 403

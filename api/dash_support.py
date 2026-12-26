# path: api/dash_support.py
"""Owner Support Access: a server admin asks the bot owner for setup help, consents for a limited time, and the owner
configures THAT server from the central owner dashboard. Works for the main bot and every clone through the same
dashboard API, because the dashboard already acts as the right bot per request (clone_id).

Routes (all on /api/dash, wired in api/dash.py):
  Customer (a normal dashboard session with Manage Server in that server; never reachable from a support session):
    GET  ?action=support_status&guild_id            -> their request, consent state, sessions and what the owner did
    POST {action: support_request, guild_id, description}
    POST {action: support_consent, guild_id, request_id, hours}   -> EXPLICIT support consent, 1..SUPPORT_CONSENT_MAX_HOURS; no separate invite checkbox
    POST {action: support_revoke, guild_id, request_id, close?}   -> withdraws consent and ends live sessions now
  Owner (DISCORD_CLONE_ADMIN_IDS only, owner session, section "access"):
    GET  ?action=owner_support_requests[&status=live|open|in_progress|resolved|closed&q&before]
    GET  ?action=owner_support_request&id        -> request + sessions + audit
    GET  ?action=owner_support_audit[&request_id|session_id&before&changes=1]
    POST {action: owner_support_start, request_id}   -> step-up required; returns the support session\n    POST {action: owner_support_test_start, guild_id, clone_id?} -> owner-only, 30-minute test session
    POST {action: owner_support_end, request_id|session_id}
    POST {action: owner_support_status, request_id, status: resolved|closed}
  Support session (the bearer is a SUPPORT session, scoped to one server on one bot):
    POST {action: support_exit} / {action: logout}

How a support session is built (nothing here is a shortcut around the normal rules):
  * It is a separate server-side dashboard session (payload.support) created only by owner_support_start. The browser never
    receives the owner's own session id or any Discord token; it receives the support session id, valid for one server.
  * EVERY request re-reads the support_sessions row and the request's consent. Revoking consent, closing the request, expiry
    or the owner losing access ends the session on the very next request (and deletes its login session).
  * The server and bot are taken from the database row, never from the browser: clone_id is overridden and guild_id must match.
  * Support mode is deny-by-default: only the routes in SUPPORT_GET / SUPPORT_POST work: bot settings plus server administration
    (members, bans, timeouts, roles, channels, message cleanup; the customer consents to exactly this in Setup help). Tickets,
    applications, XP and other private member records, checkout, Drop box, owner and member-account routes are all refused (tests
    enforce that every route is classified).
  * Customers' Discord permissions are not bypassed outside this session: it grants nothing in any other server.
"""
import logging
import re
import time
from datetime import datetime, timezone

import config
from modules import support_access_store as store

logger = logging.getLogger(__name__)

DESC_MIN, DESC_MAX = 10, 1500
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SECRET_KEY_RE = re.compile(r"token|secret|password|passwd|authorization|api_?key|cookie", re.I)

# What the owner may do while inside a customer's server. Settings and their direct helpers only.
SUPPORT_GET = frozenset({"me", "guild", "meta", "config", "export", "welcome_preview", "schedules", "quarantine",
                         "autoresponders", "prefix_commands", "announcements", "music", "level_roles", "server_health", "rr_panels"})
SUPPORT_POST = frozenset({"save", "reset", "import_check", "schedule_add", "schedule_delete", "quarantine_role_set",
                          "autoresponder_add", "autoresponder_delete", "prefix_set", "prefix_command_save", "prefix_command_delete", "announcement_add", "announcement_delete",
                          "bot_action", "level_role_add", "level_role_remove", "rr_create", "rr_delete", "support_exit", "logout"})
# Server administration (api/dash_guild_admin.py): members, bans, timeouts, roles & permissions, channels, message cleanup.
# Allowed in support mode ONLY with the wider consent wording shown to the customer (dashboard "Setup help"). In a support
# session the actor is the bot itself (its permissions and its rank), the requesting customer cannot be acted on, every
# write is audited fail-closed like any other support action, and reads are audited too.
GUILD_ADMIN_GET = frozenset({"members_list", "member_profile", "bans_list", "timeouts_list", "roles_list", "channels_list",
                             "channel_overwrites", "mod_warns", "mod_messages"})
GUILD_ADMIN_POST = frozenset({"member_kick", "member_ban", "member_unban", "member_nick", "member_role", "member_timeout",
                              "member_untimeout", "role_create", "role_edit", "role_delete", "channel_create", "channel_edit",
                              "channel_delete", "channel_lock", "channel_unlock", "channel_overwrite_set", "mod_delete_messages",
                              "invite_create"})      # also needs the customer's separate invite permission (checked in the route)
SUPPORT_GET = SUPPORT_GET | GUILD_ADMIN_GET
SUPPORT_POST = SUPPORT_POST | GUILD_ADMIN_POST
# Reviewed and refused in support mode (member data, punishing members, money, private conversations). Listed so a test can
# prove no route was forgotten: a NEW route fails that test until someone decides which side it belongs on.
SUPPORT_REVIEWED_DENIED = frozenset({
    "raid_review", "raid_action", "warn_remove", "warn_add", "warns_clear", "timeout_set", "applications",
    "application_submissions", "tickets", "ticket_messages", "giveaway_start", "giveaways", "moderation", "analytics",
    "checkout", "dropbox", "dropbox_delivery", "dropbox_read", "dropbox_send", "dropbox_delete", "xp_member", "xp_board",
    "xp_change", "xp_reset_server", "audit", "billing"})
CUSTOMER_ACTIONS = frozenset({"support_status", "support_request", "support_consent", "support_revoke"})
OWNER_GET = frozenset({"owner_support_requests", "owner_support_request", "owner_support_audit"})
OWNER_POST = frozenset({"owner_support_start", "owner_support_end", "owner_support_status", "owner_support_test_start"})
NO_PRE_AUDIT = frozenset({"support_exit", "logout"})       # these write their own session_end row

END_MESSAGES = {
    "ended": "This support session has ended.",
    "expired": "This support session expired.",
    "consent_ended": "The administrator's consent for support access has ended.",
    "revoked_by_customer": "The administrator revoked support access.",
    "revoked_by_owner": "This support session was ended by the owner.",
    "owner_lost_access": "Your owner access is no longer valid.",
    "superseded": "A newer support session replaced this one.",
}


# ───────────────────────── owner identity ─────────────────────────

def is_support_owner(sess: dict) -> bool:
    """The real owner only (DISCORD_CLONE_ADMIN_IDS), and never from inside a support session. Decided on the server from
    the Discord id stored in the session at OAuth login, never from anything the browser sends."""
    if sess.get("support"):
        return False
    try:
        return int(sess["user"]["id"]) in set(config.DISCORD_CLONE_ADMIN_IDS)
    except (KeyError, TypeError, ValueError):
        return False


def require_owner(D, sess: dict) -> None:
    if not is_support_owner(sess):
        D._fail(403, "You don't have access to that.")
    D._require_section(sess, "access")          # same owner-session age rule as the rest of the owner area


# ───────────────────────── views ─────────────────────────

def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _bot_label(row: dict) -> str:
    return (row.get("bot_name") or "").strip() or ("PRIME BOT" if not row.get("clone_id") else f"Clone #{row.get('clone_id')}")


def view(req: dict, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    return {"id": str(req["id"]), "clone_id": int(req["clone_id"]) or None, "guild_id": str(req["guild_id"]),
            "guild_name": req["guild_name"], "customer_id": req["customer_id"], "customer_name": req["customer_name"],
            "bot_name": _bot_label(req), "description": req["description"], "status": req["status"],
            "consent": store.consent_state(req, now), "consent_expires_at": _iso(req.get("consent_expires_at")),
            "created_at": _iso(req["created_at"]), "last_activity_at": _iso(req["last_activity_at"]),
            "live_sessions": int(req.get("live_sessions") or 0), "session_count": int(req.get("session_count") or 0)}


def session_view(s: dict) -> dict:
    return {"id": s["id"], "owner_name": s["owner_name"], "started_at": _iso(s["started_at"]), "expires_at": _iso(s["expires_at"]),
            "ended_at": _iso(s.get("ended_at")), "end_reason": s.get("end_reason")}


def audit_view(a: dict, with_changes: bool = True) -> dict:
    out = {"id": str(a["id"]), "session_id": a["session_id"], "request_id": str(a["request_id"]) if a.get("request_id") else None,
           "owner_id": a["owner_id"], "owner_name": a["owner_name"], "customer_id": a["customer_id"],
           "guild_id": str(a["guild_id"]) if a.get("guild_id") else None, "clone_id": int(a["clone_id"]) or None,
           "event": a["event"], "action": a["action"], "module": a["module"], "result": a["result"],
           "created_at": _iso(a["created_at"])}
    if with_changes:
        out["changes"], out["detail"] = a.get("changes") or {}, a.get("detail") or {}
    return out


def context_view(row: dict) -> dict:
    """What the banner shows. Built from the database row (authoritative), not from the login payload."""
    now = row.get("now") or datetime.now(timezone.utc)
    return {"id": row["id"], "request_id": str(row["request_id"]), "guild_id": str(row["guild_id"]),
            "guild_name": row.get("guild_name") or "", "clone_id": int(row["clone_id"]) or None,
            "bot_name": _bot_label(row), "customer_id": row["customer_id"], "customer_name": row.get("customer_name") or "",
            "owner_name": row["owner_name"], "started_at": _iso(row["started_at"]), "expires_at": _iso(row["expires_at"]),
            "seconds_left": max(0, int((row["expires_at"] - now).total_seconds()))}


def clean_description(raw) -> str:
    text = CTRL_RE.sub("", str(raw or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def safe_args(body: dict) -> dict:
    """The request's arguments for the audit row: no secrets, values cut short, nothing nested deeper than text."""
    out = {}
    for k, v in (body or {}).items():
        if k in ("action", "guild_id", "clone_id") or SECRET_KEY_RE.search(str(k)):
            continue
        if isinstance(v, (dict, list)):
            out[str(k)[:40]] = f"<{type(v).__name__} of {len(v)}>"
        else:
            out[str(k)[:40]] = str(v)[:200]
        if len(out) >= 20:
            break
    return out


# ───────────────────────── audit helpers ─────────────────────────

async def audit_session_end(row: dict, reason: str) -> None:
    """Exactly one session_end row, written by whoever actually ended the session."""
    try:
        await store.audit_add(row["id"], "session_end", request_id=row["request_id"], owner_id=row["owner_id"],
                              owner_name=row["owner_name"], customer_id=row["customer_id"], guild_id=row["guild_id"],
                              clone_id=row["clone_id"], result="ok", detail={"reason": reason})
    except Exception:
        logger.exception("support: couldn't write the session_end audit row for %s", row.get("id"))


async def sweep() -> None:
    """Closes sessions that are past their time or whose consent is gone (writes their audit rows). Called whenever the
    owner or a customer looks at support data, and on every support-mode request through guard()."""
    try:
        for row in await store.expire_due():
            await audit_session_end(row, row.get("end_reason") or "expired")
    except Exception:
        logger.exception("support: expiry sweep failed")


# ───────────────────────── support-mode request handling ─────────────────────────

async def guard(D, sess: dict) -> dict:
    """Validates the support session behind this request against the database. Returns the session with an authoritative
    `support` dict, or raises 401 {code: support_ended}."""
    sup = sess.get("support") or {}
    sid = str(sup.get("id") or "")
    row = await store.check_session(sid) if sid else None
    if row is None:
        D._fail(401, END_MESSAGES["ended"], "support_ended")
    problem = store.session_problem(row)
    if problem is None and (str(row["owner_id"]) != str(sess["user"]["id"]) or int(row["owner_id"]) not in set(config.DISCORD_CLONE_ADMIN_IDS)):
        problem = "owner_lost_access"
    if problem:
        if problem != "ended":
            ended = await store.end_session(sid, problem)
            if ended:
                await audit_session_end(ended, problem)
        D._fail(401, END_MESSAGES.get(problem, END_MESSAGES["ended"]), "support_ended")
    return {**sess, "support": context_view(row)}


async def enter(D, sess: dict, method: str, action: str, query, body: dict, ctx: dict) -> dict:
    """Runs first on every request that carries a support session. Raises to refuse; returns the validated session."""
    sess = await guard(D, sess)
    sup = sess["support"]
    ctx.update(active=True, support=sup, action=action or "", method=method, audit_id=None, owner_id=str(sess["user"]["id"]),
               module=str(((body or {}).get("module") if method == "POST" else (query.get("module") or [""])[0]) or "")[:60])
    allowed = SUPPORT_POST if method == "POST" else SUPPORT_GET
    if action not in allowed:
        ctx["denied"] = True
        raise D._Reply(403, {"ok": False, "code": "support_denied",
                             "message": "That isn't available in owner support mode."})
    if action in NO_PRE_AUDIT or action == "me":
        return sess
    if method == "POST":
        # Fail closed: a write that can't be recorded is not performed.
        try:
            ctx["audit_id"] = await _audit_action(sup, ctx, "started", detail={"args": safe_args(body)})
        except Exception:
            logger.exception("support: audit write failed; refusing the action")
            raise D._Reply(503, {"ok": False, "message": "Couldn't record this in the support audit log, so it was not done."})
    return sess


async def _audit_action(sup: dict, ctx: dict, result: str, detail=None, changes=None) -> int:
    return await store.audit_add(sup["id"], "action", request_id=int(sup["request_id"]), owner_id=_owner_of(ctx),
                                 owner_name=sup["owner_name"], customer_id=sup["customer_id"], guild_id=int(sup["guild_id"]),
                                 clone_id=sup["clone_id"], action=ctx.get("action", ""), module=ctx.get("module", ""),
                                 result=result, changes=changes, detail=detail)


def _owner_of(ctx: dict) -> str:
    return str(ctx.get("owner_id") or "")


async def finish(ctx: dict, status: int) -> None:
    """Called once per request after the reply is decided (never raises)."""
    if not ctx.get("active") or ctx.get("action") in NO_PRE_AUDIT:
        return
    sup = ctx["support"]
    result = "ok" if status < 400 else ("denied" if status < 500 else "error")
    try:
        if ctx.get("audit_id"):
            await store.audit_set(ctx["audit_id"], result, changes=ctx.get("changes"), module=ctx.get("module") or None)
        elif ctx.get("action") != "me":
            event = "denied" if ctx.get("denied") else "action"
            await store.audit_add(sup["id"], event, request_id=int(sup["request_id"]), owner_id=_owner_of(ctx),
                                  owner_name=sup["owner_name"], customer_id=sup["customer_id"], guild_id=int(sup["guild_id"]),
                                  clone_id=sup["clone_id"], action=ctx.get("action", ""), module=ctx.get("module", ""),
                                  result=result, changes=ctx.get("changes"),
                                  detail={"read": True} if ctx.get("method") == "GET" else None)
        if ctx.get("method") == "POST" and result == "ok":
            await store.touch_request(int(sup["request_id"]))
    except Exception:
        logger.exception("support: couldn't finish the audit row")


async def exit_session(D, sess: dict, reason: str = "exit") -> None:
    sup = sess["support"]
    ended = await store.end_session(sup["id"], reason)
    if ended:
        await audit_session_end(ended, reason)


# ───────────────────────── customer routes ─────────────────────────

async def _own_request(D, gid: int, raw_id) -> dict:
    """The request must belong to THIS server on THIS bot (the one the caller was just authorised for): no guessing ids."""
    try:
        rid = int(str(raw_id))
    except (TypeError, ValueError):
        D._fail(422, "Pick a request.")
    req = await store.get_request(rid)
    if not req or int(req["guild_id"]) != int(gid) or int(req["clone_id"]) != store.ck(D._cid()):
        D._fail(404, "That request wasn't found.")
    return req


async def _bot_name(D) -> str:
    cid = D._cid()
    if not cid:
        return "PRIME BOT"
    row = await D._clone_row(cid)
    return (row or {}).get("bot_username") or f"Clone #{cid}"


async def customer_status(D, sess, gid, q) -> dict:
    await sweep()
    req = await store.latest_for_guild(gid, D._cid())
    limits = {"consent_default_hours": config.SUPPORT_CONSENT_DEFAULT_HOURS, "consent_max_hours": config.SUPPORT_CONSENT_MAX_HOURS,
              "session_minutes": config.SUPPORT_SESSION_MINUTES, "description_min": DESC_MIN, "description_max": DESC_MAX}
    if not req:
        return {"ok": True, "request": None, "limits": limits, "sessions": [], "activity": []}
    sessions = await store.sessions_for_request(req["id"], 10)
    acts = await store.audit_list(request_id=req["id"], limit=30)
    activity = [{"event": a["event"], "action": a["action"], "module": a["module"], "result": a["result"],
                 "at": _iso(a["created_at"]), "who": a["owner_name"]}
                for a in acts if a["event"] in ("session_start", "session_end", "consent_granted", "consent_revoked")
                or (a["event"] == "action" and a["result"] == "ok" and not (a.get("detail") or {}).get("read"))]
    return {"ok": True, "request": view(req), "limits": limits, "sessions": [session_view(s) for s in sessions],
            "activity": activity}


async def customer_request(D, sess, gid, body) -> dict:
    uid = str(int(sess["user"]["id"]))
    D._owner_rate(sess, "support_request", 4, 3600)
    desc = clean_description(body.get("description"))
    if len(desc) < DESC_MIN:
        D._fail(422, f"Tell me a little more about what you need help with (at least {DESC_MIN} characters).")
    if len(desc) > DESC_MAX:
        D._fail(422, f"Please keep it under {DESC_MAX} characters.")
    latest = await store.latest_for_guild(gid, D._cid())
    if latest and latest["status"] in store.LIVE:
        D._fail(409, "This server already has an open request. You can follow it below.")
    if latest and config.SUPPORT_REQUEST_COOLDOWN_MINUTES:
        age = (datetime.now(timezone.utc) - latest["updated_at"]).total_seconds()
        if age < config.SUPPORT_REQUEST_COOLDOWN_MINUTES * 60:
            D._fail(429, "Please wait a few minutes before opening another request.")
    info = await D._guild_info(gid)
    req = await store.create_request(D._cid(), gid, info.get("name") or "", uid, sess["user"].get("username") or "",
                                     await _bot_name(D), desc)
    if not req:
        D._fail(409, "This server already has an open request. You can follow it below.")
    try:
        await store.audit_add(f"request-{req['id']}", "request_created", request_id=req["id"], customer_id=uid,
                              guild_id=gid, clone_id=D._cid(), result="ok")
    except Exception:
        logger.exception("support: request_created audit failed")
    return {"ok": True, "request": view(req)}


async def customer_consent(D, sess, gid, body) -> dict:
    D._owner_rate(sess, "support_consent", 10, 3600)
    req = await _own_request(D, gid, body.get("request_id"))
    if req["status"] not in store.LIVE:
        D._fail(409, "This request is closed. Open a new one if you still need help.")
    try:
        hours = float(body.get("hours", config.SUPPORT_CONSENT_DEFAULT_HOURS))
    except (TypeError, ValueError):
        D._fail(422, "Choose how long to allow access.")
    if not (1 <= hours <= config.SUPPORT_CONSENT_MAX_HOURS):
        D._fail(422, f"Access can be allowed for 1 to {config.SUPPORT_CONSENT_MAX_HOURS} hours.")
    if body.get("confirm") is not True:
        D._fail(422, "Please confirm that you allow the bot owner to change this server's bot settings.")
    # Invite creation is a normal server-admin tool, not a separate consent checkbox.
    # Keep the legacy flag false; active support-session consent is still required for all actions.
    updated = await store.grant_consent(req["id"], hours, False)
    if not updated:
        D._fail(409, "This request is closed. Open a new one if you still need help.")
    try:
        await store.audit_add(f"request-{req['id']}", "consent_granted", request_id=req["id"], customer_id=str(sess["user"]["id"]),
                              owner_name=sess["user"].get("username") or "", guild_id=gid, clone_id=D._cid(), result="ok",
                              detail={"hours": hours, "by": str(sess["user"]["id"])})
    except Exception:
        logger.exception("support: consent_granted audit failed")
    return {"ok": True, "request": view(updated)}


async def customer_revoke(D, sess, gid, body) -> dict:
    D._owner_rate(sess, "support_revoke", 20, 3600)
    req = await _own_request(D, gid, body.get("request_id"))
    updated = await store.revoke_consent(req["id"], close=bool(body.get("close")))
    for row in await store.end_sessions_for_request(req["id"], "revoked_by_customer"):
        await audit_session_end(row, "revoked_by_customer")
    try:
        await store.audit_add(f"request-{req['id']}", "consent_revoked", request_id=req["id"], customer_id=str(sess["user"]["id"]),
                              owner_name=sess["user"].get("username") or "", guild_id=gid, clone_id=D._cid(), result="ok",
                              detail={"closed": bool(body.get("close")), "by": str(sess["user"]["id"])})
    except Exception:
        logger.exception("support: consent_revoked audit failed")
    return {"ok": True, "request": view(updated)}


# ───────────────────────── owner routes ─────────────────────────

def _cursor(q):
    raw = q("before")
    if raw is not None and not str(raw).isdigit():
        return "bad"
    return int(raw) if raw else None


async def owner_requests(D, q) -> dict:
    await sweep()
    before = _cursor(q)
    if before == "bad":
        D._fail(422, "Bad cursor.")
    status = q("status") or "live"
    if status not in ("live", "all", *store.STATUSES):
        D._fail(422, "Unknown status.")
    rows = await store.list_requests(None if status == "all" else status, q("q"), before_id=before, limit=50)
    now = datetime.now(timezone.utc)
    return {"ok": True, "requests": [view(r, now) for r in rows],
            "next": str(rows[-1]["id"]) if len(rows) == 50 else None}


async def owner_request(D, q) -> dict:
    await sweep()
    raw = q("id")
    if not str(raw or "").isdigit():
        D._fail(422, "Pick a request.")
    req = await store.get_request(int(raw))
    if not req:
        D._fail(404, "That request wasn't found.")
    sessions = await store.sessions_for_request(req["id"], 20)
    audit = await store.audit_list(request_id=req["id"], limit=100)
    return {"ok": True, "request": view(req), "sessions": [session_view(s) for s in sessions],
            "audit": [audit_view(a) for a in audit]}


async def owner_audit(D, q) -> dict:
    before = _cursor(q)
    if before == "bad":
        D._fail(422, "Bad cursor.")
    rid, sid = q("request_id"), q("session_id")
    if rid is not None and not str(rid).isdigit():
        D._fail(422, "Bad request id.")
    rows = await store.audit_list(request_id=int(rid) if rid else None, session_id=sid or None, before_id=before,
                                  limit=100, only_changes=q("changes") == "1")
    return {"ok": True, "entries": [audit_view(a) for a in rows],
            "next": str(rows[-1]["id"]) if len(rows) == 100 else None}


async def prep_start(D, sess, body) -> dict:
    """prepare() for owner_support_start (api/dash.py runs it through the fail-closed owner audit, step-up required)."""
    require_owner(D, sess)
    raw = body.get("request_id")
    if not str(raw or "").isdigit():
        return {"_error": (422, "Pick a request.")}
    rid = int(raw)

    async def fn():
        await sweep()
        req = await store.get_request(rid)
        if not req:
            D._fail(404, "That request wasn't found.")
        state = store.consent_state(req)
        if state != "active":
            D._fail(409, {"none": "The administrator hasn't authorised access yet.", "expired": "The administrator's consent has expired.",
                          "revoked": "The administrator revoked access.", "closed": "This request is closed."}[state])
        # Point this request at the right bot, then confirm that bot is still in the server (same checks every later request makes).
        await D._enter_clone(req["clone_id"] or None)
        try:
            present = str(req["guild_id"]) in await D._bot_guild_ids()
        except D.DiscordError:
            D._fail(502, "Couldn't reach Discord. Try again in a moment.")
        if not present:
            D._fail(409, "The bot isn't in that server any more.")
        owner = sess["user"]
        row = await store.create_session(rid, owner["id"], owner.get("username") or "", config.SUPPORT_SESSION_MINUTES)
        if not row:
            D._fail(409, "The administrator's consent changed just now. Refresh and try again.")
        try:
            await store.audit_add(row["id"], "session_start", request_id=rid, owner_id=str(owner["id"]), owner_name=owner.get("username") or "",
                                  customer_id=req["customer_id"], guild_id=req["guild_id"], clone_id=req["clone_id"], result="ok",
                                  detail={"expires_at": _iso(row["expires_at"]), "superseded": row.get("superseded") or []})
        except Exception:
            logger.exception("support: session_start audit failed; ending the session")
            await store.end_session(row["id"], "exit")
            D._fail(503, "Couldn't record this in the support audit log, so it was not started.")
        payload = {"kind": "dash", "iat": time.time(), "guilds": [],
                   "user": {**{k: owner.get(k) for k in ("id", "avatar_url")},
                            "username": f"{owner.get('username') or 'Owner'} (owner support)"},
                   "support": {"id": row["id"]}}            # everything else is re-read from the database on every request
        try:
            support_sid = await D.db.create_login_session(payload)
        except Exception:
            await store.end_session(row["id"], "exit")
            raise
        info = await store.check_session(row["id"])
        return {"support_sid": support_sid, "support": context_view(info), "path": _path(req)}
    return {"target": f"request:{rid}", "fn": fn, "fresh": True, "detail": {"request_id": rid}}



async def prep_test_start(D, sess, body) -> dict:
    """Owner-only, explicitly labelled test access for a server the selected bot is already in.
    This creates a normal, audited support request with a short synthetic consent window; it does
    not weaken or alter the customer consent flow."""
    require_owner(D, sess)
    raw_gid = str(body.get("guild_id") or "").strip()
    raw_cid = str(body.get("clone_id") or "").strip()
    if not raw_gid.isdigit() or len(raw_gid) < 17 or len(raw_gid) > 20:
        return {"_error": (422, "Enter a valid Discord server ID.")}
    if raw_cid and (not raw_cid.isdigit() or len(raw_cid) > 10):
        return {"_error": (422, "Clone ID must be a number, or leave it blank for the main bot.")}
    gid = int(raw_gid)
    cid = int(raw_cid) if raw_cid else None
    owner = sess["user"]

    async def fn():
        await sweep()
        await D._enter_clone(cid)
        try:
            present = str(gid) in await D._bot_guild_ids()
        except D.DiscordError:
            D._fail(502, "Couldn't reach Discord. Try again in a moment.")
        if not present:
            D._fail(409, "That bot is not in the server. Invite it first, then try again.")
        info = await D._guild_info(gid)
        existing = await store.latest_for_guild(gid, cid)
        test_description = "Owner-created test session. No customer consent requested."
        if existing and existing["status"] in store.LIVE:
            if str(existing.get("customer_id")) != str(owner["id"]) or existing.get("description") != test_description:
                D._fail(409, "This server already has a customer support request. Do not use the test shortcut on a customer request.")
            req = existing
        else:
            req = await store.create_request(cid, gid, info.get("name") or "Test server",
                        str(owner["id"]), owner.get("username") or "Owner",
                        await _bot_name(D), test_description)
        if not req:
            D._fail(409, "Couldn't create a test support request for this server.")
        # Synthetic consent is short-lived and only created by this owner-only test route.
        req = await store.grant_consent(req["id"], 0.5)
        if not req:
            D._fail(409, "Couldn't authorise the test session.")
        row = await store.create_session(req["id"], owner["id"], owner.get("username") or "", 30)
        if not row:
            D._fail(409, "Couldn't start the test session. Close any existing request and retry.")
        try:
            await store.audit_add(row["id"], "session_start", request_id=req["id"], owner_id=str(owner["id"]),
                owner_name=owner.get("username") or "", customer_id=str(owner["id"]), guild_id=gid,
                clone_id=cid, result="ok", detail={"test_mode": True, "expires_at": _iso(row["expires_at"])})
        except Exception:
            logger.exception("support: test session audit failed; ending session")
            await store.end_session(row["id"], "exit")
            D._fail(503, "Couldn't record the test session in the audit log, so it was not started.")
        payload = {"kind": "dash", "iat": time.time(), "guilds": [],
                   "user": {**{k: owner.get(k) for k in ("id", "avatar_url")},
                            "username": f"{owner.get('username') or 'Owner'} (TEST SUPPORT)"},
                   "support": {"id": row["id"]}}
        try:
            support_sid = await D.db.create_login_session(payload)
        except Exception:
            await store.end_session(row["id"], "exit")
            raise
        info = await store.check_session(row["id"])
        return {"support_sid": support_sid, "support": context_view(info), "path": _path(req), "test_mode": True}
    return {"target": f"test-server:{gid}:{cid or 0}", "fn": fn, "fresh": True,
            "detail": {"test_mode": True, "guild_id": gid, "clone_id": cid}}



def _path(req: dict) -> str:
    return (f"#/c/{req['clone_id']}/g/{req['guild_id']}" if req["clone_id"] else f"#/g/{req['guild_id']}")


async def prep_end(D, sess, body) -> dict:
    require_owner(D, sess)
    sid, rid = body.get("session_id"), body.get("request_id")
    if not sid and not str(rid or "").isdigit():
        return {"_error": (422, "Pick a session or a request.")}

    async def fn():
        ended = []
        if sid:
            row = await store.end_session(str(sid), "revoked_by_owner")
            ended = [row] if row else []
        else:
            ended = await store.end_sessions_for_request(int(rid), "revoked_by_owner")
        for row in ended:
            await audit_session_end(row, "revoked_by_owner")
        return {"ended": len(ended)}
    return {"target": f"session:{sid}" if sid else f"request:{rid}", "fn": fn}


async def prep_status(D, sess, body) -> dict:
    require_owner(D, sess)
    status = body.get("status")
    if status not in ("resolved", "closed") or not str(body.get("request_id") or "").isdigit():
        return {"_error": (422, "Choose resolved or closed for a request.")}
    rid = int(body["request_id"])

    async def fn():
        req = await store.set_status(rid, status)
        if not req:
            D._fail(404, "That request wasn't found.")
        for row in await store.end_sessions_for_request(rid, "consent_ended"):
            await audit_session_end(row, "consent_ended")
        return {"request": view(req)}
    return {"target": f"request:{rid}", "fn": fn, "detail": {"status": status}}

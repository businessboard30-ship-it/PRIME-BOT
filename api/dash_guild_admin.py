# path: api/dash_guild_admin.py
"""Server administration from the dashboard: members, bans, timeouts, roles & permissions, channels, message cleanup.

Registered into api/dash_server.py's HANDLERS, so every route runs after api/dash.py's _authorised_guild (Manage Server in
THAT server), is rate limited per action, and runs against the bot the request came in on (main bot or a clone) through the
D._token()/D._cid() request context. This module never imports api.dash_server (it is imported by it).

Rules every write follows:
  1. The signed-in admin needs the matching Discord permission themselves (owner and Administrator count), checked here,
     never trusted from the browser.
  2. Role hierarchy: nobody acts on the owner, on themselves or on the bot; the admin may only act on members and roles
     strictly below their top role (the owner is exempt), and the bot's own top role must also be above the target.
  3. A role or channel id is only ever resolved from THIS server's own data, so an id from another server is a 404.
  4. An admin can never hand out a permission they don't hold themselves.
  5. Every change is written to the dashboard audit log and (for member actions) the moderation log.
Reads are cached per bot/server for a few seconds with single-flight, and any write drops that server's cached entries.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import aiohttp

from database import db
from utils import dash_schema as S

logger = logging.getLogger(__name__)

KICK_MEMBERS, BAN_MEMBERS, ADMINISTRATOR = 1 << 1, 1 << 2, 1 << 3
MANAGE_CHANNELS, MANAGE_GUILD, MANAGE_MESSAGES = 1 << 4, 1 << 5, 1 << 13
MANAGE_NICKNAMES, MANAGE_ROLES, MODERATE_MEMBERS = 1 << 27, 1 << 28, 1 << 40
SEND_MESSAGES, CONNECT = 1 << 11, 1 << 20
CREATE_INVITE, VIEW_CHANNEL = 1 << 0, 1 << 10
INVITE_AGES = (1800, 3600, 21600, 43200, 86400, 604800, 0)     # seconds Discord's own picker offers; 0 = never expires
INVITE_USES = (0, 1, 5, 10, 25, 50, 100)                       # 0 = no limit
INVITE_CHANNEL_TYPES = (0, 2, 5, 13, 15, 16)
ALL_PERMS = (1 << 53) - 1

# (name, bit, label). Order is the order the dashboard shows them in.
PERMS = [
    ("administrator", 3, "Administrator"), ("manage_guild", 5, "Manage Server"), ("manage_roles", 28, "Manage Roles"),
    ("manage_channels", 4, "Manage Channels"), ("kick_members", 1, "Kick Members"), ("ban_members", 2, "Ban Members"),
    ("moderate_members", 40, "Timeout Members"), ("manage_nicknames", 27, "Manage Nicknames"),
    ("manage_messages", 13, "Manage Messages"), ("manage_threads", 34, "Manage Threads"),
    ("manage_webhooks", 29, "Manage Webhooks"), ("manage_guild_expressions", 30, "Manage Expressions"),
    ("manage_events", 33, "Manage Events"), ("view_audit_log", 7, "View Audit Log"),
    ("view_guild_insights", 19, "View Server Insights"), ("create_instant_invite", 0, "Create Invite"),
    ("change_nickname", 26, "Change Nickname"), ("view_channel", 10, "View Channels"),
    ("send_messages", 11, "Send Messages"), ("send_messages_in_threads", 38, "Send Messages in Threads"),
    ("create_public_threads", 35, "Create Public Threads"), ("create_private_threads", 36, "Create Private Threads"),
    ("send_tts_messages", 12, "Send TTS Messages"), ("embed_links", 14, "Embed Links"), ("attach_files", 15, "Attach Files"),
    ("add_reactions", 6, "Add Reactions"), ("use_external_emojis", 18, "Use External Emoji"),
    ("use_external_stickers", 37, "Use External Stickers"), ("mention_everyone", 17, "Mention @everyone"),
    ("read_message_history", 16, "Read Message History"), ("use_application_commands", 31, "Use Slash Commands"),
    ("send_voice_messages", 46, "Send Voice Messages"), ("send_polls", 49, "Create Polls"),
    ("use_external_apps", 50, "Use External Apps"), ("connect", 20, "Connect (voice)"), ("speak", 21, "Speak"),
    ("stream", 9, "Video / Stream"), ("use_vad", 25, "Use Voice Activity"), ("priority_speaker", 8, "Priority Speaker"),
    ("mute_members", 22, "Mute Members"), ("deafen_members", 23, "Deafen Members"), ("move_members", 24, "Move Members"),
    ("request_to_speak", 32, "Request to Speak"), ("create_events", 44, "Create Events"),
    ("use_soundboard", 42, "Use Soundboard"), ("create_guild_expressions", 43, "Create Expressions"),
]
PERM_BIT = {n: 1 << b for n, b, _l in PERMS}
PERM_LABEL = {n: l for n, _b, l in PERMS}
# Guild-wide powers that make no sense as a channel overwrite.
_GUILD_ONLY = {"administrator", "manage_guild", "kick_members", "ban_members", "moderate_members", "manage_nicknames",
               "change_nickname", "manage_guild_expressions", "view_audit_log", "view_guild_insights",
               "create_guild_expressions"}
CHANNEL_PERM_NAMES = [n for n, _b, _l in PERMS if n not in _GUILD_ONLY]
DANGEROUS = ["administrator", "manage_guild", "manage_roles", "manage_channels", "kick_members", "ban_members",
             "moderate_members", "manage_messages", "manage_webhooks", "mention_everyone"]

LOCK_TEXT = PERM_BIT["send_messages"] | PERM_BIT["send_messages_in_threads"] | PERM_BIT["create_public_threads"] | PERM_BIT["create_private_threads"]
LOCK_VOICE = CONNECT
KIND_TYPE = {"text": 0, "voice": 2, "category": 4}
TYPE_KIND = {0: "text", 2: "voice", 4: "category", 5: "announcement", 13: "stage", 15: "forum", 16: "media"}
MAX_TIMEOUT_MIN = 28 * 24 * 60
MAX_SLOWMODE = 21600
LIST_PAGE = 50
SCAN_MAX_PAGES = 5            # bans/timeouts are scanned from at most 5 x 1000 entries and the page says when that cut it short
PURGE_MAX = 100
BULK_MAX_AGE_MS = 14 * 24 * 3600 * 1000 - 3600 * 1000


# ───────────────────────── small helpers ─────────────────────────

def _get(src, key):
    return src(key) if callable(src) else src.get(key)


def _snow(D, raw, what="member"):
    from modules import admin_inspect as ai
    n = ai.parse_snowflake(str(raw or ""))
    if n is None:
        D._fail(400, f"That doesn't look like a {what} ID.")
    return n


def _text(raw, limit):
    return S._clean_text(raw, limit) or ""


def _flag(raw):
    return raw is True or str(raw).lower() in ("1", "true", "yes", "on")


def _int(D, raw, lo, hi, what):
    s = str(raw if raw is not None else "").strip()
    if not s.lstrip("-").isdigit() or not lo <= int(s) <= hi:
        D._fail(422, f"{what} must be a whole number from {lo} to {hi}.")
    return int(s)


def _snow_ms(sid):
    return (int(sid) >> 22) + 1420070400000


def perm_names(bits):
    return [n for n, _b, _l in PERMS if int(bits) & PERM_BIT[n]]


def perm_bits(D, names, allowed=None, what="permissions"):
    """List of permission names -> bitfield. Unknown names are a 422, never silently dropped."""
    if names is None:
        return 0
    if not isinstance(names, list) or len(names) > len(PERMS):
        D._fail(422, f"Send {what} as a list of permission names.")
    out = 0
    for n in names:
        n = str(n)
        if n not in PERM_BIT or (allowed is not None and n not in allowed):
            D._fail(422, f"'{n[:40]}' isn't a permission I can set here.")
        out |= PERM_BIT[n]
    return out


def effective_perms(owner_id, uid, role_ids, role_perms, gid):
    """Guild-level permissions of a member (owner and Administrator hold everything)."""
    if owner_id is not None and int(owner_id) == int(uid):
        return ALL_PERMS
    p = int(role_perms.get(int(gid), 0))
    for r in role_ids:
        p |= int(role_perms.get(int(r), 0))
    return ALL_PERMS if p & ADMINISTRATOR else p


def avatar_url(u):
    uid = str(u.get("id") or "0")
    if u.get("avatar"):
        return f"https://cdn.discordapp.com/avatars/{uid}/{u['avatar']}.png?size=64"
    return f"https://cdn.discordapp.com/embed/avatars/{(int(uid) >> 22) % 6 if uid.isdigit() else 0}.png"


def _label(m):
    u = m.get("user") or {}
    return m.get("nick") or u.get("global_name") or u.get("username") or "Unknown"


def _until(m):
    raw = m.get("communication_disabled_until")
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return t if t > datetime.now(timezone.utc) else None


# ───────────────────────── Discord access ─────────────────────────

async def _dc(D, method, path, *, reason=None, body=None, query=None):
    """One Discord REST call as this request's bot. Returns (status, json-or-None). One quiet retry on 429 / 5xx GET."""
    headers = {"Authorization": f"Bot {D._token()}"}
    if reason:
        headers["X-Audit-Log-Reason"] = quote(reason[:400], safe="")
    kw = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=10)}
    if body is not None:
        kw["json"] = body
    if query:
        kw["params"] = query
    s = D._http()
    for attempt in range(2):
        async with s.request(method, f"{D.DISCORD_API}{path}", **kw) as r:
            if r.status == 429 and attempt == 0:
                try:
                    wait = float((await r.json(content_type=None)).get("retry_after", 1))
                except Exception:
                    wait = 1.0
                await asyncio.sleep(min(wait, 3))
                continue
            if r.status in (500, 502, 503, 504) and attempt == 0 and method == "GET":
                await asyncio.sleep(0.6)
                continue
            data = None
            if r.status != 204:
                try:
                    data = await r.json(content_type=None)
                except Exception:
                    data = None
            return r.status, data
    return 502, None


_DISCORD_CODES = {
    50013: "I'm missing a permission for that. Check my role's permissions in Server Settings > Roles.",
    50001: "I can't see that channel. Give me View Channel there.",
    50035: "Discord didn't accept those values.",
    30005: "This server has reached Discord's role limit (250).",
    30013: "This server has reached Discord's channel limit.",
    10007: "That member isn't in this server.",
    10008: "That message is already gone.",
    10011: "That role no longer exists.",
    10003: "That channel no longer exists.",
    10026: "That person isn't banned.",
    50016: "Slowmode is out of range.",
    20028: "Discord is rate limiting that. Try again in a few seconds.",
}


def _problem(D, status, data, what="that"):
    """Turn a Discord failure into the right dashboard error."""
    code = int((data or {}).get("code") or 0) if isinstance(data, dict) else 0
    if code in _DISCORD_CODES:
        D._fail(422 if status in (400, 403, 404) else 502, _DISCORD_CODES[code])
    if status == 403:
        D._fail(422, f"Discord refused {what}. Make sure my role is above the target and that I have the permission.")
    if status == 404:
        D._fail(404, f"{what[:1].upper() + what[1:]} no longer exists. Refresh the list.")
    if status == 429:
        D._fail(429, "Discord is rate limiting that. Try again in a few seconds.")
    D._fail(502, "Discord didn't accept that. Try again in a moment.")


def _ok(status):
    return 200 <= status < 300


def _bust(D, gid):
    """Drop every cached read for this server (this bot only). Called after any write."""
    cid = D._cid()
    for k in list(D._cache):
        key = k[1] if isinstance(k, tuple) and len(k) == 2 else None
        if k[0] == cid and isinstance(key, tuple) and len(key) > 1 and key[1] == gid and \
                (str(key[0]).startswith("gm_") or key[0] in ("meta", "guild", "perm")):
            D._cache.pop(k, None)


async def _cached_fetch(D, key, ttl, factory):
    hit = D._cached(key, ttl)
    if hit is not None:
        return hit

    async def run():
        return D._store(key, ttl, await factory())
    return await D._once(key, run)


async def _channels(D, gid):
    async def fetch():
        st, data = await _dc(D, "GET", f"/guilds/{gid}/channels")
        if st != 200 or not isinstance(data, list):
            D._fail(502, "Couldn't reach Discord. Try again in a moment.")
        return data
    return await _cached_fetch(D, ("gm_channels", gid), 30, fetch)


# ───────────────────────── actor / bot context ─────────────────────────

class Ctx:
    """Who is acting, what they and the bot may do, and the guild's role table. Built once per request."""

    def __init__(self, D, gid, uid, owner_id, my_roles, role_perms, pos, bot_id, bot_roles, info, protected=()):
        self.D, self.gid, self.uid, self.owner_id = D, gid, uid, owner_id
        self.protected = {int(x) for x in protected}      # people nobody may act on in this session (the customer, in support mode)
        self.my_roles, self.role_perms, self.pos, self.bot_id, self.info = my_roles, role_perms, pos, bot_id, info
        self.is_owner = uid == owner_id
        self.perms = effective_perms(owner_id, uid, my_roles, role_perms, gid)
        self.bot_perms = effective_perms(owner_id, bot_id, bot_roles, role_perms, gid)
        self.my_top = S.top_position(my_roles, pos)
        self.bot_top = S.top_position(bot_roles, pos)
        self.roles = {int(r["id"]): r for r in info.get("roles", [])}

    def can(self, mask):
        return bool(self.perms & (ADMINISTRATOR | mask))

    def bot_can(self, mask):
        return bool(self.bot_perms & (ADMINISTRATOR | mask))


async def _bot_identity(D):
    hit = D._cached("gm_botid", 300)
    if hit is not None:
        return hit
    me = await D._bot_get("/users/@me")
    return D._store("gm_botid", 300, int(me["id"]))


async def _ctx(D, sess, gid):
    uid = int(sess["user"]["id"])
    sup = sess.get("support")
    try:
        bot_id = await _bot_identity(D)
        if sup:
            # Owner support session: the owner is not a member of the customer's server, so there is no member record to read.
            # They act with the BOT's authority in this one server: exactly the bot's permissions and the bot's rank, never more.
            # The customer who asked for help is protected from kick/ban/timeout/role changes (they consented to help, not to this).
            bot_member, info = await asyncio.gather(D._bot_get(f"/guilds/{gid}/members/{bot_id}"), D._guild_info(gid))
            bot_roles = [int(x) for x in bot_member.get("roles", [])]
            role_perms = {int(r["id"]): int(r.get("permissions") or 0) for r in info.get("roles", [])}
            pos = {int(r["id"]): int(r.get("position") or 0) for r in info.get("roles", [])}
            return Ctx(D, gid, uid, int(info["owner_id"]), bot_roles, role_perms, pos, bot_id, bot_roles, info,
                       protected=[sup.get("customer_id")] if sup.get("customer_id") else [])
        (owner_id, my_roles, role_perms, pos), bot_member = await asyncio.gather(
            D._actor_perms(gid, uid), D._bot_get(f"/guilds/{gid}/members/{bot_id}"))
        info = await D._guild_info(gid)
    except D.DiscordError:
        D._fail(502, "Couldn't reach Discord. Try again in a moment.")
    return Ctx(D, gid, uid, owner_id, my_roles, role_perms, pos, bot_id, [int(x) for x in bot_member.get("roles", [])], info)


def _need(c, mask, label):
    if not c.can(mask):
        c.D._fail(403, f"You need the {label} permission for this.")


def _need_bot(c, mask, label):
    if not c.bot_can(mask):
        c.D._fail(422, f"I need the {label} permission for this. Give it to my role in Server Settings > Roles.")


def _abilities(c):
    def pair(mask):
        return {"you": c.can(mask), "bot": c.bot_can(mask)}
    return {"kick": pair(KICK_MEMBERS), "ban": pair(BAN_MEMBERS), "timeout": pair(MODERATE_MEMBERS),
            "nick": pair(MANAGE_NICKNAMES), "roles": pair(MANAGE_ROLES), "channels": pair(MANAGE_CHANNELS),
            "messages": pair(MANAGE_MESSAGES), "owner": c.is_owner}


def _role_list(c):
    return [{"id": str(r["id"]), "name": r.get("name", ""), "color": int(r.get("color") or 0),
             "position": int(r.get("position") or 0), "managed": bool(r.get("managed"))}
            for r in sorted(c.info.get("roles", []), key=lambda r: -int(r.get("position") or 0)) if int(r["id"]) != c.gid]


def _target_problem(c, target_id, role_ids, what="act on"):
    """None, or (status, text): the actor, then the bot, must outrank the target."""
    if target_id == c.owner_id:
        return 403, "Nobody can do that to the server owner."
    if target_id == c.uid:
        return 403, "You can't do this to yourself."
    if target_id == c.bot_id:
        return 403, "I can't do that to myself."
    if target_id in c.protected:
        return 403, "That's the person who asked for support, so this isn't available on them."
    top = S.top_position(role_ids, c.pos)
    if not c.is_owner and top >= c.my_top:
        return 403, "That person's top role is not below yours."
    if top >= c.bot_top:
        return 422, "That person's top role is at or above mine. Move my role higher in Server Settings > Roles."
    return None


async def _member_or_none(D, gid, uid):
    st, data = await _dc(D, "GET", f"/guilds/{gid}/members/{uid}")
    if st == 404:
        return None
    if st != 200 or not isinstance(data, dict):
        D._fail(502, "Couldn't reach Discord. Try again in a moment.")
    return data


async def _member_required(D, gid, uid):
    m = await _member_or_none(D, gid, uid)
    if m is None:
        D._fail(404, "That person isn't in this server.")
    return m


def _role_problem(c, rid, what="manage"):
    """(role, None) or (None, (status, text)) for a role the actor wants to assign/edit/delete."""
    role = c.roles.get(int(rid))
    if role is None or int(rid) == c.gid:
        return None, (404, "That role doesn't exist in this server.")
    if role.get("managed"):
        return None, (422, "That role is managed by an integration and can't be changed here.")
    pos = int(role.get("position") or 0)
    if not c.is_owner and pos >= c.my_top:
        return None, (403, "That role is not below your top role.")
    if pos >= c.bot_top:
        return None, (422, "That role is at or above mine. Move my role higher in Server Settings > Roles.")
    return role, None


def _role_or_fail(c, rid):
    role, bad = _role_problem(c, rid)
    if bad:
        c.D._fail(*bad)
    return role


# ───────────────────────── logging ─────────────────────────

async def _record(D, sess, gid, module, label, old, new, *, kind=None, target=None, reason=""):
    """Audit-log row for the dashboard, plus a moderation-log case for member actions. Neither can fail the action."""
    uid = int(sess["user"]["id"])
    try:
        await db.dash_audit_add(gid, str(uid), sess["user"].get("username") or "Unknown", module,
                                {label: {"from": old, "to": new}}, S.AUDIT_RETENTION_DAYS)
    except Exception:
        logger.exception("dashboard: audit write failed for %s", label)
    if kind:
        try:
            from modules import moderation_extra as modx
            await modx.log_action(gid, kind, uid, target_user_id=target, reason=f"{reason} (via dashboard)".strip())
        except Exception:
            logger.exception("dashboard: moderation log failed for %s", kind)
    logger.info("dashboard %s guild=%s user=%s target=%s", label, gid, uid, target)


def _why(sess, action, reason):
    return f"Dashboard {action} by {sess['user'].get('username') or 'admin'}" + (f": {reason}" if reason else "")


# ───────────────────────── members ─────────────────────────

def _member_view(c, m):
    u = m.get("user") or {}
    tid = int(u.get("id") or 0)
    roles = [int(x) for x in m.get("roles", [])]
    blocked = _target_problem(c, tid, roles) is not None
    until = _until(m)
    return {"id": str(tid), "name": _label(m), "username": u.get("username"), "nick": m.get("nick"),
            "avatar": avatar_url(u), "bot": bool(u.get("bot")), "roles": [str(r) for r in roles],
            "joined_at": m.get("joined_at"), "timeout_until": until.isoformat() if until else None,
            "actionable": not blocked}


async def members_list(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    q = _text(_get(src, "q"), 100)
    after = str(_get(src, "after") or "")
    if after and not after.isdigit():
        D._fail(400, "Bad page.")
    limit = _int(D, _get(src, "limit") or LIST_PAGE, 1, 100, "Page size")

    async def fetch():
        if q:
            st, data = await _dc(D, "GET", f"/guilds/{gid}/members/search", query={"query": q, "limit": min(limit, 100)})
        else:
            st, data = await _dc(D, "GET", f"/guilds/{gid}/members", query={"limit": limit, **({"after": after} if after else {})})
        if st == 403:
            D._fail(422, "Discord won't list members until the Server Members Intent is turned on for this bot in the Developer Portal.")
        if st != 200 or not isinstance(data, list):
            D._fail(502, "Couldn't reach Discord. Try again in a moment.")
        return data
    raw = await _cached_fetch(D, ("gm_members", gid, q.lower(), after, limit), 20, fetch)
    rows = [_member_view(c, m) for m in raw]
    return {"ok": True, "members": rows, "roles": _role_list(c), "can": _abilities(c), "limit": limit,
            "next": rows[-1]["id"] if (rows and not q and len(raw) == limit) else None}


async def member_profile(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    uid = _snow(D, _get(src, "user_id"))
    m = await _member_required(D, gid, uid)
    warns, total = await db.dash_mod_warns(gid, uid, 10)
    cases = await db.dash_mod_cases(gid, uid, None, None, 8)
    v = _member_view(c, m)
    u = m.get("user") or {}
    v.update({"global_name": u.get("global_name"), "created_at": datetime.fromtimestamp(_snow_ms(uid) / 1000, timezone.utc).isoformat(),
              "boosting_since": m.get("premium_since"),
              "warn_count": total,
              "warns": [{"id": int(w["id"]), "reason": w["reason"], "by": str(w["warned_by"]) if w.get("warned_by") else None,
                         "at": w["created_at"].isoformat()} for w in warns],
              "cases": [{"id": int(x["id"]), "kind": x["action_type"], "reason": x["reason"],
                         "by": str(x["performed_by"]) if x.get("performed_by") else None, "at": x["created_at"].isoformat()}
                        for x in cases[:8]]})
    return {"ok": True, "member": v, "roles": _role_list(c), "can": _abilities(c)}


async def member_kick(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, KICK_MEMBERS, "Kick Members")
    _need_bot(c, KICK_MEMBERS, "Kick Members")
    m = await _member_required(D, gid, target)
    bad = _target_problem(c, target, [int(x) for x in m.get("roles", [])])
    if bad:
        D._fail(*bad)
    reason = _text(_get(src, "reason"), 300)
    st, data = await _dc(D, "DELETE", f"/guilds/{gid}/members/{target}", reason=_why(sess, "kick", reason))
    if not _ok(st):
        _problem(D, st, data, "that kick")
    _bust(D, gid)
    await _record(D, sess, gid, "moderation", f"Kicked {_label(m)} ({target})", None, reason or "(no reason)", kind="kick", target=target, reason=reason)
    return {"ok": True, "message": f"Kicked {_label(m)}."}


async def member_ban(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, BAN_MEMBERS, "Ban Members")
    _need_bot(c, BAN_MEMBERS, "Ban Members")
    days = _int(D, _get(src, "delete_days") if _get(src, "delete_days") not in (None, "") else 0, 0, 7, "Delete days")
    m = await _member_or_none(D, gid, target)
    bad = _target_problem(c, target, [int(x) for x in (m or {}).get("roles", [])])
    if bad:
        D._fail(*bad)
    reason = _text(_get(src, "reason"), 300)
    st, data = await _dc(D, "PUT", f"/guilds/{gid}/bans/{target}", reason=_why(sess, "ban", reason),
                         body={"delete_message_seconds": days * 86400})
    if not _ok(st):
        _problem(D, st, data, "that ban")
    _bust(D, gid)
    name = _label(m) if m else str(target)
    await _record(D, sess, gid, "moderation", f"Banned {name} ({target})", None, reason or "(no reason)", kind="ban", target=target, reason=reason)
    return {"ok": True, "message": f"Banned {name}.", "user_id": str(target)}


async def member_unban(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, BAN_MEMBERS, "Ban Members")
    _need_bot(c, BAN_MEMBERS, "Ban Members")
    reason = _text(_get(src, "reason"), 300)
    st, data = await _dc(D, "DELETE", f"/guilds/{gid}/bans/{target}", reason=_why(sess, "unban", reason))
    if st == 404:
        _bust(D, gid)
        D._fail(404, "That person isn't banned (already unbanned?). Refresh the list.")
    if not _ok(st):
        _problem(D, st, data, "that unban")
    _bust(D, gid)
    await _record(D, sess, gid, "moderation", f"Unbanned {target}", "banned", None, kind="unban", target=target, reason=reason)
    return {"ok": True, "message": "Unbanned.", "user_id": str(target)}


async def member_nick(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, MANAGE_NICKNAMES, "Manage Nicknames")
    _need_bot(c, MANAGE_NICKNAMES, "Manage Nicknames")
    nick = _text(_get(src, "nick"), 32)
    if len(str(_get(src, "nick") or "").strip()) > 32:
        D._fail(422, "A nickname can be at most 32 characters.")
    m = await _member_required(D, gid, target)
    bad = _target_problem(c, target, [int(x) for x in m.get("roles", [])])
    if bad:
        D._fail(*bad)
    st, data = await _dc(D, "PATCH", f"/guilds/{gid}/members/{target}", reason=_why(sess, "nickname change", ""),
                         body={"nick": nick or None})
    if not _ok(st):
        _problem(D, st, data, "that nickname change")
    _bust(D, gid)
    await _record(D, sess, gid, "members", f"Nickname changed ({_label(m)}, {target})", m.get("nick"), nick or "(reset)")
    return {"ok": True, "message": "Nickname updated." if nick else "Nickname reset.", "nick": nick or None}


async def member_role(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    rid = _snow(D, _get(src, "role_id"), "role")
    op = str(_get(src, "op") or "")
    if op not in ("add", "remove"):
        D._fail(400, "Pick add or remove.")
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    role = _role_or_fail(c, rid)
    m = await _member_required(D, gid, target)
    # Giving or taking a role from yourself is fine when the role itself is below your top role (checked above);
    # for anyone else the member must also rank below you and the bot.
    bad = None if target == c.uid else _target_problem(c, target, [int(x) for x in m.get("roles", [])])
    if bad:
        D._fail(*bad)
    has = rid in [int(x) for x in m.get("roles", [])]
    if (op == "add") == has:
        return {"ok": True, "message": "No change needed.", "roles": [str(x) for x in m.get("roles", [])]}
    st, data = await _dc(D, "PUT" if op == "add" else "DELETE", f"/guilds/{gid}/members/{target}/roles/{rid}",
                         reason=_why(sess, f"role {op}", role.get("name", "")))
    if not _ok(st):
        _problem(D, st, data, "that role change")
    _bust(D, gid)
    roles = [int(x) for x in m.get("roles", [])]
    roles = roles + [rid] if op == "add" else [x for x in roles if x != rid]
    await _record(D, sess, gid, "roles", f"Role {'given to' if op == 'add' else 'removed from'} {_label(m)} ({target})",
                  None if op == "add" else role.get("name"), role.get("name") if op == "add" else None)
    return {"ok": True, "message": f"{'Gave' if op == 'add' else 'Removed'} {role.get('name')}.", "roles": [str(x) for x in roles]}


async def member_timeout(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, MODERATE_MEMBERS, "Timeout Members")
    _need_bot(c, MODERATE_MEMBERS, "Timeout Members")
    amount = _int(D, _get(src, "amount"), 1, MAX_TIMEOUT_MIN, "Duration")
    unit = str(_get(src, "unit") or "minutes")
    mult = {"minutes": 1, "hours": 60, "days": 1440}.get(unit)
    if mult is None:
        D._fail(400, "Pick minutes, hours or days.")
    mins = amount * mult
    if mins > MAX_TIMEOUT_MIN:
        D._fail(422, "Discord allows timeouts of up to 28 days.")
    m = await _member_required(D, gid, target)
    roles = [int(x) for x in m.get("roles", [])]
    bad = _target_problem(c, target, roles)
    if bad:
        D._fail(*bad)
    if effective_perms(c.owner_id, target, roles, c.role_perms, gid) & ADMINISTRATOR:
        D._fail(422, "Discord doesn't allow timing out someone with Administrator.")
    reason = _text(_get(src, "reason"), 300)
    until = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
    st, data = await _dc(D, "PATCH", f"/guilds/{gid}/members/{target}", reason=_why(sess, "timeout", reason),
                         body={"communication_disabled_until": until})
    if not _ok(st):
        _problem(D, st, data, "that timeout")
    _bust(D, gid)
    await _record(D, sess, gid, "moderation", f"Timeout set ({_label(m)}, {target})", None, f"{mins} min", kind="timeout", target=target, reason=f"{mins} min. {reason}".strip())
    return {"ok": True, "message": f"Timed out for {amount} {unit if amount != 1 else unit[:-1]}.", "until": until}


async def member_untimeout(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    target = _snow(D, _get(src, "user_id"))
    _need(c, MODERATE_MEMBERS, "Timeout Members")
    _need_bot(c, MODERATE_MEMBERS, "Timeout Members")
    m = await _member_required(D, gid, target)
    bad = _target_problem(c, target, [int(x) for x in m.get("roles", [])])
    if bad:
        D._fail(*bad)
    if _until(m) is None:
        _bust(D, gid)
        return {"ok": True, "message": "They weren't timed out (it may have just ended)."}
    st, data = await _dc(D, "PATCH", f"/guilds/{gid}/members/{target}", reason=_why(sess, "timeout removal", ""),
                         body={"communication_disabled_until": None})
    if not _ok(st):
        _problem(D, st, data, "removing that timeout")
    _bust(D, gid)
    await _record(D, sess, gid, "moderation", f"Timeout removed ({_label(m)}, {target})", "timed out", None, kind="untimeout", target=target, reason="Removed early")
    return {"ok": True, "message": "Timeout removed."}


# ───────────────────────── bans / timeouts (cached scans) ─────────────────────────

async def _scan(D, gid, path, key, keep=None):
    """Up to SCAN_MAX_PAGES x 1000 entries of a Discord list in id order, cached; returns (rows, partial)."""
    async def fetch():
        rows, after, partial = [], None, False
        for i in range(SCAN_MAX_PAGES):
            st, data = await _dc(D, "GET", path, query={"limit": 1000, **({"after": after} if after else {})})
            if st == 403:
                D._fail(422, "I need the permission (Ban Members, or the Server Members Intent for timeouts) to list these.")
            if st != 200 or not isinstance(data, list):
                D._fail(502, "Couldn't reach Discord. Try again in a moment.")
            rows += [x for x in data if keep is None or keep(x)]
            if len(data) < 1000:
                break
            after = str((data[-1].get("user") or {}).get("id"))
            if i == SCAN_MAX_PAGES - 1:
                partial = True
        return {"rows": rows, "partial": partial}
    got = await _cached_fetch(D, key, 30, fetch)
    return got["rows"], got["partial"]


async def bans_list(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, BAN_MEMBERS, "Ban Members")
    q = _text(_get(src, "q"), 100).lower()
    after = str(_get(src, "after") or "")
    if after and not after.isdigit():
        D._fail(400, "Bad page.")
    rows, partial = await _scan(D, gid, f"/guilds/{gid}/bans", ("gm_bans", gid))
    if q:
        rows = [b for b in rows if q in str((b.get("user") or {}).get("username", "")).lower()
                or q in str((b.get("user") or {}).get("global_name") or "").lower()
                or q == str((b.get("user") or {}).get("id")) or q in str(b.get("reason") or "").lower()]
    if after:
        rows = [b for b in rows if int((b.get("user") or {}).get("id") or 0) > int(after)]
    page = rows[:LIST_PAGE]
    ids = [int(b["user"]["id"]) for b in page]
    when = await db.dash_mod_last_actions(gid, ids, "ban") if ids else {}
    out = []
    for b in page:
        u = b["user"]
        w = when.get(int(u["id"]))
        out.append({"id": str(u["id"]), "name": u.get("global_name") or u.get("username") or "Unknown", "username": u.get("username"),
                    "avatar": avatar_url(u), "reason": b.get("reason"),
                    "banned_at": w["at"].isoformat() if w else None, "banned_by": str(w["by"]) if w and w.get("by") else None})
    return {"ok": True, "bans": out, "next": out[-1]["id"] if len(rows) > LIST_PAGE else None, "partial": partial,
            "can": _abilities(c)}


async def timeouts_list(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MODERATE_MEMBERS, "Timeout Members")
    offset = _int(D, _get(src, "offset") or 0, 0, 100000, "Offset")
    rows, partial = await _scan(D, gid, f"/guilds/{gid}/members", ("gm_timeouts", gid), keep=lambda m: _until(m) is not None)
    live = sorted((m for m in rows if _until(m) is not None), key=lambda m: _until(m))
    page = live[offset:offset + 25]
    return {"ok": True, "members": [_member_view(c, m) for m in page], "total": len(live), "offset": offset,
            "partial": partial, "can": _abilities(c)}


# ───────────────────────── roles & permissions ─────────────────────────

def _role_view(c, r):
    rid = int(r["id"])
    _, bad = _role_problem(c, rid)
    bits = int(r.get("permissions") or 0)
    return {"id": str(rid), "name": r.get("name", ""), "color": int(r.get("color") or 0), "position": int(r.get("position") or 0),
            "hoist": bool(r.get("hoist")), "mentionable": bool(r.get("mentionable")), "managed": bool(r.get("managed")),
            "everyone": rid == c.gid, "permissions": perm_names(bits), "editable": bad is None and rid != c.gid}


async def roles_list(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    rows = sorted(c.info.get("roles", []), key=lambda r: -int(r.get("position") or 0))
    return {"ok": True, "roles": [_role_view(c, r) for r in rows], "can": _abilities(c),
            "catalog": [{"name": n, "label": l, "channel": n in CHANNEL_PERM_NAMES, "danger": n in DANGEROUS} for n, _b, l in PERMS],
            "your_permissions": perm_names(c.perms)}


def _color(D, raw):
    if raw in (None, ""):
        return 0
    s = str(raw).lstrip("#")
    try:
        v = int(s, 16) if len(s) == 6 and not str(raw).isdigit() else int(s)
    except ValueError:
        D._fail(422, "Pick a colour like #5865F2.")
    if not 0 <= v <= 0xFFFFFF:
        D._fail(422, "Pick a colour like #5865F2.")
    return v


def _can_grant(c, bits):
    """Rule 4: an admin can only switch on or off permissions they hold themselves."""
    missing = bits & ~c.perms
    if missing:
        c.D._fail(403, "You can't change permissions you don't have yourself: " + ", ".join(PERM_LABEL[n] for n in perm_names(missing)) + ".")


async def role_create(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    name = _text(_get(src, "name"), 100)
    if not name:
        D._fail(422, "Give the role a name (up to 100 characters).")
    bits = perm_bits(D, _get(src, "permissions") or [])
    _can_grant(c, bits)
    body = {"name": name, "color": _color(D, _get(src, "color")), "hoist": _flag(_get(src, "hoist")),
            "mentionable": _flag(_get(src, "mentionable")), "permissions": str(bits)}
    st, data = await _dc(D, "POST", f"/guilds/{gid}/roles", reason=_why(sess, "role create", name), body=body)
    if not _ok(st) or not isinstance(data, dict):
        _problem(D, st, data, "that role")
    _bust(D, gid)
    await _record(D, sess, gid, "roles", f"Role created ({name})", None, ", ".join(perm_names(bits)) or "no permissions")
    return {"ok": True, "message": f"Created {name}.", "role_id": str(data["id"])}


async def role_edit(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    rid = _snow(D, _get(src, "role_id"), "role")
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    role = _role_or_fail(c, rid)
    body, changes = {}, []
    if _get(src, "name") not in (None,):
        name = _text(_get(src, "name"), 100)
        if not name:
            D._fail(422, "A role needs a name.")
        if name != role.get("name"):
            body["name"] = name
            changes.append(f"name {role.get('name')} -> {name}")
    if _get(src, "color") is not None:
        col = _color(D, _get(src, "color"))
        if col != int(role.get("color") or 0):
            body["color"] = col
            changes.append("colour")
    for key in ("hoist", "mentionable"):
        if _get(src, key) is not None and _flag(_get(src, key)) != bool(role.get(key)):
            body[key] = _flag(_get(src, key))
            changes.append(f"{key} {'on' if body[key] else 'off'}")
    old = int(role.get("permissions") or 0)
    new = old
    full, grant, revoke = _get(src, "permissions"), _get(src, "grant"), _get(src, "revoke")
    if full is not None:
        new = perm_bits(D, full)
    elif grant is not None or revoke is not None:
        new = (old | perm_bits(D, grant or [], what="grant")) & ~perm_bits(D, revoke or [], what="revoke")
    if new != old:
        _can_grant(c, old ^ new)
        body["permissions"] = str(new)
        added, removed = perm_names(new & ~old), perm_names(old & ~new)
        if added:
            changes.append("granted " + ", ".join(added))
        if removed:
            changes.append("revoked " + ", ".join(removed))
    if not body:
        return {"ok": True, "message": "Nothing to change."}
    st, data = await _dc(D, "PATCH", f"/guilds/{gid}/roles/{rid}", reason=_why(sess, "role edit", role.get("name", "")), body=body)
    if not _ok(st):
        _problem(D, st, data, "that role change")
    _bust(D, gid)
    await _record(D, sess, gid, "roles", f"Role edited ({role.get('name')}, {rid})", None, "; ".join(changes))
    return {"ok": True, "message": "Role updated.", "role": _role_view(c, {**role, **{k: v for k, v in (data or {}).items()}})}


async def role_delete(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    rid = _snow(D, _get(src, "role_id"), "role")
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    role = _role_or_fail(c, rid)
    if _get(src, "confirm") != "DELETE":
        D._fail(422, "Type DELETE to confirm.")
    try:
        q_role = await db.get_quarantine_role(gid, D._cid())
    except Exception:
        q_role = None
    if q_role and int(q_role) == rid:
        D._fail(422, "That's the anti-raid quarantine role. Pick another quarantine role first.")
    st, data = await _dc(D, "DELETE", f"/guilds/{gid}/roles/{rid}", reason=_why(sess, "role delete", role.get("name", "")))
    if not _ok(st):
        _problem(D, st, data, "that role")
    _bust(D, gid)
    await _record(D, sess, gid, "roles", f"Role deleted ({role.get('name')}, {rid})", ", ".join(perm_names(int(role.get("permissions") or 0))) or "no permissions", None)
    return {"ok": True, "message": f"Deleted {role.get('name')}."}


# ───────────────────────── channels ─────────────────────────

def _overwrite(ch, target_id):
    for o in ch.get("permission_overwrites") or []:
        if int(o["id"]) == int(target_id):
            return int(o.get("allow") or 0), int(o.get("deny") or 0), int(o.get("type", 0))
    return 0, 0, None


def _lock_mask(ch):
    return LOCK_VOICE if ch.get("type") in (2, 13) else LOCK_TEXT


def _channel_view(ch, gid):
    allow, deny, _t = _overwrite(ch, gid)
    t = ch.get("type")
    return {"id": str(ch["id"]), "name": ch.get("name", ""), "kind": TYPE_KIND.get(t, "other"), "type": t,
            "parent_id": str(ch["parent_id"]) if ch.get("parent_id") else None, "position": int(ch.get("position") or 0),
            "topic": ch.get("topic"), "slowmode": int(ch.get("rate_limit_per_user") or 0), "nsfw": bool(ch.get("nsfw")),
            "locked": t != 4 and bool(deny & _lock_mask(ch) & (SEND_MESSAGES | CONNECT)),
            "overwrites": len(ch.get("permission_overwrites") or [])}


async def _channel_or_fail(D, gid, raw, kinds=None):
    cid = _snow(D, raw, "channel")
    ch = next((x for x in await _channels(D, gid) if int(x["id"]) == cid), None)
    if ch is None:
        D._fail(404, "That channel doesn't exist in this server. Refresh the list.")
    if kinds and ch.get("type") not in kinds:
        D._fail(422, "That kind of channel doesn't support this.")
    return ch


async def channels_list(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    chans = await _channels(D, gid)
    rows = sorted((_channel_view(x, gid) for x in chans), key=lambda x: (x["position"], int(x["id"])))
    return {"ok": True, "channels": rows, "can": _abilities(c)}


async def channel_create(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_CHANNELS, "Manage Channels")
    _need_bot(c, MANAGE_CHANNELS, "Manage Channels")
    kind = str(_get(src, "kind") or "text")
    if kind not in KIND_TYPE:
        D._fail(422, "Pick text, voice or category.")
    name = _text(_get(src, "name"), 100)
    if not name:
        D._fail(422, "Give the channel a name (up to 100 characters).")
    body = {"name": name, "type": KIND_TYPE[kind]}
    if kind != "category" and _get(src, "parent_id"):
        parent = await _channel_or_fail(D, gid, _get(src, "parent_id"), kinds=(4,))
        body["parent_id"] = str(parent["id"])
    if kind == "text" and _get(src, "topic"):
        body["topic"] = _text(_get(src, "topic"), 1024)
    if kind != "category" and _get(src, "slowmode") not in (None, ""):
        body["rate_limit_per_user"] = _int(D, _get(src, "slowmode"), 0, MAX_SLOWMODE, "Slowmode")
    st, data = await _dc(D, "POST", f"/guilds/{gid}/channels", reason=_why(sess, "channel create", name), body=body)
    if not _ok(st) or not isinstance(data, dict):
        _problem(D, st, data, "that channel")
    _bust(D, gid)
    await _record(D, sess, gid, "channels", f"Channel created ({kind})", None, data.get("name", name))
    return {"ok": True, "message": f"Created #{data.get('name', name)}.", "channel_id": str(data["id"])}


async def channel_edit(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_CHANNELS, "Manage Channels")
    _need_bot(c, MANAGE_CHANNELS, "Manage Channels")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"))
    body, changes = {}, []
    if _get(src, "name") is not None:
        name = _text(_get(src, "name"), 100)
        if not name:
            D._fail(422, "A channel needs a name.")
        if name != ch.get("name"):
            body["name"] = name
            changes.append(f"name {ch.get('name')} -> {name}")
    if _get(src, "topic") is not None and ch.get("type") in (0, 5, 15):
        topic = _text(_get(src, "topic"), 1024)
        if topic != (ch.get("topic") or ""):
            body["topic"] = topic
            changes.append("topic")
    if _get(src, "slowmode") not in (None, "") and ch.get("type") != 4:
        sm = _int(D, _get(src, "slowmode"), 0, MAX_SLOWMODE, "Slowmode")
        if sm != int(ch.get("rate_limit_per_user") or 0):
            body["rate_limit_per_user"] = sm
            changes.append(f"slowmode {sm}s")
    if _get(src, "nsfw") is not None and ch.get("type") in (0, 5, 2, 13, 15):
        if _flag(_get(src, "nsfw")) != bool(ch.get("nsfw")):
            body["nsfw"] = _flag(_get(src, "nsfw"))
            changes.append("age-restricted " + ("on" if body["nsfw"] else "off"))
    if "parent_id" in (src if isinstance(src, dict) else {}) and ch.get("type") != 4:
        raw = _get(src, "parent_id")
        if raw:
            parent = await _channel_or_fail(D, gid, raw, kinds=(4,))
            new_parent = str(parent["id"])
        else:
            new_parent = None
        if new_parent != (str(ch["parent_id"]) if ch.get("parent_id") else None):
            body["parent_id"] = new_parent
            changes.append("category")
    if not body:
        return {"ok": True, "message": "Nothing to change."}
    st, data = await _dc(D, "PATCH", f"/channels/{int(ch['id'])}", reason=_why(sess, "channel edit", ch.get("name", "")), body=body)
    if not _ok(st):
        _problem(D, st, data, "that channel change")
    _bust(D, gid)
    await _record(D, sess, gid, "channels", f"Channel edited ({ch.get('name')}, {ch['id']})", None, "; ".join(changes))
    return {"ok": True, "message": "Channel updated."}


async def channel_delete(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_CHANNELS, "Manage Channels")
    _need_bot(c, MANAGE_CHANNELS, "Manage Channels")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"))
    if _get(src, "confirm") != "DELETE":
        D._fail(422, "Type DELETE to confirm.")
    st, data = await _dc(D, "DELETE", f"/channels/{int(ch['id'])}", reason=_why(sess, "channel delete", ch.get("name", "")))
    if not _ok(st):
        _problem(D, st, data, "that channel")
    _bust(D, gid)
    await _record(D, sess, gid, "channels", f"Channel deleted ({ch.get('name')}, {ch['id']})", TYPE_KIND.get(ch.get("type"), "channel"), None)
    return {"ok": True, "message": f"Deleted #{ch.get('name')}."}


async def _lock(D, sess, gid, src, lock):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_CHANNELS, "Manage Channels")
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_CHANNELS, "Manage Channels")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"), kinds=(0, 2, 5, 13, 15))
    mask = _lock_mask(ch)
    allow, deny, _t = _overwrite(ch, gid)
    new_allow, new_deny = (allow & ~mask, deny | mask) if lock else (allow, deny & ~mask)
    if (new_allow, new_deny) == (allow, deny):
        return {"ok": True, "message": "Already locked." if lock else "Already unlocked."}
    cid = int(ch["id"])
    reason = _why(sess, "channel lock" if lock else "channel unlock", ch.get("name", ""))
    if new_allow == 0 and new_deny == 0:
        st, data = await _dc(D, "DELETE", f"/channels/{cid}/permissions/{gid}", reason=reason)
    else:
        st, data = await _dc(D, "PUT", f"/channels/{cid}/permissions/{gid}", reason=reason,
                             body={"allow": str(new_allow), "deny": str(new_deny), "type": 0})
    if not _ok(st):
        _problem(D, st, data, "that lock change")
    _bust(D, gid)
    await _record(D, sess, gid, "channels", f"Channel {'locked' if lock else 'unlocked'} ({ch.get('name')}, {cid})", "unlocked" if lock else "locked", "locked" if lock else "unlocked")
    return {"ok": True, "message": f"Locked #{ch.get('name')}." if lock else f"Unlocked #{ch.get('name')}.", "locked": lock}


async def channel_lock(D, sess, gid, src):
    return await _lock(D, sess, gid, src, True)


async def channel_unlock(D, sess, gid, src):
    return await _lock(D, sess, gid, src, False)


async def channel_overwrites(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"))
    out, member_ids = [], []
    for o in ch.get("permission_overwrites") or []:
        oid, typ = int(o["id"]), int(o.get("type", 0))
        row = {"id": str(oid), "type": "role" if typ == 0 else "member", "allow": perm_names(int(o.get("allow") or 0)),
               "deny": perm_names(int(o.get("deny") or 0)), "name": None, "editable": True}
        if typ == 0:
            r = c.roles.get(oid)
            row["name"] = "@everyone" if oid == gid else (r or {}).get("name", "deleted role")
            row["editable"] = oid == gid or (r is not None and (c.is_owner or int(r.get("position") or 0) < c.my_top))
        else:
            member_ids.append(oid)
        out.append(row)
    if member_ids:
        found = await asyncio.gather(*[_member_or_none(D, gid, m) for m in member_ids[:15]], return_exceptions=True)
        names = {mid: (_label(f) if isinstance(f, dict) else None) for mid, f in zip(member_ids[:15], found)}
        for row in out:
            if row["type"] == "member":
                row["name"] = names.get(int(row["id"])) or f"member {row['id']}"
    return {"ok": True, "channel": {"id": str(ch["id"]), "name": ch.get("name"), "kind": TYPE_KIND.get(ch.get("type"), "other")},
            "overwrites": out, "roles": _role_list(c), "catalog": [{"name": n, "label": PERM_LABEL[n], "danger": n in DANGEROUS} for n in CHANNEL_PERM_NAMES],
            "can": _abilities(c)}


async def channel_overwrite_set(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_ROLES, "Manage Roles")
    _need(c, MANAGE_CHANNELS, "Manage Channels")
    _need_bot(c, MANAGE_ROLES, "Manage Roles")
    _need_bot(c, MANAGE_CHANNELS, "Manage Channels")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"))
    target = _snow(D, _get(src, "target_id"), "role or member")
    typ = str(_get(src, "type") or "")
    if typ not in ("role", "member"):
        D._fail(400, "Pick a role or a member.")
    allow = perm_bits(D, _get(src, "allow") or [], allowed=CHANNEL_PERM_NAMES, what="allow")
    deny = perm_bits(D, _get(src, "deny") or [], allowed=CHANNEL_PERM_NAMES, what="deny")
    if allow & deny:
        D._fail(422, "A permission can't be both allowed and denied.")
    if typ == "role":
        if target != gid:
            _role_or_fail(c, target)
    else:
        m = await _member_required(D, gid, target)
        bad = _target_problem(c, target, [int(x) for x in m.get("roles", [])]) if target != c.uid else None
        if bad:
            D._fail(*bad)
    old_allow, old_deny, _t = _overwrite(ch, target)
    _can_grant(c, (old_allow ^ allow) | (old_deny ^ deny))
    cid = int(ch["id"])
    reason = _why(sess, "channel permissions", ch.get("name", ""))
    if allow == 0 and deny == 0:
        if (old_allow, old_deny) == (0, 0):
            return {"ok": True, "message": "Nothing to change."}
        st, data = await _dc(D, "DELETE", f"/channels/{cid}/permissions/{target}", reason=reason)
    else:
        st, data = await _dc(D, "PUT", f"/channels/{cid}/permissions/{target}", reason=reason,
                             body={"allow": str(allow), "deny": str(deny), "type": 0 if typ == "role" else 1})
    if not _ok(st):
        _problem(D, st, data, "those channel permissions")
    _bust(D, gid)
    await _record(D, sess, gid, "channels", f"Channel permissions changed ({ch.get('name')}, {cid}, {typ} {target})",
                  f"allow {', '.join(perm_names(old_allow)) or '-'} | deny {', '.join(perm_names(old_deny)) or '-'}",
                  f"allow {', '.join(perm_names(allow)) or '-'} | deny {', '.join(perm_names(deny)) or '-'}")
    return {"ok": True, "message": "Channel permissions updated." if (allow or deny) else "Channel permissions cleared."}


# ───────────────────────── moderation: warnings overview + message cleanup ─────────────────────────

async def mod_warns(D, sess, gid, src):
    from modules import moderation_adapter as ma
    c = await _ctx(D, sess, gid)
    _need(c, MODERATE_MEMBERS, "Timeout Members")
    rows = await ma.recent_warns(gid, 25)
    return {"ok": True, "warns": [{"id": int(w["id"]), "user_id": str(w["user_id"]), "reason": w.get("reason"),
                                   "by": str(w["warned_by"]) if w.get("warned_by") else None,
                                   "at": w["created_at"].isoformat() if w.get("created_at") else None} for w in rows]}


def _msg_view(m):
    a = m.get("author") or {}
    return {"id": str(m["id"]), "author_id": str(a.get("id")), "author": a.get("global_name") or a.get("username") or "Unknown",
            "content": str(m.get("content") or "")[:300] or ("[embed / attachment]" if (m.get("embeds") or m.get("attachments")) else ""),
            "at": m.get("timestamp"), "pinned": bool(m.get("pinned"))}


async def mod_messages(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_MESSAGES, "Manage Messages")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"), kinds=(0, 5, 2, 13, 15))
    user = _get(src, "user_id")
    uid = _snow(D, user) if user else None
    st, data = await _dc(D, "GET", f"/channels/{int(ch['id'])}/messages", query={"limit": 100})
    if st == 403:
        D._fail(422, "I can't read that channel. Give me View Channel and Read Message History there.")
    if st != 200 or not isinstance(data, list):
        D._fail(502, "Couldn't reach Discord. Try again in a moment.")
    rows = [_msg_view(m) for m in data if uid is None or int((m.get("author") or {}).get("id") or 0) == uid]
    return {"ok": True, "messages": rows[:50], "channel": ch.get("name")}


async def _delete_messages(D, sess, gid, ch, ids, what):
    cid = int(ch["id"])
    now_ms = int(time.time() * 1000)
    recent = [i for i in ids if now_ms - _snow_ms(i) < BULK_MAX_AGE_MS]
    old = [i for i in ids if i not in recent]
    done = 0
    reason = _why(sess, what, "")
    if len(recent) == 1:
        st, data = await _dc(D, "DELETE", f"/channels/{cid}/messages/{recent[0]}", reason=reason)
        if _ok(st) or st == 404:
            done += 1
        else:
            _problem(D, st, data, "that deletion")
    elif recent:
        st, data = await _dc(D, "POST", f"/channels/{cid}/messages/bulk-delete", reason=reason,
                             body={"messages": [str(i) for i in recent]})
        if not _ok(st):
            _problem(D, st, data, "that deletion")
        done += len(recent)
    for i in old[:20]:     # Discord can't bulk delete messages older than 14 days: those go one at a time, capped
        st, _d = await _dc(D, "DELETE", f"/channels/{cid}/messages/{i}", reason=reason)
        if _ok(st) or st == 404:
            done += 1
    return done, max(0, len(old) - 20)


async def mod_delete_messages(D, sess, gid, src):
    c = await _ctx(D, sess, gid)
    _need(c, MANAGE_MESSAGES, "Manage Messages")
    _need_bot(c, MANAGE_MESSAGES, "Manage Messages")
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"), kinds=(0, 5, 2, 13, 15))
    raw = _get(src, "message_ids")
    if not isinstance(raw, list) or not 1 <= len(raw) <= PURGE_MAX:
        D._fail(422, f"Pick between 1 and {PURGE_MAX} messages.")
    ids = []
    for x in raw:
        ids.append(_snow(D, x, "message"))
    ids = sorted(set(ids))
    done, skipped = await _delete_messages(D, sess, gid, ch, ids, "message delete")
    await _record(D, sess, gid, "moderation", f"Messages deleted in #{ch.get('name')}", None, f"{done} message(s)",
                  kind="purge", target=None, reason=f"Deleted {done} message(s) in #{ch.get('name')}")
    note = f" {skipped} older message(s) were skipped." if skipped else ""
    return {"ok": True, "message": f"Deleted {done} message(s).{note}", "deleted": done}


def _channel_perms(c, ch, uid, role_ids, base):
    """`base` guild permissions with this channel's overwrites applied, in Discord's order."""
    if uid == c.owner_id or base & ADMINISTRATOR:
        return ALL_PERMS
    rows = {int(o["id"]): (int(o.get("allow") or 0), int(o.get("deny") or 0)) for o in ch.get("permission_overwrites") or []}
    allow, deny = rows.get(c.gid, (0, 0))
    perms = (base & ~deny) | allow
    allow = deny = 0
    for rid in role_ids:
        if rid != c.gid and rid in rows:
            allow, deny = allow | rows[rid][0], deny | rows[rid][1]
    perms = (perms & ~deny) | allow
    allow, deny = rows.get(uid, (0, 0))
    return (perms & ~deny) | allow


async def invite_create(D, sess, gid, src):
    age = _int(D, 86400 if _get(src, "max_age") in (None, "") else _get(src, "max_age"), 0, 604800, "Expiry")
    uses = _int(D, _get(src, "max_uses") or 0, 0, 100, "Max uses")
    if age not in INVITE_AGES or uses not in INVITE_USES:
        D._fail(422, "Pick one of the listed expiry and use limits.")
    sup = sess.get("support")
    if sup:    # it lets the owner join the server: needs the customer's own yes, and only ever a 1-use, 1-hour link
        from modules import support_access_store as store
        req = await store.get_request(int(sup["request_id"]))
        if not req or not req.get("invite_allowed") or store.consent_state(req) != "active":
            D._fail(403, "The server admin hasn't allowed support to create an invite. They can tick that box in Setup help.")
        age, uses = 3600, 1
    c = await _ctx(D, sess, gid)
    ch = await _channel_or_fail(D, gid, _get(src, "channel_id"), kinds=INVITE_CHANNEL_TYPES)
    need = VIEW_CHANNEL | CREATE_INVITE
    if _channel_perms(c, ch, c.uid, c.my_roles, c.perms) & need != need:
        D._fail(403, "You need View Channel and Create Invite in that channel.")
    bot_member = await D._bot_get(f"/guilds/{gid}/members/{c.bot_id}")
    if _channel_perms(c, ch, c.bot_id, [int(x) for x in bot_member.get("roles", [])], c.bot_perms) & need != need:
        D._fail(422, "I need View Channel and Create Invite in that channel.")
    st, data = await _dc(D, "POST", f"/channels/{ch['id']}/invites", reason=_why(sess, "invite create", ch.get("name", "")),
                         body={"max_age": age, "max_uses": uses, "unique": True})
    if not _ok(st) or not isinstance(data, dict) or not data.get("code"):
        _problem(D, st, data, "that invite")
    # the link itself is not written to the audit log: anyone reading the log could join with it
    await _record(D, sess, gid, "channels", "Invite link created", None, f"#{ch.get('name', '')}")
    return {"ok": True, "message": "Invite link created.", "url": f"https://discord.gg/{data['code']}"}


HANDLERS = {
    "invite_create": ("POST", 10, invite_create),
    "members_list": ("GET", 60, members_list),
    "member_profile": ("GET", 60, member_profile),
    "bans_list": ("GET", 30, bans_list),
    "timeouts_list": ("GET", 30, timeouts_list),
    "roles_list": ("GET", 60, roles_list),
    "channels_list": ("GET", 60, channels_list),
    "channel_overwrites": ("GET", 60, channel_overwrites),
    "mod_warns": ("GET", 30, mod_warns),
    "mod_messages": ("GET", 30, mod_messages),
    "member_kick": ("POST", 20, member_kick),
    "member_ban": ("POST", 20, member_ban),
    "member_unban": ("POST", 20, member_unban),
    "member_nick": ("POST", 20, member_nick),
    "member_role": ("POST", 30, member_role),
    "member_timeout": ("POST", 20, member_timeout),
    "member_untimeout": ("POST", 20, member_untimeout),
    "role_create": ("POST", 10, role_create),
    "role_edit": ("POST", 30, role_edit),
    "role_delete": ("POST", 10, role_delete),
    "channel_create": ("POST", 10, channel_create),
    "channel_edit": ("POST", 30, channel_edit),
    "channel_delete": ("POST", 10, channel_delete),
    "channel_lock": ("POST", 20, channel_lock),
    "channel_unlock": ("POST", 20, channel_unlock),
    "channel_overwrite_set": ("POST", 30, channel_overwrite_set),
    "mod_delete_messages": ("POST", 10, mod_delete_messages),
}

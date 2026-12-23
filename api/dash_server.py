# path: api/dash_server.py
"""Server-admin dashboard tools: member XP manager, level-reward roles, web leaderboard, warns/timeouts and a
bot status check. Called from api/dash.py's _route after _authorised_guild (Manage Server in that server).

HANDLERS[action] = (method, rate_per_min, handler). handler(D, sess, gid, src) -> dict, where D is the api.dash module
(for its Discord helpers), sess the session and src either the query getter (GET) or the JSON body (POST).
Everything is scoped to the one server and to this bot (main bot or clone) via D._cid().
"""
import logging
from datetime import datetime, timedelta, timezone

from database import db
from utils import dash_schema as S

logger = logging.getLogger(__name__)

SEND_MESSAGES, VIEW_CHANNEL, EMBED_LINKS, MANAGE_MESSAGES = 1 << 11, 1 << 10, 1 << 14, 1 << 13
BOARD_PAGE = 20
MAX_TIMEOUT_MIN = 28 * 24 * 60


def _get(src, key):
    return src(key) if callable(src) else src.get(key)


def _snow(D, raw, what="member"):
    from modules import admin_inspect as ai
    n = ai.parse_snowflake(str(raw or ""))
    if n is None:
        D._fail(400, f"That doesn't look like a {what} ID.")
    return n


async def _member(D, gid, uid):
    try:
        return await D._bot_get(f"/guilds/{gid}/members/{uid}")
    except D.DiscordError as e:
        if e.status == 404:
            D._fail(404, "That person isn't in this server.")
        D._fail(502, "Couldn't reach Discord. Try again in a moment.")


def _label(m):
    u = m.get("user") or {}
    return m.get("nick") or u.get("global_name") or u.get("username") or "Unknown"


async def _audit(D, sess, gid, module, label, old, new):
    try:
        await db.dash_audit_add(gid, str(sess["user"]["id"]), sess["user"].get("username") or "Unknown", module,
                                {label: {"from": old, "to": new}}, S.AUDIT_RETENTION_DAYS)
    except Exception:
        logger.exception("dashboard: audit write failed for %s", label)


# ───────────────────────── XP ─────────────────────────

async def xp_member(D, sess, gid, src):
    from modules.leveling import xp_progress
    uid = _snow(D, _get(src, "user_id"))
    m = await _member(D, gid, uid)
    row = await db.get_xp(gid, uid, clone_id=D._cid())
    total = int(row["total_xp"]) if row else 0
    rank = await db.get_xp_rank(gid, uid, clone_id=D._cid())
    return {"ok": True, "user_id": str(uid), "name": _label(m), "total_xp": total, "level": xp_progress(total)["level"],
            "rank": (rank or {}).get("rank")}


async def xp_change(D, sess, gid, src):
    from modules import admin_inspect as ai, xp_admin as xa
    uid = _snow(D, _get(src, "user_id"))
    mode = _get(src, "mode")
    amount = xa.parse_amount(str(_get(src, "amount") or ""))
    if mode not in xa.MODES:
        D._fail(400, "Pick what to do first.")
    err = xa.validate_amount(mode, amount)
    if err:
        D._fail(422, err)
    if mode == "reset" and _get(src, "confirm") != "RESET":
        D._fail(422, "Type RESET to confirm.")
    m = await _member(D, gid, uid)
    res = await ai.change_member_xp(uid, gid, D._cid(), mode, amount)
    await _audit(D, sess, gid, "leveling", f"XP changed for {_label(m)} ({uid}): {mode}",
                 f"level {res['old_level']}, {res['old_xp']:,} XP", f"level {res['new_level']}, {res['new_xp']:,} XP")
    return {"ok": True, **res}


async def xp_reset_server(D, sess, gid, src):
    if _get(src, "confirm") != "RESET":
        D._fail(422, "Type RESET to confirm.")
    n = await db.reset_guild_xp(gid, D._cid())
    await _audit(D, sess, gid, "leveling", "Server XP reset (everyone back to level 0)", f"{n} member(s)", "0 XP")
    return {"ok": True, "reset": int(n)}


async def xp_board(D, sess, gid, src):
    page = _get(src, "page") or "0"
    if not str(page).isdigit() or int(page) > 5000:
        D._fail(400, "Bad page.")
    page = int(page)
    rows, total = await db.get_xp_leaderboard_page(gid, BOARD_PAGE, clone_id=D._cid(), offset=page * BOARD_PAGE)
    ids = [int(r["user_id"]) for r in rows]
    names = {}
    if ids:
        pool = await db_pool()
        async with pool.acquire() as conn:
            for r in await conn.fetch("SELECT user_id, username FROM discord_username_cache WHERE user_id = ANY($1::bigint[])", ids):
                names[int(r["user_id"])] = r["username"]
    out = [{"rank": page * BOARD_PAGE + i + 1, "user_id": str(r["user_id"]), "name": names.get(int(r["user_id"])),
            "level": int(r["level"]), "total_xp": int(r["total_xp"])} for i, r in enumerate(rows)]
    return {"ok": True, "rows": out, "total": int(total or 0), "per_page": BOARD_PAGE, "page": page}


async def db_pool():
    from database import get_pool
    return await get_pool()


# ───────────────────────── level-reward roles ─────────────────────────

async def level_roles(D, sess, gid, src):
    rows = await db.get_level_roles(gid, clone_id=D._cid())
    return {"ok": True, "rows": [{"level": int(r["level"]), "role_id": str(r["role_id"])} for r in rows]}


async def _role_problem(D, gid, role_id):
    info = await D._bot_get(f"/guilds/{gid}?with_counts=false")
    me = await D._bot_get("/users/@me")
    mem = await D._bot_get(f"/guilds/{gid}/members/{me['id']}")
    roles = {str(r["id"]): r for r in info.get("roles", [])}
    role = roles.get(str(role_id))
    if role is None or str(role_id) == str(gid):
        return "That role doesn't exist in this server."
    if role.get("managed"):
        return "That role is managed by an integration and can't be given out."
    mine = [roles[str(i)] for i in mem.get("roles", []) if str(i) in roles]
    perms = int((roles.get(str(gid)) or {}).get("permissions") or 0)
    for r in mine:
        perms |= int(r.get("permissions") or 0)
    if not perms & (S.MANAGE_ROLES | S.ADMINISTRATOR):
        return "I need the Manage Roles permission to hand out level roles."
    top = max([int(r.get("position") or 0) for r in mine] or [0])
    if int(role.get("position") or 0) >= top:
        return "Move my role above that role in Server Settings > Roles, or I can't give it out."
    return None


async def level_role_add(D, sess, gid, src):
    from modules import xp_admin as xa
    level = _get(src, "level")
    if not str(level or "").isdigit() or not 1 <= int(level) <= xa.MAX_LEVEL:
        D._fail(422, f"Level must be a number from 1 to {xa.MAX_LEVEL}.")
    role_id = _snow(D, _get(src, "role_id"), "role")
    problem = await _role_problem(D, gid, role_id)
    if problem:
        D._fail(422, problem)
    ok = await db.add_level_role(gid, int(level), role_id, clone_id=D._cid())
    if not ok:
        D._fail(409, "That level already has a role. Remove it first.")
    await _audit(D, sess, gid, "leveling", f"Level reward added (level {int(level)})", None, f"role {role_id}")
    return {"ok": True}


async def level_role_remove(D, sess, gid, src):
    level = _get(src, "level")
    if not str(level or "").isdigit():
        D._fail(400, "Pick a level first.")
    gone = await db.remove_level_role(gid, int(level), clone_id=D._cid())
    if not gone:
        D._fail(404, "That reward is already gone. Refresh the list.")
    await _audit(D, sess, gid, "leveling", f"Level reward removed (level {int(level)})", "role", None)
    return {"ok": True}


# ───────────────────────── warns and timeouts ─────────────────────────

async def _need_timeout_perm(D, sess, gid, target_id):
    """Same bar as Discord's /warn: Timeout Members, and no acting on someone at or above your top role."""
    uid = int(sess["user"]["id"])
    owner_id, my_roles, role_perms, pos = await D._actor_perms(gid, uid)
    if not S.has_permission(owner_id, uid, my_roles, role_perms, gid, S.MODERATE_MEMBERS):
        D._fail(403, "You need the Timeout Members permission for this (the same as /warn).")
    if target_id == owner_id:
        D._fail(403, "Nobody can act on the server owner.")
    if target_id == uid:
        D._fail(403, "You can't do this to yourself.")
    t = await _member(D, gid, target_id)
    if uid != owner_id and S.top_position([int(x) for x in t.get("roles", [])], pos) >= S.top_position(my_roles, pos):
        D._fail(403, "That person's top role is not below yours.")
    return t


def _reason(raw):
    return S._clean_text(raw, 300) or ""


async def warn_add(D, sess, gid, src):
    from modules import moderation_adapter as ma, moderation_extra as modx
    target = _snow(D, _get(src, "user_id"))
    t = await _need_timeout_perm(D, sess, gid, target)
    reason = _reason(_get(src, "reason"))
    uid = int(sess["user"]["id"])
    rec = await ma.add_warn_record(target, gid, uid, reason)
    try:
        await modx.log_action(gid, "warn", uid, target_user_id=target, reason=f"{reason} (via dashboard)".strip())
    except Exception:
        logger.exception("dashboard: moderation log failed for warn_add")
    await _audit(D, sess, gid, "moderation", f"Warn #{rec['id']} added ({_label(t)}, {target})", None, reason or "(no reason)")
    return {"ok": True, "message": "Warned.", "warn_id": rec["id"], "warn_count": rec["count"]}


async def warns_clear(D, sess, gid, src):
    from modules import moderation_adapter as ma, moderation_extra as modx
    target = _snow(D, _get(src, "user_id"))
    await _need_timeout_perm(D, sess, gid, target)
    if _get(src, "confirm") != "CLEAR":
        D._fail(422, "Type CLEAR to confirm.")
    n = await ma.clear_warns_count(target, gid)
    uid = int(sess["user"]["id"])
    try:
        await modx.log_action(gid, "unwarn", uid, target_user_id=target, reason=f"Cleared {n} warn(s) via dashboard")
    except Exception:
        logger.exception("dashboard: moderation log failed for warns_clear")
    await _audit(D, sess, gid, "moderation", f"All warns cleared (member {target})", f"{n} warn(s)", None)
    return {"ok": True, "message": f"Cleared {n} warn(s).", "cleared": int(n or 0)}


async def timeout_set(D, sess, gid, src):
    target = _snow(D, _get(src, "user_id"))
    await _need_timeout_perm(D, sess, gid, target)
    minutes = str(_get(src, "minutes") or "").strip()
    if not minutes.isdigit() or not 0 <= int(minutes) <= MAX_TIMEOUT_MIN:
        D._fail(422, "Minutes must be a whole number from 0 (remove the timeout) to 40320 (28 days).")
    mins = int(minutes)
    until = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat() if mins else None
    reason = _reason(_get(src, "reason"))
    status = await D._bot_request("PATCH", f"/guilds/{gid}/members/{target}", reason=f"Dashboard timeout by {sess['user'].get('username')}: {reason}",
                                  json_body={"communication_disabled_until": until})
    if status == 403:
        D._fail(403, "I can't time that person out. Check my Moderate Members permission and that my role is above theirs.")
    if status >= 300:
        D._fail(502, "Discord refused that. Try again in a moment.")
    await _audit(D, sess, gid, "moderation", f"Timeout set (member {target})", None, f"{mins} min" if mins else "removed")
    return {"ok": True, "message": f"Timed out for {mins} min." if mins else "Timeout removed."}


# ───────────────────────── status check ─────────────────────────

async def server_health(D, sess, gid, src):
    info = await D._bot_get(f"/guilds/{gid}?with_counts=false")
    me = await D._bot_get("/users/@me")
    mem = await D._bot_get(f"/guilds/{gid}/members/{me['id']}")
    roles = {str(r["id"]): int(r.get("permissions") or 0) for r in info.get("roles", [])}
    perms = roles.get(str(gid), 0)
    for rid in mem.get("roles", []):
        perms |= roles.get(str(rid), 0)
    admin = bool(perms & S.ADMINISTRATOR)
    need = [("View Channels", VIEW_CHANNEL), ("Send Messages", SEND_MESSAGES), ("Embed Links", EMBED_LINKS),
            ("Manage Roles", S.MANAGE_ROLES), ("Timeout Members", S.MODERATE_MEMBERS), ("Manage Messages", MANAGE_MESSAGES)]
    missing = [] if admin else [name for name, bit in need if not perms & bit]
    issues = []
    if missing:
        issues.append({"level": "bad", "text": "I'm missing permissions: " + ", ".join(missing) + ". Some features won't work until you give them."})
    try:
        b = await D._billing(gid)
        if b.get("premium") and b.get("expires_at"):
            exp = datetime.fromisoformat(b["expires_at"])
            exp = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
            days = (exp - datetime.now(timezone.utc)).days
            if 0 <= days <= 7:
                issues.append({"level": "warn", "text": f"Premium ends in {days} day(s). Renew to keep every package."})
    except Exception:
        logger.exception("dashboard: premium check failed in server_health")
    return {"ok": True, "issues": issues}


# ───────────────────────── reaction roles ─────────────────────────

import re as _re
RR_MAX_ROLES = 25
_CUSTOM_EMOJI = _re.compile(r"^<(a?):([A-Za-z0-9_]{2,32}):(\d{15,25})>$")


def _rr_emoji(raw):
    """Button emoji for the Discord REST payload: None, a unicode emoji, or a custom <:name:id> emoji."""
    e = str(raw or "").strip()
    if not e:
        return None, None
    m = _CUSTOM_EMOJI.match(e)
    if m:
        return {"id": m.group(3), "name": m.group(2), "animated": bool(m.group(1))}, e
    if len(e) > 16 or any(c.isalnum() and c.isascii() for c in e):
        return False, None
    return {"name": e}, e


async def rr_panels(D, sess, gid, src):
    panels = await db.get_reaction_role_panels_for_guild(gid, clone_id=D._cid())
    return {"ok": True, "panels": [
        {"channel_id": str(p["channel_id"]), "message_id": str(p["message_id"]),
         "roles": [{"role_id": str(r["role_id"]), "label": r["label"], "emoji": r.get("emoji")} for r in p["roles"]]}
        for p in panels]}


async def rr_create(D, sess, gid, src):
    meta = await D._meta(gid)
    chans, role_ids = D._id_sets(meta)
    cid = str(_get(src, "channel_id") or "")
    if cid not in chans["text"]:
        D._fail(422, "Pick a text channel to post the panel in.")
    title = str(_get(src, "title") or "").strip()
    desc = str(_get(src, "description") or "").strip() or "Tap a button below to get or remove a role."
    if not 1 <= len(title) <= 100:
        D._fail(422, "Give the panel a title (up to 100 characters).")
    if len(desc) > 1000:
        D._fail(422, "The description is too long (1000 characters max).")
    raw_roles = _get(src, "roles")
    if not isinstance(raw_roles, list) or not 1 <= len(raw_roles) <= RR_MAX_ROLES:
        D._fail(422, f"Add between 1 and {RR_MAX_ROLES} roles to the panel.")
    rows, seen = [], set()
    role_names = {str(r.get("id")): r.get("name") for r in (meta.get("roles") or [])} if isinstance(meta, dict) else {}
    for item in raw_roles:
        item = item if isinstance(item, dict) else {}
        rid = _snow(D, item.get("role_id"), "role")
        if rid in seen:
            D._fail(422, "A role can only be on a panel once.")
        seen.add(rid)
        problem = await _role_problem(D, gid, rid)
        if problem:
            D._fail(422, problem)
        label = str(item.get("label") or role_names.get(str(rid)) or "Role").strip()[:80] or "Role"
        emoji_obj, emoji_txt = _rr_emoji(item.get("emoji"))
        if emoji_obj is False:
            D._fail(422, "Emoji must be a single emoji, or a custom one like <:name:123456789012345678>.")
        rows.append((rid, label, emoji_obj, emoji_txt))
    buttons = []
    for rid, label, emoji_obj, _t in rows:
        b = {"type": 2, "style": 2, "label": label, "custom_id": f"rr:{rid}"}
        if emoji_obj:
            b["emoji"] = emoji_obj
        buttons.append(b)
    components = [{"type": 1, "components": buttons[i:i + 5]} for i in range(0, len(buttons), 5)]
    msg = await D._post_to_channel(meta, int(cid), json_body={
        "embeds": [{"title": title, "description": desc, "color": 0x5865F2}],
        "components": components, "allowed_mentions": {"parse": []}})
    mid = int(msg["id"])
    for rid, label, _o, emoji_txt in rows:
        await db.add_reaction_role(gid, int(cid), mid, rid, label, emoji_txt, int(sess["user"]["id"]), clone_id=D._cid())
    await _audit(D, sess, gid, "reaction_roles", "Reaction role panel posted", None, f"{title[:60]} ({len(rows)} roles)")
    return {"ok": True, "message_id": str(mid)}


async def rr_delete(D, sess, gid, src):
    mid = _snow(D, _get(src, "message_id"), "message")
    panels = await db.get_reaction_role_panels_for_guild(gid, clone_id=D._cid())
    panel = next((p for p in panels if int(p["message_id"]) == mid), None)
    if panel is None:
        D._fail(404, "That panel is already gone. Refresh the list.")
    for r in panel["roles"]:
        await db.remove_reaction_role(mid, int(r["role_id"]))
    try:
        await D._bot_request("DELETE", f"/channels/{int(panel['channel_id'])}/messages/{mid}", reason="Reaction role panel removed from the dashboard")
    except Exception:
        logger.warning("dashboard: couldn't delete reaction role panel message %s", mid, exc_info=True)
    await _audit(D, sess, gid, "reaction_roles", "Reaction role panel removed", f"{len(panel['roles'])} roles", None)
    return {"ok": True}


HANDLERS = {
    "xp_member": ("GET", 60, xp_member),
    "xp_board": ("GET", 60, xp_board),
    "level_roles": ("GET", 60, level_roles),
    "server_health": ("GET", 20, server_health),
    "xp_change": ("POST", 20, xp_change),
    "xp_reset_server": ("POST", 3, xp_reset_server),
    "level_role_add": ("POST", 20, level_role_add),
    "level_role_remove": ("POST", 20, level_role_remove),
    "warn_add": ("POST", 20, warn_add),
    "warns_clear": ("POST", 10, warns_clear),
    "timeout_set": ("POST", 10, timeout_set),
    "rr_panels": ("GET", 60, rr_panels),
    "rr_create": ("POST", 5, rr_create),
    "rr_delete": ("POST", 10, rr_delete),
}


# Members, bans, timeouts, roles & permissions, channels and message cleanup live in api/dash_guild_admin.py.
from api import dash_guild_admin as _GA  # noqa: E402  (after HANDLERS exists; that module never imports this one)
HANDLERS.update(_GA.HANDLERS)

# AI assistant (proposes actions; execution goes through the routes above).
from api import dash_ai as _AI  # noqa: E402
HANDLERS.update(_AI.HANDLERS)

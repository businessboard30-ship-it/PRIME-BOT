# path: api/dash_owner_ops.py
"""Owner area, Phase 5 (owner-only and dangerous): helper access, clones, named database cleanup.

Same contract as api/dash_owner.py: ROUTES = GET, WRITES = (section, per-minute limit, prepare). dash.py enforces
the section, session age, rate limit, step-up and typed confirmation and runs `fn` through the fail-closed audit.
Sections used: access, servers, database. All three are in admin_access.OWNER_ONLY or owner-only on the web in
v1, because the web gives helpers no access yet (dash._owner_sections passes no helper sections).

Reuses: modules/admin_controls.py (helpers), modules/admin_clones.py (clones), modules/admin_ops.py (database).

Deliberate limits:
  * No raw SQL. The only database action is the named stale-payment cleanup Discord also has.
  * Bot tokens are accepted on register/relink only, are never echoed, logged or audited, and clone rows are listed
    without the token column.
  * No owner_jobs queue: clone_manager.py already polls discord_cloned_bots.status, so stopping a clone is a DB write.
  * "Start a stopped clone" is not here (not in the plan). Relinking a clone you own does bring it back online.
"""
import logging
import re

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"^[A-Za-z0-9._\-]{40,120}$")   # cheap shape check; Discord validates for real
CLONE_LIMIT = 100


def _actor(sess) -> int:
    return int(sess["user"]["id"])


def _snowflake(raw):
    from modules import admin_inspect as ai
    return ai.parse_snowflake(raw or "")


# NB: the body field is "clone", not "clone_id": dash.py reserves clone_id as its clone-scope selector.
def _int(raw, lo=1, hi=2 ** 31 - 1):
    s = str(raw if raw is not None else "").strip()
    return int(s) if s.isdigit() and lo <= int(s) <= hi else None


def _owner_ids() -> set:
    from api import dash_owner
    return dash_owner._owner_ids()


def _refuse(status: int, message: str):
    from api import dash           # lazy: dash imports this module
    dash._fail(status, message)


# ───────────────────────── reads ─────────────────────────

async def helpers(q) -> dict:
    from modules import admin_controls as ac
    rows = await ac.list_helpers(100)
    return {"rows": [{**r, "sections": sorted(r["sections"])} for r in rows],
            "grantable": dict(ac.GRANTABLE),
            "note": "Helpers use these sections in Discord. They get no web access yet. "
                    "Changes reach the bot within about 20 seconds."}


async def clones(q) -> dict:
    from modules import admin_clones as acl
    rows = await acl.list_clones(CLONE_LIMIT)
    return {"rows": rows, "limit": CLONE_LIMIT, "stop_note": acl.STOP_NOTE}


async def database(q) -> dict:
    from modules import admin_ops as ops
    info = await ops.db_overview()
    return {"pool": info.get("pool"),
            "counts": [{"table": t, "rows": n, "approx": t in (info.get("approx") or ())}
                       for t, n in (info.get("counts") or [])],
            "stale_payments": info.get("stale_payments", 0), "stale_hours": ops.STALE_HOURS}


# Read-only view of bot_global_settings. That table also holds the shared environment variables, so mask server-side.
SETTINGS_LIMIT = 500
_SECRET_FIELD_RE = re.compile(r"(?i)(token|secret|passw|api_?key|authorization|credential|cookie|licen[cs]e)[\w-]*[\"']\s*:")


def _setting_value(key: str, value) -> str:
    from modules import admin_ops as ops
    text = "" if value is None else str(value)
    if (key.startswith(("env:", "envprev:")) or text.startswith("enc:") or ops._is_secret_name(key)
            or _SECRET_FIELD_RE.search(text) or ops._looks_secret_value(text)):
        return "*** (hidden)"
    return text if len(text) <= 200 else text[:200] + "\u2026"


async def global_settings(q) -> dict:
    from database import get_pool
    query = str(q("q") or "").strip()[:100]
    where = "WHERE strpos(lower(key), lower($1)) > 0"
    pool = await get_pool()
    async with pool.acquire() as conn:
        total = await conn.fetchval(f"SELECT COUNT(*) FROM bot_global_settings {where}", query)
        rows = await conn.fetch(
            f"SELECT key, value, updated_at FROM bot_global_settings {where} ORDER BY key LIMIT {SETTINGS_LIMIT}", query)
    return {"total": int(total or 0),
            "entries": [{"key": r["key"], "value": _setting_value(r["key"], r["value"]),
                         "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None} for r in rows]}


async def db_usage(q) -> dict:
    """What each process's query meter saved (modules/db_meter.py): which queries move the most data."""
    import time
    from modules import db_meter
    now, procs, merged = int(time.time()), [], {}
    for snap in await db_meter.load_all():
        try:
            days = max(snap["at"] - snap["since"], 600) / 86400
            proc = {"label": snap["label"], "age": max(now - snap["at"], 0), "hours": round(days * 24, 1), "mb_day": 0.0, "calls_day": 0}
            live = proc["age"] < 1800          # stopped processes stay listed but are left out of the ranking
            for item in snap["queries"]:
                mb, calls = item["est_bytes"] / 1e6 / days, item["calls"] / days
                proc["mb_day"] += mb
                proc["calls_day"] += calls
                if live:
                    m = merged.setdefault(item["sql"], {"sql": item["sql"], "mb_day": 0.0, "calls_day": 0, "procs": 0})
                    m["mb_day"] += mb
                    m["calls_day"] += calls
                    m["procs"] += 1
            procs.append(proc)
        except (KeyError, TypeError):
            continue
    top = lambda key: sorted(merged.values(), key=lambda m: m[key], reverse=True)[:25]
    return {"processes": sorted(procs, key=lambda p: p["mb_day"], reverse=True),
            "by_data": top("mb_day"), "by_calls": top("calls_day"), "enabled": db_meter.enabled()}


async def recovery(q) -> dict:
    from modules import recovery_log
    return await recovery_log.report()


async def restore_preview(q) -> dict:
    from modules import payment_restore
    return await payment_restore.preview()


async def prep_restore_sync(sess, body) -> dict:
    from modules import gumroad_sales_sync as gs
    import config
    if not config.GUMROAD_ACCESS_TOKEN:
        return {"_error": (422, "GUMROAD_ACCESS_TOKEN isn't set on the dashboard service.")}
    async def fn():
        r = await gs.sync_sales()
        from modules import payment_restore
        done = await payment_restore.apply()
        return {**r, "message": f"Loaded {r['fetched']} sale(s)" + (". " if r["complete"] else " (history incomplete, try again). ") + done["message"]}
    return {"target": "gumroad:sales", "fn": fn}


async def prep_restore_assign(sess, body) -> dict:
    from modules import payment_restore
    ref = str(body.get("reference") or "")
    gid = _snowflake(str(body.get("guild_id") or ""))
    clone = _int(body.get("clone") or 0, lo=0)
    if not ref or len(ref) > 120 or gid is None or clone is None:
        return {"_error": (422, "Give a full server id.")}
    async def fn():
        await payment_restore.assign(ref, gid, clone)
        return {"message": "Server saved."}
    return {"target": f"guild:{gid}", "fn": fn}


async def prep_restore_apply(sess, body) -> dict:
    from modules import payment_restore
    return {"target": "payments:restore", "fn": payment_restore.apply, "fresh": True, "confirm": "APPLY"}


# ───────────────────────── helper access ─────────────────────────

async def prep_helper_set(sess, body) -> dict:
    from modules import admin_controls as ac
    uid = _snowflake(str(body.get("user_id") or ""))
    raw = body.get("sections")
    if uid is None or not isinstance(raw, list):
        return {"_error": (422, "Give a full user id and a list of sections.")}
    chosen = {s for s in raw if isinstance(s, str)}
    if not chosen or not chosen <= set(ac.GRANTABLE):
        return {"_error": (422, "Pick at least one of: " + ", ".join(sorted(ac.GRANTABLE)) + ".")}
    if uid in _owner_ids():
        return {"_error": (422, "That person is an owner already. Owners have everything.")}
    async def fn():
        stored = await ac.set_helper(uid, chosen, _actor(sess))
        return {"user_id": uid, "sections": sorted(stored), "message": "Saved. The bot picks it up within about 20 seconds."}
    return {"target": str(uid), "detail": {"sections": sorted(chosen)}, "fn": fn}


async def prep_helper_remove(sess, body) -> dict:
    from modules import admin_controls as ac
    uid = _snowflake(str(body.get("user_id") or ""))
    if uid is None:
        return {"_error": (422, "Give a full user id.")}
    async def fn():
        return {"removed": bool(await ac.remove_helper(uid)), "message": "Removed. The bot picks it up within about 20 seconds."}
    return {"target": str(uid), "fn": fn, "fresh": True, "confirm": "REMOVE"}


# ───────────────────────── clones ─────────────────────────

def _token(body):
    t = str(body.get("token") or "").strip()
    return t if TOKEN_RE.match(t) else None


async def prep_clone_register(sess, body) -> dict:
    tok = _token(body)
    if tok is None:
        return {"_error": (422, "That doesn't look like a Discord bot token.")}
    owner = _actor(sess)
    async def fn():
        from modules import admin_clones as acl
        r = await acl.register_for_owner(tok, owner)
        if not r["ok"]:
            _refuse(422, r["error"])
        return {k: r[k] for k in ("clone_id", "bot_username", "invite_url", "note")}
    # target and detail carry no token (and no bot name: that is only known after Discord validates it)
    return {"target": f"owner:{owner}", "fn": fn, "fresh": True, "confirm": "REGISTER"}


async def prep_clone_relink(sess, body) -> dict:
    cid, tok = _int(body.get("clone")), _token(body)
    if cid is None:
        return {"_error": (422, "Give a clone number.")}
    if tok is None:
        return {"_error": (422, "That doesn't look like a Discord bot token.")}
    owner = _actor(sess)
    async def fn():
        from modules import admin_clones as acl
        r = await acl.relink(cid, owner, tok)
        if not r["ok"]:
            _refuse(422, r["error"])
        return {k: r[k] for k in ("clone_id", "bot_username", "invite_url", "note")}
    return {"target": f"clone:{cid}", "fn": fn, "fresh": True, "confirm": "RELINK"}


async def prep_clone_lock(sess, body) -> dict:
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}
    async def fn():
        from modules import admin_clones as acl
        problem = await acl.set_locked(cid, True, _actor(sess))
        if problem:
            _refuse(404, problem)
        return {"clone_id": cid, "locked": True,
                "message": "Clone locked across all servers. It stays online; each server can pay once to unlock itself."}
    return {"target": f"clone:{cid}", "fn": fn}


async def prep_clone_unlock(sess, body) -> dict:
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}
    async def fn():
        from modules import admin_clones as acl
        problem = await acl.set_locked(cid, False, _actor(sess))
        if problem:
            _refuse(404, problem)
        return {"clone_id": cid, "locked": False, "message": "Clone unlocked across all servers."}
    return {"target": f"clone:{cid}", "fn": fn}


async def _prep_park(body, on: bool, sess) -> dict:
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}
    async def fn():
        from modules import admin_clones as acl
        problem = await acl.set_park(cid, on, _actor(sess))
        if problem:
            _refuse(404, problem)
        return {"clone_id": cid, "park": on,
                "message": ("Parking is ON. While every server this bot is in is locked and unpaid, its process is stopped to save "
                            "Railway cost, and it starts again within about a minute after a server pays.") if on else
                           "Parking is OFF. This bot always keeps running."}
    return {"target": f"clone:{cid}", "fn": fn}


async def prep_clone_park(sess, body) -> dict:
    return await _prep_park(body, True, sess)


async def prep_clone_unpark(sess, body) -> dict:
    return await _prep_park(body, False, sess)


async def prep_clone_stop(sess, body) -> dict:
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}
    async def fn():
        from modules import admin_clones as acl
        problem = await acl.stop(cid)
        if problem:
            _refuse(404 if problem.startswith("No clone") else 409, problem)
        return {"clone_id": cid, "message": acl.STOP_NOTE}
    return {"target": f"clone:{cid}", "fn": fn, "fresh": True, "confirm": "STOP"}


async def clone_overview(q) -> dict:
    from modules import clone_takeover as tk
    return await tk.overview(CLONE_LIMIT)


async def clone_transfer_monitor(q) -> dict:
    from modules import clone_transfer_monitor as mon
    status = q("status") or ""
    if status not in ("", "awaiting", "attention", *mon.PRESENCE_LABEL, *mon.MIGRATION_LABEL):
        status = ""
    return await mon.monitor(page=_int(q("page")) or 1, per_page=_int(q("per_page"), 1, mon.PER_PAGE_MAX) or mon.PER_PAGE_DEFAULT,
                             search=(q("search") or "")[:100], clone=_int(q("clone")), status=status, fresh=q("fresh") == "1")


async def clone_timeline(q) -> dict:
    from modules import clone_audit as au
    return {"events": await au.timeline(200), "kinds": au.LABELS}


async def main_bot_status(q) -> dict:
    from modules import main_bot_guard as mb
    return await mb.status()


async def prep_main_bot_authorize(sess, body) -> dict:
    """Separate, short-lived main-bot authorization. Needs fresh sign-in, the typed phrase AND a second acknowledgement.
    It unlocks nothing in the ordinary clone controls; it only records the authorization."""
    if str(body.get("acknowledge") or "").strip() != "THE MAIN BOT IS LIVE":
        return {"_error": (422, "Type THE MAIN BOT IS LIVE in the second box to acknowledge the risk.")}

    async def fn():
        from modules import main_bot_guard as mb
        r = await mb.authorize(_actor(sess))
        return {"expires_at": r["expires_at"], "message": f"Main-bot operations authorized for {mb.MAIN_AUTH_MINUTES} minutes. "
                "Ordinary clone controls still refuse the main bot."}
    return {"target": "main_bot:authorize", "fn": fn, "fresh": True, "confirm": "MAIN BOT"}


async def prep_main_bot_revoke(sess, body) -> dict:
    async def fn():
        from modules import main_bot_guard as mb
        await mb.revoke(_actor(sess))
        return {"message": "Main-bot authorization removed."}
    return {"target": "main_bot:revoke", "fn": fn}


async def prep_clone_source(sess, body) -> dict:
    """Select the source clones to consolidate. An empty clone list means all clones."""
    raw = body.get("clones")
    if raw is None:
        single = str(body.get("clone") or "").strip()
        raw = None if not single else [single]
    if raw is not None and (not isinstance(raw, list) or not raw):
        return {"_error": (422, "Select at least one source clone, or choose all clones.")}
    ids = None
    if raw is not None:
        ids = []
        for value in raw:
            cid = _int(value)
            if cid is None:
                return {"_error": (422, "One of the selected clone numbers is invalid.")}
            ids.append(cid)
        ids = sorted(set(ids))
        from modules import main_bot_guard as mb
        if any(mb.is_main(cid) for cid in ids):
            return {"_error": (409, mb.MAIN_MSG)}
        from modules import admin_clones as acl
        for cid in ids:
            if not await acl._db().get_discord_clone(cid):
                return {"_error": (404, f"Clone #{cid} was not found.")}

    async def fn():
        from modules import clone_takeover as tk
        await tk.set_source(ids, _actor(sess))
        label = "All clones" if ids is None else ", ".join(f"#{cid}" for cid in ids)
        return {"message": f"{label} selected as source clones. Approvals were switched off."}

    return {"target": "clone:sources", "fn": fn}


async def prep_clone_replacement(sess, body) -> dict:
    """Propose (or clear) the replacement clone. Preparation only: nothing is executed."""
    raw = str(body.get("clone") or "").strip()
    cid = _int(raw) if raw else None
    if raw and cid is None:
        return {"_error": (422, "Give a clone number.")}

    async def fn():
        from modules import admin_clones as acl, clone_takeover as tk, main_bot_guard as mb
        if cid is not None:
            if mb.is_main(cid):
                _refuse(409, mb.MAIN_MSG)
            row = await acl._db().get_discord_clone(cid)
            if not row:
                _refuse(404, "No clone with that id.")
            if row.get("status") != "active":
                _refuse(409, "Only an active clone can be the replacement.")
        await tk.set_selection(cid, _actor(sess))
        return {"clone_id": cid, "message": "Selection cleared." if cid is None else
                f"Clone #{cid} is now the proposed replacement. Nothing has been executed."}
    return {"target": f"clone:{cid}" if cid else "clone:none", "fn": fn}


async def prep_clone_approval(sess, body) -> dict:
    """Turn one takeover approval on or off. Records permission only; nothing is executed here."""
    from modules import clone_takeover as tk
    key = str(body.get("key") or "")
    if key not in tk.APPROVALS:
        return {"_error": (422, "Unknown approval.")}
    enable = body.get("enable") is True

    async def fn():
        problem = await tk.set_approval(key, enable, _actor(sess))
        if problem:
            _refuse(409, problem)
        return {"key": key, "enabled": enable,
                "message": f"{tk.APPROVALS[key]['title']}: {'approved' if enable else 'withdrawn'}. Nothing has been executed."}
    plan = {"target": f"clone_approval:{key}", "fn": fn}
    if enable:
        plan.update({"fresh": True, "confirm": "APPROVE"})
    return plan


async def prep_clone_retire(sess, body) -> dict:
    """Final retirement of one old clone. Refused unless every gate in modules/clone_retirement.py passes."""
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}

    async def fn():
        from modules import clone_retirement as cr
        r = await cr.retire(cid, _actor(sess))
        if not r["ok"]:
            _refuse(409, r["why"])
        return {"clone_id": cid, "message": r["message"]}
    return {"target": f"clone:{cid}", "fn": fn, "fresh": True, "confirm": "RETIRE"}


async def prep_clone_pending_cancel(sess, body) -> dict:
    async def fn():
        from modules import clone_server_takeover as sv
        n = await sv.cancel_pending(_actor(sess))
        return {"cancelled": n, "message": f"{n} pending departure mark(s) cancelled. Nothing else was changed."}
    return {"target": "clone_takeover:cancel_pending", "fn": fn}


async def prep_clone_pause(sess, body) -> dict:
    from modules import clone_takeover as tk
    pause = body.get("paused") is True

    async def fn():
        await tk.set_paused(pause, _actor(sess))
        return {"paused": pause, "message": "All approved operations are paused." if pause else
                "Pause lifted. Only approvals that are still switched on can act."}
    return {"target": "clone_takeover:pause", "fn": fn}


async def prep_clone_revoke(sess, body) -> dict:
    from modules import clone_takeover as tk

    async def fn():
        n = await tk.revoke_all(_actor(sess))
        return {"revoked": n, "message": f"Replacement authorization revoked ({n} approval(s) switched off)."}
    return {"target": "clone_takeover:revoke", "fn": fn}


# ───────────────────────── takeover phase 5: one server at a time ─────────────────────────

def _server_args(body):
    gid, old = _snowflake(body.get("guild")), _int(body.get("old"))
    return gid, old


async def prep_clone_server_plan(sess, body) -> dict:
    """Show the preflight checks and the data plan for one server. Read-only: moves nothing."""
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}

    async def fn():
        from modules import clone_server_takeover as st
        return await st.plan(gid, old)
    return {"target": f"clone_server_plan:{gid}", "fn": fn}


async def prep_clone_server_transfer(sess, body) -> dict:
    """Move ONE server's data to the proposed replacement. Needs the server_transfer approval, passing preflight,
    a fresh sign-in and the typed word. Never makes a clone leave."""
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}

    async def fn():
        # Route every owner-triggered transfer through the same per-server quiet,
        # settle, backup, merge and verification path used by automatic migration.
        # Calling execute_server() directly would bypass the quiet window.
        from modules import clone_quiet as cq
        outcome = await cq.migrate_pair(gid, old, _actor(sess))
        if outcome == "verified":
            return {"ok": True, "status": outcome, "message": "Transfer verified. The old clone can now depart when the departure rules allow it."}
        if outcome == "busy":
            _refuse(409, "A transfer for this server is already running.")
        if outcome == "held":
            _refuse(409, "Transfer did not fully verify. It was rolled back and placed on hold; the old clone remains.")
        if outcome == "skipped":
            _refuse(409, "This server is already transferred, on hold, or not eligible for migration.")
        _refuse(409, "Transfer could not start safely. The old clone remains active; check the transfer monitor and retry.");
    return {"target": f"clone_server:{gid}:{old}", "fn": fn, "fresh": True, "confirm": "TRANSFER"}


async def prep_clone_resume_all(sess, body) -> dict:
    async def fn():
        from modules import clone_server_takeover as st
        return await st.resume_all(_actor(sess))
    return {"target": "clone_resume:all_held", "fn": fn}


async def prep_clone_server_hold(sess, body) -> dict:
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}
    hold = body.get("hold") is True

    async def fn():
        from modules import clone_server_takeover as st
        try:
            await st.set_hold(gid, old, hold, _actor(sess))
        except ValueError as e:
            _refuse(409, str(e))
        return {"message": "Server transfer cancelled (on hold)." if hold else "Server transfer resumed."}
    return {"target": f"clone_hold:{gid}:{old}", "fn": fn}


async def prep_clone_server_rollback(sess, body) -> dict:
    """Roll one server's transfer back from its backup. Fresh sign-in and typed ROLLBACK."""
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}

    async def fn():
        from modules import clone_server_takeover as st
        r = await st.rollback(gid, old, _actor(sess))
        if "why" in r:
            _refuse(409, r["why"])
        return r
    return {"target": f"clone_rollback:{gid}:{old}", "fn": fn, "fresh": True, "confirm": "ROLLBACK"}


async def prep_clone_server_departure(sess, body) -> dict:
    """Mark a verified server as ready for the old clone to leave. Does not make it leave."""
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}

    async def fn():
        from modules import clone_server_takeover as st
        g = await st.request_departure(gid, old, _actor(sess))
        if not g["allowed"]:
            _refuse(409, g["why"])
        return {"message": "Marked ready for departure. Nothing has left yet."}
    return {"target": f"clone_departure:{gid}:{old}", "fn": fn, "fresh": True, "confirm": "DEPART"}


async def clone_backups(q) -> dict:
    from modules import clone_maintenance as cm
    return await cm.backups()


async def clone_results(q) -> dict:
    from modules import clone_maintenance as cm
    gid, old = _snowflake(q("guild")), _int(q("old"))
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}
    return await cm.results(gid, old)


_BG_TASKS: set = set()      # keeps running dry-run tasks from being garbage collected


async def clone_dry_run(q) -> dict:
    from modules import clone_server_takeover as st
    gid, old = _snowflake(q("guild")), _int(q("old"))
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}
    import asyncio
    task = asyncio.get_running_loop().create_task(st.dry_run(gid, old))
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return {"ok": True, "started": True,
            "message": "Test started. The result will be posted in the support server's bot-logs channel in a moment."}


async def clone_progress(q) -> dict:
    from modules import clone_progress as cp
    gid, old = _snowflake(q("guild")), _int(q("old"))
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}
    return await cp.read(gid, old)


def _prep_recovery(apply: bool):
    async def prep(sess, body) -> dict:
        gid, old = _server_args(body)
        if gid is None or old is None:
            return {"_error": (422, "Give a server id and the old clone number.")}

        async def fn():
            from modules import clone_recovery as rc
            r = await rc.recover(gid, old, _actor(sess), apply)
            if not r["ok"]:
                _refuse(409, r["why"])
            return r
        plan = {"target": f"clone_recover:{gid}:{old}", "fn": fn}
        if apply:
            plan.update({"fresh": True, "confirm": "RECOVER"})
        return plan
    return prep


async def prep_backup_retention(sess, body) -> dict:
    from modules import clone_maintenance as cm
    days = _int(body.get("days"))
    why = cm.retention_refusal(days)
    if why:
        return {"_error": (422, why)}

    async def fn():
        await cm.set_retention(days, _actor(sess))
        return {"message": f"Backups now expire after {days} days. Nothing is deleted until you purge."}
    return {"target": "clone_backups:retention", "fn": fn, "fresh": True, "confirm": "RETENTION"}


async def prep_backup_purge(sess, body) -> dict:
    async def fn():
        from modules import clone_maintenance as cm
        n = await cm.purge_expired(_actor(sess))
        return {"purged": n, "message": f"{n} expired backup row(s) deleted."}
    return {"target": "clone_backups:purge", "fn": fn, "fresh": True, "confirm": "PURGE"}


async def prep_clone_unretire(sess, body) -> dict:
    cid = _int(body.get("clone"))
    if cid is None:
        return {"_error": (422, "Give a clone number.")}

    async def fn():
        from modules import clone_maintenance as cm
        r = await cm.unretire(cid, _actor(sess))
        if not r["ok"]:
            _refuse(409, r["why"])
        return r
    return {"target": f"clone:{cid}", "fn": fn, "fresh": True, "confirm": "UNRETIRE"}


async def prep_clone_recover_all(sess, body) -> dict:
    """Recover every eligible rolled-back server with a retained backup."""
    async def fn():
        from modules import clone_recovery as rc
        return await rc.recover_all(_actor(sess))
    return {"target": "clone_recover:all_eligible", "fn": fn, "fresh": True, "confirm": "RECOVER ALL"}


async def prep_clone_server_rejoin(sess, body) -> dict:
    gid, old = _server_args(body)
    if gid is None or old is None:
        return {"_error": (422, "Give a server id and the old clone number.")}

    async def fn():
        from modules import clone_maintenance as cm
        r = await cm.rejoin(gid, old, _actor(sess))
        if not r["ok"]:
            _refuse(409, r["why"])
        return r
    return {"target": f"clone_rejoin:{gid}:{old}", "fn": fn, "fresh": True, "confirm": "REJOIN"}


# ───────────────────────── named database cleanup ─────────────────────────

async def prep_db_cleanup_stale(sess, body) -> dict:
    async def fn():
        from modules import admin_ops as ops
        n = await ops.run_stale_payment_cleanup()
        return {"expired": n, "older_than_hours": ops.STALE_HOURS,
                "message": f"Marked {n} stale checkout(s) as expired. Rows are kept."}
    return {"target": "stale_payments", "fn": fn, "fresh": True, "confirm": "CLEANUP"}


WRITES = {
    "owner_restore_sync": ("money", 3, prep_restore_sync),
    "owner_restore_assign": ("money", 30, prep_restore_assign),
    "owner_restore_apply": ("money", 3, prep_restore_apply),
    "owner_helper_set": ("access", 10, prep_helper_set),
    "owner_helper_remove": ("access", 10, prep_helper_remove),
    "owner_clone_register": ("servers", 3, prep_clone_register),
    "owner_clone_relink": ("servers", 3, prep_clone_relink),
    "owner_clone_stop": ("servers", 5, prep_clone_stop),
    "owner_clone_lock": ("servers", 5, prep_clone_lock),
    "owner_clone_unlock": ("servers", 5, prep_clone_unlock),
    "owner_clone_park": ("servers", 5, prep_clone_park),
    "owner_clone_unpark": ("servers", 5, prep_clone_unpark),
    "owner_clone_replacement_set": ("servers", 10, prep_clone_replacement),
    "owner_clone_source_set": ("servers", 10, prep_clone_source),
    "owner_clone_approval_set": ("servers", 10, prep_clone_approval),
    "owner_clone_retire": ("servers", 3, prep_clone_retire),
    "owner_clone_pending_cancel": ("servers", 10, prep_clone_pending_cancel),
    "owner_clone_takeover_pause": ("servers", 10, prep_clone_pause),
    "owner_clone_approvals_revoke": ("servers", 10, prep_clone_revoke),
    "owner_main_bot_authorize": ("servers", 3, prep_main_bot_authorize),
    "owner_main_bot_revoke": ("servers", 10, prep_main_bot_revoke),
    "owner_clone_server_hold": ("servers", 30, prep_clone_server_hold),
    "owner_clone_resume_all": ("servers", 5, prep_clone_resume_all),
    "owner_clone_server_rollback": ("servers", 5, prep_clone_server_rollback),
    "owner_clone_server_plan": ("servers", 30, prep_clone_server_plan),
    "owner_clone_server_transfer": ("servers", 10, prep_clone_server_transfer),
    "owner_clone_server_departure": ("servers", 10, prep_clone_server_departure),
    "owner_clone_backup_retention": ("servers", 5, prep_backup_retention),
    "owner_clone_backup_purge": ("servers", 3, prep_backup_purge),
    "owner_clone_recover_preview": ("servers", 20, _prep_recovery(False)),
    "owner_clone_recover": ("servers", 5, _prep_recovery(True)),
    "owner_clone_recover_all": ("servers", 5, prep_clone_recover_all),
    "owner_clone_unretire": ("servers", 3, prep_clone_unretire),
    "owner_clone_server_rejoin": ("servers", 5, prep_clone_server_rejoin),
    "owner_db_cleanup_stale": ("database", 2, prep_db_cleanup_stale),
}

ROUTES = {
    "owner_helpers": ("access", helpers),
    "owner_recovery": ("servers", recovery),
    "owner_restore_preview": ("money", restore_preview),
    "owner_clones": ("servers", clones),
    "owner_database": ("database", database),
    "owner_global_settings": ("database", global_settings),
    "owner_db_usage": ("database", db_usage),
    "owner_clone_overview": ("servers", clone_overview),
    "owner_clone_transfer_monitor": ("servers", clone_transfer_monitor),
    "owner_clone_timeline": ("servers", clone_timeline),
    "owner_main_bot_status": ("servers", main_bot_status),
    "owner_clone_backups": ("servers", clone_backups),
    "owner_clone_results": ("servers", clone_results),
    "owner_clone_progress": ("servers", clone_progress),
    "owner_clone_dry_run": ("servers", clone_dry_run),
}

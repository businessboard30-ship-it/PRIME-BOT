# path: modules/support_access_store.py
"""Owner Support Access: database access (policy and HTTP routes are in api/dash_support.py).

Tables come from database/migrations/109_owner_support_access.sql (support_requests, support_sessions, support_audit).
clone_id 0 means the main bot in these tables; callers pass None for the main bot and `ck()` does the conversion.

Rules this module enforces itself, so a caller can't forget them:
  * a session can only be created while the request is live AND its consent is active, checked in the same SQL
    statement that inserts the session (no gap between check and insert);
  * a session never outlives its consent (expires_at = LEAST(now + session length, consent_expires_at));
  * ending a session also deletes its dashboard login session in the same transaction, so access stops at once.
"""
import json
import logging
import secrets
from datetime import datetime, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

LIVE = ("open", "in_progress")
STATUSES = ("open", "in_progress", "resolved", "closed")
END_REASONS = ("exit", "expired", "consent_ended", "revoked_by_customer", "revoked_by_owner", "superseded",
               "owner_lost_access")


async def _pool():
    from database import get_pool
    return await get_pool()


def ck(clone_id) -> int:
    """Main bot (None) -> 0; a clone keeps its id."""
    return int(clone_id or 0)


def _row(r) -> Optional[Dict]:
    if r is None:
        return None
    d = dict(r)
    for k in ("changes", "detail"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                d[k] = {}
    return d


def consent_state(req: Dict, now: Optional[datetime] = None) -> str:
    """none | active | expired | revoked | closed. Pure, so the API and the tests share one definition."""
    now = now or datetime.now(timezone.utc)
    if req.get("status") not in LIVE:
        return "closed"
    if req.get("consent_revoked_at"):
        return "revoked"
    if not req.get("consent_granted_at"):
        return "none"
    exp = req.get("consent_expires_at")
    if exp is None or exp <= now:
        return "expired"
    return "active"


def session_problem(row: Dict) -> Optional[str]:
    """None when the session may be used right now, else the end reason to record. `row` comes from check_session()."""
    if row.get("ended_at"):
        return "ended"
    now = row["now"]
    if row.get("consent_revoked_at"):
        return "revoked_by_customer"
    if row.get("req_status") not in LIVE:
        return "consent_ended"
    exp = row.get("consent_expires_at")
    if row.get("consent_granted_at") is None or exp is None or exp <= now:
        return "consent_ended"
    if row["expires_at"] <= now:
        return "expired"
    return None


# ───────────────────────── requests ─────────────────────────

async def create_request(clone_id, guild_id: int, guild_name: str, customer_id, customer_name: str, bot_name: str,
                         description: str) -> Optional[Dict]:
    """None when this server already has a live request for this bot (the partial unique index decides, so two
    simultaneous submissions can't both win)."""
    pool = await _pool()
    async with pool.acquire() as c:
        r = await c.fetchrow(
            """INSERT INTO support_requests (clone_id, guild_id, guild_name, customer_id, customer_name, bot_name, description)
               VALUES ($1, $2, $3, $4, $5, $6, $7)
               ON CONFLICT (guild_id, clone_id) WHERE status IN ('open', 'in_progress') DO NOTHING
               RETURNING *""",
            ck(clone_id), int(guild_id), str(guild_name or "")[:100], str(customer_id), str(customer_name or "")[:80],
            str(bot_name or "")[:80], str(description))
        return _row(r)


async def get_request(request_id: int) -> Optional[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow("SELECT * FROM support_requests WHERE id = $1", int(request_id)))


async def latest_for_guild(guild_id: int, clone_id) -> Optional[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            "SELECT * FROM support_requests WHERE guild_id = $1 AND clone_id = $2 ORDER BY id DESC LIMIT 1",
            int(guild_id), ck(clone_id)))


async def list_requests(status: Optional[str] = None, q: Optional[str] = None, clone_id=None, any_clone: bool = True,
                        before_id: Optional[int] = None, limit: int = 50) -> List[Dict]:
    """Owner queue. `status` may be a single status or 'live'. `q` matches customer / server / bot / description / ids."""
    pool = await _pool()
    q = (q or "").strip()[:80] or None
    live = status == "live"
    async with pool.acquire() as c:
        rows = await c.fetch(
            """SELECT r.*, (SELECT COUNT(*) FROM support_sessions s WHERE s.request_id = r.id AND s.ended_at IS NULL
                              AND s.expires_at > NOW()) AS live_sessions,
                          (SELECT COUNT(*) FROM support_sessions s WHERE s.request_id = r.id) AS session_count
               FROM support_requests r
               WHERE ($1::bigint IS NULL OR r.id < $1)
                 AND ($2::text IS NULL OR $3::boolean OR r.status = $2)
                 AND (NOT $3::boolean OR r.status IN ('open', 'in_progress'))
                 AND ($4::boolean OR r.clone_id = $5)
                 AND ($6::text IS NULL OR r.customer_name ILIKE '%' || $6 || '%' OR r.customer_id = $6
                      OR r.guild_name ILIKE '%' || $6 || '%' OR r.guild_id::text = $6 OR r.bot_name ILIKE '%' || $6 || '%'
                      OR r.clone_id::text = $6 OR r.description ILIKE '%' || $6 || '%')
               ORDER BY r.id DESC LIMIT $7""",
            before_id, (None if (live or not status) else status), live, bool(any_clone), ck(clone_id), q,
            max(1, min(int(limit), 100)))
        return [_row(r) for r in rows]


async def grant_consent(request_id: int, hours: float, invite_allowed: bool = False) -> Optional[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            """UPDATE support_requests SET consent_granted_at = NOW(), consent_revoked_at = NULL,
                      consent_expires_at = NOW() + make_interval(secs => $2), invite_allowed = $3, updated_at = NOW(), last_activity_at = NOW()
               WHERE id = $1 AND status IN ('open', 'in_progress') RETURNING *""",
            int(request_id), float(hours) * 3600.0, bool(invite_allowed)))


async def revoke_consent(request_id: int, close: bool = False) -> Optional[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            """UPDATE support_requests SET consent_revoked_at = COALESCE(consent_revoked_at, NOW()),
                      status = CASE WHEN $2::boolean THEN 'closed' ELSE status END, updated_at = NOW(), last_activity_at = NOW()
               WHERE id = $1 RETURNING *""", int(request_id), bool(close)))


async def touch_request(request_id: int) -> None:
    """Last support activity: shown in the owner's queue."""
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute("UPDATE support_requests SET last_activity_at = NOW() WHERE id = $1", int(request_id))


async def set_status(request_id: int, status: str) -> Optional[Dict]:
    """Resolving or closing also withdraws any consent still standing: the job is over."""
    if status not in STATUSES:
        raise ValueError("bad status")
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            """UPDATE support_requests SET status = $2, updated_at = NOW(), last_activity_at = NOW(),
                      consent_revoked_at = CASE WHEN $2 IN ('resolved', 'closed') AND consent_granted_at IS NOT NULL
                                                THEN COALESCE(consent_revoked_at, NOW()) ELSE consent_revoked_at END
               WHERE id = $1 RETURNING *""", int(request_id), status))


# ───────────────────────── sessions ─────────────────────────

async def create_session(request_id: int, owner_id, owner_name: str, minutes: int) -> Optional[Dict]:
    """New session for a request with ACTIVE consent, or None. Earlier live sessions of the same request are ended first
    (one owner session per server at a time). The consent check and the insert are one statement."""
    pool = await _pool()
    sid = secrets.token_urlsafe(12)
    async with pool.acquire() as c:
        async with c.transaction():
            row = await c.fetchrow(
                """INSERT INTO support_sessions (id, request_id, owner_id, owner_name, customer_id, guild_id, clone_id, expires_at)
                   SELECT $1, r.id, $2, $3, r.customer_id, r.guild_id, r.clone_id,
                          LEAST(NOW() + make_interval(mins => $4), r.consent_expires_at)
                   FROM support_requests r
                   WHERE r.id = $5 AND r.status IN ('open', 'in_progress') AND r.consent_granted_at IS NOT NULL
                     AND r.consent_revoked_at IS NULL AND r.consent_expires_at > NOW()
                   RETURNING *""",
                sid, str(owner_id), str(owner_name or "")[:80], int(minutes), int(request_id))
            if row is None:
                return None
            old = await c.fetch(
                """UPDATE support_sessions SET ended_at = NOW(), end_reason = 'superseded'
                   WHERE request_id = $1 AND id <> $2 AND ended_at IS NULL RETURNING id""", int(request_id), sid)
            for o in old:
                await c.execute("DELETE FROM discord_login_sessions WHERE payload->'support'->>'id' = $1", o["id"])
            await c.execute("UPDATE support_requests SET status = 'in_progress', updated_at = NOW(), last_activity_at = NOW() "
                            "WHERE id = $1 AND status = 'open'", int(request_id))
            d = _row(row)
            d["superseded"] = [o["id"] for o in old]
            return d


async def check_session(session_id: str) -> Optional[Dict]:
    """The session joined with its request's consent columns, plus the database clock (`now`)."""
    pool = await _pool()
    async with pool.acquire() as c:
        return _row(await c.fetchrow(
            """SELECT s.*, r.status AS req_status, r.consent_granted_at, r.consent_expires_at, r.consent_revoked_at,
                      r.guild_name, r.customer_name, r.bot_name, NOW() AS now
               FROM support_sessions s JOIN support_requests r ON r.id = s.request_id WHERE s.id = $1""", str(session_id)))


async def end_session(session_id: str, reason: str) -> Optional[Dict]:
    """Ends a session and drops its login session. Returns the row only for the call that actually ended it, so the
    session_end audit row is written exactly once however many requests notice the end at the same moment."""
    if reason not in END_REASONS:
        reason = "exit"
    pool = await _pool()
    async with pool.acquire() as c:
        async with c.transaction():
            row = await c.fetchrow(
                "UPDATE support_sessions SET ended_at = NOW(), end_reason = $2 WHERE id = $1 AND ended_at IS NULL RETURNING *",
                str(session_id), reason)
            await c.execute("DELETE FROM discord_login_sessions WHERE payload->'support'->>'id' = $1", str(session_id))
            return _row(row)


async def end_sessions_for_request(request_id: int, reason: str) -> List[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        ids = [r["id"] for r in await c.fetch(
            "SELECT id FROM support_sessions WHERE request_id = $1 AND ended_at IS NULL", int(request_id))]
    out = []
    for sid in ids:
        row = await end_session(sid, reason)
        if row:
            out.append(row)
    return out


async def expire_due() -> List[Dict]:
    """Ends every live session that is past its expiry or whose consent is gone. Safe to call often (one indexed query
    when nothing is due). Returns the sessions this call ended, with the reason, so the caller can write their audit rows."""
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch(
            """SELECT s.id, r.consent_revoked_at, r.status AS req_status, r.consent_expires_at, s.expires_at, NOW() AS now,
                      r.consent_granted_at, s.ended_at
               FROM support_sessions s JOIN support_requests r ON r.id = s.request_id
               WHERE s.ended_at IS NULL AND (s.expires_at <= NOW() OR r.consent_revoked_at IS NOT NULL
                     OR r.status NOT IN ('open', 'in_progress') OR r.consent_expires_at <= NOW())""")
    out = []
    for r in rows:
        reason = session_problem(dict(r)) or "expired"
        ended = await end_session(r["id"], reason)
        if ended:
            out.append(ended)
    return out


async def sessions_for_request(request_id: int, limit: int = 20) -> List[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT * FROM support_sessions WHERE request_id = $1 ORDER BY started_at DESC LIMIT $2",
                             int(request_id), int(limit))
        return [_row(r) for r in rows]


# ───────────────────────── audit ─────────────────────────

def _json(v) -> str:
    return json.dumps(v if v is not None else {}, default=str)[:60000] if v else "{}"


async def audit_add(session_id: str, event: str, *, request_id=None, owner_id="", owner_name="", customer_id="",
                    guild_id=None, clone_id=None, action="", module="", result="started", changes=None, detail=None) -> int:
    """Raises on failure: callers that must fail closed rely on that."""
    pool = await _pool()
    async with pool.acquire() as c:
        return await c.fetchval(
            """INSERT INTO support_audit (session_id, request_id, owner_id, owner_name, customer_id, guild_id, clone_id,
                                          event, action, module, result, changes, detail)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, $13::jsonb) RETURNING id""",
            str(session_id), request_id, str(owner_id), str(owner_name or "")[:80], str(customer_id),
            int(guild_id) if guild_id is not None else None, ck(clone_id), str(event)[:20], str(action)[:60],
            str(module)[:60], str(result)[:20], _json(changes), _json(detail))


async def audit_set(audit_id: int, result: str, changes=None, module: Optional[str] = None) -> None:
    pool = await _pool()
    async with pool.acquire() as c:
        await c.execute(
            """UPDATE support_audit SET result = $2, changes = CASE WHEN $3::jsonb = '{}'::jsonb THEN changes ELSE $3::jsonb END,
                      module = COALESCE($4, module) WHERE id = $1""",
            int(audit_id), str(result)[:20], _json(changes), module)


async def audit_list(request_id: Optional[int] = None, session_id: Optional[str] = None, guild_id: Optional[int] = None,
                     clone_id=None, any_clone: bool = True, before_id: Optional[int] = None, limit: int = 50,
                     only_changes: bool = False) -> List[Dict]:
    pool = await _pool()
    async with pool.acquire() as c:
        rows = await c.fetch(
            """SELECT * FROM support_audit
               WHERE ($1::bigint IS NULL OR id < $1) AND ($2::bigint IS NULL OR request_id = $2)
                 AND ($3::text IS NULL OR session_id = $3) AND ($4::bigint IS NULL OR guild_id = $4)
                 AND ($5::boolean OR clone_id = $6)
                 AND (NOT $7::boolean OR event IN ('session_start', 'session_end') OR (event = 'action' AND changes <> '{}'::jsonb))
               ORDER BY id DESC LIMIT $8""",
            before_id, request_id, session_id, guild_id, bool(any_clone), ck(clone_id), bool(only_changes),
            max(1, min(int(limit), 200)))
        return [_row(r) for r in rows]

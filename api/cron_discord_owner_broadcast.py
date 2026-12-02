# FULL PATH: PRIME-BOT-main/api/cron_discord_owner_broadcast.py

"""
OPTIONAL cron-triggered endpoint that DMs out pending owner broadcasts,
queued by /admin broadcast send in discord_bot/cogs/clone_admin.py.

Why this is a stateless serverless endpoint rather than a loop inside the
always-on gateway process: recipients span the main bot AND every
independent `python -m discord_bot.bot --clone-id N` clone process (see
discord_bot/clone_manager.py's docstring) — no single running process has
a live connection to every one of those users. Opening a DM channel and
posting via each clone's own REST token works regardless of which gateway
processes happen to be up, same approach as
api/cron_discord_announcements.py.

Sends in small batches per invocation (BATCH_SIZE per clone) with a short
delay between DMs to stay well under Discord's per-route rate limits —
wire this to run every minute or so via an external scheduler (Vercel
Cron, cron-job.org, etc.). A broadcast to a few thousand users will simply
take several cron ticks to fully land; that's expected, not a bug.

Auth: header "Authorization: Bearer <CRON_SECRET>" or query param ?secret=,
same convention as api/cron_discord_announcements.py.
"""
import json
import asyncio
import logging
from http.server import BaseHTTPRequestHandler
from typing import Optional
from urllib.parse import urlparse, parse_qs

import aiohttp

from config import CRON_SECRET, DISCORD_BOT_TOKEN, DISCORD_OWNER_BRAND_NAME, DISCORD_OWNER_BROADCAST_IDS
from database import db
from api.cron_error_alerts import notify_owner_error
from utils.crypto import secret_manager

logger = logging.getLogger(__name__)

DISCORD_API_BASE = "https://discord.com/api/v10"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)
BATCH_SIZE_PER_CLONE = 25
# How many clones' worth of recipients we claim per tick. Claiming far more
# than we can actually send (the old code claimed 500 total regardless of
# how many clones that spanned) left the excess sitting claimed-but-idle
# until the 2-minute abandoned-claim window expired, needlessly slowing
# down how fast a broadcast drains — see release_owner_broadcast_recipient_claims.
MAX_CLONES_PER_TICK = 8
CLAIM_LIMIT = BATCH_SIZE_PER_CLONE * MAX_CLONES_PER_TICK
DM_SEND_DELAY_SECONDS = 0.4  # stays comfortably under Discord's DM rate limit
# Hard wall-clock budget for one invocation. CLAIM_LIMIT alone (200) times
# DM_SEND_DELAY_SECONDS (0.4s) is already 80+ seconds of guaranteed sleep,
# before any actual REST latency — comfortably past most external cron
# schedulers' request timeout (cron-job.org's default is 30s), which is
# what was producing the repeated "Failed (timeout)" ticks. This caps a
# single call well under that so it always returns in time, and anything
# claimed-but-not-yet-sent is released back to the pool (same mechanism
# already used below for recipients claimed but never attempted) so the
# next tick just picks up where this one left off — a large broadcast
# still fully lands, just over more ticks.
WALL_CLOCK_BUDGET_SECONDS = 20


async def _token_for(clone_id):
    """None -> main bot's token. Otherwise decrypts the clone's own stored
    token, since only a clone's own token can DM someone who only ever
    interacted with that clone (they may not share the main bot at all)."""
    if clone_id is None:
        return DISCORD_BOT_TOKEN or _main_token_fallback()
    clone = await db.get_discord_clone(clone_id)
    if not clone or clone.get("status") != "active":
        return None
    try:
        return secret_manager.decrypt(clone["bot_token_encrypted"])
    except Exception:                      # wrong/changed ENCRYPTION_KEY or corrupt row: skip this clone, never crash the run
        logger.warning("[cron_discord_owner_broadcast] could not decrypt the token of clone %s", clone_id, exc_info=True)
        return None


def _main_token_fallback() -> str:
    """The main bot's own token (SINOBANED2_BOT_TOKEN) when the separate DISCORD_BOT_TOKEN variable is empty."""
    from config import BOT_TOKEN
    return "" if BOT_TOKEN == "your_token_here" else (BOT_TOKEN or "")


async def _dm_user(session: aiohttp.ClientSession, token: str, user_id: int, content: str,
                    image_url: Optional[str] = None,
                    attachment_filename: Optional[str] = None) -> Optional[str]:
    """Returns None on success, or an error string on failure. A closed-DMs
    user (403) or a user who's left every mutual server (404 on channel
    open) are both expected, non-noisy failures — logged at debug, not
    warning, so a broadcast to thousands of users doesn't flood logs."""
    headers = {"Authorization": f"Bot {token}", "Content-Type": "application/json"}

    # Re-download the attachment once per DM rather than once per broadcast:
    # Discord's send-message endpoint needs the actual bytes in a multipart
    # body (there's no "attach by URL" for a non-embed file the way there is
    # for an embed image), and we only kept the original CDN URL, not the
    # bytes themselves — see the caveat on that URL's lifetime in
    # clone_admin.py's ownerbroadcast command. Re-fetching per-DM is wasteful
    # for a big broadcast but keeps this function simple and stateless; if
    # this becomes a bottleneck, fetch once per batch in the caller instead.
    file_bytes = None
    if image_url and attachment_filename:
        try:
            async with session.get(image_url) as resp:
                if resp.status == 200:
                    file_bytes = await resp.read()
                else:
                    logger.debug(f"[cron_discord_owner_broadcast] Couldn't fetch attachment for {user_id}: HTTP {resp.status}")
        except (aiohttp.ClientError, TimeoutError) as e:
            logger.debug(f"[cron_discord_owner_broadcast] Attachment fetch error for {user_id}: {e}")

    try:
        async with session.post(
            f"{DISCORD_API_BASE}/users/@me/channels",
            headers=headers, json={"recipient_id": user_id}
        ) as resp:
            if resp.status not in (200, 201):
                body = (await resp.text())[:350]
                logger.debug(f"[cron_discord_owner_broadcast] Couldn't open DM with {user_id}: HTTP {resp.status} {body}")
                return f"open_dm_failed:{resp.status}:{body}"
            channel = await resp.json()
            channel_id = channel["id"]

        payload = {"content": content}
        if image_url and not file_bytes:
            # Backward-compat fallback: either this is an old broadcast row
            # from before attachment_filename existed (no filename recorded,
            # so we can't build a proper multipart attachment), or the
            # re-fetch above failed. Embed-image is strictly worse (renders
            # for images only, and silently shows nothing for a PDF/other
            # file), but it's the best we can do without a filename or bytes.
            payload["embeds"] = [{"image": {"url": image_url}}]
        if file_bytes:
            # Real file attachment: multipart body with the file bytes plus
            # a "payload_json" part carrying everything else, per Discord's
            # multipart message-create format. Content-Type must NOT be
            # application/json for this request (aiohttp sets the correct
            # multipart boundary itself), so build a fresh headers dict
            # rather than reusing `headers` from the channel-open call above.
            form = aiohttp.FormData()
            form.add_field("payload_json", json.dumps({
                **payload,
                "attachments": [{"id": 0, "filename": attachment_filename}],
            }), content_type="application/json")
            form.add_field("files[0]", file_bytes, filename=attachment_filename,
                            content_type="application/octet-stream")
            send_headers = {"Authorization": f"Bot {token}"}
            async with session.post(
                f"{DISCORD_API_BASE}/channels/{channel_id}/messages",
                headers=send_headers, data=form
            ) as resp:
                if resp.status in (200, 201):
                    return None
                body = (await resp.text())[:350]
                logger.debug(f"[cron_discord_owner_broadcast] Couldn't DM {user_id} (attachment): HTTP {resp.status} {body}")
                return f"send_failed:{resp.status}:{body}"

        async with session.post(
            f"{DISCORD_API_BASE}/channels/{channel_id}/messages",
            headers=headers, json=payload
        ) as resp:
            if resp.status in (200, 201):
                return None
            body = (await resp.text())[:350]
            logger.debug(f"[cron_discord_owner_broadcast] Couldn't DM {user_id}: HTTP {resp.status} {body}")
            return f"send_failed:{resp.status}:{body}"
    except (aiohttp.ClientError, TimeoutError) as e:
        return f"network_error:{type(e).__name__}:{e}"


async def _post_to_channel(session: aiohttp.ClientSession, token: str, channel_id: int, content: str,
                            image_url: Optional[str] = None, attachment_filename: Optional[str] = None) -> Optional[str]:
    """Same shape/return convention as _dm_user, but posts straight into a
    channel (no DM-channel-open step) — used for /admin broadcast send's
    "Mod-log channels" target, where the recipient row's user_id column
    actually holds a channel id (see recipient_kind on
    discord_owner_broadcast_recipients). A channel the bot no longer has
    access to (deleted, kicked from the server, permission removed) is an
    expected, non-noisy failure, same as a closed-DMs user above.

    payment_button_type is deliberately not supported here — the "I've
    Paid" flow is a personal claim tied to whoever received the DM, which
    doesn't make sense for a channel post several people might see.
    """
    headers = {"Authorization": f"Bot {token}", "Content-Type": "application/json"}

    file_bytes = None
    if image_url and attachment_filename:
        try:
            async with session.get(image_url) as resp:
                if resp.status == 200:
                    file_bytes = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as e:
            logger.debug(f"[cron_discord_owner_broadcast] Attachment fetch error for channel {channel_id}: {e}")

    payload = {"content": content}
    if image_url and not file_bytes:
        payload["embeds"] = [{"image": {"url": image_url}}]

    try:
        if file_bytes:
            form = aiohttp.FormData()
            form.add_field("payload_json", json.dumps({
                **payload,
                "attachments": [{"id": 0, "filename": attachment_filename}],
            }), content_type="application/json")
            form.add_field("files[0]", file_bytes, filename=attachment_filename,
                            content_type="application/octet-stream")
            send_headers = {"Authorization": f"Bot {token}"}
            async with session.post(
                f"{DISCORD_API_BASE}/channels/{channel_id}/messages",
                headers=send_headers, data=form
            ) as resp:
                if resp.status in (200, 201):
                    return None
                body = (await resp.text())[:350]
                logger.debug(f"[cron_discord_owner_broadcast] Couldn't post to channel {channel_id} (attachment): HTTP {resp.status} {body}")
                return f"send_failed:{resp.status}:{body}"

        async with session.post(
            f"{DISCORD_API_BASE}/channels/{channel_id}/messages",
            headers=headers, json=payload
        ) as resp:
            if resp.status in (200, 201):
                return None
            body = (await resp.text())[:350]
            logger.debug(f"[cron_discord_owner_broadcast] Couldn't post to channel {channel_id}: HTTP {resp.status} {body}")
            return f"send_failed:{resp.status}:{body}"
    except (aiohttp.ClientError, TimeoutError) as e:
        return f"network_error:{e}"


def _format_message(raw_message: str) -> str:
    return f"📢 **Announcement from {DISCORD_OWNER_BRAND_NAME}**\n\n{raw_message}"


# ── Owner alerts: tell the owner by DM when a broadcast has problems they can fix ──────────────
_image_checked: set = set()      # broadcast ids whose image/attachment URL was already checked this process


def classify_failures(rows: list) -> dict:
    """rows: [{"error": str, "recipient_kind": "user"|"channel", "clone_id": int|None, "user_id": int}, ...].
    Closed DMs / users who left every mutual server are normal and only counted. Everything else is
    actionable: inactive clones, channel posts that fail (missing access, deleted channel), bad payload
    (400, e.g. a broken image link), rate limits, server errors and network failures."""
    out = {"expected": 0, "inactive_clones": {}, "channels": [], "other": {}}
    for r in rows:
        err = r.get("error") or ""
        if not err:
            continue
        kind = r.get("recipient_kind") or "user"
        if err == "clone_inactive_or_missing":
            out["inactive_clones"][r.get("clone_id")] = out["inactive_clones"].get(r.get("clone_id"), 0) + 1
        elif kind == "channel":
            out["channels"].append((r.get("clone_id"), r.get("user_id"), err))
        elif err.startswith(("open_dm_failed:403", "open_dm_failed:404", "send_failed:403")):
            out["expected"] += 1
        else:
            out["other"][err] = out["other"].get(err, 0) + 1
    return out


def build_alert_text(broadcast: dict, rows: list, image_problem: Optional[str] = None) -> Optional[str]:
    """Plain-text DM for the owner, or None when there is nothing worth fixing."""
    c = classify_failures(rows)
    problems = []
    if image_problem:
        problems.append(f"🖼️ **Image / file link problem:** {image_problem}")
    for cid, n in c["inactive_clones"].items():
        problems.append(f"🤖 **Clone {'#' + str(cid) if cid is not None else '(main bot)'} is inactive or missing** — {n} recipient(s) skipped. "
                        "Reactivate it or remove it from the broadcast list.")
    if c["channels"]:
        lines = [f"• clone {cid if cid is not None else 'main'} · channel `{ch}` → `{err}`" for cid, ch, err in c["channels"][:10]]
        more = f"\n…and {len(c['channels']) - 10} more" if len(c["channels"]) > 10 else ""
        problems.append("📣 **Server channels that didn't get the post** (403 = the bot lost access, 404 = channel deleted):\n"
                        + "\n".join(lines) + more)
    for err, n in sorted(c["other"].items(), key=lambda kv: -kv[1])[:6]:
        code = ":".join(err.split(":")[:2])
        hint = {"send_failed:400": " (Discord rejected the message — often a bad image link or message too long)",
                "send_failed:401": " (bot token rejected)", "open_dm_failed:401": " (bot token rejected)",
                "send_failed:429": " (rate limited)", "open_dm_failed:429": " (rate limited)"}.get(code, "")
        problems.append(f"⚠️ `{err}` × {n}{hint}")
    if not problems:
        return None
    return (f"🚨 **Broadcast #{broadcast.get('id')} needs attention**\n"
            f"Sent: {broadcast.get('sent_count', 0)} · Failed: {broadcast.get('failed_count', 0)} "
            f"(closed DMs, which are normal: {c['expected']})\n\n" + "\n\n".join(problems)
            + f"\n\n-# Check details with `/admin broadcast status id:{broadcast.get('id')}`")[:1900]


async def _alert_owner(session: aiohttp.ClientSession, text: str) -> None:
    """Post the broadcast alert to the shared #bot-logs channel (never a DM). Never raises."""
    try:
        from api.cron_error_alerts import deliver
        result = await deliver("broadcast alert", text)
        if not result.get("ok"):
            logger.warning(f"[cron_discord_owner_broadcast] alert not delivered to bot-logs: {result.get('attempts')}")
    except Exception:
        logger.warning("[cron_discord_owner_broadcast] owner alert failed", exc_info=True)


async def _check_attachment_url(session: aiohttp.ClientSession, url: str) -> Optional[str]:
    """None when the URL still serves a file, else a short reason."""
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            return f"`{url[:120]}` isn't a valid https link."
        async with session.get(url) as resp:
            if resp.status == 200:
                return None
            if resp.status in (403, 404, 410):
                return f"the link now returns HTTP {resp.status} (Discord attachment links expire after a while). Re-run the broadcast with a fresh upload."
            return f"the link returned HTTP {resp.status}."
    except (aiohttp.ClientError, TimeoutError) as e:
        return f"couldn't open the link ({type(e).__name__})."


async def run_pending_owner_broadcasts() -> dict:
    broadcasts = await db.get_pending_owner_broadcasts()
    totals = {"broadcasts": len(broadcasts), "sent": 0, "failed": 0}
    deadline = asyncio.get_event_loop().time() + WALL_CLOCK_BUDGET_SECONDS

    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
        for broadcast in broadcasts:
            if asyncio.get_event_loop().time() >= deadline:
                # Budget already used up by an earlier broadcast in this
                # same tick — leave the rest of the pending broadcasts
                # alone entirely (nothing claimed yet for them) and let
                # the next tick pick them up.
                break

            content = _format_message(broadcast["message"])
            if broadcast.get("image_url") and broadcast["id"] not in _image_checked:
                _image_checked.add(broadcast["id"])
                problem = await _check_attachment_url(session, broadcast["image_url"])
                if problem:
                    await _alert_owner(session, f"🚨 **Broadcast #{broadcast['id']}** — {problem}\n"
                                                "Recipients will get the text without the image until it's fixed.")
            recipients = await db.get_owner_broadcast_recipient_batch(broadcast["id"], limit=CLAIM_LIMIT)

            # Group this batch by clone_id so we resolve/decrypt each
            # clone's token once rather than once per recipient.
            by_clone: dict = {}
            for r in recipients:
                by_clone.setdefault(r["clone_id"], []).append(r)

            unattempted_ids = []
            budget_exhausted = False
            for clone_id, clone_recipients in by_clone.items():
                if budget_exhausted:
                    unattempted_ids.extend(r["id"] for r in clone_recipients)
                    continue

                token = await _token_for(clone_id)
                if not token:
                    for r in clone_recipients:
                        await db.mark_owner_broadcast_recipient_sent(r["id"], error="clone_inactive_or_missing")
                        totals["failed"] += 1
                    continue

                to_send, leftover = clone_recipients[:BATCH_SIZE_PER_CLONE], clone_recipients[BATCH_SIZE_PER_CLONE:]
                unattempted_ids.extend(r["id"] for r in leftover)

                for i, r in enumerate(to_send):
                    if asyncio.get_event_loop().time() >= deadline:
                        # Stop mid-clone rather than blow past the wall-clock
                        # budget — whatever's left in this clone (and every
                        # clone after it) goes back into the pool below,
                        # same as the "spanned more clones than we send"
                        # leftover path already did.
                        unattempted_ids.extend(r2["id"] for r2 in to_send[i:])
                        budget_exhausted = True
                        break
                    error = await _dm_user(
                        session, token, r["user_id"], content,
                        broadcast.get("image_url"),
                        broadcast.get("attachment_filename"),
                    ) if r.get("recipient_kind", "user") != "channel" else await _post_to_channel(
                        session, token, r["user_id"], content,
                        broadcast.get("image_url"), broadcast.get("attachment_filename"),
                    )
                    await db.mark_owner_broadcast_recipient_sent(r["id"], error=error)
                    totals["sent" if error is None else "failed"] += 1
                    await asyncio.sleep(DM_SEND_DELAY_SECONDS)

            # Anything claimed this tick but not actually attempted (this
            # broadcast spanned more clones than we send per tick, or we
            # hit the wall-clock budget mid-batch) goes back into the pool
            # immediately rather than sitting claimed for up to 2 minutes —
            # see release_owner_broadcast_recipient_claims.
            await db.release_owner_broadcast_recipient_claims(unattempted_ids)

            await db.finalize_owner_broadcast_if_done(broadcast["id"])
            try:
                done = await db.get_owner_broadcast(broadcast["id"])
                if done and done.get("status") == "completed":
                    rows = await db.get_owner_broadcast_failures(broadcast["id"])
                    text = build_alert_text(done, rows)
                    if text:
                        await _alert_owner(session, text)
            except Exception:
                logger.warning("[cron_discord_owner_broadcast] failure summary failed", exc_info=True)

    return totals


class handler(BaseHTTPRequestHandler):

    def _authorized(self) -> bool:
        if not CRON_SECRET:
            return False
        auth_header = self.headers.get("Authorization", "")
        if auth_header == f"Bearer {CRON_SECRET}":
            return True
        query = parse_qs(urlparse(self.path).query)
        return query.get("secret", [""])[0] == CRON_SECRET

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _handle(self):
        if not self._authorized():
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "message": "Unauthorized"}).encode())
            return

        try:
            result = asyncio.run(run_pending_owner_broadcasts())
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", **result}).encode())
        except Exception as e:
            logger.exception("[cron_discord_owner_broadcast] unhandled cron failure")
            try:                                   # reporting must never hide the real error behind a second crash
                asyncio.run(notify_owner_error("cron_discord_owner_broadcast", e,
                                               context="The broadcast cron endpoint crashed.",
                                               dedupe_key="cron_discord_owner_broadcast"))
            except Exception:
                logger.exception("[cron_discord_owner_broadcast] could not report the crash")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "message": f"{type(e).__name__}: {e}"[:600]}).encode())

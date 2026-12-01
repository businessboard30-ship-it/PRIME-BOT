"""
Cron-triggered endpoint that sweeps for lapsed clone monetization
subscriptions (the CLONE_MONETIZATION_FEE_GHS/month fee that unlocks a
clone owner connecting their own Paystack/Stripe key and setting their own
prices — see handlers/clone_bot.py and config.PRICE_REGISTRY).

Any clone whose subscription expired gets auto-reverted: payment provider
back to 'main' and custom prices wiped back to registry defaults. This is
the safe default — payments keep flowing through the main bot's account
(still netting the owner their commission split via commission_tracking)
instead of leaving a stale key or price in place indefinitely.

Auth: same pattern as api/cron_autopost.py / api/cron_broadcast.py — either
header "Authorization: Bearer <CRON_SECRET>" (what Vercel Cron sends
automatically when CRON_SECRET is set) or query param ?secret=<CRON_SECRET>.
Run this once a day; expiry granularity doesn't need finer than that.
"""
import json
import asyncio
import logging
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from config import CRON_SECRET
from database import db

from api.cron_error_alerts import report_sync

logger = logging.getLogger(__name__)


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
            reverted = asyncio.run(db.expire_monetization_subscriptions())
            try:                          # Developer-mode keys are deleted 30 days after the plan ends
                purged = asyncio.run(db.dev_connections_purge_lapsed(30))
                logger.info(f"[v0] cron dev_connections purged={purged}")
            except Exception as e:
                logger.error(f"[v0] cron dev_connections purge failed: {type(e).__name__}")
                report_sync("cron_expire_monetization:dev_connections_purge", e, "dev_connections purge failed", "expire_monetization:dev_connections_purge")
            try:                          # scheduled jobs paused by a lapsed plan are deleted after the same 30 days
                from modules import dev_jobs
                logger.info(f"[v0] cron dev_jobs purged={asyncio.run(db.dev_jobs_purge_paused(dev_jobs.PAUSED_KEEP_DAYS))}")
            except Exception as e:
                logger.error(f"[v0] cron dev_jobs purge failed: {type(e).__name__}")
                report_sync("cron_expire_monetization:dev_jobs_purge", e, "dev_jobs purge failed", "expire_monetization:dev_jobs_purge")
            try:                          # member messages are kept 30 days (privacy page promises it)
                from modules import member_msg
                gone = asyncio.run(db.msg_purge_old(member_msg.RETENTION_DAYS))
                logger.info(f"[v0] cron member messages purged={gone}")
                logger.info(f"[v0] cron member reports purged={asyncio.run(db.msg_reports_purge(member_msg.REPORT_RETENTION_DAYS))}")
            except Exception as e:
                logger.error(f"[v0] cron member messages purge failed: {type(e).__name__}")
                report_sync("cron_expire_monetization:member_messages_purge", e, "member messages purge failed", "expire_monetization:member_messages_purge")
            try:                          # privacy retention (flood rows, AI log, scam hits, IP hashes); backup to the bot loop
                from modules import data_retention
                logger.info(f"[v0] cron data retention={asyncio.run(data_retention.purge_daily())}")
            except Exception as e:
                logger.error(f"[v0] cron data retention failed: {type(e).__name__}")
                report_sync("cron_expire_monetization:data_retention", e, "data retention failed", "expire_monetization:data_retention")
            try:                          # renewal / ending reminders, at most one DM per plan per period
                from modules import renewal_reminders
                import aiohttp
                from config import DISCORD_BOT_TOKEN, DASH_PAGES_URL
                from api.cron_discord_owner_broadcast import _dm_user

                async def _remind():
                    if not DISCORD_BOT_TOKEN:
                        return {"error": "no_bot_token"}
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
                        async def send(uid, text):
                            return await _dm_user(sess, DISCORD_BOT_TOKEN, uid, text)
                        return await renewal_reminders.run(db, send, DASH_PAGES_URL)
                logger.info(f"[v0] cron renewal reminders: {asyncio.run(_remind())}")
            except Exception as e:
                logger.error(f"[v0] cron renewal reminders failed: {type(e).__name__}")
                report_sync("cron_expire_monetization:renewal_reminders", e, "renewal reminders failed", "expire_monetization:renewal_reminders")
            logger.info(f"[v0] cron_expire_monetization reverted clone_ids={reverted}")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "reverted": reverted}).encode())
        except Exception as e:
            logger.error(f"[v0] cron_expire_monetization error: {e}")
            report_sync("cron_expire_monetization", e, "expire monetization cron crashed", "cron_expire_monetization")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode())

    def log_message(self, format, *args):
        logger.debug(f"[v0] cron_expire_monetization: {format % args}")


if __name__ == '__main__':
    print(asyncio.run(db.expire_monetization_subscriptions()))

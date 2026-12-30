"""Runs modules/payment_watch every 30 minutes on the main bot and DMs the owner when payments turn red or recover."""
from modules import primary_bot
import asyncio
import logging

from discord.ext import commands, tasks

from modules import payment_watch

logger = logging.getLogger(__name__)

STARTUP_DELAY_SECONDS = 120


class PaymentWatchCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Only the main bot watches: clones share the same database and would send the owner duplicate DMs.
        if primary_bot.is_primary(getattr(bot, "clone_id", None)):
            self._loop.start()

    def cog_unload(self):
        self._loop.cancel()

    @tasks.loop(minutes=30)
    async def _loop(self):
        try:
            _issues, text, send = await payment_watch.run_check()
            if send:
                from gumroad_payments import _alert_owner
                await _alert_owner(text)
            from modules import gumroad_ping_sync, payment_recover
            st, why = await gumroad_ping_sync.sync_ping_subscription()
            if st == "changed":
                from gumroad_payments import _alert_owner
                await _alert_owner("🔧 " + why)
            from modules import gumroad_sales_sync
            sync = await gumroad_sales_sync.reconcile()      # first run = the whole sales history; later runs = last 30 days
            if sync.get("full_history") and sync.get("complete"):
                from gumroad_payments import _alert_owner
                await _alert_owner(f"📥 Gumroad history imported: {sync['fetched']} sales, {sync['imported_new']} new, "
                                   f"{sync['matched']} matched to Discord users, {sync['unmatched']} unmatched, {sync['refunded_seen']} refunded.")
            done = await payment_recover.recover_missed_sales()
            fixed = [r for r, m in done.items() if m == "ok"]
            if fixed:
                from gumroad_payments import _alert_owner
                await _alert_owner(f"✅ Recovered {len(fixed)} paid Gumroad sale(s) that missed their ping and unlocked them: "
                                   + ", ".join(f"`{r}`" for r in fixed[:10]))
        except Exception:
            logger.exception("[payment-watch] check failed")
        try:    # paid, unexpired purchases from Gumroad's history are switched on by themselves (no messages sent)
            from modules import payment_restore
            restored = await payment_restore.apply()
            if restored["applied"] or restored["failed"]:
                logger.warning("[payment-restore] %s", restored["message"])
        except Exception:
            logger.exception("[payment-restore] automatic restore failed")

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(STARTUP_DELAY_SECONDS)


async def setup(bot: commands.Bot):
    await bot.add_cog(PaymentWatchCog(bot))

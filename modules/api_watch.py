# path: modules/api_watch.py

"""Pure logic for the API watchdog: decides when to DM the owner that the API service is down / back up.
No network, no Discord here (the cog does that). One DM per outage, a reminder every REMIND_AFTER, one DM on recovery."""
from typing import Optional

DOWN_AFTER = 3            # consecutive failed checks (about 3 minutes) before we call it down
REMIND_AFTER = 3 * 3600   # seconds between reminders while it stays down


class Watch:
    def __init__(self):
        self.fails = 0
        self.down_since: Optional[float] = None
        self.last_dm = 0.0

    def step(self, ok: bool, now: float, detail: str = "") -> Optional[str]:
        """Feed one check result. Returns a DM text to send, or None."""
        if ok:
            self.fails = 0
            if self.down_since is not None:
                mins = max(1, int((now - self.down_since) // 60))
                self.down_since, self.last_dm = None, 0.0
                return f"✅ **PRIME-BOT API is back up** (it was unreachable for about {mins} min)."
            return None
        self.fails += 1
        if self.fails < DOWN_AFTER:
            return None
        if self.down_since is None:
            self.down_since = now
        if now - self.last_dm >= REMIND_AFTER or self.last_dm == 0.0:
            self.last_dm = now
            return (f"🚨 **PRIME-BOT API service looks DOWN**\n{detail}\n\n"
                    "Payment confirmations, webhooks, OAuth and the cron worker (broadcasts) all need it. "
                    "Check Railway: is the API service deployed and running, and does its public domain match "
                    "config.py PUBLIC_BASE_URL?")
        return None

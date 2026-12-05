"""One-time win-back DM for servers whose Premium has just ended.

Servers that lapsed are the warmest buyers there are: they already paid, their settings are saved but paused, and a
reminder before expiry may have been missed. One honest DM goes to whoever activated Premium, a couple of days after the
end (so a late renewal or a Gumroad retry has time to land), with the Renew button. Never sent twice for the same expiry.
Pure wording lives here so it can be tested without Discord.
"""
WINBACK_AFTER_DAYS = 2      # wait this long after expires_at before writing (late payments / retries)
WINBACK_UNTIL_DAYS = 10     # after this the moment has passed; stay quiet
BATCH = 50


def message(guild_name: str, expires_ts: int, is_trial: bool = False) -> str:
    """The DM. States facts only: what stopped, that nothing was deleted, how to resume. No pressure, no payment link."""
    name = (guild_name or "your server").strip()[:80]
    if is_trial:
        return (f"\U0001f44b The free **Premium** trial for **{name}** ended <t:{expires_ts}:R>. Nothing you set up was deleted: "
                "your Premium settings are saved and just paused. Tap below to switch them back on.")
    return (f"\U0001f44b **Premium** for **{name}** ended <t:{expires_ts}:R>. Nothing you set up was deleted: your Premium "
            "settings are saved and just paused. Tap below to switch them back on; the new time starts from today.")

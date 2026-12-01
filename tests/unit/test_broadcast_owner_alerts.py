from api import cron_discord_owner_broadcast as cb

B = {"id": 7, "sent_count": 90, "failed_count": 12}


def row(err, kind="user", clone=None, uid=1):
    return {"error": err, "recipient_kind": kind, "clone_id": clone, "user_id": uid}


def test_closed_dms_alone_do_not_alert():
    rows = [row("open_dm_failed:403"), row("send_failed:403"), row("open_dm_failed:404")]
    assert cb.build_alert_text(B, rows) is None


def test_actionable_problems_are_reported():
    rows = [row("clone_inactive_or_missing", clone=3), row("send_failed:403", kind="channel", clone=2, uid=555),
            row("send_failed:400"), row("open_dm_failed:403")]
    text = cb.build_alert_text(B, rows)
    assert "Broadcast #7" in text and "Clone #3" in text and "`555`" in text and "send_failed:400" in text
    assert "image link" in text and len(text) <= 1900


def test_image_problem_alone_triggers_alert():
    assert "expire" in cb.build_alert_text(B, [], image_problem="the link now returns HTTP 404 (Discord attachment links expire")


def test_attachment_check_rejects_non_https():
    import asyncio
    out = asyncio.run(cb._check_attachment_url(None, "http://x.com/a.png"))
    assert "https" in out


def test_watchdog_text_and_cog_import():
    from discord_bot.cogs import broadcast_watchdog as w
    t = w.stuck_text({"id": 9, "total_recipients": 100, "sent_count": 0, "failed_count": 0})
    assert "#9" in t and "0/100" in t and "CRON_SECRET" in t

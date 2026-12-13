import asyncio
from unittest.mock import AsyncMock, patch

from modules import command_usage as cu


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


def test_a_failing_panel_refresh_never_raises():
    from discord_bot.cogs import _views_welcome as vw
    with patch.object(vw, "_refresh_posted_wizard", AsyncMock(side_effect=RuntimeError("boom"))):
        run(vw.refresh_posted_wizard(object(), 1, None))      # must return, not raise


def test_crash_causes_are_remembered_without_ids():
    cu._last_errors.clear()
    cu.record_error("welcome enable", ValueError("bad channel 123456789012345678 `x`\nnext"))
    cu.record_error("welcome enable", ValueError("again"))
    (cmd, cls, msg, n, _t), = cu.recent_errors()
    assert cmd == "welcome enable" and cls == "ValueError" and n == 2
    cu._last_errors.clear()
    cu.record_error("rank", KeyError("123456789012345678"))
    assert "123456789012345678" not in cu.recent_errors()[0][2]
    cu._last_errors.clear()


def test_record_error_never_raises_on_junk():
    cu.record_error(None, ValueError("x"))
    cu.record_error("x", None)


def test_panel_text_lists_recent_crash_causes():
    cu._last_errors.clear()
    cu.record_error("welcome message", TypeError("oops"))
    stats = {"uses": 10, "errors": 1, "servers": 2, "dm": 0, "commands": 1, "days": 1, "trend": [],
             "top": [("welcome message", 10, 1, 2)], "used": {"welcome message"}, "top_servers": [], "rising": []}
    text = "\n".join(cu.render(stats, lambda g: "", "Last 7 days"))
    assert "Recent crash causes" in text and "TypeError" in text
    cu._last_errors.clear()

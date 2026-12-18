import asyncio

from api import cron_error_alerts as alerts


class _Resp:
    def __init__(self, status): self.status = status
    async def text(self): return "boom"
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class _Session:
    posts = []
    codes = {}
    def __init__(self, *a, **k): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    def post(self, url, **kw):
        _Session.posts.append(url)
        return _Resp(next((c for k, c in _Session.codes.items() if k in url), 200 if "/channels/" in url else 204))


def _setup(monkeypatch, feed, codes=None, token="tok"):
    _Session.posts, _Session.codes = [], codes or {}
    async def strict():
        if isinstance(feed, Exception): raise feed
        return feed
    async def no_cron():
        return (None, None)
    monkeypatch.setattr(alerts.log_feed_store, "get_strict", strict)
    monkeypatch.setattr(alerts.cron_feed_store, "get_strict", no_cron)
    monkeypatch.setattr(alerts.aiohttp, "ClientSession", _Session)
    monkeypatch.setattr(alerts, "DISCORD_BOT_TOKEN", token)
    monkeypatch.delenv("LOG_CHANNEL_ID", raising=False)
    monkeypatch.delenv("LOG_WEBHOOK_URL", raising=False)
    alerts._last_alert_at.clear()


HOOK = "https://discord.com/api/webhooks/123456789/abc-DEF_1"


def test_webhook_used_first(monkeypatch):
    _setup(monkeypatch, (111111111111111111, HOOK))
    r = asyncio.run(alerts.deliver("t", "x"))
    assert r["ok"] and r["via"] == "bot_log_feed_webhook"


def test_falls_back_to_channel_when_webhook_dead(monkeypatch):
    _setup(monkeypatch, (111111111111111111, HOOK), codes={"webhooks": 404})
    r = asyncio.run(alerts.deliver("t", "x"))
    assert r["ok"] and r["via"] == "bot_log_feed_channel" and "HTTP 404" in r["attempts"]["bot_log_feed_webhook"]


def test_db_failure_is_reported_not_swallowed(monkeypatch):
    _setup(monkeypatch, RuntimeError("db down"))
    r = asyncio.run(alerts.deliver("t", "x"))
    assert not r["ok"] and "db down" in r["attempts"]["bot_log_feed"]


def test_failed_delivery_not_put_on_cooldown(monkeypatch):
    _setup(monkeypatch, (None, None))
    assert not asyncio.run(alerts.notify_owner_error("s", ValueError("e")))["ok"]
    _setup(monkeypatch, (None, HOOK))
    assert asyncio.run(alerts.notify_owner_error("s", ValueError("e")))["via"] == "bot_log_feed_webhook"
    assert asyncio.run(alerts.notify_owner_error("s", ValueError("e")))["via"] == "suppressed_duplicate"


def test_redaction():
    out = alerts._redact(f"{HOOK} ghp_" + "a" * 30)
    assert "REDACTED_WEBHOOK" in out and "ghp_" not in out


CLONE_HOOK = "https://discord.com/api/webhooks/987654321/clone-HOOK_1"


class _Store:
    def __init__(self, value): self.value = value
    async def get_strict(self):
        if isinstance(self.value, Exception): raise self.value
        return self.value


def test_primary_clone_feed_is_used_first(monkeypatch):
    _setup(monkeypatch, (111111111111111111, HOOK))
    r = asyncio.run(alerts.deliver("t", "x", "CLONE TRANSFER", primary=("clone_feed", _Store((222222222222222222, CLONE_HOOK)))))
    assert r["ok"] and r["via"] == "clone_feed_webhook"
    assert "clone-HOOK_1" in _Session.posts[0]


def test_primary_clone_feed_falls_back_to_bot_logs(monkeypatch):
    _setup(monkeypatch, (111111111111111111, HOOK))
    r = asyncio.run(alerts.deliver("t", "x", "CLONE TRANSFER", primary=("clone_feed", _Store((None, None)))))
    assert r["ok"] and r["via"] == "bot_log_feed_webhook"
    r = asyncio.run(alerts.deliver("t", "x", "CLONE TRANSFER", primary=("clone_feed", _Store(RuntimeError("db down")))))
    assert r["ok"] and r["via"] == "bot_log_feed_webhook"

"""Web checkout link + editing earlier lock notices."""
import asyncio

import pytest

from modules import clone_redirect as cr
from modules import keep_clone_link as kl


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("KEEP_CLONE_LINK_SECRET", "s3cret")


def test_signature_is_bound_to_guild_and_clone():
    sig = kl.sign(10, 2)
    assert kl.verify(10, 2, sig)
    assert not kl.verify(11, 2, sig) and not kl.verify(10, 3, sig) and not kl.verify(10, 2, "x") and not kl.verify(10, 2, None)


def test_url_points_at_api_service_and_needs_secret(monkeypatch):
    assert "/api/keep_clone_checkout?g=10&c=2&s=" in kl.checkout_url(10, 2)
    monkeypatch.delenv("KEEP_CLONE_LINK_SECRET")
    monkeypatch.setattr(kl, "_cached", None)
    assert kl.checkout_url(10, 2) is None


def test_endpoint_rejects_bad_signature():
    from api import keep_clone_checkout as ep
    ep._initialized = True
    status, _ = asyncio.run(ep._handle({"g": ["10"], "c": ["2"], "s": ["bad"]}))
    assert status == 403
    status, _ = asyncio.run(ep._handle({"g": ["x"], "c": ["2"], "s": ["bad"]}))
    assert status == 400


def test_locked_notice_view_has_web_button(monkeypatch):
    monkeypatch.setattr(cr, "_state", {"locked": True, "invite": None}, raising=False)
    monkeypatch.setattr(cr, "_my_clone_id", 2)
    labels = [(getattr(i, "label", ""), getattr(i, "url", None)) for i in cr.choice_view(10).children]
    assert any(l == "Pay on the web" and u and "keep_clone_checkout" in u for l, u in labels)
    monkeypatch.setattr(cr, "_state", {"locked": False, "invite": None}, raising=False)
    assert not any(getattr(i, "label", "") == "Pay on the web" for i in cr.choice_view(10).children)


def test_old_notice_is_edited_with_the_link(monkeypatch):
    """An unlinked notice with a stored message id is edited in place, then marked linked."""
    edits, updates = [], []

    class Msg:
        id, channel = 55, type("C", (), {"id": 7})()

        async def edit(self, content=None, view=None):
            edits.append(view)

    class Chan:
        async def fetch_message(self, mid):
            return Msg()

    class Guild:
        id = 10

        def get_channel(self, cid):
            return Chan()

    class Bot:
        clone_id = 2

        def get_guild(self, gid):
            return Guild()

    class Conn:
        async def fetch(self, q, *a):
            return [{"guild_id": 10, "channel_id": 7, "message_id": 55}]

        async def execute(self, q, *a):
            updates.append(q)

    class Pool:
        def acquire(self):
            class C:
                async def __aenter__(s):
                    return Conn()

                async def __aexit__(s, *a):
                    return False
            return C()

    async def pool():
        return Pool()
    monkeypatch.setattr(cr.tk, "_pool", pool)
    monkeypatch.setattr(cr, "_state", {"locked": True, "invite": None}, raising=False)
    monkeypatch.setattr(cr, "_my_clone_id", 2)
    monkeypatch.setattr(cr, "_ready", {"clone_lock_notices", "clone_lock_notices_cols", "clone_lock_notices_premium_btn", "clone_lock_notices_rev"})

    async def nosleep(s):
        return None
    monkeypatch.setattr(cr.asyncio, "sleep", nosleep)
    asyncio.run(cr.link_existing_notices(Bot()))
    assert len(edits) == 1 and any("linked = TRUE" in q for q in updates)


def test_web_checkout_redirects_to_gumroad_and_logs_pending_row(monkeypatch):
    """Valid signed link -> pending gumroad row for that server/clone, then a redirect to the Gumroad product link."""
    import gumroad_autocreate as auto
    import gumroad_payments as gp
    from api import keep_clone_checkout as ep
    from database import db
    ep._initialized = True
    logged = []

    class Conn:
        async def fetchval(self, q, *a):
            return 1 if "discord_guilds" in q else None

        async def execute(self, *a):
            return None

    class Pool:
        def acquire(self):
            class C:
                async def __aenter__(s):
                    return Conn()

                async def __aexit__(s, *a):
                    return False
            return C()

    async def pool():
        return Pool()

    async def noload(*a, **k):
        return None

    async def log_payment(*a, **k):
        logged.append((a, k))
    import database
    monkeypatch.setattr(database, "get_pool", pool)
    monkeypatch.setattr(auto, "load_runtime", noload)
    monkeypatch.setattr(auto, "link_for", lambda t: "https://gumroad.example/l/keep")
    monkeypatch.setattr(db, "log_payment", log_payment)
    monkeypatch.setattr(cr.tk, "_pool", pool, raising=False)
    monkeypatch.setattr(cr, "_ready", {"clone_moved_guilds"})
    status, loc = asyncio.run(ep._handle({"g": ["10"], "c": ["2"], "s": [kl.sign(10, 2)]}))
    assert status == 302 and loc.startswith("https://gumroad.example/l/keep") and "reference=gum_keep_clone_0_" in loc
    (a, k), = logged
    assert k["provider"] == "gumroad" and k["payment_type"] == "keep_clone" and k["chat_id"] == 10 and k["clone_id"] == 2
    assert k["status"] == "pending"          # never unlocked here: only the verified Gumroad ping unlocks


def test_secret_is_created_in_the_database_automatically(monkeypatch):
    """No Railway variable: the first service to need it stores one in bot_global_settings; the other reads the same."""
    monkeypatch.delenv("KEEP_CLONE_LINK_SECRET")
    monkeypatch.setattr(kl, "_cached", None)
    store = {}

    class Conn:
        async def execute(self, q, key, val):
            store.setdefault(key, val)           # ON CONFLICT DO NOTHING

        async def fetchval(self, q, key):
            return store[key]

    class Pool:
        def acquire(self):
            class C:
                async def __aenter__(s):
                    return Conn()

                async def __aexit__(s, *a):
                    return False
            return C()

    async def pool():
        return Pool()
    import database
    monkeypatch.setattr(database, "get_pool", pool)
    asyncio.run(kl.ensure_secret())
    first = kl.sign(10, 2)
    monkeypatch.setattr(kl, "_cached", None)     # "the other service" starts fresh and reads the stored value
    asyncio.run(kl.ensure_secret())
    assert kl.sign(10, 2) == first and kl.verify(10, 2, first)


def test_dashboard_has_park_routes_and_setting(monkeypatch):
    from api import dash_owner_ops as ops
    assert ops.WRITES["owner_clone_park"][2] is ops.prep_clone_park
    assert ops.WRITES["owner_clone_unpark"][2] is ops.prep_clone_unpark
    prep = asyncio.run(ops.prep_clone_park({}, {"clone": "7"}))
    assert prep["target"] == "clone:7" and callable(prep["fn"])
    assert "_error" in asyncio.run(ops.prep_clone_park({}, {}))

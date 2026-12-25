import os
import sys
from urllib.parse import urlparse

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("SINOBANED2_BOT_TOKEN", "111111:main-bot-fake-token-for-tests")
os.environ.setdefault("ADMIN_ID", "999999")
os.environ.setdefault("QUIET_REBUILD", "0")
os.environ.setdefault("PUBLIC_BASE_URL", "https://example-deploy.vercel.app")
os.environ.setdefault("CLONE_BOT_REAL_ENABLED", "true")
os.environ.setdefault("ENCRYPTION_KEY", "eJgAECfAN2UynnjQcxqPCNjIxqLrS8kLiC_EQ92zNs8=")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
API_DIR = os.path.join(ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)



import asyncpg  # noqa: E402
import pytest  # noqa: E402

# config.py hardcodes the live database URL, so without this a test with a missed mock would connect to production.
_LOCAL_HOSTS = {None, "", "localhost", "127.0.0.1", "::1"}


def _local_only(original):
    def guarded(dsn=None, *args, **kwargs):
        host = kwargs.get("host") or (urlparse(dsn).hostname if dsn else None)
        if host not in _LOCAL_HOSTS and not str(host).startswith("/"):
            raise RuntimeError("tests may only connect to a local database")
        return original(dsn, *args, **kwargs)
    return guarded


asyncpg.connect = _local_only(asyncpg.connect)
asyncpg.create_pool = _local_only(asyncpg.create_pool)


@pytest.fixture(autouse=True)
def _catch_open_to_all_servers_in_tests(monkeypatch):
    """The catch game is limited to the support server in production (config
    CATCH_SUPPORT_SERVER_ONLY). Existing tests use arbitrary guild ids, so they run with the
    restriction off; tests/unit/test_catch_support_only.py turns it back on explicitly."""
    import config

    monkeypatch.setattr(config, "TEST_MAIN_BOT", False, raising=False)
    monkeypatch.setattr(config, "TEST_ALL_CLONES", False, raising=False)   # harness tests set it themselves when they need it
    monkeypatch.setenv("CATCH_SUPPORT_SERVER_ONLY", "0")
    monkeypatch.setattr(config, "CATCH_SUPPORT_SERVER_ONLY", False, raising=False)


_TRACKED_PREFIXES = ("modules", "discord_bot", "api", "config", "database")


@pytest.fixture(autouse=True)
def _restore_sys_modules_after_each_test():
    """Many tests swap fakes into sys.modules (config, database, ...) and pop project modules to
    re-import them against those fakes. If the originals aren't put back, a later test patches one
    module object while production code imports another, and passes alone but fails in the full run.
    Put back whatever existed before each test (and the parent-package attribute that import sets)."""
    def tracked(n):
        return n.split(".")[0] in _TRACKED_PREFIXES

    before = {n: m for n, m in sys.modules.items() if tracked(n) and m is not None}
    yield
    for name, orig in before.items():
        if sys.modules.get(name) is not orig:
            sys.modules[name] = orig
            parent, _, child = name.rpartition(".")
            pkg = sys.modules.get(parent) if parent else None
            if pkg is not None:
                try:
                    setattr(pkg, child, orig)
                except Exception:
                    pass


@pytest.fixture(autouse=True)
def _tests_never_post_to_clone_logs(monkeypatch):
    """The clone-transfer code posts reports to the real #clone-logs channel (modules/clone_log_report.post -> webhook / bot token
    / feed settings read from the database). Several tests drive that code with fixture data (server 1, clones 1 -> 2) and do not
    stub the post; if the suite is ever run in a shell that has the production DATABASE_URL / DISCORD_BOT_TOKEN (Railway shell,
    a copied .env) those fake "transfer not verified / ok / rolled back" reports land in the real channel. Never post from tests."""
    async def _no_post(*args, **kwargs):
        return None

    try:
        monkeypatch.setattr("modules.clone_log_report.post", _no_post)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _fresh_read_cache():
    """database.py caches some reads per process; tests must not see each other's rows."""
    yield
    mod = sys.modules.get("database")
    if mod is not None and hasattr(mod, "_read_cache"):
        mod._read_cache.clear()

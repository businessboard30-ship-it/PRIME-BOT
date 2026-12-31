import pytest


@pytest.fixture(autouse=True)
def _main_bot_is_primary(monkeypatch):
    """Older tests describe the main bot as primary. test_primary_bot.py covers the clone #1 default."""
    monkeypatch.setenv("PRIMARY_CLONE_ID", "0")

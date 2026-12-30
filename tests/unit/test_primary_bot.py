import pytest

from modules import primary_bot as pb


@pytest.mark.parametrize("value", [None, "", "abc", "0", "-2"])
def test_main_bot_stays_primary_by_default(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("PRIMARY_CLONE_ID", raising=False)
    else:
        monkeypatch.setenv("PRIMARY_CLONE_ID", value)
    assert pb.is_primary(None)
    assert not pb.is_primary(1)


def test_clone_can_take_over(monkeypatch):
    monkeypatch.setenv("PRIMARY_CLONE_ID", "1")
    assert pb.is_primary(1)
    assert not pb.is_primary(None)
    assert not pb.is_primary(2)

import pytest

from modules import primary_bot as pb


@pytest.mark.parametrize("value,expected", [(None, 1), ("", 1), ("abc", 1), ("0", None), ("2", 2)])
def test_which_bot_is_primary(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("PRIMARY_CLONE_ID", raising=False)
    else:
        monkeypatch.setenv("PRIMARY_CLONE_ID", value)
    assert pb.primary_clone_id() == expected
    assert pb.is_primary(expected)

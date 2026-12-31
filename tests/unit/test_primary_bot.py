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


def test_welcome_token_is_recognised():
    import base64
    head = base64.b64encode(str(pb.WELCOME_BOT_APP_ID).encode()).decode().rstrip("=")
    assert pb.is_welcome_token(head + ".x.y")
    for other in (None, "", "abc.def", "MTIz.x.y"):
        assert not pb.is_welcome_token(other)

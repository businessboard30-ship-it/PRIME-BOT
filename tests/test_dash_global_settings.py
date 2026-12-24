"""Owner dashboard: the Global Settings view must import and must never leak secrets."""
import pytest

from api import dash_owner_ops as ops


def test_route_registered():
    assert ops.ROUTES["owner_global_settings"] == ("database", ops.global_settings)


@pytest.mark.parametrize("key,value", [
    ("env:ANYTHING", "plain"),
    ("envprev:ANYTHING", "plain"),
    ("other", "enc:abc"),
    ("some_api_key", "short"),
    ("record", '{"access_token": "short"}'),
    ("record", '{"license_key": "AAAA-BBBB"}'),
    ("url", "postgres://user:pass@host/db"),
])
def test_secrets_are_hidden(key, value):
    assert ops._setting_value(key, value) == "*** (hidden)"


def test_ordinary_values_shown_and_clipped():
    assert ops._setting_value("image_host_channel_id", "123") == "123"
    assert ops._setting_value("note", None) == ""
    assert len(ops._setting_value("note", "a b " * 100)) == 201

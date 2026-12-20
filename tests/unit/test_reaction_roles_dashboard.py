from api import dash_server as DS


def test_handlers_are_registered_with_the_right_methods():
    assert DS.HANDLERS["rr_panels"][0] == "GET"
    assert DS.HANDLERS["rr_create"][0] == "POST" and DS.HANDLERS["rr_delete"][0] == "POST"


def test_button_emoji_forms():
    assert DS._rr_emoji("") == (None, None)
    assert DS._rr_emoji("🎮") == ({"name": "🎮"}, "🎮")
    obj, txt = DS._rr_emoji("<:pog:123456789012345678>")
    assert obj == {"id": "123456789012345678", "name": "pog", "animated": False} and txt == "<:pog:123456789012345678>"
    assert DS._rr_emoji("not an emoji")[0] is False
    assert DS._rr_emoji("a")[0] is False


def test_server_logs_module_has_the_log_channel_picker():
    from utils import dash_schema as S
    keys = [f["key"] for f in S.BY_ID["modlog"]["fields"]]
    assert "log_channel_id" in keys

from modules import ai_private


def test_detects_and_strips():
    on, text = ai_private.detect("private mode what's the capital of Ghana?")
    assert on and text == "what's the capital of Ghana?"
    on, text = ai_private.detect("hey, in private mode: tell me a joke")
    assert on and "private" not in text.lower() and "tell me a joke" in text


def test_plain_chat_untouched():
    on, text = ai_private.detect("is my profile private?")
    assert not on and text == "is my profile private?"


def test_only_trigger_leaves_empty():
    on, text = ai_private.detect("Private Mode")
    assert on and text == ""

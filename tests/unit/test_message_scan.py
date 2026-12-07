"""/messages user-scan: word + disguised-word detection, AI pass handling, allowlist wiring."""
import asyncio
from unittest.mock import patch

from modules import message_scan as ms
from modules.ai_command_allowlist import AI_COMMANDS_BY_NAME, needs_confirmation


def run(c):
    return asyncio.run(c)


def test_banned_word_whole_word_and_disguises():
    msgs = [{"id": 1, "content": "have a nice day"}, {"id": 2, "content": "you are a b4dword"},
            {"id": 3, "content": "classic pass"}, {"id": 4, "content": "b a d w o r d"}]
    hits = ms.scan_words(msgs, ["badword"])
    assert [h["id"] for h in hits] == [2, 4]


def test_fold_collapses_stretching():
    assert ms.fold("baaadword") == "badword"


def test_ai_review_parses_and_handles_failure():
    msgs = [{"id": 1, "content": "hello"}, {"id": 2, "content": "something coded"}]
    ok = (200, {"choices": [{"message": {"content": '{"flagged":[{"i":1,"why":"racist"}]}'}}]}, None)
    with patch("groq_service._groq_post", return_value=ok):
        hits, good = run(ms.ai_review(msgs))
    assert good and [h["id"] for h in hits] == [2]
    with patch("groq_service._groq_post", return_value=(500, None, "boom")):
        hits, good = run(ms.ai_review(msgs))
    assert hits == [] and good is False


def test_report_shapes():
    assert "nothing racist" in ms.format_report("x", 10, [], True)
    r = ms.format_report("x", 10, [{"id": 1, "content": "bad", "reason": "slur"}], False)
    assert "1 of 10" in r and "word check only" in r


def test_allowlisted_readonly_ai_only():
    spec = AI_COMMANDS_BY_NAME["messages_user_scan"]
    assert spec.ai_only and spec.needs_perms == ("manage_messages",) and not needs_confirmation(spec, {})

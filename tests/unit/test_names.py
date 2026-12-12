import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from modules import names


def run(c):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def _bot(known=None, fetch=None):
    b = MagicMock()
    b.get_user = lambda i: (known or {}).get(i)
    b.fetch_user = fetch or AsyncMock(side_effect=Exception("Unknown User"))
    return b


def test_label_with_and_without_a_name():
    assert names.label(5, {5: "Ama"}) == "Ama (`5`)"
    assert names.label(5, {5: None}) == "`5`"
    assert names.label("x") == "unknown"


def test_resolve_uses_cache_then_rest_and_survives_failures():
    names._CACHE.clear()
    cached = SimpleNamespace(display_name="Kofi", name="kofi")
    fetched = SimpleNamespace(display_name="Esi", name="esi")
    fetch = AsyncMock(return_value=fetched)
    bot = _bot({1: cached}, fetch)
    out = run(names.resolve(bot, [1, 2, "3", "junk"]))
    assert out[1] == "Kofi" and out[2] == "Esi"
    fetch.assert_awaited()
    gone = _bot()
    names._CACHE.clear()
    assert run(names.resolve(gone, [9]))[9] is None


def test_names_are_cleaned_so_they_cannot_break_markdown():
    names._CACHE.clear()
    u = SimpleNamespace(display_name="**@evil`name_", name="x")
    assert run(names.resolve(_bot({7: u}), [7]))[7] == "evil'name"


def test_tag_reads_the_bot_cache_and_falls_back_to_the_id():
    names._CACHE.clear()
    names.set_bot(_bot({4: SimpleNamespace(display_name="Yaw", name="yaw")}))
    assert names.tag(4) == "Yaw (`4`)"
    assert names.tag(8) == "`8`"
    names.set_bot(None)

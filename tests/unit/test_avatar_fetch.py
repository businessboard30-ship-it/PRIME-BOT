import asyncio
from unittest.mock import MagicMock

from modules import avatar_fetch as af

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


class Resp:
    def __init__(self, status, body):
        self.status, self._b = status, body
    async def read(self): return self._b
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class Session:
    def __init__(self, answers):
        self.answers, self.urls = list(answers), []
    def get(self, url, **kw):
        self.urls.append(url)
        return self.answers.pop(0) if self.answers else Resp(404, b"")


def user():
    u = MagicMock(id=7)
    u.display_avatar.replace.return_value.url = "https://cdn/avatar.png"
    u.default_avatar.url = "https://cdn/default.png"
    return u


def test_image_signatures():
    assert af.looks_like_image(PNG) and af.looks_like_image(b"\xff\xd8\xffabc") and af.looks_like_image(b"GIF89a..")
    assert af.looks_like_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    assert not af.looks_like_image(b"") and not af.looks_like_image(b"<html>rate limited</html>")


def test_good_avatar_is_returned(monkeypatch):
    s = Session([Resp(200, PNG)])
    assert run(af.fetch_avatar_bytes(user(), session=s)) == PNG and len(s.urls) == 1


def test_an_error_page_is_retried_then_default_avatar_is_used(monkeypatch):
    async def nosleep(_): pass
    monkeypatch.setattr(af.asyncio, "sleep", nosleep)
    s = Session([Resp(429, b"<html>slow down</html>"), Resp(200, b"<html>oops</html>"), Resp(200, PNG)])
    assert run(af.fetch_avatar_bytes(user(), session=s)) == PNG
    assert s.urls == ["https://cdn/avatar.png", "https://cdn/avatar.png", "https://cdn/default.png"]


def test_everything_failing_gives_empty_bytes_so_the_card_draws_a_blank_circle(monkeypatch):
    async def nosleep(_): pass
    monkeypatch.setattr(af.asyncio, "sleep", nosleep)
    assert run(af.fetch_avatar_bytes(user(), session=Session([]))) == b""

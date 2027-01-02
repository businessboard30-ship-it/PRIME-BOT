import asyncio

import pytest

from modules import env_checks as ec
from modules import owner_env as oe


@pytest.mark.parametrize("kind,value,result", [("bool", "1", "ok"), ("bool", "maybe", "bad"), ("int", "x", "bad"),
                                               ("float", "-1", "bad"), ("float", "2.5", "ok"), ("str", ' "a" ', "bad")])
def test_format(kind, value, result):
    assert ec.check_format(kind, "X", value)[0] == result


def test_every_variable_has_a_test(monkeypatch):
    async def fake_get(url, **kw):
        return 200

    async def current(name):
        return "token"

    monkeypatch.setattr(ec, "_get", fake_get)
    for name, spec in oe.BY_NAME.items():
        if name in oe.TESTABLE or name == "BUILT_BOTS_ADMIN_DATABASE_URL":
            continue
        value = "1" if spec.kind in ("bool", "int", "float") else "pk_abc123"
        result, message = asyncio.run(ec.check(name, value, spec.kind, current))
        assert result in ("ok", "unknown") and value not in message.split(), name

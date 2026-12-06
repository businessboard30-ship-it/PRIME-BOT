import ast
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules import bot_builder_license as lic
from modules import bot_builder_repo as repo
from modules import built_license as bl

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)
ORDER = {"id": 7, "application_id": 123456789012345678, "functions": ["welcome"], "expires_at": NOW + timedelta(days=730)}


def key_and_pub(order=ORDER):
    priv, pub = lic.new_keypair()
    return lic.sign(priv, lic.claims_for(order)), pub, priv


def test_valid_key_verifies_and_carries_the_order():
    key, pub, _ = key_and_pub()
    ok, why, claims = bl.verify(key, pub, now=NOW.timestamp(), application_id=123456789012345678)
    assert ok and why == "ok" and claims["b"] == 7 and claims["f"] == ["welcome"]


def test_expired_wrong_app_tampered_and_foreign_keys_are_refused():
    key, pub, _ = key_and_pub()
    assert not bl.verify(key, pub, now=(NOW + timedelta(days=731)).timestamp())[0]
    assert "different Discord application" in bl.verify(key, pub, now=NOW.timestamp(), application_id=5)[1]
    head, payload, sig = key.split(".")
    forged = ".".join([head, payload[:-2] + ("AA" if payload[-2:] != "AA" else "BB"), sig])
    assert not bl.verify(forged, pub, now=NOW.timestamp())[0]
    other_priv, _ = lic.new_keypair()                       # signed by someone else: a buyer cannot mint their own
    assert not bl.verify(lic.sign(other_priv, lic.claims_for(ORDER)), pub, now=NOW.timestamp())[0]
    for junk in ("", "nope", "PB1.a.b", "PB1..", None):
        assert not bl.verify(junk, pub)[0]


def test_public_key_is_derivable_from_the_private_key():
    priv, pub = lic.new_keypair()
    assert lic.public_from_private(priv) == pub


def test_built_repo_embeds_only_the_public_key_and_checks_the_licence():
    root = Path(__file__).resolve().parents[2]
    key, pub, priv = key_and_pub()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "bot"
        repo.build(root, ["welcome"], out, public_key=pub)
        shipped = (out / "modules" / "built_license.py").read_text()
        assert f'PUBLIC_KEY = "{pub}"' in shipped and priv not in shipped
        assert not (out / "modules" / "bot_builder_license.py").exists()
        entry = (out / "bot.py").read_text()
        ast.parse(entry)
        assert "built_license.verify" in entry and "setup_hook" in entry
        assert not any(priv in f.read_text(errors="ignore") for f in out.rglob("*.py"))

"""Repo generator for Build Your Own Bot: manifest, exclusions, secret scan, and a build + import smoke test for every combination."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from modules import bot_builder as bb
from modules import bot_builder_repo as rp

ROOT = Path(__file__).resolve().parents[2]


def test_every_combination_is_covered():
    combos = rp.all_combinations()
    assert len(combos) == 6 + 15 + 20 and all(1 <= len(c) <= bb.MAX_FUNCTIONS for c in combos)


def test_bad_picks_are_refused():
    with pytest.raises(ValueError):
        rp.plan_for(ROOT, ["leveling", "welcome", "tickets", "music"])
    with pytest.raises(ValueError):
        rp.plan_for(ROOT, ["nope"])


def test_the_plan_has_the_chosen_cogs_and_no_owner_only_files():
    plan = rp.plan_for(ROOT, ["tickets"])
    assert "discord_bot/cogs/ticket.py" in plan.files and "database.py" in plan.files
    assert not [f for f in plan.files if rp.BLOCKED.search(f)]
    assert "discord_bot/cogs/music.py" not in plan.files


def test_scan_catches_secrets_ids_invites_and_owner_files():
    assert rp.scan({"a.py": "t = 'ghp_" + "a" * 30 + "'"})
    assert rp.scan({"a.py": "OWNER = 1534574875274903562"})
    assert rp.scan({"a.py": "https://discord.gg/abcdef"})
    assert rp.scan({"modules/payments_x.py": "x = 1"})
    assert not rp.scan({"a.py": "x = 1"})
    assert not rp.scan({"database.py": "K = 11230050916342268293"})


def test_sanitize_strips_ids_and_invites():
    out = rp.sanitize("config.py", "A = 1534574875274903562\nB = 'https://discord.gg/DYfajXrP9B'")
    assert "1534574875274903562" not in out and "discord.gg" not in out


def test_the_env_example_holds_names_only(tmp_path):
    rp.build(ROOT, ["tickets"], tmp_path)
    assert (tmp_path / ".env.example").read_text() == "DISCORD_TOKEN=\nDATABASE_URL=\nLICENSE_KEY=\n"
    assert "bot_builds" not in (tmp_path / "bot.py").read_text()


def _import_cogs(out: Path, cogs):
    code = "import importlib, sys\nsys.path.insert(0, '.')\n" + "".join(
        f"importlib.import_module('discord_bot.cogs.{c}')\n" for c in cogs)
    return subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "HOME": str(out), "DATABASE_URL": "postgresql://u:p@localhost:5432/d",
                               "DISCORD_TOKEN": "x", "LICENSE_KEY": "x"})


@pytest.mark.parametrize("combo", rp.all_combinations(), ids=lambda c: "+".join(c))
def test_each_combination_builds_and_its_cogs_import(combo, tmp_path):
    rp.build(ROOT, combo, tmp_path)
    r = _import_cogs(tmp_path, bb.cogs_for(combo))
    assert r.returncode == 0, r.stderr[-800:]


def test_the_built_entry_point_turns_on_built_bot_mode_before_anything_loads(tmp_path):
    rp.build(ROOT, ["tickets"], tmp_path)
    text = (tmp_path / "bot.py").read_text()
    assert text.index('os.environ["BUILT_BOT"] = "1"') < text.index("import discord")


def test_built_bot_mode_counts_as_premium_and_prime_bot_itself_does_not(monkeypatch):
    import asyncio
    import config
    from database import db

    async def boom(*a, **k):
        raise AssertionError("must not look the server up in built mode")

    monkeypatch.setattr(config, "BUILT_BOT", False)
    assert config.BUILT_BOT is False
    monkeypatch.setattr(db, "get_guild_premium", lambda *a, **k: asyncio.sleep(0, result=None))
    assert asyncio.run(db.is_guild_premium_active(123)) is False
    monkeypatch.setattr(config, "BUILT_BOT", True)
    monkeypatch.setattr(db, "get_guild_premium", boom)
    assert asyncio.run(db.is_guild_premium_active(123)) is True
    assert asyncio.run(db.is_guild_premium_active(0)) is False

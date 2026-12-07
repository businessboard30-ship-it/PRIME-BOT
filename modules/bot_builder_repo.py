# path: modules/bot_builder_repo.py

"""
Repo generator for "Build your own bot" (phase 5). Pure file logic: no Discord, no database, no network.

Given the picked functions it works out which files the built bot needs (the module-level import closure of the chosen cogs),
replaces owner-only modules with harmless stubs, strips PRIME BOT's own ids and links, scans the result for secrets, and writes
a folder that is ready to become the owner's private GitHub repo. Creating the GitHub repo itself is a later step.

Rules kept here
  * Only module-level imports are followed. Imports inside functions are reported (``lazy_missing``) but not shipped when they are
    owner-only; the CI smoke test (tests/unit/test_bot_builder_repo.py) builds every combination and imports every cog.
  * Owner-only code never ships: admin panels, clone manager, payments, bot builder itself. A shipped module that needs one gets a stub.
  * No secret ever ships: .env.example lists names only, and the scan fails the build on anything that looks like a token.
"""

from __future__ import annotations

import ast
import itertools
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

from modules import bot_builder as bb

# Owner-only: never copied. A module-level import of one of these is answered with a stub from STUBS.
BLOCKED = re.compile(
    r"(^|/)(_?admin\w*|_views_admin\w*|clone\w*|discord_clone_service|payments\w*|gumroad\w*|paystack\w*|selar\w*|premium_discount"
    r"|owner_env|bot_builder\w*|_views_bot_builder|_views_bot_manager|auto_create)\.py$")

STUBS: Dict[str, str] = {
    "modules/owner_env.py": (
        '"""Stub: the owner-only settings store is not part of a built bot."""\n'
        "def bootstrap(*a, **k):\n    return None\n\n"
        "def note_missing(*a, **k):\n    return None\n"),
    "discord_bot/cogs/_admin_mount.py": (
        '"""Stub: the owner-only admin panel is not part of a built bot."""\n'
        "def mount(*a, **k):\n    return None\n\n"
        "def __getattr__(name):\n    return lambda *a, **k: None\n"),
}

ALWAYS = ("config.py", "database.py", "discord_bot/__init__.py", "modules/__init__.py", "utils/__init__.py", "modules/built_license.py",
          "modules/built_shop.py", "discord_bot/cogs/built_shop.py")
ASSET_DIRS = {"__all__": ("assets/fonts",), "leveling": ("assets/images/level_tiers",), "welcome": ("assets/images",)}
ROOT_FONTS = ("DejaVuSans-Bold.ttf", "FreeSansBold.ttf")

SECRET_RE = re.compile(r"(ghp_\w{20,}|github_pat_\w{20,}|[MN][A-Za-z\d]{23}\.[\w-]{6}\.[\w-]{27}|sk_(live|test)_\w{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
SNOWFLAKE_RE = re.compile(r"\b\d{17,20}\b")
INVITE_RE = re.compile(r"(https?://)?(www\.)?(discord\.gg|discord\.com/invite|discordapp\.com/invite)/[\w-]+")
SNOWFLAKE_ALLOWED_IN = {"database.py"}        # a 64-bit constant there is a lock key, not a Discord id

ENV_EXAMPLE = "DISCORD_TOKEN=\nDATABASE_URL=\nLICENSE_KEY=\n"


@dataclass
class Plan:
    functions: List[str]
    files: Set[str] = field(default_factory=set)
    stubs: Set[str] = field(default_factory=set)
    blocked_lazy: Set[str] = field(default_factory=set)      # owner-only modules reached from inside functions: not shipped


def _py_path(root: Path, module: str) -> Path | None:
    base = Path(module.replace(".", "/"))
    for cand in (root / base.with_suffix(".py"), root / base / "__init__.py"):
        if cand.exists():
            return cand
    return None


def _imports(path: Path) -> Tuple[Set[str], Set[str]]:
    """(module-level imports, imports inside functions) as dotted names, including 'pkg.name' for 'from pkg import name'."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    top: Set[str] = set()
    lazy: Set[str] = set()

    def visit(node, in_func: bool):
        for ch in ast.iter_child_nodes(node):
            func = in_func or isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            bucket = lazy if func else top
            if isinstance(ch, ast.Import):
                bucket.update(a.name for a in ch.names)
            elif isinstance(ch, ast.ImportFrom) and ch.module and ch.level == 0:
                bucket.add(ch.module)
                bucket.update(f"{ch.module}.{a.name}" for a in ch.names)
            visit(ch, func)

    visit(tree, False)
    return top, lazy


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def plan_for(root: Path, keys: Iterable[str]) -> Plan:
    keys, error = bb.validate_functions(keys)
    if error:
        raise ValueError(error)
    plan = Plan(functions=keys)
    todo = [root / "discord_bot" / "cogs" / f"{c}.py" for c in bb.cogs_for(keys)] + [root / a for a in ALWAYS if (root / a).exists()]
    seen: Set[Path] = set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        rel = _rel(root, p)
        if BLOCKED.search(rel):
            if rel in STUBS:
                plan.stubs.add(rel)
            continue
        plan.files.add(rel)
        top, lazy = _imports(p)
        for m in top:
            q = _py_path(root, m)
            if q:
                todo.append(q)
        for m in lazy:
            q = _py_path(root, m)
            if q and BLOCKED.search(_rel(root, q)):
                plan.blocked_lazy.add(_rel(root, q))
    missing = [r for r in plan.stubs if r not in STUBS]
    if missing:
        raise RuntimeError(f"owner-only modules reached with no stub: {missing}")
    return plan


def sanitize(rel: str, text: str) -> str:
    """Removes PRIME BOT's own Discord ids and invite links from a shipped file."""
    if rel not in SNOWFLAKE_ALLOWED_IN:
        text = SNOWFLAKE_RE.sub("0", text)
    return INVITE_RE.sub("", text)


def scan(files: Dict[str, str]) -> List[str]:
    """Problems found in {relative path: text}. An empty list means safe to hand over."""
    problems: List[str] = []
    for rel, text in files.items():
        if SECRET_RE.search(text):
            problems.append(f"{rel}: looks like a secret")
        if INVITE_RE.search(text):
            problems.append(f"{rel}: discord invite link")
        if rel not in SNOWFLAKE_ALLOWED_IN and SNOWFLAKE_RE.search(text):
            problems.append(f"{rel}: hard-coded Discord id")
        if BLOCKED.search(rel) and rel not in STUBS:
            problems.append(f"{rel}: owner-only file shipped")
    return problems


ENTRY_TEMPLATE = '''"""Entry point of your bot. Set DISCORD_TOKEN, DATABASE_URL and LICENSE_KEY in your host's environment variables."""
import asyncio
import os
import sys

os.environ["BUILT_BOT"] = "1"  # every feature in this bot counts as Premium

import discord
from discord.ext import commands

from modules import built_license, built_shop


async def main():
    token = os.environ["DISCORD_TOKEN"]
    license_key = os.environ.get("LICENSE_KEY", "")
    ok, why, claims = built_license.verify(license_key)
    if not ok:
        sys.exit(f"Cannot start: {why}.")
    bot = commands.Bot(command_prefix=commands.when_mentioned, intents=discord.Intents.all())

    async def guard():
        while True:                                   # the licence is re-checked every hour, so an expired bot stops by itself
            await asyncio.sleep(3600)
            still_ok, reason, _ = built_license.verify(license_key)
            if not still_ok:
                print(f"Stopping: {reason}.")
                await bot.close()
                return

    async def setup_hook():
        info = await bot.application_info()
        ok2, reason, _ = built_license.verify(license_key, application_id=info.id)
        if not ok2:
            print(f"Stopping: {reason}.")
            await bot.close()
            return
        asyncio.create_task(guard())
        built_shop.install(bot)

    bot.setup_hook = setup_hook
    async with bot:
@@LOADS@@
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
'''


def entry_point(cogs: List[str]) -> str:
    loads = "\n".join(f'        await bot.load_extension("discord_bot.cogs.{c}")' for c in cogs)
    return ENTRY_TEMPLATE.replace("@@LOADS@@", loads)


def build(root: Path, keys: Iterable[str], out: Path, public_key: str = "", shop_api: str = "") -> Plan:
    """Writes the owner's repo folder. Raises RuntimeError if the scan finds anything."""
    root, out = Path(root), Path(out)
    plan = plan_for(root, keys)
    cogs = bb.cogs_for(plan.functions)
    texts: Dict[str, str] = {}
    for rel in sorted(plan.files):
        texts[rel] = sanitize(rel, (root / rel).read_text(encoding="utf-8"))
    for rel in sorted(plan.stubs):
        texts[rel] = STUBS[rel]
    if "modules/built_license.py" in texts and public_key:
        texts["modules/built_license.py"] = texts["modules/built_license.py"].replace('PUBLIC_KEY = ""', f'PUBLIC_KEY = "{public_key}"', 1)
    if "modules/built_shop.py" in texts:
        shop = texts["modules/built_shop.py"]
        if shop_api:
            shop = shop.replace('API_BASE = ""', f'API_BASE = "{shop_api}"', 1)
        mapping = {c: k for k in plan.functions for c in bb.FUNCTIONS[k].cogs}
        shop = shop.replace("COG_TO_FUNCTION: Dict[str, str] = {}", f"COG_TO_FUNCTION: Dict[str, str] = {mapping!r}", 1)
        texts["modules/built_shop.py"] = shop
    texts["bot.py"] = entry_point(cogs + ["built_shop"])
    texts[".env.example"] = ENV_EXAMPLE
    texts[".gitignore"] = ".env\n__pycache__/\n"
    texts["README.md"] = (f"# Your bot\n\nFunctions: {', '.join(plan.functions)}.\n\n1. Create your own Discord application and copy its token.\n"
                          "2. Set `DISCORD_TOKEN`, `DATABASE_URL` and `LICENSE_KEY` as environment variables on your host (never in this repo).\n"
                          "3. `pip install -r requirements.txt` then `python bot.py`.\n")
    problems = scan(texts)
    if problems:
        raise RuntimeError("build refused: " + "; ".join(problems))
    for rel, text in texts.items():
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    req = root / "requirements.txt"
    if req.exists():
        shutil.copyfile(req, out / "requirements.txt")
    for d in ASSET_DIRS["__all__"] + tuple(itertools.chain.from_iterable(ASSET_DIRS.get(k, ()) for k in plan.functions)):
        if (root / d).is_dir():
            shutil.copytree(root / d, out / d, dirs_exist_ok=True)
    for f in ROOT_FONTS:
        if (root / f).exists():
            shutil.copyfile(root / f, out / f)
    return plan


def all_combinations() -> List[Tuple[str, ...]]:
    keys = list(bb.FUNCTIONS)
    return [c for n in range(1, bb.MAX_FUNCTIONS + 1) for c in itertools.combinations(keys, n)]

# path: modules/bot_builder_delivery.py

"""
Hand-over for "Build your own bot": builds the owner's repo, puts it in a PRIVATE GitHub repo and invites the buyer, and (for the
managed database mode) creates their isolated database. This is the `activate` step of modules/bot_builder_jobs.py.

Settings (ours, never shipped) live in the database like the bot's other keys: fill them in with /admin envsetup, group "Build your own
bot" (BOT_BUILDER_GITHUB_TOKEN, BOT_BUILDER_GITHUB_ORG; BUILT_BOTS_ADMIN_DATABASE_URL and BUILT_BOTS_PUBLIC_HOST/PORT are optional: without them the bot's own DATABASE_URL server is used). They are encrypted
at rest, read at call time (no redeploy), and Railway variables of the same name still work as the fallback.

Rules kept here
  * Safe to run again: an existing repo is reused and force-pushed, an existing database role gets a fresh password.
  * The GitHub token goes to git through environment variables, never on a command line, in a URL or in .git/config.
  * The database URL is returned ONCE to the caller to DM; it is not stored or logged. A lost one is replaced by rotate_password.
  * The buyer's bot token never reaches this file.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from pathlib import Path
from typing import Dict, Optional

import aiohttp

from modules import bot_builder as bb
from modules import bot_builder_license as licence
import config
from modules import bot_builder_repo as repo
from modules import owner_env

API = "https://api.github.com"
USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


def valid_github_username(name: Optional[str]) -> bool:
    return bool(name and USERNAME_RE.match(name))


def repo_name(order: Dict) -> str:
    return f"prime-bot-{int(order['id'])}"


def git_env(token: str) -> Dict[str, str]:
    """Environment that makes git send the token as a header, so it never appears in argv, a URL or .git/config."""
    import base64
    header = "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraheader", "GIT_CONFIG_VALUE_0": header}


def _settings() -> Dict[str, str]:
    token = owner_env.env("BOT_BUILDER_GITHUB_TOKEN").strip()
    if not token:
        raise RuntimeError("BOT_BUILDER_GITHUB_TOKEN is not set")
    return {"token": token, "org": owner_env.env("BOT_BUILDER_GITHUB_ORG").strip()}


async def _gh(session: aiohttp.ClientSession, method: str, path: str, token: str, body: Optional[dict] = None):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    async with session.request(method, API + path, json=body, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        text = await resp.text()
        return resp.status, text


async def ensure_repo(session, token: str, org: str, name: str) -> str:
    """Creates the private repo (or reuses it if a retry finds it). Returns 'owner/name'."""
    path = f"/orgs/{org}/repos" if org else "/user/repos"
    status, text = await _gh(session, "POST", path, token, {"name": name, "private": True, "auto_init": False,
                                                            "has_issues": False, "has_wiki": False})
    if status in (200, 201):
        import json
        return json.loads(text)["full_name"]
    if status == 422 and org:                       # already exists from an earlier attempt
        return f"{org}/{name}"
    if status == 422:
        status, text = await _gh(session, "GET", "/user", token)
        if status == 200:
            import json
            return f"{json.loads(text)['login']}/{name}"
    raise RuntimeError(f"GitHub refused to create the repo (HTTP {status})")


async def _git(args, cwd: Path, env: Dict[str, str]) -> None:
    proc = await asyncio.create_subprocess_exec("git", *args, cwd=str(cwd), env=env,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {out.decode(errors='replace')[:200]}")


async def push_folder(folder: Path, full_name: str, token: str) -> None:
    env = git_env(token)
    await _git(["init", "-q", "-b", "main"], folder, env)
    await _git(["add", "-A"], folder, env)
    await _git(["-c", "user.name=PRIME BOT", "-c", "user.email=noreply@invalid", "commit", "-q", "-m", "Your bot"], folder, env)
    await _git(["push", "-q", "--force", f"https://github.com/{full_name}.git", "main"], folder, env)


async def invite(session, token: str, full_name: str, username: str) -> None:
    status, _ = await _gh(session, "PUT", f"/repos/{full_name}/collaborators/{username}", token, {"permission": "push"})
    if status not in (201, 204):
        raise RuntimeError(f"could not invite the GitHub user (HTTP {status})")


async def managed_database_url(order: Dict) -> str:
    from modules import bot_builder_db as bdb
    host, port = bdb.public_endpoint()      # nothing to set: read from DATABASE_URL / Railway (BUILT_BOTS_PUBLIC_HOST still wins)
    conn = await bdb.connect_admin()
    try:
        await bdb.harden_instance(conn)
        info = await bdb.provision(conn, int(order["id"]))
        password = info["password"] or await bdb.rotate_password(conn, int(order["id"]))
    finally:
        await conn.close()
    return bdb.database_url(host, port, int(order["id"]), password)


async def activate(order: Dict, root: Optional[Path] = None) -> Dict:
    """Jobs step: returns {'repo_url', 'database_url'?}. Raises on any failure so the job retries."""
    if not valid_github_username(order.get("github_username")):
        raise RuntimeError("order has no valid GitHub username")
    cfg = _settings()
    root = Path(root or Path(__file__).resolve().parent.parent)
    result: Dict = {}
    if order.get("db_mode", "managed") == "managed":
        result["database_url"] = await managed_database_url(order)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "bot"
        result["license_key"], public_key = await licence.key_for(order)
        await asyncio.to_thread(repo.build, root, order["functions"], out, public_key,
                               f"{config.PUBLIC_BASE_URL.rstrip('/')}/api/bot_shop")
        async with aiohttp.ClientSession() as session:
            full = await ensure_repo(session, cfg["token"], cfg["org"], repo_name(order))
            await push_folder(out, full, cfg["token"])
            await invite(session, cfg["token"], full, order["github_username"])
    result["repo_url"] = f"https://github.com/{full}"
    return result


def owner_message(order: Dict, kind: str) -> str:
    """Text for the owner's DM. Plain words, no secret unless it is the one-time database URL."""
    name = order.get("bot_name") or "your bot"
    if kind == "activate":
        lines = [f"✅ **{name} is ready.** Accept the GitHub invite for **{order['repo_url']}** (check your email or github.com/notifications).",
                 "", "Deploy it on your own host and set these environment variables there (never put them in the repo):",
                 "• `DISCORD_TOKEN` : your bot's token from the Discord developer portal",
                 f"• `LICENSE_KEY` : `{order['license_key']}`"]
        if order.get("database_url"):
            lines += ["• `DATABASE_URL` : `" + order["database_url"] + "` (shown once, save it now; ask for a new one if you lose it)"]
        else:
            lines += ["• `DATABASE_URL` : your own Postgres connection string"]
        lines += ["", f"Your licence runs until {order['expires_at']:%d %B %Y}."]
        return "\n".join(lines)
    if kind == "late_alert":
        return f"⏳ Your bot **{name}** is taking longer than the 6 hours we aim for. Delivery can take up to 2 days: we keep retrying and will message you as soon as it's ready."
    if kind == "give_up_alert":
        return f"⚠️ We couldn't finish building **{name}** automatically. Our team has been told and will run it again; delivery can take up to 2 more days. We'll message you as soon as it's ready."
    if kind in ("remind_30", "remind_7"):
        days = 30 if kind == "remind_30" else 7
        return f"🔔 Your bot **{name}** licence ends in about {days} days ({order['expires_at']:%d %B %Y}). After that its database stops and your data is kept 14 more days, then deleted."
    if kind == "expire":
        return f"⛔ The licence for **{name}** has ended and its database is switched off. Your data is kept for 14 days, then deleted."
    return ""

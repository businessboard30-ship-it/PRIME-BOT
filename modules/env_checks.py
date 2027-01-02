# path: modules/env_checks.py
"""Read-only checks for the variables that had no test. Never returns or logs a value."""
import base64
import os
import re
from typing import Awaitable, Callable, Tuple

SAFE_ID = re.compile(r"[A-Za-z0-9_\-=.]{1,80}")
FORMAT_ONLY = " (format check only: the service that uses it can't be asked)"


def check_format(kind: str, name: str, value: str) -> Tuple[str, str]:
    if value != value.strip() or value[:1] in "\"'" or value[-1:] in "\"'":
        return "bad", "has extra spaces or quote marks around it"
    if kind == "bool":
        if value.lower() in ("1", "0", "true", "false", "yes", "no", "on", "off"):
            return "ok", "a valid on/off value"
        return "bad", "use 1 or 0"
    if kind in ("int", "float"):
        try:
            number = int(value) if kind == "int" else float(value)
        except ValueError:
            return "bad", "must be a number"
        return ("ok", "a valid number") if 0 <= number < float("inf") else ("bad", "must be zero or more")
    if name == "PAYSTACK_PUBLIC_KEY" and not value.startswith("pk_"):
        return "bad", "a Paystack public key starts with pk_"
    return "ok", "looks well formed" + FORMAT_ONLY


async def _get(url: str, method: str = "GET", **kw) -> int:
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        async with sess.request(method, url, allow_redirects=False, **kw) as r:
            return r.status


async def check(name: str, value: str, kind: str, current: Callable[[str], Awaitable[str]]) -> Tuple[str, str]:
    """current(name) gives the saved or running value of another variable."""
    result = check_format(kind, name, value)
    if result[0] == "bad" or kind in ("bool", "float"):
        return result
    try:
        url, kw, needs = "", {}, ""
        if name == "TMDB_API_KEY":
            url = "https://api.themoviedb.org/3/configuration"
            kw = ({"headers": {"Authorization": f"Bearer {value}"}} if value.startswith("eyJ")
                  else {"params": {"api_key": value}})
        elif name == "DISCORD_OAUTH_CLIENT_SECRET":
            import config
            basic = base64.b64encode(f"{config.DISCORD_OAUTH_CLIENT_ID}:{value}".encode()).decode()
            url = "https://discord.com/api/v10/oauth2/token"
            kw = {"method": "POST", "headers": {"Authorization": f"Basic {basic}"},
                  "data": {"grant_type": "client_credentials", "scope": "identify"}}
        elif name == "BUILT_BOTS_ADMIN_DATABASE_URL":
            import asyncpg
            conn = await asyncpg.connect(value, timeout=8, statement_cache_size=0)
            await conn.close()
            return "ok", "connected to the database"
        elif not SAFE_ID.fullmatch(value):
            return result
        elif name.startswith("PAYSTACK_PLAN_"):
            needs = "PAYSTACK_SECRET_KEY"
            url = f"https://api.paystack.co/plan/{value}"
        elif name.startswith("GUMROAD_") and name.endswith("_ID"):
            needs = "GUMROAD_ACCESS_TOKEN"
            url = f"https://api.gumroad.com/v2/products/{value}"
        elif name.endswith(("_CHANNEL_ID", "_SERVER_ID", "_BOT_ID")):
            needs = "DISCORD_BOT_TOKEN"
            path = "channels" if name.endswith("_CHANNEL_ID") else "guilds" if name.endswith("_SERVER_ID") else "users"
            url = f"https://discord.com/api/v10/{path}/{value}"
        elif name == "BOT_BUILDER_GITHUB_ORG":
            url = f"https://api.github.com/orgs/{value}"
        if not url:
            return result
        if needs:
            token = os.environ.get(needs) if needs == "DISCORD_BOT_TOKEN" else await current(needs)
            if not token:
                return "unknown", f"set {needs} first, then test again"
            if needs == "GUMROAD_ACCESS_TOKEN":
                kw = {"params": {"access_token": token}}
            else:
                kw = {"headers": {"Authorization": f"{'Bot' if needs == 'DISCORD_BOT_TOKEN' else 'Bearer'} {token}"}}
        status = await _get(url, **kw)
    except Exception as exc:
        return "unknown", f"couldn't reach the service ({type(exc).__name__})"
    if status == 200:
        return "ok", "confirmed by the service"
    if status in (400, 401, 403, 404):
        return "bad", f"the service rejected it (HTTP {status})"
    return "unknown", f"couldn't tell (HTTP {status})"

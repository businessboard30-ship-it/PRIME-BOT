# path: discord_bot/cogs/dthings_stats.py

"""
Keeps the DiscordThings (dsc.sh) listing in sync with the bot:

  - server_count / shard_count / user_count, posted on start, on guild
    join/leave (debounced), then every DTHINGS_POST_INTERVAL_MINUTES
    (POST /bots/{id}/stats)
  - the slash-command list for the listing's public page, pushed once per
    process start (POST /bots/{id}/commands), minus anything in
    DTHINGS_HIDE_COMMANDS (default: the owner-only /admin group)

Only the process whose Discord application id equals DTHINGS_BOT_ID posts, so
no other bot/clone can overwrite the listing's numbers. Auth is the raw API
token in the Authorization header. The token comes from the DTHINGS_API_KEY
environment variable if set, otherwise from the encrypted listing_api_tokens
table. When the listed bot has neither, it DMs its owner a button + modal to
paste the token once (discord_bot/listing_tokens.py) — never commit a token.

Rate limits (per dsc.sh docs): 1 request/minute per endpoint, 30/min per token.
Every request is best-effort: failures are logged and retried on the next tick.
"""

from modules import primary_bot
import asyncio
import logging

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from discord_bot import listing_tokens
from modules import dthings_vote

logger = logging.getLogger(__name__)

DTHINGS_API = "https://dsc.sh/api"
REQUEST_TIMEOUT_SECONDS = 10
# dsc.sh allows 1 request/minute per endpoint; guild join/leave bursts are
# collapsed into one post this many seconds after the first event.
EVENT_POST_DEBOUNCE_SECONDS = 90


def build_stats_payload(guild_count: int, shard_count, user_count=None) -> dict:
    payload = {"server_count": int(guild_count), "shard_count": int(shard_count or 1)}
    if user_count is not None:
        payload["user_count"] = int(user_count)
    return payload


def build_commands_payload(command_dicts: list, hidden: set) -> list:
    """Drops hidden top-level commands (case-insensitive)."""
    return [c for c in command_dicts if str(c.get("name", "")).lower() not in hidden]


async def vote_claim_message(user_id: int) -> str:
    """Checks the person's DiscordThings vote, records it, and says what happened."""
    status, new = await dthings_vote.sync_vote(user_id)
    mult, hours = config.TOPGG_VOTE_MULTIPLIER, config.TOPGG_VOTE_HOURS
    if status == dthings_vote.VOTED:
        if new:
            return (f"✅ Thanks for voting! You now have a **{mult:g}x XP boost** for up to {hours:g} hours, "
                    "in every server I'm in.")
        return ("✅ I already have that vote on record, so your XP boost is active. "
                "Vote again when DiscordThings lets you to get a fresh one.")
    if status == dthings_vote.NOT_VOTED:
        return ("🤔 I can't see a vote from you yet. Vote on DiscordThings, give it a few seconds, "
                "then press **I voted** again.")
    if status == dthings_vote.NO_TOKEN:
        return "⚠️ Vote checking isn't set up yet: the bot owner needs to add the DiscordThings token."
    return "⚠️ I couldn't reach DiscordThings just now. Try again in a minute."


class VoteClaimView(discord.ui.View):
    """Link to the vote page + a button that verifies the vote and grants the boost."""

    def __init__(self, url: str):
        super().__init__(timeout=600)
        if url:
            self.add_item(discord.ui.Button(label="Vote on DiscordThings", emoji="🗳️",
                                            style=discord.ButtonStyle.link, url=url))

    @discord.ui.button(label="I voted", emoji="✅", style=discord.ButtonStyle.success)
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await vote_claim_message(interaction.user.id), ephemeral=True)


class DthingsStatsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._commands_pushed = False
        self._skip_logged = False
        self._event_post_task = None
        self._db_token = ""  # token entered via the DM modal (see listing_tokens.py)
        self._stats_loop.change_interval(minutes=config.DTHINGS_POST_INTERVAL_MINUTES)
        self._stats_loop.start()

    @property
    def token(self) -> str:
        # The env key is the main bot's. A clone only ever uses the token saved for its own application id.
        return (config.DTHINGS_API_KEY if self._is_listed_bot() else "") or self._db_token

    def _my_id(self) -> str:
        me = getattr(self.bot, "application_id", None) or getattr(getattr(self.bot, "user", None), "id", None)
        return str(me) if me is not None else ""

    def _is_clone(self) -> bool:
        return not primary_bot.is_primary(getattr(self.bot, "clone_id", None))

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def cog_load(self):
        # Keeps the DM's "Add token" button working across restarts.
        self.bot.add_view(listing_tokens.TokenPromptView("dthings"))

    async def try_token(self, token: str):
        """Used by the token modal: test-posts with `token`; keeps it on
        success. Returns (ok, detail) — detail never contains the token."""
        previous = self._db_token
        self._db_token = token
        guilds = self.bot.guilds
        users = sum(getattr(g, "member_count", 0) or 0 for g in guilds)
        status, text = await self._post("/stats", build_stats_payload(len(guilds), self.bot.shard_count, users))
        if 200 <= status < 300:
            logger.info("[dthings] token accepted via DM modal")
            return True, "ok"
        self._db_token = previous
        return False, f"HTTP {status}"

    def _is_listed_bot(self) -> bool:
        listed = str(config.DTHINGS_BOT_ID or "").strip()
        me = getattr(self.bot, "application_id", None) or getattr(getattr(self.bot, "user", None), "id", None)
        return bool(listed) and me is not None and str(me) == listed

    def cog_unload(self):
        self._stats_loop.cancel()
        if self._event_post_task and not self._event_post_task.done():
            self._event_post_task.cancel()

    async def _post(self, path: str, body: dict, bot_id=None, token=None):
        """Returns (status, text). Never raises. Defaults to this bot's own listing and token."""
        url = f"{DTHINGS_API}/bots/{bot_id or self._my_id() or config.DTHINGS_BOT_ID}{path}"
        token = token or self.token
        if not token:
            return 0, "no token"
        headers = {"Authorization": token, "Content-Type": "application/json"}
        try:
            timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                async with session.post(url, json=body) as r:
                    text = (await r.text())[:300]
                    if r.status == 429:
                        logger.warning("[dthings] rate limited (retry-after=%s)", r.headers.get("Retry-After"))
                    return r.status, text
        except Exception as e:
            logger.warning("[dthings] request POST %s failed: %s", path, e)
            return 0, str(e)

    async def post_stats(self) -> bool:
        guilds = self.bot.guilds
        users = sum(getattr(g, "member_count", 0) or 0 for g in guilds)
        payload = build_stats_payload(len(guilds), self.bot.shard_count, users)
        status, text = await self._post("/stats", payload)
        if 200 <= status < 300:
            logger.info("[dthings] posted stats %s", payload)
            return True
        logger.warning("[dthings] stats post failed: HTTP %s %s", status, text)
        return False

    async def sweep_clones(self) -> int:
        """Main bot only: reads every clone's saved DiscordThings token from the DB and posts that clone's server count,
        counted from discord_guilds, so a clone is covered even when its own process isn't posting. Returns how many posted."""
        from database import db
        posted = 0
        shared_tokens = await listing_tokens.load_all_tokens("dthings")
        try:
            clones = await db.get_active_discord_clones()
        except Exception:
            logger.exception("[dthings] couldn't list clones")
            return 0
        for c in clones or []:
            app_id = c.get("application_id") or c.get("bot_user_id")
            if not app_id or str(app_id) == self._my_id():
                continue
            tokens = []
            for t in [await listing_tokens.load_token("dthings", int(app_id)), self.token] + shared_tokens:
                if t and t not in tokens:
                    tokens.append(t)
            if not tokens:
                continue
            try:
                from database import get_pool
                async with (await get_pool()).acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT COUNT(*) AS n, COALESCE(SUM(member_count), 0) AS u FROM discord_guilds "
                        "WHERE clone_id = $1 AND left_at IS NULL", int(c["clone_id"]))
                payload = build_stats_payload(int(row["n"]), 1, int(row["u"]))
                status, text = 0, ""
                for token in tokens[:4]:       # a token for another account is refused (401/403/404): try the next
                    status, text = await self._post("/stats", payload, bot_id=app_id, token=token)
                    if 200 <= status < 300 or status not in (401, 403, 404):
                        break
                if 200 <= status < 300:
                    posted += 1
                    logger.info("[dthings] posted clone %s stats %s", c.get("clone_id"), payload)
                else:
                    logger.warning("[dthings] clone %s stats post failed: HTTP %s %s", c.get("clone_id"), status, text)
            except Exception:
                logger.exception("[dthings] clone %s stats sweep failed", c.get("clone_id"))
            await asyncio.sleep(2)   # dsc.sh allows 30 requests/min per token, and each clone has its own
        return posted

    async def push_commands(self) -> bool:
        raw = [c.to_dict(self.bot.tree) for c in self.bot.tree.get_commands()]
        payload = build_commands_payload(raw, config.DTHINGS_HIDE_COMMANDS)
        if not payload:
            return False
        status, text = await self._post("/commands", {"commands": payload})
        if 200 <= status < 300:
            logger.info("[dthings] pushed %d commands (hid %d)", len(payload), len(raw) - len(payload))
            return True
        logger.warning("[dthings] command push failed: HTTP %s %s", status, text)
        return False

    async def _debounced_post(self):
        try:
            await asyncio.sleep(EVENT_POST_DEBOUNCE_SECONDS)
            await self.post_stats()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[dthings] event-driven stats post failed")

    def _schedule_event_post(self):
        if not self.enabled or not self.bot.is_ready():
            return
        if self._event_post_task is None or self._event_post_task.done():
            self._event_post_task = asyncio.create_task(self._debounced_post())

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        self._schedule_event_post()

    @commands.Cog.listener()
    async def on_guild_remove(self, guild):
        self._schedule_event_post()

    @tasks.loop(minutes=30)
    async def _stats_loop(self):
        try:
            if not self.token:
                app_id = listing_tokens.bot_app_id(self.bot)
                self._db_token = await listing_tokens.load_token("dthings", app_id) if app_id else ""
            if not self.token:
                shared = await listing_tokens.load_all_tokens("dthings")   # one token covers every bot on the account
                if shared:
                    self._db_token = shared[0]
            if not self.token:
                # Main bot: ask every day until set. A clone is only asked now and then, since most clones aren't
                # on DiscordThings at all; once its owner pastes the token the main bot posts its count from the DB.
                hours = 24 * 30 if self._is_clone() else None
                if await listing_tokens.prompt_owner_for_token(self.bot, "dthings", cooldown_hours=hours):
                    logger.info("[dthings] no token — DM'd the owner a token prompt")
            if self._is_clone():
                return   # the main bot posts every clone's count from the DB (sweep_clones)
            if self.token:
                await self.post_stats()
            await self.sweep_clones()      # covers clones even while the main bot has no token of its own
            if self.token and not self._commands_pushed:
                self._commands_pushed = await self.push_commands()
        except Exception:
            logger.exception("[dthings] stats loop iteration failed")

    @_stats_loop.before_loop
    async def _before_stats_loop(self):
        await self.bot.wait_until_ready()


    @app_commands.command(name="vote", description="Vote for the bot on DiscordThings and claim a free XP boost")
    async def vote(self, interaction: discord.Interaction):
        url = getattr(config, "DTHINGS_VOTE_URL", "")
        if not url:
            await interaction.response.send_message("Voting isn't set up right now.", ephemeral=True)
            return
        text = (f"🗳️ **Vote for me on DiscordThings** and get a free **{config.TOPGG_VOTE_MULTIPLIER:g}x XP boost** "
                f"for {config.TOPGG_VOTE_HOURS:g} hours, in every server I'm in.\n"
                "Vote, then tap **I voted** and I'll check it.")
        await interaction.response.send_message(text, view=VoteClaimView(url), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(DthingsStatsCog(bot))

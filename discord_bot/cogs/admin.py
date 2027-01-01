"""
Bot-owner admin tools — Discord equivalent of the portable pieces of
handlers/admin_panel.py + handlers/admin_tools.py + handlers/admin_config.py.

Gated by DISCORD_CLONE_ADMIN_IDS (config.py), same convention as
clone_admin.py and ads_marketplace.py — this is the bot OWNER's toolkit,
not a per-guild admin's (that's what Manage Server-gated commands like
/createpremium and /automod already cover).

THREE THINGS FROM THE OLD ADMIN SURFACE DELIBERATELY NOT PORTED HERE, with
reasons rather than just dropped silently:

1. handlers/admin_remote.py (pick-a-group-from-a-list, run-a-command-there
   remotely). This existed because Telegram admin commands only work inside
   the chat they're typed in, so reaching a group you're not currently in
   needed a remote-dispatch UI. Discord slash commands have the same
   "runs where you type it" constraint, so the same gap exists in
   principle — but the fix isn't a straight port: it'd mean building a
   picker over every guild the bot is in and executing arbitrary other
   slash commands against a synthesized Interaction, which is a much bigger
   and riskier piece of infra than anything else in this pass. If you
   actually hit this need often, it's worth its own design pass rather
   than bolting on here.

2. handlers/admin_tools.py's cmd_addsponsor / handlers/admin_tools.py's
   cmd_registerme. addsponsor queued into the Telegram-only autopost cron
   table — superseded by /ad submit + /ad approve in ads_marketplace.py,
   which already reaches api/cron_discord_announcements.py's pattern.
   registerme doesn't have a Discord equivalent to port: a Telegram bot
   needs each group's admin to opt in because it can't otherwise enumerate
   "chats it's in" the way this needs; a discord.py bot already has
   self.guilds live from the gateway connection, so there's nothing to
   register — /admin stats below reads guild count directly.

3. admin_config.py's botstore/superbot GHS-priced field editor. Editing
   Telegram-specific commerce config (subscription price in GHS, referral
   coin rewards) isn't a Discord concern — Discord's equivalent knobs
   already live in /createpremium (per-guild price) and DISCORD_CLONE_FEE_GHS
   (config.py, clone_admin.py). Nothing left here to port.

/admin submissions reuses the SAME submissions table Telegram's
handler/submit.py + admin_panel.py used (global, not per-platform) — so
approving one here approves it everywhere this data is read from. No
Discord-side /submit command exists yet to create new ones (only
handlers/submit.py does, on the Telegram side) — this cog only reviews
what's already pending. Say the word if you want a Discord /submit too.

Same collision caveat as discover.py's categories: `users`/`submissions`
are keyed on a bare user_id int with no platform column.
"""

import csv
import io
import logging
from datetime import date, timezone

import discord
from discord import app_commands
from discord.ext import commands

from database import db, get_pool
from modules.superbot_adapter import get_global_stats
from config import DISCORD_CLONE_ADMIN_IDS
from discord_clone_service import build_invite_url

from modules import names as names_mod
logger = logging.getLogger(__name__)


def _is_bot_admin(user_id: int) -> bool:
    return user_id in DISCORD_CLONE_ADMIN_IDS


async def _deny(interaction: discord.Interaction):
    msg = "You're not authorized to use admin tools."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


class SubmissionReviewView(discord.ui.View):
    """One submission at a time, same flow as the old admin_panel.py
    (approve / reject-with-reason / skip), advancing through the pending
    queue rather than requiring the admin to re-run the command each time."""

    def __init__(self, cog: "AdminCog", submissions: list, index: int = 0):
        super().__init__(timeout=300)
        self.cog = cog
        self.submissions = submissions
        self.index = index

    @property
    def current(self) -> dict:
        return self.submissions[self.index]

    def embed(self) -> discord.Embed:
        s = self.current
        embed = discord.Embed(
            title=f"📤 Submission Review ({self.index + 1}/{len(self.submissions)})",
            description=s.get("synopsis") or "No description",
            color=discord.Color.orange(),
        )
        embed.add_field(name="Title", value=s.get("anime_name", "Unknown"))
        embed.add_field(name="Episodes", value=str(s.get("episodes", "?")))
        embed.add_field(name="Genres", value=s.get("genres") or "N/A", inline=False)
        embed.add_field(name="From user", value=str(s.get("user_id")))
        if s.get("image_url"):
            embed.set_thumbnail(url=s["image_url"])
        return embed

    async def _advance(self, interaction: discord.Interaction):
        self.index += 1
        if self.index >= len(self.submissions):
            await interaction.response.edit_message(
                content="✅ No more pending submissions.", embed=None, view=None
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="✅ Approve", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await db.approve_submission(self.current["submission_id"])
        await self._advance(interaction)

    @discord.ui.button(label="❌ Reject", style=discord.ButtonStyle.danger)
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RejectReasonModal(self, interaction.message))

    @discord.ui.button(label="⏭️ Skip", style=discord.ButtonStyle.secondary)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._advance(interaction)


class RejectReasonModal(discord.ui.Modal, title="Reject Submission"):
    reason = discord.ui.TextInput(label="Reason (shown in logs, not to the user)", required=False, max_length=200)

    def __init__(self, view: SubmissionReviewView, message: discord.Message):
        super().__init__()
        self.view = view
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await db.reject_submission(self.view.current["submission_id"], self.reason.value or "No reason given")
        self.view.index += 1
        if self.view.index >= len(self.view.submissions):
            await interaction.edit_original_response(content="✅ No more pending submissions.", embed=None, view=None)
            return
        await interaction.edit_original_response(embed=self.view.embed(), view=self.view)


class AdminCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    admin = app_commands.Group(name="admin", description="[Owner] Bot administration")
    tools = app_commands.Group(name="tools", description="[Owner] Music Pro and autopost content", parent=admin)

    async def _run_owner_tool(self, interaction: discord.Interaction, cog_name: str, method: str, *args):
        cog = self.bot.get_cog(cog_name)
        if interaction.user.id not in DISCORD_CLONE_ADMIN_IDS or cog is None:
            await interaction.response.send_message("This is owner-only.", ephemeral=True)
            return
        await getattr(cog, method)(interaction, *args)

    @tools.command(name="activate-pro", description="[Owner] Activate Music Pro after confirming payment")
    @app_commands.describe(server_id="Server to activate (default: this one)")
    async def tools_activate_pro(self, interaction: discord.Interaction, server_id: str = None):
        if server_id and not server_id.isdigit():
            await interaction.response.send_message("That isn't a server ID.", ephemeral=True)
            return
        await self._run_owner_tool(interaction, "MusicCog", "activate_pro", int(server_id) if server_id else None)

    @tools.command(name="autopost-add", description="[Owner] Add a post to the autopost rotation")
    async def tools_autopost_add(self, interaction: discord.Interaction, category: str, title: str, body: str,
                                 example_command: str = None):
        await self._run_owner_tool(interaction, "AutopostCog", "content_add", category, title, body, example_command)

    @tools.command(name="autopost-list", description="[Owner] List the autopost content library")
    async def tools_autopost_list(self, interaction: discord.Interaction):
        await self._run_owner_tool(interaction, "AutopostCog", "content_list")

    @tools.command(name="autopost-remove", description="[Owner] Remove a post from the autopost rotation")
    async def tools_autopost_remove(self, interaction: discord.Interaction, content_id: int):
        await self._run_owner_tool(interaction, "AutopostCog", "content_remove", content_id)

    @app_commands.command(name="invite", description="Get this bot's invite link, so you can add it to another server")
    async def invite(self, interaction: discord.Interaction):
        # self.bot.application_id is populated by discord.py from the
        # gateway IDENTIFY response — always the CURRENT running bot's own
        # application, so this is correct for the main bot AND for every
        # clone process (each clone runs bot.py with its own token, so its
        # application_id is naturally its own, never hardcoded anywhere).
        app_id = self.bot.application_id
        if app_id is None:
            await interaction.response.send_message(
                "Couldn't determine this bot's application ID yet — try again in a moment.", ephemeral=True
            )
            return
        url = build_invite_url(app_id)
        embed = discord.Embed(
            title="➕ Add me to your server",
            description=f"[Click here to invite]({url})",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Requests moderation, roles, and messaging permissions this bot's features need.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @admin.command(name="stats", description="[Owner] Bot-wide analytics")
    async def stats(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        pool = await get_pool()
        async with pool.acquire() as conn:
            total_ai_chat = await conn.fetchval("SELECT COUNT(*) FROM ai_chat_usage")
            total_ai_image = await conn.fetchval("SELECT COUNT(*) FROM ai_image_usage")
            pending_submissions = await conn.fetchval("SELECT COUNT(*) FROM submissions WHERE status = 'pending'")
            pending_ads = await conn.fetchval("SELECT COUNT(*) FROM ad_submissions WHERE status = 'pending'")

        global_stats = await get_global_stats()

        embed = discord.Embed(title="📈 Bot Analytics", color=discord.Color.blurple())
        embed.add_field(name="Servers", value=str(len(self.bot.guilds)), inline=True)
        embed.add_field(name="Tiered users", value=str(global_stats["total_users"]), inline=True)
        embed.add_field(
            name="Tier split",
            value=" / ".join(f"{k}: {v}" for k, v in global_stats["tier_distribution"].items()) or "n/a",
            inline=False,
        )
        embed.add_field(name="AI chat uses (all-time)", value=str(total_ai_chat), inline=True)
        embed.add_field(name="AI images (all-time)", value=str(total_ai_image), inline=True)
        embed.add_field(name="Pending anime submissions", value=str(pending_submissions), inline=True)
        embed.add_field(name="Pending ads", value=str(pending_ads), inline=True)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @admin.command(name="guilds", description="[Owner] List servers this bot is in, with join dates")
    async def guilds(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        clone_id = getattr(self.bot, "clone_id", None)
        rows = await db.list_discord_guilds(clone_id=clone_id)
        if not rows:
            await interaction.followup.send("Not in any servers yet.", ephemeral=True)
            return

        lines = []
        for r in rows:
            name = discord.utils.escape_markdown(discord.utils.escape_mentions(r['guild_name'] or 'Unknown'))
            # No backticks around the ID: inline code mixed with <t:..> timestamps rendered with the IDs
            # shoved to the end of the message and "()" left behind in the client.
            joined = r.get('joined_at')
            when = f"<t:{int(joined.timestamp())}:R>" if joined else "unknown"
            line = f"**{name}** · ID {r['guild_id']} · {r['member_count'] or '?'} members · joined {when}"
            line += f" · [invite]({r['invite_url']})" if r.get('invite_url') else " · no invite on file"
            lines.append(line[:1000])

        # Split on line boundaries so a long list never gets cut mid-link. Discord also caps ALL embeds in
        # one message at 6000 characters together, so every chunk goes out as its own message.
        chunks, cur = [], ""
        for line in lines:
            if cur and len(cur) + len(line) + 1 > 3800:
                chunks.append(cur)
                cur = ""
            cur = f"{cur}\n{line}" if cur else line
        chunks.append(cur)
        try:
            for n, chunk in enumerate(chunks, 1):
                embed = discord.Embed(
                    title=f"🏠 Servers ({len(rows)})" + (f" · {n}/{len(chunks)}" if len(chunks) > 1 else ""),
                    description=chunk, color=discord.Color.blurple())
                await interaction.followup.send(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.exception("[admin] /admin guilds could not send the server list")
            await interaction.followup.send("⚠️ Couldn't show the server list — see the bot log.", ephemeral=True)

    @admin.command(name="submissions", description="[Owner] Review pending anime submissions")
    async def submissions(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        pending = await db.get_pending_submissions()
        if not pending:
            await interaction.followup.send("✅ No pending submissions to review.", ephemeral=True)
            return
        view = SubmissionReviewView(self, pending, 0)
        await interaction.followup.send(embed=view.embed(), view=view, ephemeral=True)

    @admin.command(name="exportusers", description="[Owner] Export all user records as CSV")
    async def exportusers(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT user_id, username, first_name, tier, subscription_status, joined_date FROM users"
            )

        buf = io.StringIO()
        fieldnames = ["user_id", "username", "first_name", "tier", "subscription_status", "joined_date"]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(r))

        data = io.BytesIO(buf.getvalue().encode("utf-8"))
        filename = f"users_export_{date.today().isoformat()}.csv"
        await interaction.followup.send(
            content=f"📁 {len(rows)} user records exported.",
            file=discord.File(data, filename=filename),
            ephemeral=True,
        )

    @admin.command(name="envcheck", description="[Owner] Sanity-check required environment variables")
    async def envcheck(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        import os
        checks = {
            "DISCORD_BOT_TOKEN": bool(os.getenv("DISCORD_BOT_TOKEN")),
            "DATABASE_URL": bool(os.getenv("DATABASE_URL")),
            "GROQ_API_KEY": bool(os.getenv("GROQ_API_KEY")),
            "GROQ_API_KEY_BACKUP (optional)": bool(os.getenv("GROQ_API_KEY_BACKUP")),
            "GROQ_API_KEY_BACKUP2 (optional)": bool(os.getenv("GROQ_API_KEY_BACKUP2")),
            "GROQ_API_KEYS extra, comma-separated (optional)": bool(os.getenv("GROQ_API_KEYS")),
            "FAL_API_KEY or OPENAI_API_KEY": bool(os.getenv("FAL_API_KEY") or os.getenv("OPENAI_API_KEY")),
            "ENCRYPTION_KEY": bool(os.getenv("ENCRYPTION_KEY")),
        }
        embed = discord.Embed(title="Environment check", color=discord.Color.blurple())
        for name, ok in checks.items():
            embed.add_field(name=name, value="✅ set" if ok else "❌ missing", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @admin.command(name="aidebug", description="[Owner] Send a test prompt to Groq and show the real error if it fails")
    async def aidebug(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)
        from modules.ai_features import ai_chat, GROQ_API_KEY, GROQ_API_KEY_BACKUP
        result = await ai_chat(interaction.user.id, "Say 'ok' and nothing else.", kind="aidebug")
        embed = discord.Embed(
            title="AI debug",
            color=discord.Color.green() if result and not isinstance(result, dict) else discord.Color.red(),
        )
        embed.add_field(name="GROQ_API_KEY", value="✅ set" if GROQ_API_KEY else "❌ missing", inline=True)
        embed.add_field(name="GROQ_API_KEY_BACKUP", value="✅ set" if GROQ_API_KEY_BACKUP else "❌ missing", inline=True)
        embed.add_field(
            name="Result",
            value=(str(result)[:500] if result else "None (call failed — see error below)"),
            inline=False,
        )
        if ai_chat.last_error:
            embed.add_field(name="Last error", value=str(ai_chat.last_error)[:1000], inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── Revenue / subscriber / commission / clone tooling ────────────────
    # Discord equivalent of admin_panel.py's show_revenue_dashboard /
    # show_subscribers_list / show_commissions_tracking / show_bot_analytics
    # / show_clone_management. Built off REAL data (payment_logs via the
    # new db.get_revenue_by_type) rather than porting the Telegram
    # dashboard's hardcoded/placeholder numbers verbatim — see that file's
    # comments ("Commission data from Stripe payments", "Detailed analytics
    # coming soon!") for why those weren't worth porting as-is.

    # Every payment_type any Discord cog currently logs via db.log_payment —
    # add a new one here whenever a new paywall is built so it shows up in
    # /admin revenue automatically.
    _DISCORD_PAYMENT_TYPES = {
        "discord_clone": "Clone registrations",
        "discord_clone_monetization": "Clone monetization activations",
        "media_connect_subscription": "Media Connect subscriptions",
        "image_search_unlock": "Image search unlocks",
        "image_search_yandex": "Yandex direct-search subscriptions",
        "premium_group_join": "Premium group joins",
        "ai_store_topup": "AI Store credit top-ups",
        "ai_store_boost": "AI Store listing boosts",
        # These 7 were missing entirely — every one of them is a real
        # payment_type logged via UNLOCK_HANDLERS (payments_manual.py) but
        # never added here, so /admin revenue was silently undercounting:
        # completed_total/completed_count never included a single one of
        # these payments.
        "welcome_card_pack": "Welcome card pack",
        "ultra_welcome_pack": "Ultra welcome pack",
        "custom_role": "Custom role",
        "keep_clone": "Keep moved clone",
        "music_pro": "Music Pro activations",
        "xp_boost": "XP boosts",
        "level_pass": "Level Passes",
        "xp_boost_3": "XP boost 3-packs",
        "xp_boost_5": "XP boost 5-packs",
        "xp_server_boost": "XP server boost (24h)",
        "xp_server_boost_month": "XP server boost (1 month)",
        # Gumroad-sold types that were missing, so paid sales never showed here:
        "premium": "Premium subscriptions",
        "hardcore_roast": "Hardcore roast",
        "ad_placement": "Ad placements",
        "bot_builder": "Build Your Own Bot orders",
    }

    @admin.command(name="revenue", description="[Owner] Revenue dashboard across all paid features")
    async def revenue(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        rows = await db.get_revenue_by_type(list(self._DISCORD_PAYMENT_TYPES.keys()))
        by_type = {r["payment_type"]: r for r in rows}

        total = sum(r["completed_total"] for r in rows)
        total_count = sum(r["completed_count"] for r in rows)
        total_pending = sum(r["pending_count"] for r in rows)

        embed = discord.Embed(title="💰 Revenue Dashboard", color=discord.Color.green())
        embed.add_field(name="Total completed (GHS)", value=f"{total:g}", inline=True)
        embed.add_field(name="Completed payments", value=str(total_count), inline=True)
        embed.add_field(name="Pending checkouts", value=str(total_pending), inline=True)

        breakdown_lines = []
        for ptype, label in self._DISCORD_PAYMENT_TYPES.items():
            r = by_type.get(ptype)
            if not r or (r["completed_count"] == 0 and r["pending_count"] == 0):
                continue
            breakdown_lines.append(
                f"• **{label}** — GHS {r['completed_total']:g} ({r['completed_count']} paid"
                + (f", {r['pending_count']} pending" if r["pending_count"] else "") + ")"
            )
        embed.add_field(
            name="By feature",
            value="\n".join(breakdown_lines) if breakdown_lines else "No payments logged yet.",
            inline=False,
        )

        # Which servers paid. Name comes from discord_guilds; if that has none
        # (e.g. a clone's guild), try the live gateway cache, then fall back to the id.
        try:
            paid_servers = await db.get_paid_servers(list(self._DISCORD_PAYMENT_TYPES.keys()), limit=10)
        except Exception:
            logger.exception("[admin revenue] couldn't load paid servers")
            paid_servers = []
        if paid_servers:
            server_lines = []
            for srv in paid_servers:
                name = srv.get("guild_name")
                if not name:
                    live = interaction.client.get_guild(int(srv["guild_id"]))
                    name = live.name if live else f"Unknown server ({srv['guild_id']})"
                name = discord.utils.escape_markdown(name)[:40]
                server_lines.append(
                    f"• **{name}** — GHS {srv['completed_total']:g} ({srv['completed_count']} paid)"
                )
            value = "\n".join(server_lines)
            if len(value) > 1024:
                value = value[:1020] + "…"
            embed.add_field(name="Paid servers", value=value, inline=False)

        embed.set_footer(text="Excludes commission splits — see /admin commissions for that breakdown. Use /admin pending for per-checkout detail.")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @admin.command(name="paymentcheck", description="[Owner] Check payment health now: API, secrets, Gumroad token, paid-but-stuck sales")
    async def paymentcheck(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)
        from modules import payment_watch
        try:
            _issues, text, _send = await payment_watch.run_check(force=True)
        except Exception:
            logger.exception("[payment-watch] manual check failed")
            text = "⚠️ The payment check itself failed. Look at the bot logs."
        await interaction.followup.send(text, ephemeral=True)

    @admin.command(name="pending", description="[Owner] List individual pending checkouts, not just the count")
    async def pending(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        rows = await db.get_pending_payments(list(self._DISCORD_PAYMENT_TYPES.keys()), limit=15)
        if not rows:
            await interaction.followup.send("No pending checkouts.", ephemeral=True)
            return

        lines = []
        buyer_names = await names_mod.resolve(self.bot, [r["user_id"] for r in rows])
        for r in rows:
            label = self._DISCORD_PAYMENT_TYPES.get(r["payment_type"], r["payment_type"])
            age = discord.utils.format_dt(r["created_date"].replace(tzinfo=timezone.utc), style="R") \
                if r["created_date"] else "unknown"
            guild_part = f" in <#{r['chat_id']}>" if r["chat_id"] else ""
            lines.append(f"• **{label}** — GHS {r['amount']:g} — {names_mod.label(r['user_id'], buyer_names)}{guild_part} — {age}")

        embed = discord.Embed(
            title="⏳ Pending Checkouts",
            description="\n".join(lines),
            color=discord.Color.orange(),
        )
        embed.set_footer(text=f"Showing up to 15 most recent. Total pending count is in /admin revenue.")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @admin.command(name="subscribers", description="[Owner] List active Media Connect + premium-group subscribers")
    async def subscribers(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        pool = await get_pool()
        async with pool.acquire() as conn:
            mc_rows = await conn.fetch(
                "SELECT user_id, expires_at FROM media_connect_subscriptions "
                "WHERE status = 'active' AND expires_at > NOW() ORDER BY expires_at ASC LIMIT 10"
            )
            mc_total = await conn.fetchval(
                "SELECT COUNT(*) FROM media_connect_subscriptions WHERE status = 'active' AND expires_at > NOW()"
            )
            pg_total = await conn.fetchval(
                "SELECT COUNT(*) FROM payment_logs WHERE payment_type = 'premium_group_join' AND status = 'completed'"
            )

        embed = discord.Embed(title="👥 Active Subscribers", color=discord.Color.blurple())
        embed.add_field(name="Media Connect (active)", value=str(mc_total or 0), inline=True)
        embed.add_field(name="Premium group joins (all-time)", value=str(pg_total or 0), inline=True)
        if mc_rows:
            sub_names = await names_mod.resolve(self.bot, [r["user_id"] for r in mc_rows])
            lines = "\n".join(f"• {names_mod.label(r['user_id'], sub_names)} — expires {r['expires_at'].strftime('%Y-%m-%d')}" for r in mc_rows)
            embed.add_field(name="Next 10 Media Connect renewals", value=lines, inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @admin.command(name="commissions", description="[Owner] Commission split for monetized clone bots")
    async def commissions(self, interaction: discord.Interaction):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer(ephemeral=True)

        pool = await get_pool()
        async with pool.acquire() as conn:
            active_monetized = await conn.fetchval(
                "SELECT COUNT(*) FROM discord_clone_monetization_subscriptions "
                "WHERE status = 'active' AND expires_at > NOW()"
            )
            main_routed = await conn.fetchval(
                """
                SELECT COUNT(*) FROM discord_cloned_bots dc
                LEFT JOIN discord_clone_monetization_subscriptions ms ON ms.clone_id = dc.clone_id
                WHERE dc.status = 'active'
                  AND (ms.clone_id IS NULL OR ms.status != 'active' OR ms.expires_at <= NOW())
                """
            )
            own_key_routed = await conn.fetchval(
                "SELECT COUNT(*) FROM discord_cloned_bots WHERE status = 'active' "
                "AND custom_data->>'payment_provider' = 'paystack'"
            )

        embed = discord.Embed(title="💳 Commission Tracking", color=discord.Color.gold())
        embed.description = (
            "Clones **not** monetized (or that haven't connected their own key) route payments through "
            "the main bot's Paystack account — those are the ones the main bot actually collects a cut of. "
            "Clones with their own connected key keep 100% themselves."
        )
        embed.add_field(name="Active monetization subscriptions", value=str(active_monetized or 0), inline=True)
        embed.add_field(name="Clones routed through main account", value=str(main_routed or 0), inline=True)
        embed.add_field(name="Clones on their own Paystack key", value=str(own_key_routed or 0), inline=True)
        embed.set_footer(text="Use /admin revenue for the actual GHS totals moving through the main account.")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @admin.command(name="clones", description="[Owner] Manage active Discord bot clones")
    async def clones(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        clones = await db.list_active_discord_clones()
        if not clones:
            await interaction.followup.send("No active Discord clones right now.", ephemeral=True)
            return
        view = CloneManagementView(self.bot, clones)
        embed = await view.embed()
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class CloneManagementView(discord.ui.View):
    """One-clone-at-a-time wizard for /admin clones — Discord equivalent of
    admin_panel.py's show_clone_management + handle_deactivate_clone, but
    paged instead of a flat list so each card has room for the clone's live
    avatar/name (pulled fresh via fetch_user, since the row only has
    bot_username as of whenever it last registered/relinked) plus its
    current server count (get_discord_guild_count) — neither of which fit
    in the old one-line-per-clone embed.

    Prev/Next just move the index and re-render; Deactivate removes the
    current clone from the in-memory list (no re-query) and re-renders in
    place, same "no need to re-run /admin clones" goal as before."""

    def __init__(self, bot: commands.Bot, clones: list, index: int = 0):
        super().__init__(timeout=300)
        self.bot = bot
        self.clones = clones
        self.index = index
        self._update_buttons()

    @property
    def current(self) -> dict:
        return self.clones[self.index]

    def _update_buttons(self):
        self.prev_button.disabled = self.index <= 0
        self.next_button.disabled = self.index >= len(self.clones) - 1
        self.deactivate_button.label = f"🛑 Deactivate #{self.current['clone_id']}"

    async def embed(self) -> discord.Embed:
        c = self.current
        embed = discord.Embed(
            title=f"🤖 Manage Clones ({self.index + 1}/{len(self.clones)} active)",
            color=discord.Color.blurple(),
        )

        # Live lookup rather than trusting the stored bot_username, so a
        # clone owner who's since renamed/re-avatared their bot's Discord
        # application shows up as it actually looks right now.
        display_name = c.get("bot_username") or "(no username on file)"
        avatar_url = None
        bot_user_id = c.get("bot_user_id")
        if bot_user_id:
            try:
                user = self.bot.get_user(bot_user_id) or await self.bot.fetch_user(bot_user_id)
                display_name = str(user)
                avatar_url = user.display_avatar.url
            except discord.HTTPException:
                pass  # fall back to the stored username, no avatar

        server_count = await db.get_discord_guild_count(c["clone_id"])

        embed.add_field(name="Clone", value=f"`#{c['clone_id']}`", inline=True)
        embed.add_field(name="Current name", value=f"@{display_name}", inline=True)
        embed.add_field(name="Servers", value=str(server_count), inline=True)
        owner_names = await names_mod.resolve(self.bot, [c["owner_id"]])
        embed.add_field(name="Owner", value=names_mod.label(c["owner_id"], owner_names), inline=False)
        if avatar_url:
            embed.set_thumbnail(url=avatar_url)
        return embed

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        self.index -= 1
        self._update_buttons()
        await interaction.response.edit_message(embed=await self.embed(), view=self)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        self.index += 1
        self._update_buttons()
        await interaction.response.edit_message(embed=await self.embed(), view=self)

    @discord.ui.button(label="🛑 Deactivate", style=discord.ButtonStyle.danger)
    async def deactivate_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _is_bot_admin(interaction.user.id):
            await _deny(interaction)
            return
        await interaction.response.defer()
        await db.set_discord_clone_status(self.current["clone_id"], "inactive")
        del self.clones[self.index]
        if not self.clones:
            await interaction.edit_original_response(content="No active clones left.", embed=None, view=None)
            return
        if self.index >= len(self.clones):
            self.index = len(self.clones) - 1
        self._update_buttons()
        await interaction.edit_original_response(embed=await self.embed(), view=self)


async def setup(bot: commands.Bot):
    await bot.add_cog(AdminCog(bot))

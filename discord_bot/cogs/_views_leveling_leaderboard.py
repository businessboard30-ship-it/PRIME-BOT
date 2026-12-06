# path: discord_bot/cogs/_views_leveling_leaderboard.py

"""
Components-v2 replacement for the old Pillow-rendered leaderboard image
(see discord_bot/cogs/leveling.py's old _build_leaderboard_payload, which
did an aiohttp avatar fetch per member + a PIL render on every single
/leaderboard call and every autopost tick). This builds a live LayoutView/Container instead — no image render.
Avatars/names/role colors come from Discord's local cache when a member
is already resolvable there; when they're not (a large guild without
member-intent chunking, mainly) build_leaderboard_view batch-resolves the
whole page in one gateway query_members round-trip before rendering
(_bulk_cache_members) — see its docstring for why an earlier
asyncio.gather-only fix here wasn't enough on its own (gather doesn't
escape Discord's per-guild REST rate limit on fetch_member).

Two tabs, switched with a dropdown (StringSelect can't be a Section
accessory in Components v2, so it lives in its own ActionRow — same
pattern as _views_leveling_wizard.py's rate/announce/card selects):

  - "local"  — this guild's discord_xp rows only (clone_id-scoped, same
    as the original /leaderboard).
  - "global" — total_xp summed per user across EVERY guild and clone this
    bot (and all its clones) run in. Deliberately account-wide, not
    clone-scoped — see database.py's get_global_xp_leaderboard docstring.

Every control (mode select, prev/next/top, My Rank) is a persistent
DynamicItem, same restart-proof pattern as every other view in this
codebase (see _views_leveling_boost.py's BoostXPButton), because the
daily leaderboard autopost message needs to keep working after a
redeploy, not just for the lifetime of one /leaderboard invocation.

"Your Current Stats" reflects whoever most recently interacted with the
message (My Rank / a page turn / the initial /leaderboard invoker) — a
shared message has no single fixed "viewer", so this is the same
last-actor-wins tradeoff other shared/persistent panels in this codebase
already make (e.g. the wizard messages). The very first render (right
after /leaderboard or an autopost) has no clicker yet — autopost has none
at all, so that panel starts blank ("no stats yet, tap My Rank") until
someone clicks.

Per-entry accessory: a boosted user gets a small disabled button reading
their exact multiplier (e.g. "⚡ 2.0x active") instead of an avatar
thumbnail — that's the "own allocated button with a description of the
exact multiplier" a boosted entry gets that a non-boosted one doesn't.
Non-boosted entries get a Thumbnail(avatar) when the member/user object is
resolvable, or a plain disabled rank-number button as a last-resort
accessory (a Section always needs exactly one).
"""

import asyncio
import logging
import math
import re

import discord

from database import db
from modules import leveling
from discord_bot.cogs._views_leveling_boost import BoostXPButton
from discord_bot.cogs._views_leveling_wallet import build_boost_wallet_row, BuyBoostSelect

logger = logging.getLogger(__name__)

PAGE_SIZE = 10
MODES = ("local", "global")


def _clone_part(clone_id) -> str:
    return "-" if clone_id is None else str(clone_id)


def _clone_from(part: str):
    return None if part == "-" else int(part)


def _medal_or_rank(rank: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"**{rank}.**")


async def _resolve_display(bot, guild, mode: str, user_id: int):
    """Returns (display_name, avatar_url, role_name, role_color) — role
    info only ever populated in local mode (global has no single guild's
    roles to show). Assumes the caller has already batch-resolved
    uncached members for the whole page via _bulk_cache_members below —
    this only hits the REST fetch_member/fetch_user fallback for a user
    that batch resolution itself couldn't find (they left every mutual
    server, or the account no longer exists), which should be rare."""
    member = guild.get_member(user_id) if (mode == "local" and guild) else None
    if member is None and mode == "local" and guild is not None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            member = None
    user = member or bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            user = None
    if user is None:
        return f"User {user_id}", None, None, None
    name = member.display_name if member else user.display_name
    avatar_url = str(user.display_avatar.replace(size=64).url)
    role_name = role_color = None
    if member is not None and member.top_role.name != "@everyone":
        role_name = member.top_role.name
        if member.top_role.color.value:
            role_color = str(member.top_role.color)
    return name, avatar_url, role_name, role_color


async def _bulk_cache_members(bot, guild, mode: str, user_ids: list[int]):
    """Resolves every not-yet-cached member of the page in ONE gateway
    round-trip instead of leaving _resolve_display to hit fetch_member
    per row.

    The earlier fix (asyncio.gather over the per-row _resolve_display
    calls) cut the WALL-CLOCK wait to the slowest single lookup, but it
    didn't touch the actual bottleneck: fetch_member is a REST call, and
    Discord rate-limits that route to roughly 1 request/second PER GUILD
    regardless of how many the bot fires "concurrently" — discord.py's
    own rate limiter queues them on the same bucket. A page with most of
    its 10 rows uncached (typical on a large guild without member-intent
    chunking) still took several seconds, just hidden behind gather
    instead of a visible loop. That's the "still slow" people kept
    hitting.

    guild.query_members(user_ids=...) asks for specific members over the
    gateway (needs the privileged members intent, already enabled in
    bot.py) and returns all of them in a single round-trip, caching them
    as it goes — so guild.get_member() picks them up afterward and
    _resolve_display's fetch_member fallback is only ever hit for a user
    batch-resolution itself couldn't find (they left, etc.), not for
    every merely-uncached row."""
    if mode != "local" or guild is None:
        return
    uncached = [uid for uid in user_ids if guild.get_member(uid) is None]
    if not uncached:
        return
    try:
        await guild.query_members(user_ids=uncached, cache=True)
    except discord.HTTPException:
        # Best-effort — _resolve_display's per-row fetch_member fallback
        # still covers anyone this didn't manage to resolve.
        pass


async def _safe_voters(user_ids: list) -> set:
    """Which of these users have an active Top.gg vote boost. Best-effort: a
    failed lookup (e.g. table not migrated yet) must never break the
    leaderboard, so it degrades to "no voters"."""
    try:
        return await db.get_active_topgg_voters(user_ids)
    except Exception:
        logger.warning("[topgg] voter lookup failed for leaderboard", exc_info=True)
        return set()


async def _format_stats_text(rank_row, name: str) -> str:
    """Pure formatter — no I/O. Split out of the old _stats_lines so the
    rank DB query and the name resolution can be pipelined through the
    same bulk-cache + gather flow as everything else instead of each
    doing its own separate, racing lookup (see build_leaderboard_view)."""
    if rank_row is None or rank_row.get("total_xp") is None:
        return None
    rank = rank_row["rank"]
    total_players = rank_row["total_players"] or 1
    pct = round((rank / total_players) * 100, 1)
    return (
        f"**Your Current Stats**\n"
        f"User: {name}\n"
        f"Rank: #{rank} (Top {pct}%)\n"
        f"XP: {rank_row['total_xp']}"
    )


def _dashboard_link_button(clone_id, mode: str, guild_id=None):
    """Link button to the web dashboard.

    Main bot: the member pages (global mode -> the global leaderboard page, local -> My rank).
    Clone bots: the member pages show main-bot data only, so a clone's button opens that clone's server
    dashboard instead (#/c/<clone_id>/g/<guild_id>, same link /dashboard gives). No button only when no
    dashboard URL is configured."""
    import config as _cfg
    if not _cfg.DASH_PAGES_URL:
        return None
    if clone_id is not None:
        if not guild_id:
            return None
        from utils.dash_links import dashboard_url
        url = dashboard_url(guild_id, clone_id)
    else:
        page = "/me/leaderboard" if mode == "global" else "/me/rank"
        url = f"{_cfg.DASH_PAGES_URL}/#{page}"
    return discord.ui.Button(label="Dashboard", emoji="📈", style=discord.ButtonStyle.link, url=url)


async def build_leaderboard_view(bot, guild: discord.Guild, clone_id, mode: str = "local",
                                  page: int = 0, stats_for_user_id=None) -> "discord.ui.LayoutView | None":
    """Shared builder for /leaderboard, the daily autopost loop, and every
    button/select callback below — exactly one place assembles the
    Container so all three stay in sync. Returns None only when there's
    truly nothing to show yet (no XP anywhere in scope)."""
    # Kicked off immediately and only awaited right before it's needed at
    # the bottom of the function — it doesn't depend on anything else
    # computed here, so there's no reason for it to sit at the end of a
    # sequential chain of DB round-trips.
    premium_task = asyncio.create_task(db.is_guild_premium_active(guild.id, clone_id))
    # The server's own branding (accent colour, what they call "level"); {} when none, never raises.
    from modules import guild_brand
    _brand = await guild_brand.get(guild.id, clone_id)
    _accent = await guild_brand.accent_color(guild.id, clone_id, discord.Color.blurple())
    _level_word = guild_brand.level_word(_brand).title()

    # Count + rows used to be two sequential DB round-trips before either
    # even started — get_xp_leaderboard_page/get_global_xp_leaderboard_page
    # return both together via a COUNT(*) OVER() window function in one
    # trip. That matters most on a small guild like this one, where the
    # actual query time is tiny and the fixed per-round-trip latency to
    # Supabase is most of what you're waiting on.
    raw_offset = max(0, page) * PAGE_SIZE
    if mode == "local":
        rows, total = await db.get_xp_leaderboard_page(guild.id, limit=PAGE_SIZE, clone_id=clone_id, offset=raw_offset)
    else:
        rows, total = await db.get_global_xp_leaderboard_page(limit=PAGE_SIZE, offset=raw_offset)

    if not total:
        premium_task.cancel()
        return None

    total_pages = max(1, math.ceil(total / PAGE_SIZE))
    page = max(0, min(page, total_pages - 1))
    offset = page * PAGE_SIZE

    if offset != raw_offset:
        # Only hit when the requested page was actually out of range (a
        # stale page number, e.g. someone's XP pushed the row they were
        # on onto an earlier page between clicks) — pays one extra
        # round-trip, but only in that rare case, not on every render.
        if mode == "local":
            rows, total = await db.get_xp_leaderboard_page(guild.id, limit=PAGE_SIZE, clone_id=clone_id, offset=offset)
        else:
            rows, total = await db.get_global_xp_leaderboard_page(limit=PAGE_SIZE, offset=offset)
        total_pages = max(1, math.ceil(total / PAGE_SIZE))

    user_ids = [r["user_id"] for r in rows]
    if mode == "local":
        # These three only depend on user_ids, not on each other — they
        # were previously awaited one at a time (boosts, THEN clan_seats,
        # THEN leader_links), each paying its own round-trip latency in
        # series. Firing them together cuts that to the slowest single
        # one instead of the sum of all three.
        boosts, chief_seats, leader_links, voters = await asyncio.gather(
            db.get_active_xp_boosts_for_users(guild.id, user_ids, clone_id=clone_id),
            db.get_clan_seats(guild.id, clone_id=clone_id),
            db.get_leader_links_for_users(guild.id, user_ids, clone_id=clone_id),
            _safe_voters(user_ids),
        )
        # Chief seats are local-only (Option B, per-server exclusive seats
        # — see database.py's recompute_clan_chiefs). Build a user_id ->
        # clan_slug map once per render rather than per row.
        chief_by_user_id = {s["user_id"]: s["clan_slug"] for s in chief_seats if s["user_id"] is not None}
    else:
        boosts, voters = await asyncio.gather(
            db.get_active_global_boosts_for_users(user_ids),
            _safe_voters(user_ids),
        )
        chief_by_user_id = {}
        leader_links = {}
    # Top.gg voters get the same "⚡ Nx active" badge; like leveling.py, the
    # larger of paid/vote shows, never a product.
    if voters:
        import config as _tg_config
        for uid in voters:
            boosts[uid] = max(boosts.get(uid, 0.0), _tg_config.TOPGG_VOTE_MULTIPLIER)

    async def _assemble(max_badges: int, max_links: int):
        """Builds the whole message. Split out so a page that would blow
        Discord's 40-component ceiling can be rebuilt compact instead of
        raising ValueError at the user."""
        view = discord.ui.LayoutView(timeout=None)
        container = discord.ui.Container(accent_colour=_accent)

        mode_label = "Local" if mode == "local" else "Global"
        container.add_item(discord.ui.TextDisplay(
            f"### 📊 {mode_label} {_level_word} Leaderboard\nLeaderboard for user {_level_word.lower()}s."
        ))
        mode_row = discord.ui.ActionRow()
        mode_row.add_item(LeaderboardModeSelect(guild.id, clone_id, mode))
        container.add_item(mode_row)

        if mode == "local":
            if guild.icon:
                guild_section = discord.ui.Section(accessory=discord.ui.Thumbnail(guild.icon.url))
                guild_section.add_item(f"**Guild:** {guild.name}")
                container.add_item(guild_section)
            else:
                container.add_item(discord.ui.TextDisplay(f"**Guild:** {guild.name}"))
        else:
            container.add_item(discord.ui.TextDisplay("**Global** — across all servers this bot runs in"))

        container.add_item(discord.ui.Separator())

        stats_text = None
        stats_task = None
        if stats_for_user_id is not None:
            # Just the rank DB query now — no name resolution here (see
            # below), so this can run purely concurrently with everything
            # else with nothing left inside it that could race
            # _bulk_cache_members.
            if mode == "local":
                stats_task = asyncio.create_task(db.get_xp_rank(guild.id, stats_for_user_id, clone_id=clone_id))
            else:
                stats_task = asyncio.create_task(db.get_global_xp_rank(stats_for_user_id))

        # One gateway round-trip resolves every uncached row (+ the stats-line
        # user) at once — see _bulk_cache_members' docstring for why the
        # earlier asyncio.gather-only fix wasn't enough on its own.
        bulk_ids = [r["user_id"] for r in rows]
        needs_stats_display = stats_for_user_id is not None and stats_for_user_id not in bulk_ids
        if needs_stats_display:
            bulk_ids.append(stats_for_user_id)
        await _bulk_cache_members(bot, guild, mode, bulk_ids)

        # _resolve_display only hits a REST fetch_member/fetch_user fallback
        # now for whatever _bulk_cache_members above didn't resolve (left the
        # guild, etc.) — firing those via gather still helps for that
        # remainder, it's just no longer doing the heavy lifting. The
        # stats-panel user's name is resolved in this SAME gather (added to
        # the batch below) rather than via its own separate _resolve_display
        # call afterward — that separate call used to run concurrently with
        # _bulk_cache_members above as its own task, which meant it could hit
        # an uncached member and fire a redundant REST fetch_member before
        # bulk-caching had finished — the exact per-row REST fallback
        # _bulk_cache_members exists to avoid. Resolving it here instead,
        # strictly after the cache is warm, closes that race.
        display_ids = list(rows)
        if needs_stats_display:
            display_ids.append({"user_id": stats_for_user_id})
        display_results = await asyncio.gather(
            *[_resolve_display(bot, guild, mode, r["user_id"]) for r in display_ids]
        )
        display_by_user_id = {r["user_id"]: d for r, d in zip(display_ids, display_results)}

        if stats_task is not None:
            rank_row = await stats_task
            stats_name = (display_by_user_id[stats_for_user_id][0]
                          if stats_for_user_id in display_by_user_id else f"User {stats_for_user_id}")
            stats_text = await _format_stats_text(rank_row, stats_name)
        stats_section = discord.ui.Section(accessory=LeaderboardMyRankButton(guild.id, clone_id, mode, page))
        stats_section.add_item(stats_text or "**Your Current Stats**\nTap *My Rank* to see where you stand.")
        container.add_item(stats_section)
        container.add_item(discord.ui.Separator())

        rankings_section = discord.ui.Section(accessory=LeaderboardNavButton(guild.id, clone_id, mode, page, "top"))
        rankings_section.add_item("**Rankings**")
        container.add_item(rankings_section)

        link_row = discord.ui.ActionRow()
        MAX_BOOST_BADGES = max_badges   # real Section+button entries; each costs 3 components
        MAX_LEADER_LINKS = max_links   # link_row costs 1 (row) + N (buttons)
        ENTRY_DIVIDER = "\n-# ⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯\n"
        badge_budget = MAX_BOOST_BADGES
        chunk_lines = []

        def _flush_chunk():
            if chunk_lines:
                container.add_item(discord.ui.TextDisplay(ENTRY_DIVIDER.join(chunk_lines)))
                chunk_lines.clear()

        for i, row in enumerate(rows, start=offset + 1):
            name, avatar_url, role_name, _role_color = display_by_user_id[row["user_id"]]
            total_xp = row["total_xp"]
            level = row["level"] if mode == "local" else leveling.compute_level(total_xp)
            multiplier = boosts.get(row["user_id"])
            chief_clan = chief_by_user_id.get(row["user_id"])
            crown_prefix = f"👑 {chief_clan} " if chief_clan else ""
            line = f"{_medal_or_rank(i)} {crown_prefix}{name}\nLvl `{level}` — {total_xp} xp"

            if multiplier and badge_budget > 0:
                # Real Section + disabled button ("own allocated button with the
                # exact multiplier") — capped at MAX_BOOST_BADGES per page so a
                # page that happens to be mostly-boosted users can never push
                # this message over Discord's 40-component ceiling (see the
                # ValueError this replaced). Any boosted entries past the cap
                # still show their multiplier, just inline as text instead of a
                # standalone button — flush whatever plain-text chunk is
                # pending first so ordering on the page stays correct.
                _flush_chunk()
                badge_budget -= 1
                accessory = discord.ui.Button(
                    label=f"⚡ {multiplier:g}x active", style=discord.ButtonStyle.success,
                    disabled=True, custom_id=f"lvllb_badge:{row['user_id']}:{i}",
                )
                entry_section = discord.ui.Section(accessory=accessory)
                entry_section.add_item(line)
                container.add_item(entry_section)
                container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            else:
                if multiplier:
                    line += f" · ⚡ {multiplier:g}x active"
                chunk_lines.append(line)

            if mode == "local" and len(link_row.children) < MAX_LEADER_LINKS:
                link = leader_links.get(row["user_id"])
                if link and link["status"] == "approved":
                    link_row.add_item(discord.ui.Button(
                        label=f"#{i} · {name}'s server", style=discord.ButtonStyle.link, url=link["invite_url"]
                    ))

        _flush_chunk()

        total_line = f"-# Total players: {total}"
        import config as _vote_config
        if _vote_config.DTHINGS_VOTE_URL:
            # Markdown link inside the existing TextDisplay: zero extra components
            # (this message is already close to Discord's 40-component ceiling).
            total_line += (
                f"\n-# 🗳️ [Vote for us on DiscordThings]({_vote_config.DTHINGS_VOTE_URL}), then run `/vote` for a free "
                f"{_vote_config.TOPGG_VOTE_MULTIPLIER:g}x XP boost ({_vote_config.TOPGG_VOTE_HOURS:g}h)"
            )
        container.add_item(discord.ui.TextDisplay(total_line))
        container.add_item(discord.ui.Separator())

        nav_row = discord.ui.ActionRow()
        nav_row.add_item(LeaderboardNavButton(guild.id, clone_id, mode, page, "prev", disabled=(page <= 0)))
        nav_row.add_item(discord.ui.Button(label=f"{page + 1}/{total_pages}", style=discord.ButtonStyle.secondary,
                                            disabled=True, custom_id=f"lvllb_pageind:{guild.id}:{page}"))
        nav_row.add_item(LeaderboardNavButton(guild.id, clone_id, mode, page, "next", disabled=(page >= total_pages - 1)))
        container.add_item(nav_row)

        if link_row.children:
            container.add_item(link_row)

        container.add_item(discord.ui.Separator())
        try:
            is_prem = await premium_task
        except Exception:
            logger.warning("swallowed exception in build_leaderboard_view._assemble", exc_info=True)
            is_prem = False
        # XP controls (Boost XP, level-up pings, Clans, server boost) live in one tabbed wizard behind the "XP & Clans"
        # button. "My card" and "Gift" sit next to it; Gift is a Premium feature, so on other servers it opens the pay options.
        boost_row = discord.ui.ActionRow()
        boost_row.add_item(LeaderboardXPOptionsButton(guild.id, clone_id))
        boost_row.add_item(LeaderboardCardButton(guild.id, clone_id))
        boost_row.add_item(LeaderboardSettingsButton(guild.id, clone_id))
        boost_row.add_item(LeaderboardGiftButton(guild.id, clone_id))   # non-premium servers: tapping it opens the Premium pay options
        container.add_item(boost_row)

        # Go Premium footer — only show if guild isn't already premium.
        # premium_task was kicked off at the very top of this function, so by
        # the time we get here (after several DB round-trips + a gateway
        # query_members call) it's almost certainly already resolved — this
        # just collects the result instead of firing a brand-new query and
        # waiting on it cold.
        if not is_prem:
            import config as _config
            prem_row = discord.ui.ActionRow()
            prem_row.add_item(_LeaderboardGoPremiumButton(guild.id, clone_id))
            container.add_item(discord.ui.TextDisplay(          # no separator here: the page is at Discord's 40-component ceiling
                f"-# 💎 **Go Premium** — ${_config.PREMIUM_FEE_USD:g}/month unlocks every feature for this server."
            ))
            container.add_item(prem_row)

        view.add_item(container)
        return view

    try:
        return await _assemble(2, 3)
    except ValueError:
        logger.warning("[leaderboard] page over the component ceiling; rebuilding compact")
        return await _assemble(0, 1)


async def post_leaderboard_to_channel(bot, guild: discord.Guild, clone_id, channel_id) -> tuple:
    """The ONE place the daily XP leaderboard is posted — used by the autopost
    loop and the wizard's "Post it now" button, so a test post proves the real
    thing works. Never raises. Returns (ok, reason) where reason is a short,
    human-readable explanation when ok is False (it is shown to the admin and
    logged), or "" when the post went out."""
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel is None:
        return False, "I can't find the channel it should post in — pick one in the wizard."
    if not hasattr(channel, "send"):
        return False, f"{getattr(channel, 'mention', '#channel')} isn't a text channel I can post in."
    me = guild.me
    if me is not None:
        perms = channel.permissions_for(me)
        missing = [n for n, ok in (("View Channel", perms.view_channel), ("Send Messages", perms.send_messages)) if not ok]
        if missing:
            return False, f"I'm missing **{' and '.join(missing)}** in {channel.mention}."
    try:
        view = await build_leaderboard_view(bot, guild, clone_id, mode="local", page=0)
    except Exception:
        logger.exception("[leaderboard-autopost] couldn't build the leaderboard for guild %s", guild.id)
        return False, "I couldn't build the leaderboard (database problem). It will try again."
    if view is None:
        return False, "Nobody has earned XP yet, so there's nothing to post."
    try:
        await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        return False, f"Discord refused the post in {channel.mention} — check my channel permissions."
    except Exception:
        logger.exception("[leaderboard-autopost] send failed for guild %s channel %s", guild.id, channel_id)
        return False, "Discord rejected the post. It will try again."
    return True, ""


async def _rerender(interaction: discord.Interaction, guild_id: int, clone_id, mode: str, page: int):
    # Ack the interaction FIRST, before any slow work — build_leaderboard_view
    # does DB queries and can fall back to a member/user API fetch per
    # unresolved entry (_resolve_display), which can easily blow past
    # Discord's 3-second component-interaction ack window. Deferring
    # up front means we always have the full 15-minute followup window to
    # actually edit the message, instead of racing the build against the
    # ack deadline and getting "404 Unknown interaction" when it loses.
    if not interaction.response.is_done():
        await interaction.response.defer()

    guild = interaction.client.get_guild(guild_id) or interaction.guild
    view = await build_leaderboard_view(
        interaction.client, guild, clone_id, mode=mode, page=page, stats_for_user_id=interaction.user.id,
    )
    if view is None:
        await interaction.edit_original_response(content="No XP earned yet.", view=None)
        return
    await interaction.edit_original_response(view=view)


class LeaderboardModeSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"^lvllb_mode:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id, current_mode: str):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Select(
            placeholder=f"{'Local' if current_mode == 'local' else 'Global'} Level Leaderboard",
            min_values=1, max_values=1,
            custom_id=f"lvllb_mode:{guild_id}:{_clone_part(clone_id)}",
            options=[
                discord.SelectOption(label="Local Level Leaderboard", value="local",
                                      description="Just this server", default=(current_mode == "local")),
                discord.SelectOption(label="Global Level Leaderboard", value="global",
                                      description="Across every server", default=(current_mode == "global")),
            ],
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id = int(match.group(1))
        clone_id = _clone_from(match.group(2))
        return cls(guild_id, clone_id, "local")

    async def callback(self, interaction: discord.Interaction):
        new_mode = self.item.values[0]
        # Mode switch always resets to page 0 — a saved page number from
        # the other tab has no meaning once the underlying list changes.
        await _rerender(interaction, self.guild_id, self.clone_id, new_mode, 0)


class LeaderboardNavButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"^lvllb_nav:(\d+):(-|\d+):(local|global):(\d+):(prev|next|top)$"):
    def __init__(self, guild_id: int, clone_id, mode: str, page: int, action: str, disabled: bool = False):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.mode = mode
        self.page = page
        self.action = action
        labels = {"prev": "◀", "next": "▶", "top": "Top"}
        styles = {"prev": discord.ButtonStyle.secondary, "next": discord.ButtonStyle.secondary,
                  "top": discord.ButtonStyle.primary}
        super().__init__(discord.ui.Button(
            label=labels[action], style=styles[action], disabled=disabled,
            custom_id=f"lvllb_nav:{guild_id}:{_clone_part(clone_id)}:{mode}:{page}:{action}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id = int(match.group(1))
        clone_id = _clone_from(match.group(2))
        mode = match.group(3)
        page = int(match.group(4))
        action = match.group(5)
        return cls(guild_id, clone_id, mode, page, action)

    async def callback(self, interaction: discord.Interaction):
        if self.action == "top":
            new_page = 0
        elif self.action == "prev":
            new_page = self.page - 1
        else:
            new_page = self.page + 1
        await _rerender(interaction, self.guild_id, self.clone_id, self.mode, new_page)


class LeaderboardMyRankButton(discord.ui.DynamicItem[discord.ui.Button],
                               template=r"^lvllb_myrank:(\d+):(-|\d+):(local|global):(\d+)$"):
    def __init__(self, guild_id: int, clone_id, mode: str, page: int):
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.mode = mode
        self.page = page
        super().__init__(discord.ui.Button(
            label="My Rank", emoji="📊", style=discord.ButtonStyle.secondary,
            custom_id=f"lvllb_myrank:{guild_id}:{_clone_part(clone_id)}:{mode}:{page}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id = int(match.group(1))
        clone_id = _clone_from(match.group(2))
        mode = match.group(3)
        page = int(match.group(4))
        return cls(guild_id, clone_id, mode, page)

    async def callback(self, interaction: discord.Interaction):
        # Jump the page to wherever the clicker's own rank actually falls,
        # in whichever mode is currently active — not just re-render in
        # place, since "My Rank" implies "take me there".
        if self.mode == "local":
            rank_row = await db.get_xp_rank(self.guild_id, interaction.user.id, clone_id=self.clone_id)
        else:
            rank_row = await db.get_global_xp_rank(interaction.user.id)
        target_page = self.page
        if rank_row and rank_row.get("total_xp") is not None:
            target_page = (rank_row["rank"] - 1) // PAGE_SIZE
        await _rerender(interaction, self.guild_id, self.clone_id, self.mode, target_page)
        # Level Pass holders also get their own designed card (private, best effort).
        if rank_row and rank_row.get("total_xp") is not None:
            try:
                import io as _io
                from modules import leveling as _lv, level_card_design as _lcd
                p = _lv.xp_progress(int(rank_row["total_xp"]))
                png = await _lcd.render_member_card(db, interaction.user, p["level"], p["current_xp_in_level"],
                                                    p["xp_needed_for_next_level"], rank=rank_row["rank"],
                                                    clone_id=self.clone_id)
                if png:
                    await interaction.followup.send(file=discord.File(_io.BytesIO(png), filename=_lcd.file_name("rank", png)), ephemeral=True)
            except Exception:
                logger.warning("[leaderboard] couldn't send the custom rank card", exc_info=True)


class LeaderboardClansButton(discord.ui.DynamicItem[discord.ui.Button],
                              template=r"^lvllb_clans:(\d+):(-|\d+)$"):
    """Opens an ephemeral clan picker. This is a persistent DynamicItem
    like every other control on the leaderboard message (so it survives a
    redeploy), but the picker it opens is a brand-new ephemeral message —
    that one doesn't need to survive a restart, so ClanPickSelect below is
    a plain (non-Dynamic) Select."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Clans", emoji="🏰", style=discord.ButtonStyle.secondary,
            custom_id=f"lvllb_clans:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        # Old leaderboard messages still carry this button: it now opens the XP & Clans wizard on its Clans tab.
        from discord_bot.cogs._views_xp_wizard import open_xp_wizard
        await open_xp_wizard(interaction, self.guild_id, self.clone_id, tab="clans")


class LeaderboardPingButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"^lvllb_ping:(\d+):(-|\d+)$"):
    """Opens an ephemeral panel showing the member's current level-up ping
    setting (ON/OFF) with a button to flip it, so the shared leaderboard
    message never changes and checking never toggles."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Level-up pings", emoji="🔔", style=discord.ButtonStyle.secondary,
            custom_id=f"lvllb_ping:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            muted = interaction.user.id in await db.get_level_ping_muted(self.guild_id, [interaction.user.id])
        except Exception:
            logger.exception("[leveling] ping status lookup failed")
            await interaction.followup.send("Couldn't check your ping setting right now. Try again in a moment.", ephemeral=True)
            return
        await interaction.followup.send(view=build_ping_status_view(self.guild_id, muted), ephemeral=True)


class LeaderboardCardButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"^lvllb_card:(\d+):(-|\d+)$"):
    """Opens the private level-card designer (same as /levelcard). On the leaderboard page, next to XP & Clans."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="My card", emoji="🎨", style=discord.ButtonStyle.secondary,
            custom_id=f"lvllb_card:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_level_card import open_card_wizard
        await open_card_wizard(interaction)


class LeaderboardGiftButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"^lvllb_gift:(\d+):(-|\d+)$"):
    """Premium: owner gifts free levels / XP boosts."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Gift", emoji="🎁", style=discord.ButtonStyle.success,
            custom_id=f"lvllb_gift:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_premium_gift import open_gift_panel
        await open_gift_panel(interaction, self.clone_id)


class LeaderboardSettingsButton(discord.ui.DynamicItem[discord.ui.Button],
                                template=r"^lvllb_settings:(\d+):(-|\d+)$"):
    """Opens the Settings hub for whoever taps it: "Build your own bot" (everyone) and "XP admin" (checks Manage Server on tap, and
    non-premium servers get the Premium pay options instead, shared with /xp)."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Settings", emoji="⚙️", style=discord.ButtonStyle.secondary,
            custom_id=f"lvllb_settings:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_builder import open_settings_hub
        await open_settings_hub(interaction, self.clone_id)


class LeaderboardXPOptionsButton(discord.ui.DynamicItem[discord.ui.Button],
                                 template=r"^lvllb_xpopts:(\d+):(-|\d+)$"):
    """ONE entry for every XP-related control: opens the tabbed XP & Clans wizard (Boost XP, Pings, Clans, Server boost).
    The custom_id is unchanged, so leaderboard messages posted before the rename keep working."""
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="XP & Clans", emoji="⚡", style=discord.ButtonStyle.primary,
            custom_id=f"lvllb_xpopts:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), _clone_from(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_xp_wizard import open_xp_wizard
        await open_xp_wizard(interaction, self.guild_id, self.clone_id)


def _ping_status_text(muted: bool) -> str:
    if muted:
        return ("🔕 **Level-up pings are currently OFF.**\n"
                "Level-up announcements still appear, but I won't @ping you.")
    return ("🔔 **Level-up pings are currently ON.**\n"
            "I'll @ping you when you level up.")


def build_ping_status_view(guild_id: int, muted: bool) -> discord.ui.LayoutView:
    """Ephemeral panel opened by LeaderboardPingButton: the member's current ping state plus a
    button to flip it, so merely checking never changes it. Components V2, no timeout."""
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Color.dark_grey() if muted else discord.Color.green())
    box.add_item(discord.ui.TextDisplay(_ping_status_text(muted)))
    box.add_item(discord.ui.ActionRow(LevelPingToggleButton(guild_id, muted)))
    view.add_item(box)
    return view


class LevelPingToggleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^lvl_pingtoggle:(\d+)$"):
    """Flips the member's level-up ping setting. The guild is in the custom_id and the current
    state is read from the database on every click, so an old panel (or one from before a
    restart) always acts on, and shows, the real setting."""

    def __init__(self, guild_id: int, muted: bool = False):
        self.guild_id = guild_id
        super().__init__(discord.ui.Button(
            label="Turn pings ON" if muted else "Turn pings OFF",
            emoji="🔔" if muted else "🔕",
            style=discord.ButtonStyle.success if muted else discord.ButtonStyle.danger,
            custom_id=f"lvl_pingtoggle:{guild_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        muted = await db.toggle_level_ping_optout(self.guild_id, interaction.user.id)
        await interaction.response.edit_message(view=build_ping_status_view(self.guild_id, muted))


class LevelUpPingButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^lvlup_ping:(\d+):(\d+)$"):
    """Sits on the level-up message itself. Only the member who levelled up can press it; it flips their level-up
    ping opt-out (same setting as the leaderboard's 🔔 button) and answers privately, so the card never changes."""
    def __init__(self, guild_id: int, user_id: int, muted: bool = False):
        self.guild_id = guild_id
        self.user_id = user_id
        super().__init__(discord.ui.Button(
            label="Pings off" if not muted else "Pings on", emoji="🔕" if not muted else "🔔",
            style=discord.ButtonStyle.secondary, custom_id=f"lvlup_ping:{guild_id}:{user_id}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        return cls(int(match.group(1)), int(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                f"This button is for <@{self.user_id}>. You can use the 🔔 Level-up pings button on /leaderboard.",
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return
        await interaction.response.defer(ephemeral=True)
        try:
            muted = await db.toggle_level_ping_optout(self.guild_id, interaction.user.id)
        except Exception:
            logger.exception("[leveling] level-up ping toggle failed")
            await interaction.followup.send("Couldn't change your ping setting right now. Try again in a moment.", ephemeral=True)
            return
        await interaction.followup.send(_ping_status_text(muted) + "\nPress the button again any time to flip it.", ephemeral=True)


def level_up_ping_view(guild_id: int, user_id: int, muted: bool = False) -> "discord.ui.View":
    view = discord.ui.View(timeout=None)
    view.add_item(LevelUpPingButton(guild_id, user_id, muted))
    return view


class ClanPickSelect(discord.ui.Select):
    """One-off (non-persistent) select backing the Clans button's ephemeral
    picker — see LeaderboardClansButton for why this doesn't need to be a
    DynamicItem. Reuses leveling.py's _send_clan_members_page so this and
    /clan members can't drift apart."""
    def __init__(self, guild_id: int, clone_id):
        from modules.clan_cards import CLAN_CARDS
        self.guild_id = guild_id
        self.clone_id = clone_id
        options = [discord.SelectOption(label=label, value=filename) for filename, label, *_ in CLAN_CARDS]
        super().__init__(placeholder="Choose a clan…", options=options)

    async def callback(self, interaction: discord.Interaction):
        leveling_cog = interaction.client.get_cog("LevelingCog")
        if leveling_cog is None:
            await interaction.response.send_message("Clan lookup isn't available right now.", ephemeral=True)
            return
        await leveling_cog._send_clan_members_page(
            interaction, self.values[0], self.clone_id, page=0, edit=True,
        )


class _LeaderboardGoPremiumButton(discord.ui.DynamicItem[discord.ui.Button],
                                   template=r"^lvllb_goprem:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        import config as _config
        super().__init__(discord.ui.Button(
            label=f"Go Premium 💎 — ${_config.PREMIUM_FEE_USD:g}/month",
            style=discord.ButtonStyle.primary,
            custom_id=f"lvllb_goprem:{guild_id}:{_clone_part(clone_id)}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        clone_part = match.group(2)
        clone_id = None if clone_part == "-" else int(clone_part)
        return cls(int(match.group(1)), clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_premium import send_premium_pitch
        await interaction.response.defer(ephemeral=True)
        await send_premium_pitch(interaction, self.guild_id, self.clone_id)


DYNAMIC_ITEMS = (LeaderboardModeSelect, LeaderboardNavButton, LeaderboardMyRankButton,
                 LeaderboardClansButton, LeaderboardPingButton, _LeaderboardGoPremiumButton,
                 LeaderboardXPOptionsButton, LeaderboardCardButton, LeaderboardGiftButton, LeaderboardSettingsButton, LevelUpPingButton,
                 LevelPingToggleButton)

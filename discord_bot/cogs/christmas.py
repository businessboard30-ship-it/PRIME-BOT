"""Christmas season: /christmas advent (daily doors), xpevent (holiday XP event, Premium),
giveaway (gift-prize templates, Premium owner) and Secret Santa. All rewards are free grants."""
import json
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

import config
from database import db
from discord_bot.cogs._dm_support import GuildOnlyCog
from modules import christmas as xm
from modules import premium_gifts as pg

logger = logging.getLogger(__name__)


def _cid(bot):
    return getattr(bot, "clone_id", None)


async def _award_xp(guild_id: int, user_id: int, xp: int, clone_id, levels: int = 0):
    from modules.leveling import compute_level, xp_for_level
    row = await db.get_xp(guild_id, user_id, clone_id)
    total = int(row.get("total_xp") or 0)
    if levels:
        target = min(compute_level(total) + levels, pg.MAX_LEVEL)
        xp += max(0, xp_for_level(target) - total)
    await db.add_xp(guild_id, user_id, max(1, xp), compute_level(total + max(1, xp)), clone_id, count_nice=False)


class SantaButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^santa:(join|leave|draw):(\d+)$"):
    LABELS = {"join": ("Join", "🎅", discord.ButtonStyle.success), "leave": ("Leave", "🚪", discord.ButtonStyle.secondary),
              "draw": ("Draw names", "🎲", discord.ButtonStyle.primary)}

    def __init__(self, action: str, santa_id: int):
        self.action, self.santa_id = action, santa_id
        label, emoji, style = self.LABELS[action]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style,
                                           custom_id=f"santa:{action}:{santa_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match.group(1), int(match.group(2)))

    async def callback(self, interaction: discord.Interaction):
        pool = await _pool()
        async with pool.acquire() as conn:
            ev = await conn.fetchrow("SELECT * FROM discord_secret_santa WHERE id=$1", self.santa_id)
            if ev is None or ev["status"] != "open":
                return await interaction.response.send_message("This Secret Santa is closed.", ephemeral=True)
            if self.action == "join":
                n = await conn.fetchval("SELECT COUNT(*) FROM discord_secret_santa_members WHERE santa_id=$1", self.santa_id)
                if n >= xm.SANTA_MAX:
                    return await interaction.response.send_message("It's full.", ephemeral=True)
                await conn.execute("INSERT INTO discord_secret_santa_members (santa_id,user_id) VALUES ($1,$2) ON CONFLICT DO NOTHING",
                                   self.santa_id, interaction.user.id)
                return await interaction.response.send_message("🎅 You're in! Make sure your DMs are open for the draw.", ephemeral=True)
            if self.action == "leave":
                await conn.execute("DELETE FROM discord_secret_santa_members WHERE santa_id=$1 AND user_id=$2",
                                   self.santa_id, interaction.user.id)
                return await interaction.response.send_message("You left the Secret Santa.", ephemeral=True)
        # draw
        if interaction.user.id != ev["host_id"] and not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("Only the host or a server manager can draw.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await _draw(interaction, ev)


async def _pool():
    from database import get_pool
    return await get_pool()


async def _draw(interaction: discord.Interaction, ev):
    pool = await _pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            claimed = await conn.fetchval(
                "UPDATE discord_secret_santa SET status='drawn' WHERE id=$1 AND status='open' RETURNING id", ev["id"])
            if not claimed:
                return await interaction.followup.send("Already drawn.", ephemeral=True)
            ids = [r["user_id"] for r in await conn.fetch(
                "SELECT user_id FROM discord_secret_santa_members WHERE santa_id=$1", ev["id"])]
            if len(ids) < xm.SANTA_MIN:
                raise _TooFew()
            pairs = xm.derangement(ids)
            for giver, giftee in pairs.items():
                await conn.execute("UPDATE discord_secret_santa_members SET giftee_id=$3 WHERE santa_id=$1 AND user_id=$2",
                                   ev["id"], giver, giftee)
    guild = interaction.guild
    failed = []
    for giver, giftee in pairs.items():
        member = guild.get_member(giver)
        target = guild.get_member(giftee)
        try:
            await member.send(f"🎅 **Secret Santa in {guild.name}!** You're gifting **{target.display_name if target else giftee}**. Shh, keep it secret!")
        except Exception:
            failed.append(f"<@{giver}>")
    note = ""
    if ev["gift_json"]:
        g = json.loads(ev["gift_json"])
        ok_n = 0
        for uid in ids:
            m = guild.get_member(uid)
            if m:
                ok, _ = await pg.grant(guild, ev["host_id"], m, g["kind"], float(g["amount"]), int(g.get("days", 0)),
                                       clone_id=ev["clone_id"], source="giveaway")
                ok_n += 1 if ok else 0
        note = f"\n🎁 Everyone also got **{pg.label_for(g['kind'], g['amount'], g.get('days', 0))}** ({ok_n}/{len(ids)} granted)."
    ch = guild.get_channel(ev["channel_id"])
    if ch:
        await ch.send(f"🎄 Secret Santa names are drawn! **{len(ids)}** participants. Check your DMs.{note}"
                      + (f"\n-# ⚠️ Couldn't DM: {', '.join(failed)} — open DMs and ask the host to redraw." if failed else ""))
    await interaction.followup.send("Done — names drawn.", ephemeral=True)


class _TooFew(Exception):
    pass


class ChristmasCog(GuildOnlyCog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(SantaButton)

    group = app_commands.guild_only()(app_commands.Group(name="christmas", description="Christmas season features 🎄"))
    santa = app_commands.Group(name="santa", description="Secret Santa", parent=group)

    # ── advent ──
    @group.command(name="advent", description="Open today's advent calendar door (Dec 1-25)")
    async def advent(self, interaction: discord.Interaction):
        day = xm.advent_day()
        if day is None:
            return await interaction.response.send_message(
                "🎄 The advent calendar is open **December 1-25**. See you then!", ephemeral=True)
        gid, uid, cid = interaction.guild_id, interaction.user.id, _cid(self.bot)
        pool = await _pool()
        year = xm.today_utc().year
        async with pool.acquire() as conn:
            got = await conn.fetchval(
                """INSERT INTO discord_advent_claims (guild_id, clone_id, user_id, year, day)
                   VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING day""", gid, cid, uid, year, day)
        if got is None:
            return await interaction.response.send_message(
                f"🎁 You already opened door **{day}**. Come back tomorrow!", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        prize = xm.prize_for_day(day)
        try:
            await _award_xp(gid, uid, prize["xp"], cid, prize.get("levels", 0))
            if prize.get("boost"):
                m, d = prize["boost"]
                await db.activate_xp_boost(gid, uid, m, d, cid, stack=True)
        except Exception:
            logger.exception("advent award failed")
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM discord_advent_claims WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2 "
                                   "AND user_id=$3 AND year=$4 AND day=$5", gid, cid, uid, year, day)
            return await interaction.followup.send("Something went wrong — try the door again.", ephemeral=True)
        async with pool.acquire() as conn:
            opened = await conn.fetchval("SELECT COUNT(*) FROM discord_advent_claims WHERE guild_id=$1 AND "
                                         "clone_id IS NOT DISTINCT FROM $2 AND user_id=$3 AND year=$4", gid, cid, uid, year)
        await interaction.followup.send(
            f"🎄 **Door {day}** — {prize['label']}\n-# You've opened {opened}/25 doors this year. New door every day (UTC).",
            ephemeral=True)

    # ── Santa's Nice List ──
    @group.command(name="nicelist", description="Santa's Nice List: top XP earners this December")
    async def nicelist(self, interaction: discord.Interaction):
        year = xm.today_utc().year
        pool = await _pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT user_id, xp FROM discord_nice_list WHERE guild_id=$1 AND clone_id IS NOT DISTINCT FROM $2
                   AND year=$3 ORDER BY xp DESC LIMIT 10""", interaction.guild_id, _cid(self.bot), year)
        if not rows:
            return await interaction.response.send_message(
                "🎅 The Nice List is empty. Chat in December to get on it! (Counts chat XP only.)", ephemeral=True)
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> — **{r['xp']:,}** XP" for i, r in enumerate(rows)]
        embed = discord.Embed(title=f"🎅 Santa's Nice List {year}", description="\n".join(lines), color=discord.Color.red())
        embed.set_footer(text="December chat XP only. Gifts and advent prizes don't count.")
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    # ── holiday XP event ──
    @group.command(name="xpevent", description="Start a holiday XP event for the whole server (Premium)")
    @app_commands.describe(multiplier="XP multiplier, 1.5 to 5", hours="How long, 1 to 168 hours")
    async def xpevent(self, interaction: discord.Interaction, multiplier: app_commands.Range[float, 1.5, 5.0],
                      hours: app_commands.Range[int, 1, 168]):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("You need **Manage Server**.", ephemeral=True)
        cid = _cid(self.bot)
        if not await db.is_guild_premium_active(interaction.guild_id, cid):
            from discord_bot.cogs._views_premium import send_premium_pitch
            await interaction.response.defer(ephemeral=True)
            return await send_premium_pitch(interaction, interaction.guild_id, cid)
        await db.activate_guild_xp_boost(interaction.guild_id, float(multiplier), int(hours), cid)
        end = datetime.now(timezone.utc) + timedelta(hours=hours)
        await interaction.response.send_message(
            f"🎄 **Holiday XP event!** Everyone earns **{multiplier:g}x XP** until <t:{int(end.timestamp())}:f> (<t:{int(end.timestamp())}:R>). Happy holidays! ❄️")

    # ── giveaway templates ──
    @group.command(name="giveaway", description="Post a ready-made Christmas giveaway (Premium, server owner)")
    @app_commands.describe(template="Which giveaway", channel="Where to post it")
    @app_commands.choices(template=[app_commands.Choice(name=v[0], value=k) for k, v in xm.GIVEAWAY_TEMPLATES.items()])
    async def giveaway(self, interaction: discord.Interaction, template: app_commands.Choice[str],
                       channel: discord.TextChannel):
        cid = _cid(self.bot)
        if interaction.user.id != interaction.guild.owner_id:
            return await interaction.response.send_message("Gift-prize giveaways are started by the **server owner**.", ephemeral=True)
        if not await db.is_guild_premium_active(interaction.guild_id, cid):
            from discord_bot.cogs._views_premium import send_premium_pitch
            await interaction.response.defer(ephemeral=True)
            return await send_premium_pitch(interaction, interaction.guild_id, cid)
        title, winners, hours, preset = xm.GIVEAWAY_TEMPLATES[template.value]
        kind, amt, days = config.GIFT_GIVEAWAY_PRESETS[preset]
        prize = f"{title}: {pg.label_for(kind, amt, days)}"
        from discord_bot.cogs.giveaways import GiveawayEntryView, _giveaway_embed
        ends_at = datetime.now(timezone.utc) + timedelta(hours=hours)
        await interaction.response.defer(ephemeral=True)
        cog = self.bot.get_cog("GiveawayCog")
        try:
            posted = await channel.send(embed=_giveaway_embed(prize, winners, ends_at, interaction.user, 0,
                                                              color=discord.Color.red()),
                                        view=GiveawayEntryView(cog))
        except (discord.Forbidden, discord.HTTPException) as e:
            return await interaction.followup.send(f"Couldn't post there: {e}", ephemeral=True)
        await db.create_giveaway(interaction.guild_id, channel.id, posted.id, interaction.user.id, prize, winners, ends_at,
                                 clone_id=cid, prize_gift_json=json.dumps({"kind": kind, "amount": amt, "days": days}))
        await interaction.followup.send(f"🎉 Started in {channel.mention}. Winners are granted the prize automatically.", ephemeral=True)

    # ── Secret Santa ──
    @santa.command(name="open", description="Open Secret Santa signups in a channel")
    @app_commands.describe(channel="Where to post signups", gift="Optional free gift for every participant (Premium owner)")
    @app_commands.choices(gift=[app_commands.Choice(name=pg.label_for(k_, a_, d_), value=key)
                                for key, (k_, a_, d_) in config.GIFT_GIVEAWAY_PRESETS.items()][:25])
    async def santa_open(self, interaction: discord.Interaction, channel: discord.TextChannel,
                         gift: app_commands.Choice[str] = None):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("You need **Manage Server**.", ephemeral=True)
        cid = _cid(self.bot)
        gift_json = None
        if gift is not None:
            if interaction.user.id != interaction.guild.owner_id or not await db.is_guild_premium_active(interaction.guild_id, cid):
                return await interaction.response.send_message(
                    "A free gift for everyone needs a **Premium** server and the **server owner** to open it.", ephemeral=True)
            k, a, d = config.GIFT_GIVEAWAY_PRESETS[gift.value]
            gift_json = json.dumps({"kind": k, "amount": a, "days": d})
        pool = await _pool()
        async with pool.acquire() as conn:
            sid = await conn.fetchval(
                "INSERT INTO discord_secret_santa (guild_id, clone_id, channel_id, host_id, gift_json) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                interaction.guild_id, cid, channel.id, interaction.user.id, gift_json)
        view = discord.ui.View(timeout=None)
        for act in ("join", "leave", "draw"):
            view.add_item(SantaButton(act, sid))
        extra = f"\n🎁 Everyone who takes part also gets **{pg.label_for(k, a, d)}**." if gift_json else ""
        embed = discord.Embed(title="🎅 Secret Santa", color=discord.Color.red(), description=(
            f"Press **Join** to take part ({xm.SANTA_MIN}-{xm.SANTA_MAX} people). When the host draws names, "
            f"you'll get a DM with the person you're gifting. Keep it secret!{extra}"))
        try:
            msg = await channel.send(embed=embed, view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            return await interaction.response.send_message(f"Couldn't post there: {e}", ephemeral=True)
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discord_secret_santa SET message_id=$2 WHERE id=$1", sid, msg.id)
        await interaction.response.send_message(f"🎄 Signups open in {channel.mention}. Press **Draw names** there when ready.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ChristmasCog(bot))

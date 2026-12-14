# path: discord_bot/cogs/_views_premium_v2.py

"""Premium wizard (Components V2): what `/premium` and every "Go Premium" button open.

Replaces the old one-wall-of-text pitch followed by six loosely grouped plan buttons. Three pages in one
ephemeral message, edited in place:

  home     status, a clearly grouped plan picker (💎 Premium: monthly / yearly / lifetime / first-time offer,
           ✨ Plus: monthly / yearly), and two buttons to learn more. Tapping a plan goes straight to the
           pay card -- the same one tap as before, so organising the information did not add a step.
  perks    every perk, by category (dropdown), each with what Free / Premium / Plus get.
  compare  one table of every plain number (AI chat, scam checks, forms, music ...).

Nothing about payment changed: a plan button runs _views_premium._start_plan_checkout (or the 50% offer's
premium_discount.start_discount_checkout), which end in payments_manual.start_dual_mode_payment exactly
like before, so Gumroad / Paystack routing, Verify and the unlock handlers are untouched. What changed is
what the buyer sees on the way there:
  * the plan screen tells them, before they tap, which checkout they will get (and that the first-time offer
    is Gumroad-only), and
  * the pay card (see _views_premium._start_plan_checkout) is short enough that the pay buttons are on screen.

Every number shown comes from modules/premium_perks.py, which reads it from the code that enforces it.

The view is not persistent (like the plan picker it replaces): it is ephemeral and times out after
TIMEOUT_SECONDS, then says so instead of leaving dead buttons. The entry points that ARE persistent --
/premium, PremiumPitchButton, PremiumSubscribeButton -- are unchanged.
"""

import logging
from dataclasses import dataclass
from typing import Optional

import discord

import config
from database import db
from modules import premium_perks as pp

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 600
_ALL = "__all"          # the dropdown's "Overview" value
OFFER = "offer"         # not a payment_type: the 50% first-time Yearly offer (premium_discount.py)


# ── status ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PremiumStatus:
    active: bool = False
    lifetime: bool = False
    expires_ts: Optional[int] = None
    plus_ts: Optional[int] = None
    unknown: bool = False      # the lookup failed: show the plans anyway rather than an error
    is_trial: bool = False         # the active Premium is the free trial
    trial_available: bool = False  # this server has never had Premium: it can start its one free trial


async def load_status(guild_id: int, clone_id) -> PremiumStatus:
    from discord_bot.cogs._views_premium import _is_lifetime_expiry
    try:
        row = await db.get_guild_premium(guild_id, clone_id=clone_id)
        if not row or not await db.is_guild_premium_active(guild_id, clone_id):
            trial = False
            if config.PREMIUM_TRIAL_ENABLED and config.PREMIUM_TRIAL_DAYS > 0:
                trial = await db.premium_trial_available(guild_id)
            return PremiumStatus(trial_available=trial)
        plus_ts = None
        if row.get("plus_expires_at") and await db.is_guild_plus_active(guild_id, clone_id):
            plus_ts = int(row["plus_expires_at"].timestamp())
        return PremiumStatus(
            active=True, lifetime=_is_lifetime_expiry(row["expires_at"]),
            expires_ts=int(row["expires_at"].timestamp()), plus_ts=plus_ts,
            is_trial=bool(row.get("is_trial")),
        )
    except Exception:
        logger.exception("[premium] status lookup failed for guild %s", guild_id)
        return PremiumStatus(unknown=True)


def status_text(s: PremiumStatus) -> str:
    if s.unknown:
        return "Couldn't check this server's Premium status just now — you can still pick a plan below."
    if not s.active:
        if s.trial_available:
            return (f"Not active on this server yet — but you can try **everything free for "
                    f"{config.PREMIUM_TRIAL_DAYS} days**, no payment needed.")
        return "Not active on this server yet."
    if s.is_trial and not s.lifetime:
        return (f"🎁 **Your free Premium trial is running** until <t:{s.expires_ts}:D> (<t:{s.expires_ts}:R>). "
                "Pick a plan below to keep everything when it ends.")
    if s.lifetime:
        out = "♾️ **Lifetime Premium is active** on this server. Nothing more to pay, ever."
    else:
        out = (f"✅ **Premium is active** on this server until <t:{s.expires_ts}:D> (<t:{s.expires_ts}:R>). "
               "Renew below to add more time.")
    if s.plus_ts:
        out += f"\n✨ **Premium Plus is active** until <t:{s.plus_ts}:D> (<t:{s.plus_ts}:R>)."
    return out


def payment_hint(mode: str) -> str:
    """What the buyer is about to see, matching the admin's payment mode (db.get_payment_mode)."""
    if mode == "gumroad":
        return "-# 🌍 You'll pay with Gumroad (card / PayPal) — cancel anytime."
    if mode == "auto":
        return "-# 💳 Next you'll get a **Pay Now** button — tap it, then **Verify**."
    return ("-# 🌍 Global: Gumroad, cancel anytime · 🇬🇭 Ghana: Paystack, 30 days per payment — "
            "you pick on the next screen.")


async def _payment_mode(clone_id) -> str:
    try:
        return await db.get_payment_mode(clone_id)
    except Exception:
        logger.exception("[premium] payment-mode lookup failed")
        return "split"      # the documented default: both checkouts are offered


# ── compare table (pure) ─────────────────────────────────────────────────

def render_compare_table(rows) -> str:
    """Monospace Free / Prem / Plus table, narrow enough for a phone."""
    w = max(len(r[0]) for r in rows)
    head = f"{'':<{w}}  {'Free':>4}  {'Prem':>4}  {'Plus':>4}"
    body = [f"{label:<{w}}  {free:>4}  {prem:>4}  {plus:>4}" for label, free, prem, plus in rows]
    return "```\n" + "\n".join([head, *body]) + "\n```"


def perk_lines(perk: pp.Perk) -> list:
    """Two lines per perk: what it is, then what each tier gets."""
    tiers = f"Free: {perk.free or 'not included'} · 💎 Premium: {perk.premium or 'included'}"
    if perk.plus:
        tiers += f" · ✨ Plus: {perk.plus}"
    return [f"{perk.emoji} **{perk.title}** — {perk.blurb}", f"-# {tiers}"]


# ── the view ─────────────────────────────────────────────────────────────

def _premium_plans():
    pct = pp.yearly_savings_pct()
    return (
        ("premium", f"Monthly ${config.PREMIUM_FEE_USD:g}", discord.ButtonStyle.secondary, "🗓️"),
        ("premium_yearly", f"⭐ Yearly ${config.PREMIUM_YEARLY_FEE_USD:g} · -{pct}%", discord.ButtonStyle.primary, "💎"),
        ("premium_ten_year", f"10 Years ${config.PREMIUM_TEN_YEAR_FEE_USD:g}", discord.ButtonStyle.success, "🗓️"),
        ("premium_lifetime", f"Lifetime ${config.PREMIUM_LIFETIME_FEE_USD:g}", discord.ButtonStyle.secondary, "♾️"),
    )


def _plus_plans():
    return (
        ("premium_plus", f"Plus ${config.PREMIUM_PLUS_FEE_USD:g}/mo", discord.ButtonStyle.secondary, "✨"),
        ("premium_plus_yearly", f"Plus ${config.PREMIUM_PLUS_YEARLY_FEE_USD:g}/yr", discord.ButtonStyle.secondary, "✨"),
    )


class PremiumWizardView(discord.ui.LayoutView):
    def __init__(self, guild, clone_id, buyer_id: int, status: PremiumStatus, mode: str = "split",
                 page: str = "home", category: Optional[str] = None, bot_name: str = "Premium"):
        super().__init__(timeout=TIMEOUT_SECONDS)
        self.bot_name = bot_name     # the name of the bot the buyer is talking to (a clone shows its own name)
        self.guild = guild
        self.clone_id = clone_id
        self.buyer_id = buyer_id
        self.status = status
        self.mode = mode
        self.page = page
        self.category = category
        self.message = None          # the sent message, so on_timeout can retire it
        self._busy = False           # a checkout is being opened: ignore a second tap on a plan
        self.render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.buyer_id:
            await interaction.response.send_message(
                "This menu isn't for you — run **/premium** to open your own.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        self.clear_items()
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay("⌛ This menu timed out. Run **/premium** to pick a plan."),
            accent_colour=discord.Color.light_grey()))
        try:
            if self.message is not None:
                await self.message.edit(view=self)
        except Exception:
            logger.debug("[premium] couldn't retire the timed-out menu", exc_info=True)

    # ── rendering ──
    def render(self) -> None:
        self.clear_items()
        build = {"home": self._home, "perks": self._perks, "compare": self._compare, "report": self._report}[self.page]
        children, accent = build()
        self.add_item(discord.ui.Container(*children, accent_colour=accent))

    def _button(self, label, style, emoji, callback) -> discord.ui.Button:
        btn = discord.ui.Button(label=label, style=style, emoji=emoji)
        btn.callback = callback
        return btn

    def _row(self, *buttons) -> discord.ui.ActionRow:
        row = discord.ui.ActionRow()
        for b in buttons:
            row.add_item(b)
        return row

    def _plan_button(self, plan, label, style, emoji) -> discord.ui.Button:
        async def cb(interaction: discord.Interaction, _plan=plan):
            await self._checkout(interaction, _plan)
        return self._button(label, style, emoji, cb)

    def _home(self):
        import premium_discount as pd
        s = self.status
        T = discord.ui.TextDisplay
        kids = [T("\n".join([
            f"## 💎 {self.bot_name} Premium",
            status_text(s),
            *([] if s.lifetime else [pp.recommended_line()]),
            f"-# One plan covers the whole server · {len(pp.perks())} perks · ✨ Plus adds {pp.plus_extras()}",
        ]))]
        if s.trial_available:
            kids.append(self._row(self._button(f"Start free {config.PREMIUM_TRIAL_DAYS}-day trial",
                                               discord.ButtonStyle.success, "\U0001f381", self._start_trial)))
        if s.lifetime:
            kids.append(self._row(*(self._plan_button(*p) for p in _plus_plans())))
        else:
            kids.append(self._row(*(self._plan_button(*p) for p in _premium_plans())))
            kids.append(self._row(
                *(self._plan_button(*p) for p in _plus_plans()),
                self._plan_button(OFFER, f"50% off first year ${pd.discounted_usd():g}",
                                  discord.ButtonStyle.success, "🎟️")))
        info = [self._button("What's included", discord.ButtonStyle.secondary, "📋", self._to("perks")),
                self._button("Compare", discord.ButtonStyle.secondary, "⚖️", self._to("compare"))]
        if s.active:
            info.append(self._button("What Premium did", discord.ButtonStyle.secondary, "\U0001f4ca", self._to("report")))
        kids.append(self._row(*info))
        hint = payment_hint(self.mode)
        if not s.lifetime:
            hint = "-# 🎟️ First-time offer: Gumroad only (card / PayPal).\n" + hint
        kids.append(T(hint))
        return kids, discord.Color.gold()

    def _perks(self):
        T, S = discord.ui.TextDisplay, discord.ui.Separator
        cats = pp.CATEGORIES
        if self.category is None:
            lines = ["## 📋 What's included", "Everything Premium unlocks, by category. Free keeps the core of each feature.", ""]
            for c in cats:
                titles = " · ".join(p.title for p in pp.perks_in(c.key))
                lines.append(f"{c.emoji} **{c.label}** — {titles}")
            lines += ["", "-# Pick a category below to see what Free, Premium and Plus each get."]
        else:
            cat = pp.CATEGORY_BY_KEY[self.category]
            lines = [f"## {cat.emoji} {cat.label}"]
            for p in pp.perks_in(cat.key):
                lines += ["", *perk_lines(p)]

        select = discord.ui.Select(
            placeholder="Browse by category",
            options=[discord.SelectOption(label="Overview", value=_ALL, emoji="📋", default=self.category is None),
                     *(discord.SelectOption(label=c.label, value=c.key, emoji=c.emoji,
                                            description=f"{len(pp.perks_in(c.key))} perks",
                                            default=self.category == c.key) for c in cats)])

        async def pick(interaction: discord.Interaction):
            val = select.values[0]
            await self._show(interaction, "perks", None if val == _ALL else val)
        select.callback = pick
        row = discord.ui.ActionRow()
        row.add_item(select)
        return [T("\n".join(lines)), S(), row, self._nav("compare")], discord.Color.blurple()

    def _compare(self):
        T, S = discord.ui.TextDisplay, discord.ui.Separator
        only = " · ".join(pp.premium_only_titles())
        text = "\n".join([
            "## ⚖️ Free vs Premium vs Plus",
            render_compare_table(pp.limit_rows()),
            f"✅ **Premium & Plus only:** {only}",
            f"✨ **Plus adds:** {pp.plus_extras()}. Everything else is the same as Premium.",
            "-# Not included: clones & temporary XP boosts. The 🎟️ first-time offer is Gumroad only.",
            f"-# 💎 ${config.PREMIUM_FEE_USD:g}/month · ⭐ ${config.PREMIUM_YEARLY_FEE_USD:g}/year (recommended) · "
            f"${config.PREMIUM_TEN_YEAR_FEE_USD:g}/10 years · ${config.PREMIUM_LIFETIME_FEE_USD:g} lifetime   ✨ ${config.PREMIUM_PLUS_FEE_USD:g}/month · "
            f"${config.PREMIUM_PLUS_YEARLY_FEE_USD:g}/year",
        ])
        return [T(text), S(), self._nav("perks")], discord.Color.blurple()

    def _report(self):
        T, S = discord.ui.TextDisplay, discord.ui.Separator
        text = getattr(self, "report_text", "") or "Loading\u2026"
        return [T("## \U0001f4ca What Premium did\n" + text), S(),
                self._row(self._button("Back to plans", discord.ButtonStyle.success, "\U0001f4b3", self._to("home")))], discord.Color.gold()

    async def _start_trial(self, interaction: discord.Interaction) -> None:
        """Starts the server's one free trial. Needs Manage Server; the INSERT is guarded, so a double tap or a second
        admin can never grant a second trial."""
        if not (config.PREMIUM_TRIAL_ENABLED and config.PREMIUM_TRIAL_DAYS > 0):
            # Trials are switched off; an old Premium screen can still show the button, so refuse here too.
            await interaction.response.send_message("The free Premium trial is no longer available.", ephemeral=True)
            return
        perms = getattr(interaction.user, "guild_permissions", None)
        if not (perms and (perms.manage_guild or perms.administrator)):
            await interaction.response.send_message(
                "You need **Manage Server** to start this server's trial.", ephemeral=True)
            return
        if self._busy:
            await interaction.response.send_message("Starting your trial \u2014 one moment\u2026", ephemeral=True)
            return
        self._busy = True
        try:
            expires = await db.start_guild_premium_trial(
                self.guild.id, interaction.user.id, config.PREMIUM_TRIAL_DAYS, self.clone_id)
        except Exception:
            logger.exception("[premium] couldn't start the trial for guild %s", self.guild.id)
            self._busy = False
            await interaction.response.send_message("Couldn't start the trial just now \u2014 try again in a moment.",
                                                    ephemeral=True)
            return
        self._busy = False
        self.status = await load_status(self.guild.id, self.clone_id)
        self.render()
        await interaction.response.edit_message(view=self)
        if expires is None:
            await interaction.followup.send("This server has already used its free trial.", ephemeral=True)
            return
        logger.info("[premium] trial started for guild %s by %s", self.guild.id, interaction.user.id)
        await interaction.followup.send(
            f"\U0001f381 **Your free trial is on!** Every Premium feature is unlocked for {config.PREMIUM_TRIAL_DAYS} days. "
            "Nothing to cancel \u2014 it just ends, and I'll remind you before it does.", ephemeral=True)

    async def _show_report(self, interaction: discord.Interaction) -> None:
        from modules import premium_report as pr
        await interaction.response.defer()
        stats = await pr.gather(self.guild.id)
        text = pr.render(stats, is_trial=self.status.is_trial)
        extra = pr.worth_it_line(stats)
        self.report_text = text + ("\n" + extra if extra else "")
        self.page, self.category = "report", None
        self.render()
        await interaction.edit_original_response(view=self)

    def _nav(self, other: str) -> discord.ui.ActionRow:
        """Back to the plans (the one obvious next step) plus a hop to the sibling info page."""
        sibling = {"perks": ("What's included", "📋"), "compare": ("Compare plans", "⚖️")}[other]
        return self._row(
            self._button("Back to plans", discord.ButtonStyle.success, "💳", self._to("home")),
            self._button(sibling[0], discord.ButtonStyle.secondary, sibling[1], self._to(other)))

    # ── navigation ──
    def _to(self, page: str):
        async def cb(interaction: discord.Interaction):
            if page == "report":
                await self._show_report(interaction)
                return
            await self._show(interaction, page, None)
        return cb

    async def _show(self, interaction: discord.Interaction, page: str, category: Optional[str]) -> None:
        self.page, self.category = page, category
        self.render()
        await interaction.response.edit_message(view=self)

    # ── paying ──
    async def _checkout(self, interaction: discord.Interaction, plan: str) -> None:
        """Hands off to the existing checkout. Anything that goes wrong tells the buyer instead of leaving
        the 'thinking' spinner hanging."""
        if self._busy:
            await interaction.response.send_message("Opening your checkout — one moment…", ephemeral=True)
            return
        self._busy = True
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            if plan == OFFER:
                import premium_discount as pd
                if (await load_status(self.guild.id, self.clone_id)).lifetime:
                    await interaction.followup.send("♾️ This server already has **Lifetime Premium**.", ephemeral=True)
                    return
                await pd.start_discount_checkout(interaction, self.guild, self.clone_id)
            else:
                from discord_bot.cogs._views_premium import _start_plan_checkout
                await _start_plan_checkout(interaction, self.guild, self.clone_id, plan)
        except Exception:
            logger.exception("[premium] couldn't open checkout for plan %s in guild %s", plan, self.guild.id)
            try:
                await interaction.followup.send(
                    "Couldn't open the checkout just now — tap the plan again in a moment.", ephemeral=True)
            except Exception:
                logger.warning("swallowed exception in PremiumWizardView._checkout", exc_info=True)
                pass
        finally:
            self._busy = False


def bot_display_name(interaction) -> str:
    """The name of the bot that received this interaction. Every clone is its own Discord bot with its own name,
    so its Premium screen must say that name, never the main bot's."""
    user = getattr(getattr(interaction, "client", None), "user", None)
    name = (getattr(user, "display_name", None) or getattr(user, "name", None) or "").strip()
    return name or "Server"


async def open_premium_wizard(interaction: discord.Interaction, guild, clone_id, *, page: str = "home") -> None:
    """Call AFTER interaction.response.defer(ephemeral=True) -- the same contract as send_premium_pitch."""
    status = await load_status(guild.id, clone_id)
    mode = await _payment_mode(clone_id)
    view = PremiumWizardView(guild, clone_id, interaction.user.id, status, mode, page=page,
                             bot_name=bot_display_name(interaction))
    view.message = await interaction.followup.send(view=view, ephemeral=True)

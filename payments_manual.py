# path: payments_manual.py

"""Payment routing helpers.

Buyers in Ghana pay through Paystack (the automatic gateway path in
payments.py/resolve_gateway()); everyone else pays through Gumroad
(gumroad_payments.py, confirmed automatically by its ping webhook).

/admin payments mode picks how a purchase is routed:
  - "split"   (default) the buyer chooses Ghana (Paystack) or International (Gumroad)
  - "auto"    everyone goes through Paystack/Stripe
  - "gumroad" everyone goes through Gumroad

Every path ends in the same UNLOCK_HANDLERS entry for the payment_type, so
what "paid" means never diverges between providers. The admin
Approve/Reject buttons and /admin payments approve, /admin payments reject stay as a
manual override; /admin payments approve and /admin payments reject also work on Paystack
and Gumroad payments still 'pending' because the gateway's automatic
confirmation never landed.
"""

import logging
import re
import secrets
import asyncio
from typing import Optional

import discord

from database import db
import config
from config import DISCORD_CLONE_ADMIN_IDS

logger = logging.getLogger(__name__)

PROVIDER = "gumroad"

_APPROVAL_ID_RE = r"(\d+)"


async def _resolve_approvers(bot: discord.Client, guild_id: Optional[int],
                              payment_type: Optional[str] = None) -> list[int]:
    """Main-bot admins always get the DM. If this payment happened inside
    a guild running a Discord clone, that clone's owner is added too —
    looked up via the clone's owner_id, not guesswork.

    Carve-out: discord_clone registrations (including clone-of-clone ones
    made through a hosting clone's own "Build Bot" wizard) never add the
    hosting clone's owner here, regardless of which clone process the
    registration happened through — that revenue and approval right
    belongs solely to the main project owner (DISCORD_CLONE_ADMIN_IDS),
    never to whichever clone owner happened to host the sub-clone's
    registration."""
    approvers = set(DISCORD_CLONE_ADMIN_IDS)
    if payment_type == "discord_clone":
        return list(approvers)
    clone_id = getattr(bot, "clone_id", None)
    if clone_id:
        clone = await db.get_discord_clone(clone_id)
        if clone and clone.get("owner_id"):
            approvers.add(clone["owner_id"])
    return list(approvers)


class ManualPaymentResolution:
    """Result of resolve_manual_payment_approval/_rejection — enough for a
    caller (button callback or slash command) to report back to whoever
    triggered it without needing to know the DB row shape itself."""

    def __init__(self, ok: bool, message: str, row: Optional[dict] = None):
        self.ok = ok
        self.message = message
        self.row = row


_GATEWAY_PROVIDERS = ("paystack", "gumroad")


def _is_pending_gateway_row(row: dict) -> bool:
    """A Paystack/Gumroad payment still waiting on its gateway's automatic
    confirmation (Paystack verify / Gumroad ping). These never reach
    'awaiting_review', so /admin payments approve and /admin payments reject need this
    second path to act on them."""
    return row.get("status") == "pending" and row.get("provider") in _GATEWAY_PROVIDERS


async def _approve_pending_gateway_payment(bot: discord.Client, row: dict,
                                           amount: Optional[float]) -> "ManualPaymentResolution":
    """Admin override for a Paystack/Gumroad payment the gateway never
    confirmed. Claims the row atomically (pending -> completed) BEFORE
    unlocking, exactly like the Gumroad webhook does, so a webhook arriving
    at the same moment can't unlock it a second time. If the unlock handler
    fails, the claim is reverted so the payment isn't left 'completed' with
    nothing delivered. Calls the handler the way the automatic paths do
    (clone_id as the last argument)."""
    handler = UNLOCK_HANDLERS.get(row["payment_type"])
    if handler is None:
        return ManualPaymentResolution(
            False, f"No unlock handler wired for `{row['payment_type']}` yet — approve manually in code.", row
        )

    from gumroad_payments import _GUILD_SCOPED_TYPES
    if row["payment_type"] in _GUILD_SCOPED_TYPES and not row.get("chat_id"):
        return ManualPaymentResolution(
            False,
            f"`{row['payment_type']}` unlocks a specific server, and this payment has none attached. "
            f"Use `/admin payments assign` with this reference and the server ID instead.", row,
        )

    claimed = await db.claim_gateway_payment_for_approval(row["payment_id"], amount)
    if not claimed:
        return ManualPaymentResolution(False, "This payment's already been resolved or wasn't found.", row)

    try:
        await handler(claimed["paystack_reference"], claimed["user_id"], claimed.get("chat_id"), claimed.get("clone_id"))
    except Exception:
        logger.exception(f"[approvepayment] unlock failed for {claimed['paystack_reference']}; reverting claim")
        await db.revert_gateway_payment_claim(claimed["payment_id"])
        return ManualPaymentResolution(
            False, f"Unlock failed for `{claimed['payment_type']}` — the payment is back to pending, check the logs and retry.", row
        )

    await _notify_buyer(bot, claimed["user_id"], claimed["payment_type"], approved=True)
    return ManualPaymentResolution(
        True, f"Approved and unlocked `{claimed['payment_type']}` ({claimed['provider']}) for <@{claimed['user_id']}>.", claimed
    )


async def resolve_manual_payment_approval(bot: discord.Client, payment_id: int, amount: Optional[float] = None) -> ManualPaymentResolution:
    """Shared by _ManualPayApproveButton's click and the /admin payments approve
    slash command — same lookup, same UNLOCK_HANDLERS dispatch, same
    buyer DM, so a payment approved from a command is applied identically
    to one approved from the DM card. Does NOT touch the DM card's own
    message/view (only the button callback does that, since a slash
    command has no card message to edit) — callers that DO have a card
    message handle disabling/editing it themselves after this returns ok.

    amount: the real GHS amount, confirmed by the approving admin against
    the payment dashboard (manually logged payments carry a 0.0
    placeholder amount until an admin supplies the real one). Pass None only
    for a caller that genuinely can't ask (there is currently none) — the
    payment still gets approved/unlocked, just with the old amount-blind
    behavior."""
    row = await db.get_payment_row_by_id(payment_id)
    if row and _is_pending_gateway_row(row):
        return await _approve_pending_gateway_payment(bot, row, amount)
    if not row or row.get("status") != "awaiting_review":
        return ManualPaymentResolution(False, "This payment's already been resolved or wasn't found.", row)

    handler = UNLOCK_HANDLERS.get(row["payment_type"])
    if handler is None:
        return ManualPaymentResolution(
            False, f"No unlock handler wired for `{row['payment_type']}` yet — approve manually in code.", row
        )

    if amount is not None:
        await db.mark_payment_paid_with_amount(row["paystack_reference"], amount)
    else:
        await db.mark_payment_paid(row["paystack_reference"])
    await handler(row["paystack_reference"], row["user_id"], row.get("chat_id"), row.get("group_id"))
    await _notify_buyer(bot, row["user_id"], row["payment_type"], approved=True)
    return ManualPaymentResolution(True, f"Approved and unlocked `{row['payment_type']}` for <@{row['user_id']}>.", row)


async def resolve_manual_payment_rejection(bot: discord.Client, payment_id: int) -> ManualPaymentResolution:
    """Reject counterpart to resolve_manual_payment_approval — see that
    function's docstring for the shared-logic rationale."""
    row = await db.get_payment_row_by_id(payment_id)
    if row and _is_pending_gateway_row(row):
        if not await db.reject_pending_gateway_payment(payment_id):
            return ManualPaymentResolution(False, "This payment's already been resolved or wasn't found.", row)
        await _notify_buyer(bot, row["user_id"], row["payment_type"], approved=False)
        return ManualPaymentResolution(True, f"Rejected the `{row['payment_type']}` payment from <@{row['user_id']}>.", row)
    if not row or row.get("status") != "awaiting_review":
        return ManualPaymentResolution(False, "This payment's already been resolved or wasn't found.", row)

    await db.mark_manual_payment_rejected(payment_id)
    await _notify_buyer(bot, row["user_id"], row["payment_type"], approved=False)
    return ManualPaymentResolution(True, f"Rejected the `{row['payment_type']}` payment from <@{row['user_id']}>.", row)


class _ManualPayApproveAmountModal(discord.ui.Modal, title="Confirm amount paid"):
    """Shown when Approve is tapped — the admin is already told to check
    the payment dashboard for a matching sale before approving (see the DM
    card's own text), so this just asks them to also copy the real amount
    from there instead of the payment staying logged at its 0.0
    placeholder forever. See resolve_manual_payment_approval's docstring
    for why that placeholder exists and why nothing used to correct it."""

    amount = discord.ui.TextInput(
        label="Amount paid, in GHS (from the payment dashboard)",
        placeholder="e.g. 35.00",
        required=True, max_length=12,
    )

    def __init__(self, payment_id: int, view: "ManualApprovalView"):
        super().__init__()
        self.payment_id = payment_id
        self._approval_view = view

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount_value = float(str(self.amount).strip())
        except ValueError:
            await interaction.response.send_message(
                "That doesn't look like a number — tap Approve again and enter e.g. `35.00`.", ephemeral=True,
            )
            return
        await interaction.response.defer()

        result = await resolve_manual_payment_approval(interaction.client, self.payment_id, amount=amount_value)
        if not result.ok:
            await interaction.followup.send(result.message, ephemeral=True)
            return

        for child in self._approval_view.children:
            child.disabled = True
        await interaction.message.edit(
            content=f"{interaction.message.content}\n\n✅ **Approved** by {interaction.user.mention} — GHS {amount_value:g}",
            view=self._approval_view,
        )


class _ManualPayApproveButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"^manualpay_approve:{_APPROVAL_ID_RE}$"):
    """Approve half of the admin DM card. DynamicItem (not a plain View)
    so it survives restarts: nothing about this button can rely on
    in-memory state; everything it needs is re-derived from payment_id at
    click time via a fresh DB lookup."""

    def __init__(self, payment_id: int):
        self.payment_id = payment_id
        super().__init__(discord.ui.Button(
            label="✅ Approve", style=discord.ButtonStyle.success,
            custom_id=f"manualpay_approve:{payment_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: "re.Match"):
        return cls(int(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        # Modal must be the FIRST response to this interaction — can't
        # defer() first and send one after, unlike Reject below.
        await interaction.response.send_modal(_ManualPayApproveAmountModal(self.payment_id, self.view))


class _ManualPayRejectButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"^manualpay_reject:{_APPROVAL_ID_RE}$"):
    def __init__(self, payment_id: int):
        self.payment_id = payment_id
        super().__init__(discord.ui.Button(
            label="❌ Reject", style=discord.ButtonStyle.danger,
            custom_id=f"manualpay_reject:{payment_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: "re.Match"):
        return cls(int(match.group(1)))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        result = await resolve_manual_payment_rejection(interaction.client, self.payment_id)
        if not result.ok:
            await interaction.followup.send(result.message, ephemeral=True)
            return

        for child in self.view.children:
            child.disabled = True
        await interaction.message.edit(
            content=f"{interaction.message.content}\n\n❌ **Rejected** by {interaction.user.mention}",
            view=self.view,
        )


class ManualApprovalView(discord.ui.View):
    """timeout=None + DynamicItem children (see above) so this survives a
    bot restart instead of expiring in-memory — a real concern here since
    review can happen well after the DM was sent."""

    def __init__(self, payment_id: int):
        super().__init__(timeout=None)
        self.payment_id = payment_id
        self.add_item(_ManualPayApproveButton(payment_id))
        self.add_item(_ManualPayRejectButton(payment_id))


# Registered in discord_bot/bot.py via bot.add_dynamic_items(*MANUAL_PAYMENT_DYNAMIC_ITEMS)
# so Approve/Reject keep working after a restart, same mechanism as every
# other persistent button in this codebase.
MANUAL_PAYMENT_DYNAMIC_ITEMS = (_ManualPayApproveButton, _ManualPayRejectButton)


async def _notify_buyer(bot: discord.Client, buyer_id: int, payment_type: str, approved: bool) -> None:
    try:
        user = await bot.fetch_user(buyer_id)
        if approved:
            await user.send(f"✅ Your payment for **{payment_type}** was confirmed and applied — enjoy!")
        else:
            await user.send(
                f"❌ We couldn't confirm your payment for **{payment_type}**. "
                f"If you already paid, contact support with your reference."
            )
    except discord.HTTPException:
        logger.warning(f"[manual-pay] couldn't DM buyer {buyer_id} about {payment_type} decision")


async def start_manual_payment(interaction: discord.Interaction, payment_type: str,
                                amount_display: str, guild_id: Optional[int] = None,
                                reference: Optional[str] = None,
                                intro: Optional[str] = None) -> str:
    """Start a Gumroad checkout for payment_type (the international path).
    Kept under this name so existing callers don't change. Call after
    interaction.response.defer(ephemeral=True, thinking=True).

    reference: pass a pre-generated reference when the caller stashed
    payment-type-specific data (e.g. clone_admin.py's
    store_discord_clone_pending_payment) under it beforehand.
    guild_id: the guild this purchase is FOR for whole-guild unlocks,
    None for account-level purchases."""
    from gumroad_payments import start_gumroad_payment
    return await start_gumroad_payment(
        interaction, payment_type, amount_display, guild_id=guild_id, reference=reference, intro=intro
    )


_REGION_KEY = "pay_region:{}"


async def _saved_region(user_id: int) -> Optional[str]:
    """'ghana' / 'international' if we already know, else None. Order:
    remembered earlier choice, then a /currency the buyer set to GHS."""
    saved = await db.get_global_setting(_REGION_KEY.format(user_id))
    if saved in ("ghana", "international"):
        return saved
    try:
        if (await db.get_user_currency(user_id) or "").upper() == "GHS":
            return "ghana"
    except Exception:
        logger.warning("swallowed exception in _saved_region", exc_info=True)
        pass
    return None


class _RegionChoiceView(discord.ui.View):
    """Shown only the FIRST time a buyer pays; the answer is remembered."""

    def __init__(self, user_id: int, on_ghana, on_international):
        super().__init__(timeout=600)
        self._user_id = user_id
        self._on_ghana = on_ghana
        self._on_international = on_international

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self._user_id

    @discord.ui.button(label="Ghana — Paystack", emoji="🇬🇭", style=discord.ButtonStyle.success)
    async def ghana(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await db.set_global_setting(_REGION_KEY.format(self._user_id), "ghana")
        await self._on_ghana(interaction)

    @discord.ui.button(label="International — Gumroad", emoji="🌍", style=discord.ButtonStyle.primary)
    async def international(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await db.set_global_setting(_REGION_KEY.format(self._user_id), "international")
        await self._on_international(interaction)


async def offer_region_choice(interaction: discord.Interaction, *, on_ghana, on_international) -> None:
    """Call after interaction.response.defer(...). Discord never tells a bot
    where a user is, so: use what we already know (remembered choice or a
    GHS currency) and go straight to checkout; ask once only if unknown."""
    region = await _saved_region(interaction.user.id)
    if region == "ghana":
        await on_ghana(interaction)
        return
    if region == "international":
        await on_international(interaction)
        return
    await interaction.followup.send(
        "Where are you paying from? (asked once, then remembered)\n"
        "🇬🇭 **Ghana** — Paystack (Mobile Money / local cards)\n"
        "🌍 **Anywhere else** — Gumroad (international cards / PayPal)",
        view=_RegionChoiceView(interaction.user.id, on_ghana, on_international),
        ephemeral=True,
    )


# ─────────────────────────────────────────────────────────────────────
# Unlock handlers — reused as-is from the automatic path. Each takes
# (reference, buyer_id, guild_id, clone_id).
# ─────────────────────────────────────────────────────────────────────

async def _unlock_welcome_card_pack(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    await db.unlock_welcome_card_pack(guild_id, clone_id=clone_id)


async def _unlock_ultra_pack(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    await db.unlock_ultra_pack(guild_id, clone_id=clone_id)


async def _unlock_discord_clone(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """discord_clone's pending row (token, bot_user_id, etc.) was already
    stashed by clone_admin.py BEFORE payment via
    store_discord_clone_pending_payment(reference=reference, ...) — this
    mirrors what api/paystack_webhook.py's discord_clone case does, and is
    idempotent the same way."""
    await db.complete_discord_clone_pending_payment(reference)


async def _unlock_discord_clone_monetization(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Mirrors activate_discord_monetization_subscription_by_reference's
    existing role as the webhook backstop for /clonemonetize activate —
    looks the target clone up by payment_reference (stashed by
    db.start_discord_monetization_payment before payment) instead of
    needing the target clone_id passed in here."""
    from config import CLONE_MONETIZATION_DAYS
    activated = await db.activate_discord_monetization_subscription_by_reference(reference, days=CLONE_MONETIZATION_DAYS)
    if not activated and clone_id:
        # Both checkouts (Paystack + Gumroad) were created up front and the
        # subscription row only remembers one reference; the payment row's
        # clone_id is the clone being activated, so use that.
        await db.activate_discord_monetization_subscription(int(clone_id), days=CLONE_MONETIZATION_DAYS)


async def _unlock_custom_role(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Per-user entitlement, not the role itself — see
    db.grant_custom_role_entitlement's docstring. guild_id is required here
    (start_manual_payment must be called with guild_id=interaction.guild.id
    for this payment_type) since the perk is scoped to one guild, same as
    the wizard that consumes it."""
    await db.grant_custom_role_entitlement(guild_id, buyer_id, clone_id=clone_id)


async def _unlock_keep_clone(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """One server pays to keep using a clone that has moved (modules/clone_redirect.py)."""
    from modules import clone_redirect
    if not guild_id or not clone_id:
        logger.warning("[keep_clone] %s: refusing to unlock without a guild and clone", reference)
        return
    await clone_redirect.mark_paid(int(guild_id), int(clone_id), int(buyer_id or 0))


async def _unlock_music_pro(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Replaces the old manual /activate-pro command (discord_bot/cogs/
    music.py) as the thing that actually flips db.discord_pro_guilds — the
    command itself still exists as a fallback, but approving here does the
    same db.set_guild_pro call automatically. guild_id is required (Music
    Pro is per-server, same as welcome_card_pack/ultra_welcome_pack) —
    start_manual_payment must be called with guild_id=interaction.guild.id
    for this payment_type."""
    await db.set_guild_pro(guild_id, True, buyer_id, clone_id=clone_id)


async def _unlock_xp_boost(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Per-user, per-guild temporary XP multiplier (see
    leveling-boost-build-prompt.md §2 and database/migrations/013_xp_boost.
    sql's discord_xp_boosts table). guild_id is required — the boost only
    applies in the server it was bought from, so
    discord_bot/cogs/_views_music_panel.py-style buttons for this
    payment_type must call start_manual_payment with
    guild_id=interaction.guild.id, same as custom_role/music_pro above."""
    from config import XP_BOOST_MULTIPLIER, XP_BOOST_DURATION_DAYS
    await db.activate_xp_boost(guild_id, buyer_id, XP_BOOST_MULTIPLIER, XP_BOOST_DURATION_DAYS, clone_id=clone_id)


async def _grant_card_days(event_id: str, buyer_id: int, provider: str) -> None:
    """The custom level-up card (card_plan access) for config.LEVEL_PASS_CARD_DAYS days. Idempotent per event id, so a
    gateway retry never extends it twice. Do this BEFORE anything that is not idempotent (boosts stack)."""
    import config
    from modules import user_billing
    await user_billing.apply_event(
        db, event_id=event_id, user_id=buyer_id, product="card_plan", kind="charge", provider=provider,
        period_days=int(config.LEVEL_PASS_CARD_DAYS))


async def _unlock_bot_builder(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Build Your Own Bot: marks the buyer's order paid (starts the 6-hour ready-by and the 5-year licence). Idempotent. The Gumroad
    ping has already checked the price and the sale before calling this. If the order can't take the payment (cancelled, no match)
    nothing is retried: the owner is alerted to check and refund."""
    from modules import bot_builder_checkout as co
    result = await co.mark_paid("gumroad", reference, buyer_id)
    if result == co.IGNORED:
        from gumroad_payments import _alert_owner
        await _alert_owner(f"\u26a0\ufe0f **Build-your-own-bot payment not applied** (reference `{reference}`, buyer <@{buyer_id}>): "
                           "the order is missing or was cancelled. Check it and refund or fix by hand.")


async def _unlock_level_pass(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Level Pass: ONE payment -> the custom level-up card (card_plan access, LEVEL_PASS_CARD_DAYS days, the same
    entitlement the dashboard and the bot already read) AND one XP boost in the server it was bought from.
    Idempotent: the card event id is the payment reference, so a gateway retry never extends it twice, and the retry
    after a failed boost only repeats the boost."""
    import config
    await _grant_card_days(f"levelpass:{reference}", buyer_id, "level_pass")
    if guild_id:
        await db.activate_xp_boost(guild_id, buyer_id, config.XP_BOOST_MULTIPLIER, config.XP_BOOST_DURATION_DAYS,
                                   clone_id=clone_id)


def _make_unlock_xp_boost_bundle(bundle_key: str):
    """One handler per config.XP_BOOST_BUNDLES entry. Same 2x multiplier as a
    single boost, but boosts x XP_BOOST_DURATION_DAYS of time, stacked onto
    any time the buyer already has left (stack=True)."""
    async def _handler(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
        from config import XP_BOOST_BUNDLES, XP_BOOST_MULTIPLIER, XP_BOOST_DURATION_DAYS
        if not guild_id:
            raise RuntimeError("xp boost bundle payment has no guild_id")
        bundle = XP_BOOST_BUNDLES[bundle_key]
        # Packs also unlock the custom level-up card (same days as the Level Pass). Card first: it is idempotent,
        # the stacking boost below is not.
        await _grant_card_days(f"boostpack:{reference}", buyer_id, bundle_key)
        await db.activate_xp_boost(
            guild_id, buyer_id, XP_BOOST_MULTIPLIER,
            bundle["boosts"] * XP_BOOST_DURATION_DAYS, clone_id=clone_id, stack=True,
        )
    return _handler


async def _unlock_premium(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Monthly per-server Premium (see config.PREMIUM_* and
    db.activate_guild_premium). guild_id is required. Fires for a Paystack
    payment (30 days each time, renewed by paying again), and for the FIRST
    Gumroad membership charge; Gumroad's later renewal charges are handled in
    gumroad_payments.process_gumroad_ping instead (they carry no reference)."""
    from config import PREMIUM_DAYS
    if not guild_id:
        raise RuntimeError("premium payment has no guild_id")
    await db.activate_guild_premium(guild_id, buyer_id, PREMIUM_DAYS, clone_id=clone_id)


async def _unlock_premium_yearly(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """One-time yearly Premium: PREMIUM_YEARLY_DAYS stacked on any time left."""
    from config import PREMIUM_YEARLY_DAYS
    if not guild_id:
        raise RuntimeError("yearly premium payment has no guild_id")
    if await db.is_guild_premium_lifetime(guild_id, clone_id):
        logger.warning(f"[unlock-premium-yearly] guild {guild_id} is already lifetime; ref={reference}")
        return
    await db.activate_guild_premium(guild_id, buyer_id, PREMIUM_YEARLY_DAYS, clone_id=clone_id)


async def _unlock_premium_ten_year(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """One-time 10-year Premium: 3650 days stacked on any time left."""
    from config import PREMIUM_TEN_YEAR_DAYS
    if not guild_id:
        raise RuntimeError("10-year premium payment has no guild_id")
    if await db.is_guild_premium_lifetime(guild_id, clone_id):
        logger.warning(f"[unlock-premium-10y] guild {guild_id} is already lifetime; ref={reference}")
        return
    await db.activate_guild_premium(guild_id, buyer_id, PREMIUM_TEN_YEAR_DAYS, clone_id=clone_id)


async def _unlock_premium_lifetime(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """One-time lifetime Premium: far-future expiry (config.PREMIUM_LIFETIME_DAYS).
    Idempotent — a retried ping can't push the expiry out another 100 years."""
    from config import PREMIUM_LIFETIME_DAYS
    if not guild_id:
        raise RuntimeError("lifetime premium payment has no guild_id")
    if await db.is_guild_premium_lifetime(guild_id, clone_id):
        return
    await db.activate_guild_premium(guild_id, buyer_id, PREMIUM_LIFETIME_DAYS, clone_id=clone_id)


async def _unlock_premium_plus(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Monthly per-server Premium Plus (see config.PREMIUM_PLUS_* and db.activate_guild_plus). Also keeps Premium
    itself active for the same window. guild_id is required. Fires for a Paystack payment (30 days each time,
    renewed by paying again) and for the FIRST Gumroad membership charge; Gumroad's later renewal charges are handled
    in gumroad_payments._process_premium_renewal (they carry no reference)."""
    from config import PREMIUM_DAYS
    if not guild_id:
        raise RuntimeError("premium plus payment has no guild_id")
    await db.activate_guild_plus(guild_id, buyer_id, PREMIUM_DAYS, clone_id=clone_id)


async def _unlock_premium_plus_yearly(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """One-time yearly Premium Plus: PREMIUM_PLUS_YEARLY_DAYS stacked on any Plus time left."""
    from config import PREMIUM_PLUS_YEARLY_DAYS
    if not guild_id:
        raise RuntimeError("yearly premium plus payment has no guild_id")
    await db.activate_guild_plus(guild_id, buyer_id, PREMIUM_PLUS_YEARLY_DAYS, clone_id=clone_id)


def _make_unlock_xp_server_boost_tier(tier_key: str):
    """One handler per config.XP_SERVER_BOOST_TIERS entry — each tier is
    its own product/payment_type, but they all just activate a
    guild-wide multiplier for that tier's duration. buyer_id is whoever
    paid, but the boost itself applies to every member of guild_id, not
    just them.

    (The old XP Wallet's _make_unlock_xp_wallet_tier factory used to sit
    here — removed along with the wallet product itself; see config.py's
    XP_WALLET removal note for why.)"""
    async def _handler(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
        from config import XP_SERVER_BOOST_TIERS
        tier = XP_SERVER_BOOST_TIERS[tier_key]
        await db.activate_guild_xp_boost(guild_id, tier["multiplier"], tier["duration_hours"], clone_id=clone_id)
    return _handler


async def _unlock_hardcore_roast(reference: str, user_id: int, chat_id, clone_id):
    """Hardcore roast per-battle unlock. Marks the pending row as
    'awaiting_consent' — RoastCog's _hardcore_consent_poller picks it up
    within 30s and fires the target's consent DM. No direct bot reference
    needed here (webhook process has no live discord.py client)."""
    from database import db as _db
    row = await _db.fetchrow(
        "UPDATE discord_hardcore_roast_pending SET status = 'awaiting_consent' "
        "WHERE challenger_id = $1 AND status = 'awaiting_payment' RETURNING id",
        user_id,
    )
    if not row:
        logger.warning(f"[unlock-hc] no awaiting_payment row for user {user_id} ref={reference}")
        return
    logger.info(f"[unlock-hc] pending_id={row['id']} marked awaiting_consent — poller will DM target")


_AD_PLACEMENT_ID_RE = re.compile(r"_ad(\d+)$")


async def _unlock_ad_placement(reference: str, buyer_id: int, guild_id: Optional[int], clone_id: Optional[int]):
    """Auto-approves the ad this payment was for. discord_bot/cogs/
    ads_marketplace.py's ad_submit encodes the ad's id as a "_ad<id>" suffix
    on the Gumroad reference (there's no ad_id column on payment_logs), so
    we recover it from the reference string rather than looking it up any
    other way. Falls back to a warning (no crash, no revert) if the ad was
    already approved/rejected by the time payment lands — approve_ad() is a
    conditional UPDATE ... WHERE status = 'pending', so it's naturally
    idempotent against a retried ping."""
    from modules.ads_marketplace import approve_ad
    match = _AD_PLACEMENT_ID_RE.search(reference)
    if not match:
        logger.error(f"[unlock-ad] reference {reference!r} has no ad id suffix — can't approve")
        return
    ad_id = int(match.group(1))
    ok = await approve_ad(ad_id)
    if not ok:
        logger.warning(f"[unlock-ad] ad #{ad_id} not pending (already approved/rejected?) ref={reference}")
    else:
        logger.info(f"[unlock-ad] ad #{ad_id} auto-approved after payment (buyer {buyer_id}) ref={reference}")


def _make_unlock_user_plan(product: str):
    async def _handler(reference: str, buyer_id: int, guild_id, clone_id):
        from modules import user_billing
        await user_billing.apply_event(db, event_id=f"pay:{reference}", user_id=buyer_id, product=product,
                                       kind="charge", provider="payment")
    return _handler


UNLOCK_HANDLERS = {
    "card_plan": _make_unlock_user_plan("card_plan"),
    "dev_monthly": _make_unlock_user_plan("dev_monthly"),
    "dev_yearly": _make_unlock_user_plan("dev_yearly"),
    "anime_plus": _make_unlock_user_plan("anime_plus"),
    "welcome_card_pack": _unlock_welcome_card_pack,
    "ultra_welcome_pack": _unlock_ultra_pack,
    "discord_clone": _unlock_discord_clone,
    "discord_clone_monetization": _unlock_discord_clone_monetization,
    "custom_role": _unlock_custom_role,
    "keep_clone": _unlock_keep_clone,
    "music_pro": _unlock_music_pro,
    "premium": _unlock_premium,
    "premium_yearly": _unlock_premium_yearly,
    "premium_ten_year": _unlock_premium_ten_year,
    "premium_lifetime": _unlock_premium_lifetime,
    "premium_plus": _unlock_premium_plus,
    "premium_plus_yearly": _unlock_premium_plus_yearly,
    "xp_boost": _unlock_xp_boost,
    "level_pass": _unlock_level_pass,
    "bot_builder": _unlock_bot_builder,
    "xp_boost_3": _make_unlock_xp_boost_bundle("xp_boost_3"),
    "xp_boost_5": _make_unlock_xp_boost_bundle("xp_boost_5"),
    "xp_server_boost": _make_unlock_xp_server_boost_tier("xp_server_boost"),
    "xp_server_boost_month": _make_unlock_xp_server_boost_tier("xp_server_boost_month"),
    "hardcore_roast": _unlock_hardcore_roast,
    "ad_placement": _unlock_ad_placement,
}


async def start_geo_payment(interaction: discord.Interaction, *, payment_type: str, price_usd: float,
                            product_title: str, product_description: str, amount_display: str,
                            guild_id: Optional[int] = None, extra: Optional[dict] = None) -> None:
    """Show BOTH checkout buttons with a line saying who each is for:
    Paystack (Ghana, paid in GHS) and Gumroad (everyone else). Both
    checkouts are created up front; whichever one the buyer pays is the one
    that unlocks the purchase. Call after interaction.response.defer(ephemeral=True, ...)."""
    from gumroad_payments import _GUILD_SCOPED_TYPES
    if guild_id is None and payment_type in _GUILD_SCOPED_TYPES:
        from discord_bot.cogs._views_gumroad_claim import prompt_server_for_checkout
        await prompt_server_for_checkout(
            interaction, payment_type,
            lambda i, gid: start_geo_payment(
                i, payment_type=payment_type, price_usd=price_usd, product_title=product_title,
                product_description=product_description, amount_display=amount_display,
                guild_id=gid, extra=extra),
        )
        return
    clone_id = getattr(interaction.client, "clone_id", None)
    intent = {
        "payment_type": payment_type, "user_id": interaction.user.id, "guild_id": guild_id,
        "clone_id": clone_id, "price_usd": price_usd, "extra": extra or {},
    }
    # Gumroad first, Paystack second: the Verify button looks up the LATEST
    # pending payment, which should be the Paystack one (Gumroad confirms itself).
    gumroad_url = paystack_url = None
    try:
        gumroad_url = await create_checkout_for_intent(intent, "XX")
    except Exception:
        logger.exception("[pay] Gumroad checkout creation failed")
    try:
        paystack_url = await create_checkout_for_intent(intent, "GH")
    except Exception:
        logger.exception("[pay] Paystack checkout creation failed")

    if not gumroad_url and not paystack_url:
        await interaction.followup.send("Couldn't start checkout right now — please try again shortly.", ephemeral=True)
        return

    from discord_bot.cogs._views_payment_card import order_summary, wrong_server_note, add_check_status_button
    lines = [order_summary(interaction, payment_type, amount_display, guild_id), ""]
    wrong = wrong_server_note(guild_id, payment_type)
    if wrong:
        lines += [wrong, ""]
    lines += [product_description, "", config.PAYMENT_SUPPORT_LINE, ""]
    if paystack_url:
        lines.append("🇬🇭 **Ghana** — Paystack (MoMo / local cards). After paying, tap **Verify**.")
    if gumroad_url:
        lines.append("🌍 **International** — Gumroad (card / PayPal). Unlocks automatically.")
    if not paystack_url:
        lines.append("_Paystack is unavailable right now._")
    if not gumroad_url:
        lines.append("_Gumroad is unavailable right now._")
    embed = discord.Embed(title=product_title, description="\n".join(lines), color=discord.Color.gold())

    view = _GenericVerifyPaymentView(payment_type, guild_id)
    if paystack_url:
        view.add_item(discord.ui.Button(label="Paystack — Ghana", emoji="🇬🇭", url=paystack_url, style=discord.ButtonStyle.link))
    if gumroad_url:
        view.add_item(discord.ui.Button(label="Gumroad — International", emoji="🌍", url=gumroad_url, style=discord.ButtonStyle.link))
    if not paystack_url:
        view.remove_item(view.verify)
    add_check_status_button(view, interaction.user.id, payment_type, guild_id)
    from discord_bot.cogs._views_premium import add_go_premium_option
    add_go_premium_option(view, interaction, payment_type, guild_id)
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


async def _create_user_plan_checkout(intent: dict, country: Optional[str]) -> Optional[str]:
    """Per-user recurring plan (card_plan / dev_*). The price comes from modules.user_subs, never
    from the intent. Ghana -> Paystack recurring plan; elsewhere -> Gumroad membership. If the
    plan isn't configured for that gateway we return None (no checkout) instead of a one-off charge."""
    from modules import user_subs
    payment_type = intent["payment_type"]
    user_id = int(intent["user_id"])
    price_usd = user_subs.price_usd(payment_type)
    if (country or "").upper() == "GH":
        import config
        import paystack_autocreate
        await paystack_autocreate.load_runtime()
        plan_code = paystack_autocreate.plan_code_for(payment_type)
        if not plan_code:
            logger.error(f"[user-plan] no Paystack plan code configured for {payment_type}")
            return None
        import utils.currency as fx
        from payments import paystack
        amount_minor_units, charge_currency = fx.usd_to_minor_units(price_usd, "GHS")
        result = await asyncio.to_thread(
            paystack.initialize_payment,
            f"user_{user_id}@animebot.com", amount_minor_units, user_id, f"{payment_type}_{user_id}",
            payment_type=payment_type, extra_metadata={"provider": "discord", "user_plan": True},
            currency=charge_currency, plan=plan_code,
        )
        if not result or result.get("status") != "success":
            logger.error(f"[user-plan:{payment_type}] paystack initialize failed for user {user_id}: {result!r}")
            return None
        await db.log_payment(user_id, price_usd, result["reference"], status="pending",
                             payment_type=payment_type, chat_id=None, provider="paystack", clone_id=None)
        return result["authorization_url"]
    import gumroad_payments as gp
    await gp._auto.load_runtime()
    reference = gp.new_reference(payment_type, user_id)
    link = gp.build_link(payment_type, user_id, reference)
    if not link:
        logger.error(f"[user-plan] no Gumroad link configured for {payment_type}")
        return None
    await db.log_payment(user_id, price_usd, reference, status="pending",
                         payment_type=payment_type, chat_id=None, provider="gumroad", clone_id=None)
    return link


async def create_checkout_for_intent(intent: dict, country: Optional[str]) -> Optional[str]:
    """Called by the dashboard (server Premium and user plans) and the Discord payment flow. Ghana (country 'GH') -> Paystack in GHS;
    anything else -> Gumroad. Logs the pending payment row and returns the
    checkout URL, or None if the provider couldn't start a checkout."""
    payment_type = intent["payment_type"]
    user_id = int(intent["user_id"])
    guild_id = intent.get("guild_id")
    clone_id = intent.get("clone_id")
    price_usd = float(intent["price_usd"])
    mon_clone = (intent.get("extra") or {}).get("monetize_clone_id")

    from modules import user_subs
    if user_subs.is_plan(payment_type):
        return await _create_user_plan_checkout(intent, country)

    if (country or "").upper() == "GH" and mon_clone:
        # Clone monetization is priced in GHS on Paystack, with its own pending row.
        from payments import paystack
        from config import CLONE_MONETIZATION_FEE_GHS
        result = await asyncio.to_thread(
            paystack.initialize_payment,
            f"discorduser_{user_id}@animebot.com", CLONE_MONETIZATION_FEE_GHS * 100, user_id,
            f"DiscordCloneMonetize_{mon_clone}",
            payment_type="discord_clone_monetization", extra_metadata={"clone_id": int(mon_clone)},
        )
        if not result or result.get("status") != "success":
            logger.error(f"[geo-pay:monetize] initialize_payment failed for user {user_id}: {result!r}")
            return None
        await db.start_discord_monetization_payment(int(mon_clone), user_id, result["reference"])
        await db.log_payment(
            user_id, float(CLONE_MONETIZATION_FEE_GHS), result["reference"], status="pending",
            payment_type=payment_type, chat_id=None, provider="paystack", clone_id=int(mon_clone),
        )
        return result["authorization_url"]

    if (country or "").upper() != "GH":
        import gumroad_payments as gp
        await gp._auto.load_runtime()
        reference = gp.new_reference(payment_type, user_id)
        link = gp.build_link(payment_type, user_id, reference)
        if not link:
            return None
        if mon_clone:
            await db.start_discord_monetization_payment(int(mon_clone), user_id, reference)
        await db.log_payment(
            user_id, gp.expected_price_usd(payment_type) or price_usd, reference, status="pending",
            payment_type=payment_type, chat_id=guild_id, provider="gumroad", clone_id=mon_clone or clone_id,
        )
        return link

    from payments import resolve_gateway
    import utils.currency as fx
    gateway, api_key, provider = await resolve_gateway(clone_id or 0, platform="discord")
    if provider == "stripe":
        amount_minor_units, charge_currency = round(price_usd * 100), "usd"
    else:
        amount_minor_units, charge_currency = fx.usd_to_minor_units(price_usd, "GHS")
    result = await asyncio.to_thread(
        gateway.initialize_payment,
        f"user_{user_id}@animebot.com", amount_minor_units, user_id,
        f"{payment_type}_{user_id}_{guild_id or 0}",
        payment_type=payment_type, extra_metadata={"guild_id": guild_id, "provider": "discord", "clone_id": clone_id},
        api_key=api_key, currency=charge_currency,
    )
    if not result or result.get("status") != "success":
        logger.error(f"[geo-pay:{payment_type}] initialize_payment failed for user {user_id}: {result!r}")
        return None
    await db.log_payment(
        user_id, price_usd, result["reference"], status="pending",
        payment_type=payment_type, chat_id=guild_id, provider=provider, clone_id=clone_id,
    )
    return result["authorization_url"]


async def start_dual_mode_payment(interaction: discord.Interaction, *, payment_type: str,
                                   price_usd: float, product_title: str, product_description: str,
                                   amount_display_manual: str, guild_id: Optional[int] = None,
                                   force_mode: Optional[str] = None,
                                   currency_override: Optional[str] = None) -> None:
    """Single entry point for a one-time paid feature that supports BOTH
    the Gumroad (international) and Paystack (Ghana) paths,
    switched live via /admin payments mode instead of a hardcoded choice — call
    this instead of calling start_manual_payment directly, so a feature
    never has to hand-roll the automatic-gateway half itself (that used to
    mean copy-pasting ~40 lines per feature — see views_card_pack.py's
    start_card_pack_payment/start_ultra_pack_payment, written before this
    helper existed, which is why those two still have their own copies).

    payment_type MUST already have an UNLOCK_HANDLERS entry above — that
    same function fires on a successful purchase in EITHER mode: the
    manual path's admin-approval dispatch already used it (see
    process_manual_payment_decision below), and _GenericVerifyPaymentView
    below reuses it for the automatic path's Verify button too, so the
    actual unlock logic is never duplicated per mode.

    Call after interaction.response.defer(ephemeral=True, thinking=True).
    guild_id: pass the guild this purchase is FOR when it's a whole-guild
    or per-guild-effect unlock — None for account-level purchases. Same
    convention start_manual_payment already uses."""
    clone_id = getattr(interaction.client, "clone_id", None)
    mode = force_mode or await db.get_payment_mode(clone_id)
    if mode == "split":
        await start_geo_payment(
            interaction, payment_type=payment_type, price_usd=price_usd, product_title=product_title,
            product_description=product_description, amount_display=amount_display_manual, guild_id=guild_id,
        )
        return
    if mode == "split":
        def _again(m, cur=None):
            async def _run(i: discord.Interaction):
                await start_dual_mode_payment(
                    i, payment_type=payment_type, price_usd=price_usd, product_title=product_title,
                    product_description=product_description, amount_display_manual=amount_display_manual,
                    guild_id=guild_id, force_mode=m, currency_override=cur,
                )
            return _run
        await offer_region_choice(interaction, on_ghana=_again("auto", "GHS"), on_international=_again("gumroad"))
        return
    if mode == "gumroad":
        await start_manual_payment(
            interaction, payment_type, amount_display_manual, guild_id=guild_id,
            intro=f"**{product_title}**\n{product_description}",
        )
        return

    from payments import resolve_gateway
    import utils.currency as fx
    user = interaction.user
    gateway, api_key, provider = await resolve_gateway(clone_id or 0, platform="discord")
    email = f"user_{user.id}@animebot.com"

    if provider == "stripe":
        amount_minor_units = round(price_usd * 100)
        charge_currency = "usd"
    else:
        stored_currency = await db.get_user_currency(user.id)
        # The Paystack account only has GHS enabled ("Currency not supported by merchant"
        # for USD etc.), so the Paystack path always charges in GHS.
        target_currency = "GHS"
        amount_minor_units, charge_currency = fx.usd_to_minor_units(price_usd, target_currency)

    payment_result = await asyncio.to_thread(
        gateway.initialize_payment,
        email, amount_minor_units, user.id,
        f"{payment_type}_{user.id}_{guild_id or 0}",
        payment_type=payment_type, extra_metadata={"guild_id": guild_id, "provider": "discord", "clone_id": clone_id},
        api_key=api_key, currency=charge_currency,
    )
    if not payment_result or payment_result.get("status") != "success":
        logger.error(
            f"[dual-payment:{payment_type}] gateway.initialize_payment failed for user {user.id} "
            f"guild {guild_id} provider={provider!r} api_key_set={bool(api_key)} result={payment_result!r}"
        )
        await interaction.followup.send("Couldn't start a payment right now — please try again shortly.", ephemeral=True)
        return

    reference = payment_result["reference"]
    payment_link = payment_result["authorization_url"]
    await db.log_payment(
        user.id, price_usd, reference, status="pending",
        payment_type=payment_type, chat_id=guild_id, provider=provider, clone_id=clone_id,
    )

    charged_amount_display = (
        f"${price_usd:g} USD" if charge_currency.upper() == "USD"
        else f"{amount_minor_units / fx.MINOR_UNIT_MULTIPLIER.get(charge_currency, 100):.2f} {charge_currency.upper()} (≈ ${price_usd:g} USD)"
    )
    embed = discord.Embed(
        title=product_title,
        description=(
            f"**Amount:** {charged_amount_display}\n\n{product_description}\n\n"
            f"{config.PAYMENT_SUPPORT_LINE}\n\n"
            f"Tap **Pay**, then **Verify**."
        ),
        color=discord.Color.gold(),
    )
    view = _GenericVerifyPaymentView(payment_type, guild_id)
    view.add_item(discord.ui.Button(label="💳 Pay Now", url=payment_link, style=discord.ButtonStyle.link))
    from discord_bot.cogs._views_premium import add_go_premium_option
    add_go_premium_option(view, interaction, payment_type, guild_id)
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class _GenericVerifyPaymentView(discord.ui.View):
    """Ephemeral 'I've Paid — Verify' button for start_dual_mode_payment's
    automatic-gateway half. Generic across every payment_type — unlike
    views_card_pack.py's VerifyCardPackPaymentView (which hardcodes
    db.unlock_welcome_card_pack), this always dispatches through
    UNLOCK_HANDLERS, so adding a new dual-mode feature never means writing
    a new Verify view too. Not persistent (no fixed custom_id), same
    reasoning as VerifyCardPackPaymentView — only ever handed to the
    specific buyer who just triggered this specific purchase."""

    def __init__(self, payment_type: str, guild_id: Optional[int]):
        super().__init__(timeout=600)
        self.payment_type = payment_type
        self.guild_id = guild_id
        if payment_type == "keep_clone":
            # Lets a locked clone recognise THIS checkout's Verify button by custom_id (never by label).
            import uuid
            self.verify.custom_id = f"keepverify:{guild_id or 0}:{uuid.uuid4().hex[:12]}"

    @discord.ui.button(label="✅ I've Paid — Verify", style=discord.ButtonStyle.success)
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        user = interaction.user

        pending = await db.get_latest_pending_payment(user.id, self.payment_type, self.guild_id)
        if not pending:
            await interaction.followup.send(
                "I don't see a pending payment for you here — start the purchase again.", ephemeral=True,
            )
            return

        if (pending.get("provider") or "") == "gumroad":
            await interaction.followup.send(
                "Gumroad purchases unlock automatically within a few seconds of paying — "
                "you'll get a DM when it's done. Nothing to verify here.", ephemeral=True,
            )
            return

        reference = pending["paystack_reference"]
        clone_id = getattr(interaction.client, "clone_id", None)
        from payments import resolve_gateway_for_provider
        gateway, api_key = await resolve_gateway_for_provider(clone_id or 0, pending.get("provider") or "paystack", platform="discord")
        result = await asyncio.to_thread(gateway.verify_payment, reference, api_key=api_key)

        if result and result.get("status") == "success":
            await db.mark_payment_paid(reference)
            handler = UNLOCK_HANDLERS.get(self.payment_type)
            if handler:
                await handler(reference, user.id, self.guild_id, clone_id)
            await interaction.followup.send("✅ Payment confirmed and unlocked!", ephemeral=True)
        else:
            await interaction.followup.send(
                "Payment not confirmed yet. If you just paid, wait a few seconds and tap Verify again.", ephemeral=True,
            )

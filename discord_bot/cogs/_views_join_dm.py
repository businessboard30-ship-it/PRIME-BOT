# path: discord_bot/cogs/_views_join_dm.py

"""
Buttons on the combined owner join DM (discord_bot/bot.py's
_send_combined_owner_join_dm): "Remind me later" reschedules that same DM
once via discord_quickstart_dm.remind_at (picked up by
AnimeBotDiscord.join_dm_reminder_loop), "Don't ask again" sets the
`dismissed` flag so neither the original send path nor the reminder loop
ever contacts this owner about it again. Plus one "Turn on" wizard button
per quickstart feature (see FeatureToggleButton below) that flips the
feature on with sane defaults, no slash command required.

Built with discord.ui.DynamicItem (not a plain discord.ui.View) so the
buttons keep working across bot restarts and NEVER time out — the
guild_id/clone_id (and, for feature buttons, the feature key) are encoded
straight into each button's custom_id and parsed back out by the class'
`from_custom_id`, rather than relying on an in-memory view instance
staying alive or a View(timeout=...) window. Registered once via
bot.add_dynamic_items(...) in setup_hook, same idea as the fixed-custom_id
persistent views already registered there (PremiumPayView etc.) — this
just needs a per-guild (and per-feature) id in the custom_id, which a
plain persistent View can't do.
"""

import re
import asyncio
import logging
import secrets

import discord
from modules.text_styles import plain_name as _plain_name

from database import db
from config import DISCORD_CLONE_ADMIN_IDS, DASHBOARD_BASE_URL, DISCORD_SUPPORT_SERVER_INVITE, WEBSITE_URL, CUSTOM_ROLE_FEE_USD, AD_PLACEMENT_FEE_USD
import config as _cfg
from modules.ads_marketplace import submit_ad
from gumroad_payments import start_gumroad_payment
# Reused business logic for the listing/registry-invite offer now embedded
# on the join DM's last page (see JoinDMLayoutView's join_offer handling
# below) — same functions the standalone _views_auto_listing_offer.py /
# _views_registry_invite_consent.py / _views_combined_join_offer.py use,
# so there's exactly one place each of those actions is actually performed.
from discord_bot.cogs._views_registry_invite_consent import _create_invite_for_registry
from discord_bot.cogs._views_shared import user_can_manage_guild

logger = logging.getLogger(__name__)

# custom_id shape: join_dm_feat:<feature_key>:<guild_id>:<clone_id or "-">
_FEATURE_ID_RE = re.compile(r"^join_dm_feat:([a-z_]+):(\d+):(-|\d+)$")


def _encode(action: str, guild_id: int, clone_id) -> str:
    clone_part = "-" if clone_id is None else str(clone_id)
    return f"join_dm_{action}:{guild_id}:{clone_part}"


def _decode(match: "re.Match"):
    """Used only by _RemindLaterButton/_DontAskAgainButton, whose
    templates are now each their own distinct 2-group pattern
    (^join_dm_remind:(\\d+):(-|\\d+)$ / ^join_dm_dismiss:...$) — group(1)
    is guild_id, group(2) is the clone-id-or-dash. Previously both
    buttons shared one 3-group template with the action name as group(1)
    (see the fixed dynamic-item template collision above), which is why
    this used to read group(2)/group(3) instead."""
    guild_id = int(match.group(1))
    clone_part = match.group(2)
    clone_id = None if clone_part == "-" else int(clone_part)
    return guild_id, clone_id


async def _enabled_feature_keys(guild_id: int, clone_id) -> set:
    """Which FEATURE_TOGGLES keys are already turned on for this guild,
    so rebuilding the button set (pagination, Back) can show "On: ..."
    instead of re-offering a "Turn on" a feature already has. Checked
    per-feature since each one persists its enabled state differently;
    reactionroles/analytics/channels have no single enabled flag (they're
    one-tap actions, not toggles) so they're never reported as "on" here.
    Best-effort: a lookup failure just means that one feature falls back
    to showing as not-yet-enabled rather than blocking the rebuild."""
    async def _catch_config():
        from modules.catch_setup import load_setup
        return {"enabled": (await load_setup(guild_id, clone_id)).enabled}

    checks = (
        ("catch", _catch_config, "enabled"),
        ("welcome", lambda: db.get_welcome_config(guild_id, clone_id=clone_id), "enabled"),
        ("automod", lambda: db.get_automod_config(guild_id, clone_id=clone_id), "word_filter_enabled"),
        ("leveling", lambda: db.get_voice_xp_config(guild_id, clone_id=clone_id), "enabled"),
        ("tickets", lambda: db.get_ticket_config(guild_id, clone_id=clone_id), "panel_channel_id"),
        ("starboard", lambda: db.get_starboard_config(guild_id, clone_id=clone_id), "channel_id"),
        ("suggestions", lambda: db.get_suggestion_config(guild_id, clone_id=clone_id), "approved_log_channel_id"),
        ("downloadhub", lambda: db.get_download_config(guild_id, clone_id=clone_id), "channel_id"),
        ("birthdays", lambda: _birthday_config(guild_id, clone_id), "enabled"),
    )

    async def _check_one(fetch, field):
        # Best-effort: any single lookup failing must not sink the others,
        # since asyncio.gather would otherwise propagate the first
        # exception and cancel every other in-flight lookup.
        try:
            config = await fetch()
            return bool(config and config.get(field))
        except Exception:
            logger.warning("swallowed exception in _enabled_feature_keys._check_one", exc_info=True)
            return False

    # Independent per-feature lookups used to run one-by-one, so total
    # latency was the sum of all 8 round trips (~2s+). None of these
    # depend on each other's results, so fire them all concurrently and
    # only wait as long as the slowest single lookup takes.
    results = await asyncio.gather(*(_check_one(fetch, field) for _, fetch, field in checks))
    return {key for (key, _, _), ok in zip(checks, results) if ok}


def _apply_enabled_state(view, enabled_keys: set) -> None:
    """Deprecated no-op, kept only so any straggler caller doesn't crash.
    JoinDMLayoutView now takes enabled_keys directly in its constructor
    (see build_join_dm_view) and applies the post-toggle "On: ..." look
    while building the Section/accessory pair in one place, instead of
    mutating a flat view.children list after the fact — there's no flat
    button list to walk anymore now that buttons live nested inside
    per-feature Sections."""
    return


async def _fresh_ad_for_join_dm(bot=None) -> dict | None:
    """The single freshest approved sponsored ad (get_active_ads is
    already most-recently-approved-first), for the join DM's last page
    only. Best-effort: a lookup failure just means no ad slot shows this
    time, not a broken DM."""
    try:
        from modules.ads_marketplace import get_active_ads
        ads = await get_active_ads(limit=1)
        if not ads:
            return None
        ad = ads[0]
        if bot is not None and ad.get("image_message_id"):
            from discord_bot.ad_images import resolve_ad_image_url
            ad["image_url"] = await resolve_ad_image_url(bot, ad)
        return ad
    except Exception:
        logger.exception("Couldn't fetch fresh ad for join DM")
        return None


def _paginate(feature_keys) -> tuple:
    """Shared page-math helper — the single source of truth for how
    feature_keys splits into pages, so the layout builder and the nav
    button below can never compute a different page count for the same
    list."""
    keys = [k for k in (feature_keys or []) if k in FEATURE_TOGGLES]
    total_pages = max(1, -(-len(keys) // FEATURES_PER_PAGE))  # ceil div
    return keys, total_pages


class JoinDMLayoutView(discord.ui.LayoutView):
    """Components V2 rebuild of the combined owner join DM. Replaces the
    old embed-fields-plus-a-separate-button-tree approach — which is what
    let a "Turn on" button visually drift away from the feature text it
    belonged to (an owner-reported bug: word-filter/Ship notice fields
    had no button under them at all, while the DM read as if every field
    should have one).

    Each feature is now a discord.ui.Section: its text and its "Turn on"
    button are ONE component, accessory-attached, so they can never be
    laid out apart from each other — there's no longer a separate embed
    field list and a separate button row list to fall out of sync.
    Informational notices (word-filter status, Ship) get their own
    Section too, with no accessory — visually grouped the same way, so
    it reads as "these are notices" rather than "these buttons are
    missing," matching the bordered/no-button notice card in the
    reference mockup rather than looking like a broken toggle.

    timeout=None + DynamicItem accessories (unchanged from before) means
    this still survives bot restarts and never expires."""

    def __init__(
        self, guild_id: int, clone_id, feature_keys, page: int, intro: str,
        title: str = "🚀 Thanks for adding me!", notices=None, enabled_keys=None,
        guild_name: str = None, join_offer: dict = None, fresh_ad: dict = None,
    ):
        super().__init__(timeout=None)
        keys, total_pages = _paginate(feature_keys)
        page = max(0, min(page, total_pages - 1))
        page_keys = keys[page * FEATURES_PER_PAGE:(page + 1) * FEATURES_PER_PAGE]
        enabled_keys = enabled_keys or set()

        container = discord.ui.Container(accent_colour=discord.Color.blurple())
        container.add_item(discord.ui.TextDisplay(f"## {title}\n{intro}"))

        for key in page_keys:
            label, emoji, _, _, blurb = FEATURE_TOGGLES[key]
            btn = _FeatureToggleButton(key, guild_id, clone_id)
            if key in enabled_keys:
                btn.item.label = f"On: {label}"
                btn.item.style = discord.ButtonStyle.secondary
                btn.item.emoji = None
                btn.item.disabled = True
            section = discord.ui.Section(accessory=btn)
            section.add_item(f"{emoji} **{label}**\n{blurb}")
            container.add_item(section)

        # (The one-time "List your server on Disguild" link button used to sit here. The directory isn't ready, so
        # Scam Shield took its place on page 1, see below. join_offer["show_disguild"] is accepted but no longer drawn.)

        # Informational-only notices (word filter status, Ship, etc.) —
        # no accessory button on purpose, grouped separately with a
        # divider so they read as "FYI" rather than "toggle missing its
        # button." Matches the bordered notice-card treatment in the
        # reference mockup, which also ships these as text + a slash-
        # command hint, never a button.
        #
        # Only shown on the LAST page now, not every page — page 1 used to
        # spend space on these plain-text notices even though they're not
        # the first thing a brand-new owner needs; moving them to the end
        # frees that space for an extra "Turn on" button up front instead
        # (see FEATURES_PER_PAGE below).
        is_last_page = page == total_pages - 1
        if notices and is_last_page:
            container.add_item(discord.ui.Separator())
            for notice_title, notice_body in notices:
                container.add_item(discord.ui.TextDisplay(f"**{notice_title}**\n{notice_body}"))

        # The one-time "list this server?" / "OK to create a registry
        # invite?" asks — used to be their own separate DM(s) fired
        # right after this one (_views_combined_join_offer.py /
        # _views_auto_listing_offer.py / _views_registry_invite_consent.py).
        # Folded onto the last page here instead so it's one message, not
        # two "shots" landing back-to-back in the owner's inbox. Only
        # rendered when bot.py's _send_combined_owner_join_dm determined
        # (via the one-time DB claim / missing-invite check) that the
        # relevant question still needs asking.
        name = guild_name or "your server"
        if join_offer and is_last_page:
            show_invite = join_offer.get("show_invite")
            if show_invite:
                container.add_item(discord.ui.Separator())
            if show_invite:
                container.add_item(discord.ui.TextDisplay(
                    f"One more thing about **{name}** — I keep a private admin registry of servers "
                    "I'm in (only visible to my own bot owner, never shared publicly), and it's more "
                    "useful with an invite link on file. Your server doesn't have a vanity URL or a "
                    "readable existing invite, so I'd need to create a fresh one. Only do this if "
                    "you're OK with that — otherwise just decline, everything else about the bot "
                    "works exactly the same either way."
                ))
                container.add_item(discord.ui.ActionRow(
                    _JoinOfferInviteButton("allow", guild_id, clone_id),
                    _JoinOfferInviteButton("decline", guild_id, clone_id),
                ))

        # Sponsored ad slot — freshest approved ad only (fresh_ad is
        # already picked via get_active_ads(limit=1), most-recent first),
        # and only on the last page, same treatment as the notices/
        # join_offer blocks above. Old approved ads roll off automatically
        # as soon as a newer one is approved — there's never more than one
        # shown here.
        if fresh_ad and is_last_page:
            container.add_item(discord.ui.Separator())
            # Links (target URL + any URLs typed into the text) become link
            # buttons instead of raw URLs — same helper the bump-channel ad
            # placement uses (modules/ad_links.py).
            from modules.ad_links import split_ad_links
            (ad_title, ad_desc), ad_buttons = split_ad_links(
                [fresh_ad["ad_title"], fresh_ad["ad_description"]], target_url=fresh_ad.get("target_url"),
            )
            ad_lines = [f"📣 **{fresh_ad['company_name']} — {ad_title}**"]
            if ad_desc:
                ad_lines.append(ad_desc)
            container.add_item(discord.ui.TextDisplay("\n".join(ad_lines)))
            if ad_buttons:
                container.add_item(discord.ui.ActionRow(*[
                    discord.ui.Button(label=label, style=discord.ButtonStyle.link, url=url)
                    for label, url in ad_buttons
                ]))
            if fresh_ad.get("image_url"):
                container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(fresh_ad["image_url"])))

        if page == 0:
            container.add_item(discord.ui.Separator())
            raid_section = discord.ui.Section(accessory=_AntiRaidButton(guild_id, clone_id))
            raid_section.add_item(
                "🛡️ **Protect your server from raids**\nSpike detection, one-tap lockdown and staff alerts."
            )
            container.add_item(raid_section)
            # Replaced the "List your server" button: opens the Scam Shield screen (example scam picture, auto-ban /
            # quarantine / more, premium upgrades) by editing this same message. See _views_join_dm_scamshield.py.
            from discord_bot.cogs._views_join_dm_scamshield import OpenScamShieldButton
            scam_section = discord.ui.Section(accessory=OpenScamShieldButton(guild_id, clone_id))
            scam_section.add_item(
                "🚨 **Block scams**\nDelete fake giveaways and crypto scams, and auto-ban or quarantine whoever posts them."
            )
            container.add_item(scam_section)
            confess_section = discord.ui.Section(accessory=_ConfessionButton(guild_id, clone_id))
            confess_section.add_item(
                "💬 **Anonymous confessions**\nA confession channel with staff approval and anonymous replies."
            )
            container.add_item(confess_section)

        if page == 0:
            # Tells new owners the AI can do server setup from plain words (mention / reply / DM). The AI commands are
            # not slash commands -- some are AI-only (AICommandSpec.ai_only) -- so this line is how people find them.
            container.add_item(discord.ui.TextDisplay(
                "🤖 **Just ask me:** @mention me (or reply to me, or DM me) and say what you want in plain words, "
                "like *\"make a channel for every day of the week\"* or *\"add a gold VIP role\"*. I'll show you "
                "exactly what I'll do and wait for your Confirm."
            ))
        footer = "Run /help anytime for the full command list."
        if total_pages > 1:
            footer = f"Page {page + 1}/{total_pages} — {footer}"
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(f"-# {footer}"))

        nav_children = []
        if total_pages > 1:
            if page > 0:
                nav_children.append(_PageNavButton("prev", guild_id, clone_id, page))
            if page < total_pages - 1:
                nav_children.append(_PageNavButton("next", guild_id, clone_id, page))
        if nav_children:
            container.add_item(discord.ui.ActionRow(*nav_children))

        # "Don't ask again" intentionally no longer rendered (_DontAskAgainButton stays
        # registered below so buttons on already-sent DMs keep working).
        # "Remind me later" no longer rendered (_RemindLaterButton stays registered
        # below so buttons on already-sent DMs keep working).
        # Page 1 no longer carries Applications / Partnership / Advertise with us: they live on the
        # "More features" screen (see JoinDMMoreView) so the first page has room for Cat. Later
        # pages keep Advertise exactly as before. The buttons' custom_ids are unchanged, so DMs
        # that were already sent keep working.
        bottom_children = [] if page == 0 else [_AdvertiseButton(guild_id, clone_id)]
        if page > 0:    # not page 1: it is already at Discord's 40-component limit
            from discord_bot.cogs._views_terms import TermsLifetimeButton
            bottom_children.append(TermsLifetimeButton(guild_id))
        extra_connect_row = None
        if page == 1:
            # Connect lives on page 2 now (page 1 has the More features button in its slot).
            bottom_children.insert(0, _ConnectButton(guild_id, clone_id))
        elif page == 0 and total_pages == 1:
            # A one-page DM has no page 2, so Connect gets its own row rather than vanishing.
            extra_connect_row = discord.ui.ActionRow(_ConnectButton(guild_id, clone_id))
        if page == 0:
            bottom_children.append(_MoreFeaturesButton(guild_id, clone_id))
            bottom_children.append(_HoneypotButton(guild_id, clone_id))
            bottom_children.append(_CatButton(guild_id, clone_id))
            # Edit bot profile is also on page 1 (it stays on More features too). Nothing else moved.
            bottom_children.append(_BotProfileButton(guild_id, clone_id))
            # Open server panel stays LAST on the first page (same button the /start pointer uses).
            from discord_bot.cogs._views_quickstart_pointer import OpenPanelButton
            bottom_children.append(OpenPanelButton(guild_id, clone_id))

        # Manual + support are masked text links (not buttons), so the row below
        # only holds the action buttons (Connect / Advertise).
        _manual_base = _cfg.STABLE_BASE_URL or DASHBOARD_BASE_URL
        from utils.dash_links import dashboard_url, dashboard_supported
        link_bits = []
        if dashboard_supported(clone_id):
            link_bits.append(f"🖥️ [Open dashboard]({dashboard_url(guild_id, clone_id)})")
        link_bits += [f"📖 [Read bot manual]({_manual_base}/manual{'/' if _cfg.STABLE_BASE_URL else ''}#moderation)"]
        if DISCORD_SUPPORT_SERVER_INVITE:
            link_bits.append(f"🆘 [Join our support server]({DISCORD_SUPPORT_SERVER_INVITE})")
        if WEBSITE_URL:
            link_bits.append(f"🌐 [Website]({WEBSITE_URL})")
        container.add_item(discord.ui.TextDisplay("  •  ".join(link_bits)))
        if extra_connect_row is not None:
            container.add_item(extra_connect_row)
        container.add_item(discord.ui.ActionRow(*bottom_children))

        self.add_item(container)


def build_join_dm_view(guild_id: int, clone_id=None, feature_keys=None, page: int = 0,
                        intro: str = "", title: str = "🚀 Thanks for adding me!", notices=None,
                        enabled_keys=None, guild_name: str = None, join_offer: dict = None,
                        fresh_ad: dict = None) -> "JoinDMLayoutView":
    """Thin wrapper kept so existing call sites (bot.py, the nav/back
    button callbacks below) don't all need to construct JoinDMLayoutView
    directly. Callers now send this view on its own — `await
    owner.send(view=...)` — with no separate `embed=` argument, since the
    title/intro/features/notices/footer all live inside the view's
    Container now."""
    return JoinDMLayoutView(
        guild_id, clone_id, feature_keys, page, intro, title=title,
        notices=notices, enabled_keys=enabled_keys, guild_name=guild_name,
        join_offer=join_offer, fresh_ad=fresh_ad,
    )


class _RebuiltCopyView(discord.ui.LayoutView):
    """Rebuilds the message that was just clicked, walking the raw
    Components V2 tree (Container > Section/ActionRow/TextDisplay >
    Button, recursively) — needed because the whole message is now one
    nested Container rather than a flat embed + separate button rows, so
    there's no flat `view.children` list to patch after the fact the way
    the old embed-based DM allowed.

    `button_patch(custom_id, component)` is called for every join_dm_*
    button found; return a replacement discord.ui.Button (or None to drop
    it). Two callers reuse this: Remind/Dismiss disable every button,
    while a feature-toggle click only flips the one button that was
    clicked and leaves the rest exactly as shown. Link buttons (the
    support-server one) have no custom_id and are always carried over
    as-is."""

    def __init__(self, source_components, button_patch):
        super().__init__(timeout=None)
        self._button_patch = button_patch
        for component in source_components:
            rebuilt = self._rebuild(component)
            if rebuilt is not None:
                self.add_item(rebuilt)

    def _rebuild(self, component):
        if isinstance(component, discord.Container):
            container = discord.ui.Container(
                accent_colour=component.accent_colour, spoiler=component.spoiler,
            )
            for child in component.children:
                rebuilt_child = self._rebuild(child)
                if rebuilt_child is not None:
                    container.add_item(rebuilt_child)
            return container
        if isinstance(component, discord.ActionRow):
            row = discord.ui.ActionRow()
            for child in component.children:
                rebuilt_child = self._rebuild(child)
                if rebuilt_child is not None:
                    row.add_item(rebuilt_child)
            return row
        if isinstance(component, discord.SectionComponent):
            accessory = self._rebuild(component.accessory) if component.accessory else None
            if accessory is None:
                return None
            section = discord.ui.Section(accessory=accessory)
            for child in component.children:
                rebuilt_child = self._rebuild(child)
                if rebuilt_child is not None:
                    section.add_item(rebuilt_child)
            return section
        if isinstance(component, discord.TextDisplay):
            return discord.ui.TextDisplay(component.content)
        if isinstance(component, discord.SeparatorComponent):
            return discord.ui.Separator()
        if isinstance(component, discord.Button):
            if component.style == discord.ButtonStyle.link and component.url:
                return discord.ui.Button(
                    label=component.label, style=discord.ButtonStyle.link,
                    emoji=component.emoji, url=component.url,
                )
            if component.custom_id and component.custom_id.startswith(("join_dm_", "terms_lifetime:")):
                return self._button_patch(component.custom_id, component)
            return None
        return None


def _offer_state_from_message(message) -> dict:
    """Reads which half(s) of the listing/registry-invite offer are still
    unanswered straight off the message's current buttons (same
    read-live-state idea as _views_combined_join_offer.py's
    _open_groups), rather than re-deriving it from the DB — so a page-nav
    click that lands on the last page shows the offer buttons again only
    if they hadn't been answered yet, and never resurrects a half the
    owner already agreed/declined."""
    from modules.guildatlas import is_join_dm_list_url
    show_listing = show_invite = False
    disguild_url = None
    for row in getattr(message, "components", []) or []:
        for child in _iter_components(row):
            cid = getattr(child, "custom_id", None) or ""
            if cid.startswith("join_dm_offer:listing:"):
                show_listing = True
            elif cid.startswith("join_dm_offer:invite:"):
                show_invite = True
            elif is_join_dm_list_url(getattr(child, "url", None)):
                # The Disguild reminder's link button: keep it exactly as it was sent (never re-claimed, never re-derived).
                disguild_url = child.url
    return {"show_listing": show_listing, "show_invite": show_invite,
            "show_disguild": bool(disguild_url), "disguild_url": disguild_url}


def _iter_components(component):
    """Flattens one Components V2 tree node into itself plus any nested
    children (Container > Section/ActionRow > Button etc.), so callers
    can scan for a custom_id anywhere in the tree without knowing its
    exact shape."""
    yield component
    for child in getattr(component, "children", []) or []:
        yield from _iter_components(child)
    accessory = getattr(component, "accessory", None)
    if accessory is not None:
        yield from _iter_components(accessory)


def _disabled_view(interaction: discord.Interaction) -> discord.ui.LayoutView:
    def _disable_all(custom_id, component):
        return discord.ui.Button(
            label=component.label, style=component.style, emoji=component.emoji,
            custom_id=custom_id, disabled=True,
        )
    return _RebuiltCopyView(interaction.message.components, _disable_all)


class _PageNavButton(discord.ui.DynamicItem[discord.ui.Button], template=re.compile(r"^join_dm_page:(prev|next):(\d+):(-|\d+):(\d+)$").pattern):
    """Prev/Next on the main join-DM feature list. DynamicItem like every
    other button here, so paging survives bot restarts and never times
    out. Rebuilds the whole main view (not just itself) via
    build_join_dm_view — same as _WelcomeBackButton does — using the
    canonical full FEATURE_TOGGLES key order, since bot.py always shows
    every feature (nothing here depends on the specific set that was
    live when this button was first sent, so it's safe to recompute)."""

    def __init__(self, direction: str, guild_id: int, clone_id, current_page: int):
        self.direction = direction
        self.guild_id = guild_id
        self.clone_id = clone_id
        self.current_page = current_page
        label = "← Prev" if direction == "prev" else "Next →"
        super().__init__(discord.ui.Button(
            # row=3: rows 0-2 are reserved for the (up to 3) per-feature
            # buttons on this page, so nav has to sit below all of them,
            # not on row 1 — which used to collide/interleave with feature
            # buttons once there were more than 2 on a page.
            label=label, style=discord.ButtonStyle.secondary, row=3,
            custom_id=f"join_dm_page:{direction}:{guild_id}:{'-' if clone_id is None else clone_id}:{current_page}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        direction = match.group(1)
        guild_id = int(match.group(2))
        clone_part = match.group(3)
        clone_id = None if clone_part == "-" else int(clone_part)
        current_page = int(match.group(4))
        return cls(direction, guild_id, clone_id, current_page)

    async def callback(self, interaction: discord.Interaction):
        # Defer FIRST, before either await below — Discord expires the
        # interaction token 3 seconds after it's sent, and both
        # _enabled_feature_keys and _extract_layout_intro_title_notices
        # hit the DB (and the second one can also hit Discord's API for
        # notices). Under load that pair can easily blow past 3 seconds,
        # which used to surface to the owner as "Welcome Bot didn't
        # respond in time" and a 404 Unknown interaction in the logs when
        # edit_message ran on an already-expired token. Deferring is a
        # near-instant local ack with no DB dependency, so it beats the
        # window even when the rest of this doesn't.
        await interaction.response.defer()
        target_page = self.current_page + 1 if self.direction == "next" else self.current_page - 1
        all_feature_keys = list(FEATURE_TOGGLES.keys())
        enabled = await _enabled_feature_keys(self.guild_id, self.clone_id)
        guild = interaction.client.get_guild(self.guild_id)
        intro, title, notices = await _extract_layout_intro_title_notices(interaction, guild, self.guild_id, self.clone_id)
        join_offer = _offer_state_from_message(interaction.message)
        fresh_ad = await _fresh_ad_for_join_dm(interaction.client)
        new_view = build_join_dm_view(
            self.guild_id, clone_id=self.clone_id, feature_keys=all_feature_keys, page=target_page,
            intro=intro, title=title, notices=notices, enabled_keys=enabled,
            guild_name=guild.name if guild else None, join_offer=join_offer, fresh_ad=fresh_ad,
        )
        # One edit with the whole rebuilt layout — the embed and buttons
        # can no longer be two separate calls with two separate sources
        # of truth (that mismatch is exactly what let a page's fields and
        # buttons drift apart before). Since the response was already
        # deferred above, this has to go through edit_original_response
        # rather than response.edit_message (the initial response slot is
        # already used).
        await interaction.edit_original_response(view=new_view)


class _RemindLaterButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_remind:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                # row=4: always the last row, below any per-feature rows
                # (0-2) and Prev/Next (3) — pinned explicitly rather than
                # left to auto-placement so it can't drift onto row 3 and
                # collide with the nav buttons on a short (unpaginated) page.
                label="Remind me later", style=discord.ButtonStyle.secondary,
                emoji="⏰", custom_id=_encode("remind", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await db.set_join_dm_remind_later(self.guild_id, clone_id=self.clone_id, hours=24)
        await interaction.edit_original_response(view=_disabled_view(interaction))
        await interaction.followup.send("Got it — I'll send this again in a day.", ephemeral=True)


class _ConnectButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_connect:(\d+):(-|\d+)$"):
    """Opens the /connections hub (YouTube + Roblox). Blue = Discord's primary
    style (Discord has no yellow button colour)."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Connect", style=discord.ButtonStyle.primary,
                emoji="🔗", custom_id=_encode("connect", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_connect import Ctx, build_hub
        ctx = Ctx(interaction.user.id, interaction.guild, getattr(interaction.client, "clone_id", None))
        await interaction.response.send_message(view=build_hub(ctx), ephemeral=interaction.guild is not None)


class _ApplyFormButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_apply:(\d+):(-|\d+)$"):
    """"Applications" — same one-tap pattern as Anti-raid/Honeypot: resolves the guild from the
    custom_id (clicked from a DM), checks Manage Server, then posts the /application wizard into
    the server. Took Connect's slot on page 1 (Connect moved to page 2)."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Applications", style=discord.ButtonStyle.primary,
                emoji="📝", custom_id=_encode("apply", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.client.get_guild(self.guild_id)
        if guild is None:
            await interaction.followup.send("I'm not in that server any more.", ephemeral=True)
            return
        if not await user_can_manage_guild(guild, interaction.user.id):
            await interaction.followup.send("You need the **Manage Server** permission to create application forms.", ephemeral=True)
            return
        channel = _default_text_channel(guild)
        if channel is None:
            await interaction.followup.send(
                "I couldn't find a channel I'm able to post in — give me **Send Messages** in one and tap this again.",
                ephemeral=True)
            return
        try:
            from discord_bot.cogs.applications import open_wizard
            await open_wizard(guild, self.clone_id, interaction.user.id, channel=channel)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm apply wizard failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the wizard — make sure I can **Send Messages** in your server's channels.", ephemeral=True)
            return
        except Exception:
            logger.exception("join_dm apply wizard failed for guild %s", self.guild_id)
            await interaction.followup.send("Something went wrong — try again in a moment, or run `/application` in your server.", ephemeral=True)
            return
        await interaction.followup.send(f"📝 The application-form wizard is open in {channel.mention} — head there to build it.", ephemeral=True)


class _PartnershipButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_bump:(\d+):(-|\d+)$"):
    """"Partnership" = the bump network (most owners call it partnership).
    Red (danger) so it stands apart from the blue/green/grey buttons. Tapping
    it makes sure the server has a #bump channel (reusing the configured or an
    existing #bump one, otherwise auto-creating it) and posts the /bumpsetup
    wizard there. Needs Manage Server, same as the feature toggles."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Partnership (Bump)", style=discord.ButtonStyle.danger,
                emoji="🤝", custom_id=_encode("bump", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.client.get_guild(self.guild_id)
        if guild is None:
            await interaction.followup.send("I'm not in that server anymore.", ephemeral=True)
            return
        if not await user_can_manage_guild(guild, interaction.user.id):
            await interaction.followup.send(
                "You need Manage Server permission in that server to set up partnership.", ephemeral=True,
            )
            return

        from discord_bot.cogs.bump_setup import (
            BumpWizardView, _create_bump_channel_ex, ensure_bot_can_post, find_existing_bump_channels,
        )
        try:
            current = await db.bump_get_guild_config(self.guild_id, clone_id=self.clone_id) or {}
            channel = guild.get_channel(current.get("bump_channel_id")) if current.get("bump_channel_id") else None
            if channel is None:
                found = find_existing_bump_channels(guild)
                channel = found[0] if found else None
            created = False
            if channel is None:
                if not guild.me.guild_permissions.manage_channels:
                    await interaction.followup.send(
                        "I need the **Manage Channels** permission to create the bump channel — "
                        "grant it, or run `/bumpsetup` in your server.", ephemeral=True,
                    )
                    return
                channel, created = await _create_bump_channel_ex(interaction, guild=guild, user=interaction.user)

            if not await ensure_bot_can_post(channel):
                await interaction.followup.send(
                    f"I can't post in {channel.mention} and couldn't give myself access — "
                    "grant me **Send Messages** + **Embed Links** there, then tap this again.", ephemeral=True,
                )
                return
            wizard = BumpWizardView(interaction.user.id, current)
            wizard.channel_id = channel.id
            if created:
                wizard.created_channel_id = channel.id
            for item in wizard.children:
                if item.__class__.__name__ == "BumpChannelSelect":
                    item.default_values = [discord.Object(id=channel.id, type=discord.abc.GuildChannel)]
            await channel.send(
                content=f"{interaction.user.mention} started partnership (bump) setup from the setup DM — finish it below.",
                embed=wizard.build_embed(), view=wizard,
            )
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm partnership setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "I couldn't post in the bump channel — check my permissions there, or run `/bumpsetup` in your server.",
                ephemeral=True,
            )
            return
        except Exception:
            logger.exception("join_dm partnership setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "Something went wrong — try again in a moment, or run `/bumpsetup` in your server.", ephemeral=True,
            )
            return
        note = "created" if created else "ready"
        await interaction.followup.send(
            f"🤝 Partnership setup is {note} in {channel.mention} — head there to finish it.", ephemeral=True,
        )


class _HoneypotButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_honeypot:(\d+):(-|\d+)$"):
    """"Honeypot" — free trap channel for spam bots / hacked accounts.
    Same one-tap pattern as Partnership: needs Manage Server, auto-creates
    the #honeypot channel (reusing a configured/existing one first), posts
    the "do not post here" notice in it, and opens the settings panel as an
    ephemeral follow-up. All the logic lives in cogs/honeypot.py
    (open_honeypot), shared with the /honeypot slash command. Free for every
    server; only the extras inside the panel are premium. Grey (secondary) so it stands
    apart from the blue/green/red buttons beside it."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Honeypot", style=discord.ButtonStyle.secondary,
                emoji="🍯", custom_id=_encode("honeypot", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        from discord_bot.cogs.honeypot import _authorize, open_honeypot
        try:
            guild = await _authorize(interaction, self.guild_id)
            if guild is None:
                return
            await open_honeypot(interaction, guild, self.clone_id)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm honeypot setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "I couldn't set up the honeypot — check my permissions, or run `/honeypot` in your server.",
                ephemeral=True,
            )
        except Exception:
            logger.exception("join_dm honeypot setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "Something went wrong — try again in a moment, or run `/honeypot` in your server.",
                ephemeral=True,
            )


class _AntiRaidButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_antiraid:(\d+):(-|\d+)$"):
    """"Anti-raid" — same one-tap pattern as Honeypot: resolves the guild from
    the custom_id (this is clicked from a DM), checks Manage Server, then posts the
    anti-raid setup wizard into the server. Panel/auth logic lives in cogs/antiraid.py.
    Replaced the old "Enter code" (referral) button on page 1 of the join DM."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Anti-raid", style=discord.ButtonStyle.danger,
                emoji="🛡️", custom_id=_encode("antiraid", guild_id, clone_id),
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        from discord_bot.cogs.antiraid import _authorize, build_panel, resolve_log_channel
        try:
            guild = await _authorize(interaction, self.guild_id)
            if guild is None:
                return
            channel = _default_text_channel(guild)
            if channel is None:
                await interaction.followup.send(
                    "I couldn't find a channel I'm able to post in — give me **Send Messages** "
                    "in one and tap this again.", ephemeral=True,
                )
                return
            cfg = await db.get_antiraid_config(guild.id, clone_id=self.clone_id)
            log_channel = await resolve_log_channel(guild, self.clone_id, cfg)
            note = ("" if cfg.get("enabled") else
                    f"👋 {interaction.user.mention} opened this from the setup DM — go through the steps, then tap **Turn on**.")
            # Posted straight into the server (not an ephemeral DM follow-up) so the wizard's
            # pickers/buttons run inside the guild. Its items are DynamicItems keyed by guild_id.
            from modules.antiraid_pro import is_premium
            premium = await is_premium(guild.id, self.clone_id)
            await channel.send(
                view=build_panel(guild, self.clone_id, cfg, log_channel, note=note, premium=premium),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm antiraid setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "I couldn't post the anti-raid setup — make sure I can **Send Messages** in your server's channels, then try again.",
                ephemeral=True,
            )
            return
        except Exception:
            logger.exception("join_dm antiraid setup failed for guild %s", self.guild_id)
            await interaction.followup.send("Something went wrong — try again in a moment.", ephemeral=True)
            return
        await interaction.followup.send(
            f"🛡️ Anti-raid setup is open in {channel.mention} — head there to finish it.", ephemeral=True,
        )


class _AdvertiseModal(discord.ui.Modal, title="Advertise with us"):
    what = discord.ui.TextInput(label="What do you want to advertise?", max_length=200)
    link = discord.ui.TextInput(label="Link (server invite, website, store)", max_length=300, required=False)
    details = discord.ui.TextInput(
        label="Details: audience, duration, budget", style=discord.TextStyle.paragraph, max_length=1000, required=False,
    )
    contact = discord.ui.TextInput(label="Best way to reach you (Discord tag, email)", max_length=100, required=False)

    def __init__(self, guild_id: int, clone_id=None):
        super().__init__()
        self.guild_id = guild_id
        self.clone_id = clone_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.client.get_guild(self.guild_id)
        # Saved BEFORE the owner DM (it used to be after) so the DM can say whether
        # the save worked. Records this in ad_submissions (same table/flow as /ad submit) so
        # it gets an id, shows up in /ad pending|status, and — once paid —
        # auto-approves the same way via payments_manual._unlock_ad_placement.
        # This modal has no separate "budget" field (it's free text inside
        # `details`), so the Gumroad checkout is prefilled at the
        # AD_PLACEMENT_FEE_USD minimum; it's still pay-what-you-want, so the
        # advertiser can raise it on the Gumroad page itself if they offered more.
        ad_id = await submit_ad(
            interaction.user.id,
            company_name=str(interaction.user)[:100],
            ad_title=str(self.what)[:200],
            ad_description=str(self.details) or "(no details provided)",
            target_url=str(self.link) or "N/A",
            budget_usd=AD_PLACEMENT_FEE_USD,
        )
        embed = discord.Embed(title="📣 New advertising request", colour=discord.Colour.gold())
        embed.add_field(name="Advertising", value=str(self.what)[:1024], inline=False)
        if str(self.link):
            embed.add_field(name="Link", value=str(self.link)[:1024], inline=False)
        if str(self.details):
            embed.add_field(name="Details", value=str(self.details)[:1024], inline=False)
        if str(self.contact):
            embed.add_field(name="Contact", value=str(self.contact)[:1024], inline=False)
        if ad_id:
            embed.add_field(name="Status", value=f"✅ Saved as ad **#{ad_id}** — review it with `/ad pending`", inline=False)
        else:
            embed.colour = discord.Colour.red()
            embed.add_field(
                name="Status",
                value="⚠️ NOT SAVED (database error) — this will NOT show in `/ad pending`. "
                      "Search the bot log for `Error submitting ad`.",
                inline=False,
            )
        embed.set_footer(text=f"From {interaction.user} ({interaction.user.id}) • server: {guild.name if guild else self.guild_id}")

        for owner_id in getattr(_cfg, "DISCORD_OWNER_BROADCAST_IDS", ()):
            try:
                user = interaction.client.get_user(owner_id) or await interaction.client.fetch_user(owner_id)
                await user.send(embed=embed)
            except Exception:
                logger.warning("swallowed exception in _AdvertiseModal.on_submit", exc_info=True)
                continue

        placement_note = (
            "\n\nOnce approved, this ad is placed in the combined join DM and in every "
            "clone's bump channel."
            + (f" Want an image on it? Run `/ad image ad_id:{ad_id}` and attach one." if ad_id else "")
        )

        if not ad_id:
            await interaction.followup.send(
                f"Thanks! Your request was sent. Join our support server to talk about pricing: "
                f"{DISCORD_SUPPORT_SERVER_INVITE}{placement_note}",
                ephemeral=True,
            )
            return

        reference = f"gum_ad_placement_{interaction.user.id}_{secrets.token_hex(4)}_ad{ad_id}"
        await start_gumroad_payment(
            interaction, "ad_placement", f"${AD_PLACEMENT_FEE_USD:.2f}+",
            guild_id=self.guild_id, reference=reference, amount_usd=AD_PLACEMENT_FEE_USD,
        )
        await interaction.followup.send(placement_note.strip(), ephemeral=True)


class _AdvertiseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_advertise:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                label="Advertise with us", style=discord.ButtonStyle.success,
                emoji="📣", custom_id=_encode("advertise", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_AdvertiseModal(self.guild_id, self.clone_id))


_REFERRAL_MESSAGES = {
    "applied": "✅ Applied! Thanks, your friend just got credit for referring you.",
    "already_set": "You've already used a referral code. It only works once per person, ever.",
    "self": "You can't use your own referral code.",
    "not_found": "That code doesn't match anyone. Double-check it and try again.",
    "error": "❌ Something went wrong. Try again.",
}


class _ReferralCodeModal(discord.ui.Modal, title="Enter a referral code"):
    def __init__(self):
        super().__init__(timeout=300)
        self.code = discord.ui.TextInput(label="Code from your friend", max_length=32, placeholder="e.g. AB12CD34")
        self.add_item(self.code)

    async def on_submit(self, interaction: discord.Interaction):
        from modules.referrals import use_referral_code
        await interaction.response.defer(ephemeral=True)
        result = await use_referral_code(interaction.user.id, self.code.value.strip())
        await interaction.followup.send(_REFERRAL_MESSAGES.get(result.get("reason"), _REFERRAL_MESSAGES["error"]),
                                        ephemeral=True)


class _ReferralCodeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_refcode:(\d+):(-|\d+)$"):
    """No longer rendered on the join DM (replaced by _AntiRaidButton); stays registered
    so "Enter code" buttons on already-sent DMs keep working.

    Lets whoever added the bot say who referred them. Same redemption as /referral use
    (counts toward referral giveaways)."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(label="Enter code", style=discord.ButtonStyle.primary,
                              emoji="🎁", custom_id=_encode("refcode", guild_id, clone_id))
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_ReferralCodeModal())


class _DontAskAgainButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_dismiss:(\d+):(-|\d+)$"):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(
            discord.ui.Button(
                # row=4: sits next to Remind me later, same reasoning as above.
                label="Don't ask again", style=discord.ButtonStyle.danger,
                emoji="🚫", custom_id=_encode("dismiss", guild_id, clone_id), row=4,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await db.set_join_dm_dismissed(self.guild_id, clone_id=self.clone_id)
        await interaction.edit_original_response(view=_disabled_view(interaction))
        await interaction.followup.send("Understood — I won't send this again.", ephemeral=True)


def _default_text_channel(guild: discord.Guild):
    """Best-effort channel to default a feature into when it needs one and
    the owner hasn't picked one: system channel first, else the first text
    channel the bot can actually post in."""
    if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
        return guild.system_channel
    for channel in guild.text_channels:
        if channel.permissions_for(guild.me).send_messages:
            return channel
    return None


class _AutomodOptionsView(discord.ui.View):
    """Short-lived ephemeral follow-up shown right after "Turn on:
    Auto-moderation" — lets the owner pick the violation action and
    mass-mention threshold without typing `/automod action` /
    `/automod mentionthreshold`. Ephemeral and only useful in the few
    seconds after the tap, so a plain timeout=180 View (not a
    DynamicItem) is fine here — the toggle itself already happened and
    never expires; this is just a nicety on top of it."""

    def __init__(self, guild_id: int, clone_id):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.clone_id = clone_id

    @discord.ui.select(
        placeholder="Violation action", options=[
            discord.SelectOption(label="Warn", value="warn"),
            discord.SelectOption(label="Timeout 10 min", value="timeout"),
            discord.SelectOption(label="Delete only", value="delete"),
        ],
    )
    async def action_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        await interaction.response.defer(ephemeral=True)
        fields = {"action": select.values[0]}
        if select.values[0] == "timeout":
            fields["timeout_minutes"] = 10
        await db.set_automod_config(self.guild_id, clone_id=self.clone_id, **fields)
        await interaction.followup.send(f"Violations now trigger: **{select.values[0]}**.", ephemeral=True)

    @discord.ui.select(
        placeholder="Mass-mention threshold", options=[
            discord.SelectOption(label=f"{n} mentions", value=str(n)) for n in (3, 5, 8, 12)
        ],
    )
    async def threshold_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        await interaction.response.defer(ephemeral=True)
        await db.set_automod_config(self.guild_id, clone_id=self.clone_id, anti_mention_threshold=int(select.values[0]))
        await interaction.followup.send(f"Mass-mention threshold set to {select.values[0]}.", ephemeral=True)


class _LevelingOptionsView(discord.ui.View):
    """Same idea as _AutomodOptionsView, for the XP-per-minute rate."""

    def __init__(self, guild_id: int, clone_id):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.clone_id = clone_id

    @discord.ui.select(
        placeholder="XP per minute (voice + text)", options=[
            discord.SelectOption(label="Slow (5 xp/min)", value="5"),
            discord.SelectOption(label="Default (10 xp/min)", value="10"),
            discord.SelectOption(label="Fast (20 xp/min)", value="20"),
        ],
    )
    async def rate_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        await interaction.response.defer(ephemeral=True)
        await db.set_voice_xp_config(self.guild_id, clone_id=self.clone_id, xp_per_minute=int(select.values[0]))
        await interaction.followup.send(f"XP rate set to {select.values[0]}/min.", ephemeral=True)


class _WelcomeBackButton(discord.ui.DynamicItem[discord.ui.Button], template=re.compile(r"^join_dm_wsub_back:(\d+):(-|\d+)$").pattern):
    """Back button on the welcome sub-screen. DynamicItem (not a plain
    View button) for the same reason the main feature buttons are — the
    guild_id/clone_id ride in the custom_id, so this survives bot
    restarts and never times out, matching the rest of the wizard."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Back", style=discord.ButtonStyle.secondary, emoji="⬅️", row=1,
            custom_id=f"join_dm_wsub_back:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        # Defer first — see _PageNavButton.callback for why: the two
        # awaits below can outrun Discord's 3-second interaction-token
        # window, and deferring is the near-instant ack that beats it.
        await interaction.response.defer()
        all_feature_keys = list(FEATURE_TOGGLES.keys())
        enabled = await _enabled_feature_keys(self.guild_id, self.clone_id)
        enabled.add("welcome")  # got here by just turning welcome on
        intro, title, notices = await _build_main_join_dm_parts(interaction.client, self.guild_id, self.clone_id)
        main_view = build_join_dm_view(
            self.guild_id, clone_id=self.clone_id, feature_keys=all_feature_keys,
            intro=intro, title=title, notices=notices, enabled_keys=enabled,
        )
        # attachments=[] clears the welcome-card image left on the message
        # from the preview screen — otherwise Discord keeps serving it even
        # though the new layout no longer references it. Goes through
        # edit_original_response now that the initial response is deferred.
        await interaction.edit_original_response(view=main_view, attachments=[])


class _WelcomeEditButton(discord.ui.DynamicItem[discord.ui.Button], template=re.compile(r"^join_dm_wsub_edit:(\d+):(-|\d+)$").pattern):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Edit message", style=discord.ButtonStyle.secondary, emoji="📝",
            custom_id=f"join_dm_wsub_edit:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs.welcome import WelcomeNudgeEditModal
        # send_modal() must be this interaction's literal first response —
        # there's no deferring around a slow DB call the way other buttons
        # do. A short timeout here means a slow/contended pool still opens
        # the modal (with an empty default the user can retype) instead of
        # blowing the 3-second ack window and showing "didn't respond in
        # time" — see get_pool()'s comment in database.py for the deeper
        # fix (pool size) this is paired with.
        try:
            config = await asyncio.wait_for(
                db.get_welcome_config(self.guild_id, clone_id=self.clone_id), timeout=2.0
            )
            current_template = config.get("message_template") or ""
            channel_id = config.get("channel_id")
        except asyncio.TimeoutError:
            current_template = ""
            channel_id = None

        # Guard against a duplicate/late dispatch of this same interaction
        # (e.g. a gateway resume replaying the event, or the DB call above
        # eating enough of the 3s window that a race lets this callback run
        # twice). send_modal() must be a first response, so if something
        # already acknowledged this interaction, don't try again.
        if interaction.response.is_done():
            return
        try:
            await interaction.response.send_modal(
                WelcomeNudgeEditModal(self.guild_id, channel_id, current_template)
            )
        except discord.HTTPException as e:
            if e.code != 40060:  # already acknowledged — safe to swallow
                raise


class _WelcomeChannelButton(discord.ui.DynamicItem[discord.ui.Button], template=re.compile(r"^join_dm_wsub_chan:(\d+):(-|\d+)$").pattern):
    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Change channel", style=discord.ButtonStyle.secondary, emoji="📌",
            custom_id=f"join_dm_wsub_chan:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "Pick a channel with `/welcome setup` — this DM can't browse your server's channel list.",
            ephemeral=True,
        )


class _WelcomeDeliveryButton(discord.ui.DynamicItem[discord.ui.Button], template=re.compile(r"^join_dm_wsub_deliv:(\d+):(-|\d+)$").pattern):
    """Toggles delivery_mode between 'channel' and 'dm' right from the
    join DM's welcome sub-screen. DynamicItem for the same restart-proof/
    no-timeout reason as its siblings here — guild_id/clone_id ride in
    the custom_id instead of any in-memory state."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Switch to DM delivery", style=discord.ButtonStyle.secondary, emoji="✉️",
            custom_id=f"join_dm_wsub_deliv:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        new_mode = "channel" if config.get("delivery_mode") == "dm" else "dm"
        await db.set_welcome_config(self.guild_id, clone_id=self.clone_id, delivery_mode=new_mode)
        guild = interaction.client.get_guild(self.guild_id)
        config["delivery_mode"] = new_mode
        container, file = await _welcome_preview_container(guild, config, interaction.user)
        sub_view = build_welcome_sub_view(self.guild_id, self.clone_id, container, delivery_mode=new_mode, dm_fallback=bool(config.get("dm_fallback_to_channel")))
        await interaction.edit_original_response(view=sub_view, attachments=[file])


class _WelcomeDmFallbackButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_wsub_dmfb:(\d+):(-|\d+)$"):
    """Phase 6b: the same "DMs closed: post in channel" switch as the /welcome wizard, on the join DM's welcome
    sub-screen. Only shown while delivery is DM. Needs a welcome channel to be turned on."""

    def __init__(self, guild_id: int, clone_id=None, on: bool = False):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label=f"DMs closed: post in channel ({'on' if on else 'off'})",
            style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary, emoji="📬",
            custom_id=f"join_dm_wsub_dmfb:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        turning_on = not config.get("dm_fallback_to_channel")
        if turning_on and not config.get("channel_id"):
            await interaction.followup.send(
                "Pick a welcome channel first (use **Change channel** or `/welcome setup`), so I know where to post "
                "when someone's DMs are closed.", ephemeral=True)
            return
        await db.set_welcome_dm_fallback(self.guild_id, self.clone_id, turning_on)
        guild = interaction.client.get_guild(self.guild_id)
        config["dm_fallback_to_channel"] = turning_on
        container, file = await _welcome_preview_container(guild, config, interaction.user)
        sub_view = build_welcome_sub_view(self.guild_id, self.clone_id, container,
                                          delivery_mode=config.get("delivery_mode") or "channel",
                                          dm_fallback=turning_on)
        await interaction.edit_original_response(view=sub_view, attachments=[file])


class _WelcomeCardOptionsButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_wsub_cards:(\d+):(-|\d+)$"):
    """Opens the full welcome-card wizard (themes/looks, avatar shape, sticker,
    Preview, Customize Card) as its own message."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Card options", style=discord.ButtonStyle.primary, emoji="🎨",
            custom_id=f"join_dm_wsub_cards:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_welcome import fetch_goodbye, open_wizard_message
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        view, tv_kwargs = await open_wizard_message(
            interaction, self.guild_id, self.clone_id, interaction.user.id, config,
            goodbye=await fetch_goodbye(self.guild_id, self.clone_id))
        await interaction.followup.send(view=view, ephemeral=interaction.guild is not None, **tv_kwargs)


class _WelcomeCustomizeCardButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_wsub_custom:(\d+):(-|\d+)$"):
    """\"Customize Card\" on the welcome sub-screen: opens the same ultra-card wizard as the /welcome setup wizard's
    Customize Card button (own background, banner, colours, heading; one-time unlock; the free trial is closed to new servers).
    DynamicItem like its siblings, so it survives bot restarts and never times out. Needs Manage Server in that server."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Customize Card", style=discord.ButtonStyle.success, emoji="🖼️",
            custom_id=f"join_dm_wsub_custom:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_welcome import _check_access
        if not await _check_access(interaction, None, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        from discord_bot.cogs._views_card_customize import open_customize_wizard
        await open_customize_wizard(interaction, self.guild_id, self.clone_id)


class _WelcomePreviewRefreshButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_wsub_prev:(\d+):(-|\d+)$"):
    """Re-renders the card preview on this screen (use after changing card options)."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Preview", style=discord.ButtonStyle.success, emoji="👁️",
            custom_id=f"join_dm_wsub_prev:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        clone_part = match.group(2)
        return cls(int(match.group(1)), None if clone_part == "-" else int(clone_part))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.client.get_guild(self.guild_id)
        config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
        container, file = await _welcome_preview_container(guild, config, interaction.user)
        sub_view = build_welcome_sub_view(self.guild_id, self.clone_id, container, delivery_mode=config.get("delivery_mode") or "channel", dm_fallback=bool(config.get("dm_fallback_to_channel")))
        await interaction.edit_original_response(view=sub_view, attachments=[file])


def build_welcome_sub_view(guild_id: int, clone_id, welcome_container: discord.ui.Container, delivery_mode: str = "channel",
                           dm_fallback: bool = False) -> "WelcomeSubLayoutView":
    """Wraps the already-built welcome-preview Container (see
    _welcome_preview_container) together with its action buttons into one
    LayoutView. Components V2, not the old classic View+embed: once the
    parent join-DM message is sent as Components V2 (which the main
    quickstart wizard now always is), Discord permanently forbids embeds
    on that message, even on a later edit — there is no opting back out.
    So this sub-screen has to be V2 too, or editing into it would be
    rejected by Discord outright."""
    return WelcomeSubLayoutView(guild_id, clone_id, welcome_container, delivery_mode, dm_fallback)


class WelcomeSubLayoutView(discord.ui.LayoutView):
    def __init__(self, guild_id: int, clone_id, welcome_container: discord.ui.Container, delivery_mode: str,
                 dm_fallback: bool = False):
        super().__init__(timeout=None)
        row = discord.ui.ActionRow(
            _WelcomeEditButton(guild_id, clone_id),
            _WelcomeChannelButton(guild_id, clone_id),
        )
        delivery_btn = _WelcomeDeliveryButton(guild_id, clone_id)
        # Label reflects the mode this button will switch TO, matching
        # the rest of the sub-screen's action-button phrasing.
        delivery_btn.item.label = "Switch to channel delivery" if delivery_mode == "dm" else "Switch to DM delivery"
        row.add_item(delivery_btn)
        if delivery_mode == "dm":
            row.add_item(_WelcomeDmFallbackButton(guild_id, clone_id, bool(dm_fallback)))     # Phase 6b
        welcome_container.add_item(row)
        row2 = discord.ui.ActionRow(
            _WelcomeCardOptionsButton(guild_id, clone_id),
            _WelcomeCustomizeCardButton(guild_id, clone_id),
            _WelcomePreviewRefreshButton(guild_id, clone_id),
            _WelcomeBackButton(guild_id, clone_id),
        )
        welcome_container.add_item(row2)
        self.add_item(welcome_container)


async def _build_main_join_dm_parts(client, guild_id: int, clone_id) -> tuple:
    """Rebuilds the main join-DM's title/intro/notices live from the same
    sources bot.py's _send_combined_owner_join_dm used originally
    (automod's log-channel/word-filter notice, ship's onboarding blurb —
    QUICKSTART_ITEMS itself isn't needed here since the feature Sections
    are rebuilt straight from FEATURE_TOGGLES by build_join_dm_view).
    Used by Back and page-nav so both work even after a bot restart, when
    nothing about the original message object is available — only the
    guild_id/clone_id encoded in the button's own custom_id. Returns
    (intro, title, notices) for build_join_dm_view."""
    guild = client.get_guild(guild_id)
    title = "🚀 Thanks for adding me!"
    intro = f"Here's everything worth knowing about **{guild.name if guild else 'your server'}** in one message:"
    intro += "\n\n🔁 **Need this again?** Run `/start` anytime in your server and I'll DM you this setup guide again."
    notices = []
    automod_cog = client.get_cog("AutomodCog")
    if automod_cog and guild:
        try:
            for notice_title, body in await automod_cog.build_join_notice_fields(guild, clone_id=clone_id):
                notices.append((notice_title, body))
        except Exception:
            logger.warning("swallowed exception in _build_main_join_dm_parts", exc_info=True)
            pass
    ship_cog = client.get_cog("ShipCog")
    if ship_cog and guild:
        try:
            field = await ship_cog.build_join_notice_field(guild)
            if field:
                notices.append((field[0], field[1]))
        except Exception:
            logger.warning("swallowed exception in _build_main_join_dm_parts", exc_info=True)
            pass
    return intro, title, notices


async def _extract_layout_intro_title_notices(interaction, guild, guild_id: int, clone_id) -> tuple:
    """Thin alias so page-nav can share the exact same rebuild logic Back
    uses — always recomputed fresh rather than parsed back out of the
    clicked message, since the live word-filter/Ship status can have
    changed since the message was first sent."""
    return await _build_main_join_dm_parts(interaction.client, guild_id, clone_id)


async def _welcome_preview_container(guild: discord.Guild, config: dict, owner: discord.abc.User):
    """Renders the same default welcome-card image members actually see
    (modules/welcome_card.render_welcome_card — identical call to the one
    /welcome preview uses), not a text-only mockup. Uses the server
    owner's own avatar as the stand-in member (there's no real new
    member to render yet) since they're the one viewing this DM. Returns
    (Container, File) — Components V2's TextDisplay + MediaGallery
    replace the old embed title/description + set_image, since this
    sub-screen now has to render on the same (already Components V2)
    message as the main quickstart wizard, where embeds are permanently
    disallowed. The caller must still pass the returned File via
    attachments=/files= alongside the view — referencing it from
    MediaGalleryItem doesn't upload it by itself."""
    import io
    import aiohttp
    from modules.welcome_card import render_welcome_card
    from discord_bot.cogs.welcome import _fetch_sticker_bytes

    channel = guild.get_channel(config.get("channel_id")) if config.get("channel_id") else None
    if config.get("delivery_mode") == "dm":
        destination_note = "Sending as a **direct message** to each new member."
    else:
        destination_note = f"Posting in {channel.mention if channel else 'no channel set'}."
    async with aiohttp.ClientSession() as session:
        async with session.get(str(owner.display_avatar.replace(size=256).url), timeout=aiohttp.ClientTimeout(total=10)) as resp:
            avatar_bytes = await resp.read()
        sticker_bytes = await _fetch_sticker_bytes(session, config.get("sticker_url"))
    card_bytes, image_format = await asyncio.to_thread(
        render_welcome_card,
        avatar_bytes, owner.display_name, f"Member #{guild.member_count}",
        background_color=config.get("background_color"), accent_color=config.get("accent_color"),
        sticker_bytes=sticker_bytes, animate=(config.get("card_style") == "gif"),
        guild_name=guild.name, use_template=config.get("use_template", True),
    )
    ext = "gif" if image_format == "GIF" else "png"
    file = discord.File(fp=io.BytesIO(card_bytes), filename=f"preview.{ext}")

    container = discord.ui.Container(accent_colour=discord.Color.green())
    container.add_item(discord.ui.TextDisplay(
        f"## ✅ Welcome messages are on\n{destination_note} Here's the default card new members will see:"
    ))
    container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(media=file)))
    return container, file


async def _enable_downloadhub(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Same auto-create-#downloads path as DownloadCreateChannelButton in
    _views_download_wizard.py (that file's the source of truth for the
    actual channel-creation + panel-posting logic — reused here rather
    than duplicated so the two never drift apart). Only difference: if a
    downloads channel/config already exists for this guild, this doesn't
    touch it or create a second one — just points the owner at the
    existing one, since re-running channel creation from a DM button
    (unlike the explicit /setup downloadhub wizard) isn't something an
    owner would expect to duplicate."""
    existing = await db.get_download_config(guild.id, clone_id=clone_id)
    existing_channel_id = existing.get("channel_id")
    if existing_channel_id and guild.get_channel(existing_channel_id) is not None:
        return True, f"Downloadhub is already set up in <#{existing_channel_id}>."

    from discord_bot.cogs._views_download_wizard import _post_submit_panel
    try:
        channel = await guild.create_text_channel("downloads", reason="Set up via the join-DM Downloadhub button")
    except discord.Forbidden:
        return False, "I don't have permission to create channels here — create one and try `/setup downloadhub`."
    await db.set_download_config(guild.id, clone_id=clone_id, channel_id=channel.id, channel_auto_created=True)
    await _post_submit_panel(interaction, guild.id, clone_id, channel)
    return True, f"Downloadhub is set up in {channel.mention} — members can submit music/video links or upload files there."


async def _enable_channels(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Unlike every other FEATURE_TOGGLES handler, this doesn't toggle
    anything itself — it responds directly (editing this same message into
    setup_channels.SetupSuggestView) and returns None/None so the generic
    success/rebuilt-button path in _FeatureToggleButton.callback is skipped
    entirely. That view already does this job properly (per-channel
    Create/Skip/Rename + Create All) — this used to also bulk-create every
    missing channel on a single tap AND a second, separate DM with that
    same picker view was sent right after, so the owner got asked to set
    up channels twice through two different, disconnected messages, and
    whichever one they used first left the other showing stale Create
    buttons for channels that no longer existed. Routing through one
    message removes both problems: there's only ever one live
    channel-creation UI, so nothing is left behind to go stale."""
    from discord_bot.cogs.setup_channels import scan_missing_channels, build_suggestions_layout_view
    missing = await scan_missing_channels(guild, clone_id)
    layout = build_suggestions_layout_view(guild, missing)
    # NOT interaction.response.edit_message(...): the caller
    # (_FeatureToggleButton.callback) already called
    # interaction.response.defer(...) before reaching this handler, so the
    # response slot is used up — a second interaction.response.* call here
    # raises discord.InteractionResponded. edit_original_response is the
    # correct way to edit the message after a defer (see how the "welcome"
    # sub-screen swap and the generic rebuilt-button path both do this a
    # few lines below in that same callback).
    await interaction.edit_original_response(view=layout)
    return None, None


async def _enable_tickets(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Opens the ticket setup wizard (panel channel, support role, ticket category, welcome message, Post panel) in the
    server's default channel, the same wizard `/ticket setup` shows. It used to post a bare panel straight into a new
    #tickets channel with no support role; now the owner is walked through the setup first and nothing is posted until
    they press Post panel. The wizard re-checks who may use it, so showing it in the server is safe."""
    from discord_bot.cogs._views_ticket_wizard import build_wizard_view, remember_wizard_message
    channel = _default_text_channel(guild)
    if channel is None:
        return False, ("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one and tap "
                       "Support tickets again, or run `/ticket setup` in a channel yourself.")
    await db.set_ticket_config(guild.id, clone_id=clone_id, wizard_invoker_id=interaction.user.id)
    config = dict(await db.get_ticket_config(guild.id, clone_id=clone_id))
    config["clone_id"] = clone_id
    try:
        premium = bool(await db.is_guild_premium_active(guild.id, clone_id))
    except Exception:
        logger.warning("swallowed exception in _enable_tickets", exc_info=True)
        premium = False
    try:
        sent = await channel.send(view=build_wizard_view(guild, config, premium),
                                  allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException):
        logger.exception("join_dm ticket setup failed for guild %s", guild.id)
        return False, "I couldn't post the ticket setup. Make sure I can **Send Messages** and **Embed Links** in your server."
    await remember_wizard_message(guild.id, clone_id, interaction.user.id, channel.id, sent.id)
    await interaction.followup.send(
        f"🎫 Ticket setup is open in {channel.mention}. Pick the panel channel, the support role and the ticket category, "
        "then press **Post panel**.", ephemeral=True)
    return None, ""        # None: this handler already answered


async def _enable_welcome(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/welcome setup`."
    await db.set_welcome_config(guild.id, clone_id=clone_id, enabled=True, channel_id=channel.id)
    return True, (f"Welcome messages are on in {channel.mention}. Change it anytime with `/welcome setup` "
                  "— the 👋 Goodbye button there sets up a message for members who leave.")


async def _enable_automod(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    await db.set_automod_config(guild.id, clone_id=clone_id, word_filter_enabled=True)
    return True, "Word filter is on with the starter list."


async def _enable_reaction_roles(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    # A panel needs at least one role to be useful, and we can't safely
    # guess which role the owner wants — so this posts an empty starter
    # panel (same as /reactionrole create with defaults) in one tap, and
    # points them at /reactionrole add for the one step that genuinely
    # needs a role picker.
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/reactionrole create`."
    embed = discord.Embed(
        title="Get your roles", description="Tap a button below to get a role.",
        color=discord.Color.blurple(),
    )
    msg = await channel.send(embed=embed)
    return True, (
        f"Panel posted in {channel.mention}. Add roles to it with "
        f"`/reactionrole add message_id:{msg.id} role:<role> label:<text>`."
    )


async def _enable_custom_role_panel(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Auto-creates (or reuses) a #custom-roles channel and posts the
    persistent "Get Custom Role" panel — same create-if-missing,
    reuse-if-it-already-exists shape as _enable_downloadhub/_enable_tickets
    above. The panel button (CustomRolePanelButton) launches the exact same
    buy-or-wizard flow as running /customrole directly."""
    from discord_bot.cogs._views_custom_role import post_custom_role_panel

    existing = await db.get_custom_role_panel(guild.id, clone_id=clone_id)
    existing_channel_id = existing.get("panel_channel_id") if existing else None
    existing_channel = guild.get_channel(existing_channel_id) if existing_channel_id else None
    if existing_channel is not None:
        return True, f"Custom Role panel is already posted in {existing_channel.mention}."

    try:
        channel = await guild.create_text_channel("custom-roles", reason="Custom Role panel set up via join-DM button")
    except discord.Forbidden:
        return False, "I don't have permission to create channels here — create one and try `/customrole`."

    msg = await post_custom_role_panel(channel, guild.id, clone_id)
    await db.set_custom_role_panel(guild.id, channel.id, msg.id, clone_id=clone_id)
    return True, f"Custom Role panel posted in {channel.mention} — members can buy and style their own role there."


async def _enable_leveling(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    channel = _default_text_channel(guild)
    await db.set_voice_xp_config(guild.id, clone_id=clone_id, enabled=True)
    if channel is not None:
        await db.set_leveling_config(guild.id, clone_id=clone_id, announce_channel_id=channel.id)
    return True, "Leveling / XP is on."


async def _enable_analytics(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    # Analytics is a read-only report, not a toggle — nothing to persist.
    return True, "Run `/serveranalytics` anytime for a snapshot — nothing to turn on here."


def _is_general_chat_channel(guild: discord.Guild, channel) -> bool:
    """True for the channel an old version of _enable_bump used to default the
    bump network into: the server's system channel / #general. Ads and other
    servers' bumps don't belong in the main chat."""
    if channel is None or "bump" in _plain_name(channel.name):
        return False
    return channel == _default_text_channel(guild) or "general" in _plain_name(channel.name)


def _catch_guild_allowed(guild_id: int) -> bool:
    from modules.catch_gate import guild_allowed
    return guild_allowed(guild_id)


async def _enable_catch(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Turns creature catching on, spawning in a dedicated #wild-zone channel
    (an already-configured spawn channel is kept; an existing #wild-zone is
    reused; otherwise it is created when the bot has Manage Channels). NEVER
    falls back to the system channel / #general, so spawns can't bury the
    main chat."""
    from dataclasses import replace
    from modules.catch_gate import SUPPORT_ONLY_REASON, set_feature_flag
    from modules.catch_setup import load_setup, save_setup

    if not _catch_guild_allowed(guild.id):
        return False, f"Creature catching isn't open to this server yet: {SUPPORT_ONLY_REASON}."
    setup = await load_setup(guild.id, clone_id)
    channel = next((guild.get_channel(c) for c in setup.spawn_channel_ids if guild.get_channel(c)), None)
    if channel is None:
        channel = discord.utils.get(guild.text_channels, name="wild-zone")
        if channel is None:
            if not guild.me.guild_permissions.manage_channels:
                return False, (
                    "I need **Manage Channels** to create #wild-zone for the creatures. Give me that "
                    "permission, or open `/catch` → **Server setup** and pick the spawn channels yourself."
                )
            channel = await guild.create_text_channel("wild-zone", reason="Creature catching setup")
        setup = setup.with_spawn_channels([channel.id])
    setup = replace(setup, enabled=True)
    await save_setup(guild.id, setup, clone_id)
    await set_feature_flag(
        guild.id, clone_id, "game", True, updated_by=interaction.user.id, reason="Join DM toggle",
    )
    return True, (
        f"Creature catching is on — wild creatures will appear in {channel.mention}. Members play with "
        "`/catch`. Change spawn speed or channels any time from `/catch` → **Server setup**."
    )


async def _enable_bump(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Turns the bump network on in a dedicated #bump channel — reuses the
    configured one (unless it's the old #general default) or an existing
    #bump, else creates a bot-posting-only #bump. NEVER falls back to the
    system channel / first text channel like other one-tap features do: that
    put other servers' bumps and sponsored ads into #general."""
    from discord_bot.cogs.bump_setup import (
        _create_bump_channel_ex, ensure_bot_can_post, ensure_server_listing, find_existing_bump_channels,
    )
    from database import get_pool

    current = await db.bump_get_guild_config(guild.id, clone_id=clone_id) or {}
    channel = guild.get_channel(current["bump_channel_id"]) if current.get("bump_channel_id") else None
    if channel is None or _is_general_chat_channel(guild, channel):
        found = find_existing_bump_channels(guild)
        channel = found[0] if found else None
    created = False
    if channel is None:
        if not guild.me.guild_permissions.manage_channels:
            return False, (
                "I need the **Manage Channels** permission to create a #bump channel — grant it, "
                "or run `/bumpsetup` and pick a channel."
            )
        try:
            channel, created = await _create_bump_channel_ex(interaction, guild=guild, user=interaction.user)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("_enable_bump couldn't create #bump in guild %s", guild.id)
            return False, "I couldn't create a #bump channel — run `/bumpsetup` and pick one."
    if not await ensure_bot_can_post(channel):
        return False, (
            f"I can't post in {channel.mention} and couldn't give myself access — "
            "grant me **Send Messages** + **Embed Links** there, then try again."
        )
    await db.bump_set_guild_config(
        guild_id=guild.id, clone_id=clone_id, configured_by=interaction.user.id,
        bump_channel_id=channel.id, receives_bumps=True,
    )
    if created:
        try:
            pool = await get_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE bump_guild_config SET channel_auto_created = TRUE "
                    "WHERE guild_id = $1 AND COALESCE(clone_id, -1) = COALESCE($2, -1)",
                    guild.id, clone_id,
                )
        except Exception:
            logger.exception("_enable_bump couldn't flag channel_auto_created for guild %s", guild.id)
    await ensure_server_listing(interaction.client, guild, clone_id, interaction.user.id)
    return True, f"Bump network is on in {channel.mention}. Fine-tune the listing with `/bumpsetup`."


async def _enable_starboard(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    # set_starboard_config only overrides the fields you pass — threshold
    # and emoji fall back to their existing (or default 5 / ⭐) values, so
    # a channel is the only thing this one-tap needs to supply.
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/starboard setup`."
    await db.set_starboard_config(guild.id, clone_id=clone_id, channel_id=channel.id)
    return True, f"Starboard is on in {channel.mention} — posts hitting 5 ⭐ get pinned there. Adjust with `/starboard setup`."


async def _birthday_config(guild_id: int, clone_id):
    from modules import birthday_store
    return await birthday_store.get_config(guild_id, clone_id)


async def _enable_birthdays(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    # One tap: announce in the default channel at 09:00 UTC. Members add theirs with
    # /birthday; admins fine-tune channel, ping role, message and time from the Server setup button there.
    from modules import birthday_store
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and run `/birthday`."
    await birthday_store.set_config(guild.id, clone_id, enabled=True, channel_id=channel.id)
    cog = interaction.client.get_cog("BirthdayCog")
    if cog is not None:
        cog.wake()        # the announcer sleeps until a server turns birthdays on
    return True, (f"Birthdays are on — I'll announce them in {channel.mention} at 09:00 UTC. "
                  "Members add theirs with `/birthday`; admins change the channel, message or time from its **Server setup** button.")


async def _open_counting_setup(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Counting. Not a one-tap enable: it needs its own channel (counting in #general would eat the chat), so this posts
    the setup panel in the default channel for an admin to pick one, like the More features Counting button. Already
    permission-checked and deferred by _FeatureToggleButton; returns None/None so the button never flips to "On:"."""
    from discord_bot.cogs.birthdays import _is_premium
    from discord_bot.cogs.counting import build_setup_view
    from modules import counting_store
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in. Give me **Send Messages** in one and tap again."
    cfg = await counting_store.get_config(guild.id, clone_id)
    premium = await _is_premium(guild.id, clone_id)
    await channel.send(
        view=build_setup_view(guild, cfg, premium, note="Only people with **Manage Server** can change these settings."),
        allowed_mentions=discord.AllowedMentions.none())
    await interaction.followup.send(f"🔢 Counting setup is open in {channel.mention}. Pick the channel to count in, "
                                    "then turn it on.", ephemeral=True)
    return None, None


async def _enable_suggestions(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    # /suggest already works with zero config — this just points approved
    # suggestions somewhere so they don't only live as reaction state on
    # the original message.
    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/suggestions setup`."
    await db.set_suggestion_config(guild.id, clone_id=clone_id, approved_log_channel_id=channel.id)
    return True, f"Suggestions are on — `/suggest` works anywhere, and approved ones now log to {channel.mention}."


async def _enable_verification(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Same trick as _enable_invites below: WizardView's ChannelSelect/
    RoleSelect and its role-creating/channel-locking button callbacks
    (verification.py) all read interaction.guild/interaction.user
    directly rather than a stored guild_id — which only fails when the
    wizard is attached to a DM message (interaction.guild is None
    there). A component interaction otherwise always carries the guild
    of whatever channel its message lives in, regardless of how that
    message got posted — so sending this same WizardView as a normal
    (non-ephemeral) message straight into the guild, instead of as the
    ephemeral followup /setupverification uses, gives every one of its
    pickers/buttons a real guild to act on. Not persistent (WizardView
    is a plain discord.ui.View with timeout=600, not a DynamicItem) and
    doesn't survive a bot restart mid-setup — same limitation
    /setupverification itself already has, nothing new introduced here."""
    from discord_bot.cogs.verification import WizardView

    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/setupverification`."

    current = await db.get_verification_config(guild.id, clone_id=clone_id)
    wizard = WizardView(interaction.user.id, current)
    try:
        await channel.send(view=wizard)
    except (discord.Forbidden, discord.HTTPException):
        return False, "I couldn't post there — try `/setupverification` directly in the server instead."
    return True, f"Posted the join verification setup in {channel.mention} — head over and pick your options there."


async def _enable_invites(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Same trick as _enable_verification just above — see that
    docstring for the full reasoning. build_wizard_view/
    _views_invites.py's ChannelSelect and create-channel button both
    need a live guild-bound interaction to work, but building the view itself doesn't; it's the
    same view InvitesCog.post_setup_wizard_on_join posts via a plain
    channel.send(view=...), no interaction involved. So instead of
    pointing the owner back at a slash command, this posts that exact
    wizard straight into the guild right now and tells them where to
    find it — clicking its picker/create-channel button there gives it a
    normal in-guild interaction, so those work exactly as they do when
    /invites setup posts them. invoker_id is set to whoever tapped this
    button (already permission-checked in _FeatureToggleButton.callback
    above), same invoker-gated pattern check_wizard_access uses
    everywhere else."""
    from discord_bot.cogs._views_invites import build_wizard_view, remember_wizard_message

    channel = _default_text_channel(guild)
    if channel is None:
        return False, "I couldn't find a channel I'm able to post in — create one and try `/invites setup`."

    config = await db.get_invite_tracker_config(guild.id, clone_id=clone_id)
    intro = (
        f"{interaction.user.mention} started this from the setup DM — pick a channel below "
        f"(or create one) to finish turning on the invite tracker."
    )
    view = build_wizard_view(guild.id, clone_id, interaction.user.id, config, intro=intro)
    try:
        message = await channel.send(view=view)
    except (discord.Forbidden, discord.HTTPException):
        return False, "I couldn't post there — try `/invites setup` directly in the server instead."
    await remember_wizard_message(guild.id, clone_id, interaction.user.id, message.channel.id, message.id)
    return True, f"Posted the invite tracker setup in {channel.mention} — head over and pick your channel there."


async def _enable_role_setup_wizard(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """Own personal button (not combined with channels/downloadhub — see
    "channels" and "downloadhub" below for those). Opens the real
    /role setup wizard (RoleSetupWizard from role_setup.py) as an
    ephemeral follow-up — the full preset-role picker + Create
    selected/Create all + panel-channel picker + Post role panel flow,
    not the bare empty-panel shortcut the standalone "reactionroles"
    button posts. Reused directly rather than copied, so any future
    change to the wizard is picked up here automatically. Doesn't touch
    the join-DM message itself — the wizard is self-contained in its own
    ephemeral message — so this returns None/None rather than True:
    nothing is actually created yet until the admin uses the wizard, so
    the "Turn on" button shouldn't flip to a misleading "On: ..." state
    here."""
    if not guild.me.guild_permissions.manage_roles:
        return False, ("I need the **Manage Roles** permission before I can set up self-roles here — "
                        "grant that, then try `/role setup`.")

    from discord_bot.cogs.role_setup import RoleSetupWizard
    wizard = RoleSetupWizard(interaction.user.id, guild=guild)
    await interaction.followup.send(embed=wizard.build_embed(), view=wizard, ephemeral=True)
    return None, None


class _BuildBotPasteButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=re.compile(r"^join_dm_buildbot_paste:(\d+):(-|\d+)$").pattern):
    """Retired. Token entry no longer exists for anyone. Kept only so a button left in an OLD join DM still
    answers ("not available") instead of showing "interaction failed". It never opens a form."""

    def __init__(self, guild_id: int, clone_id):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Unavailable", style=discord.ButtonStyle.secondary, emoji="🚫", disabled=True,
            custom_id=f"join_dm_buildbot_paste:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id = int(match.group(1))
        clone_part = match.group(2)
        clone_id = None if clone_part == "-" else int(clone_part)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        # Token entry was removed for everyone. This class only exists so a button left in an OLD DM answers
        # politely instead of failing; it never opens a form and never asks for a token.
        await interaction.response.send_message("This option isn't available any more.", ephemeral=True)


async def _open_style_wizard(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """"Channel names & fonts" — opens the /style wizard right here, no
    slash command needed. Already deferred by _FeatureToggleButton, so
    this just follows up with the wizard message; the wizard's own
    buttons (Convert/Ask AI/channel-select) are DynamicItem, same as
    everything else in this file, so it keeps working no matter how long
    the DM sits unread. Returns None/None: nothing is "enabled" here,
    this never behaves like a toggle."""
    from discord_bot.cogs._views_style_wizard import StyleWizardLayoutView
    await interaction.followup.send(view=StyleWizardLayoutView(guild.id, clone_id))
    return None, None


async def _open_premium_pitch(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """"Go Premium" — not a toggle: explains the per-server monthly tier and
    offers the Subscribe button (see _views_premium.py). Already deferred by
    _FeatureToggleButton; returns None/None so the button never flips to
    "On:" and can be tapped again to renew."""
    from discord_bot.cogs._views_premium import send_premium_pitch
    await send_premium_pitch(interaction, guild.id, clone_id)
    return None, None


async def _open_build_bot(interaction: discord.Interaction, guild: discord.Guild, clone_id):
    """\"Build Bot\" — not a toggle: the pitch plus the dashboard and website buttons. Already deferred by _FeatureToggleButton."""
    from discord_bot.cogs._views_bot_builder import send_pitch
    await send_pitch(interaction, answered=True)
    return None, None


# key -> (label, emoji, handler, options_view_builder | None, blurb). Handler
# returns (success: bool | None, message: str | None); None/None means it
# already responded itself. options_view_builder(guild_id, clone_id) -> View
# | None is an optional short-lived follow-up (see _AutomodOptionsView etc.)
# for features that have a couple of quick knobs worth surfacing right away.
# blurb is the one-line description shown in the embed field that this
# feature's "Turn on" button sits directly under (see JoinDMLayoutView) —
# this is the single source of truth for both, so the field and its button
# can never drift out of sync or out of order the way two separately
# maintained lists (embed fields vs. button keys) used to.
FEATURE_TOGGLES = {
    "go_premium": ("Go Premium", "💎", _open_premium_pitch, None,
                   "Everything unlocked for your whole server — premium fonts & designs, welcome cards, custom roles, "
                   "Music Pro, Hardcore Roast, Roblox alerts, custom bot branding and every future feature — for just "
                   f"${_cfg.PREMIUM_FEE_USD:g}/month. Tap to see what you get."),
    # Build Bot sits right after Go Premium so it is on PAGE 1 of the join DM (page 1 = the first FEATURES_PER_PAGE keys).
    "build_bot": ("Build Bot", "🛠️", _open_build_bot, None,
                  "Tired of paying others instead of getting paid? Own a Discord bot of your own: pick up to 3 functions, pay once. Tap to see how."),
    "welcome": ("Welcome messages", "👋", _enable_welcome, None,
                "Greet new members automatically in a channel of your choice."),
    "tickets": ("Support tickets", "🎫", _enable_tickets, None,
                "Let members open a private ticket channel with staff."),
    "verification": ("Join verification", "🔐", _enable_verification, None,
                      "Anti-raid gate — new members get an Unverified role until they pass a captcha or button click."),
    "invites": ("Invite tracker", "🔗", _enable_invites, None,
                "See who invited each new member, with a leaderboard and join announcements."),
    "downloadhub": ("Downloadhub", "📥", _enable_downloadhub, None,
                     "Auto-creates a #downloads channel where members submit music/video links or upload files, with playback right in voice."),
    "customrole": ("Custom Role", "🎨", _enable_custom_role_panel, None,
                    "Let members buy a personal custom role — their own name, font, color, and icon."),
    "leveling": ("Leveling / XP", "📈", _enable_leveling, _LevelingOptionsView,
                 "Reward active members with levels and roles over time."),
    "analytics": ("Server analytics", "📊", _enable_analytics, None,
                  "See member/activity stats and where to find more members."),
    "styles": ("Channel names & fonts", "🔤", _open_style_wizard, None,
               "Style text into fancy fonts, or ask AI for channel-name ideas, then apply them right to a channel."),
    "channels": ("Create suggested channels", "📁", _enable_channels, None,
                 "Create commonly-useful channels for this server in one tap."),
    "starboard": ("Starboard", "⭐", _enable_starboard, None,
                  "Pin standout messages to a channel once they hit a star threshold."),
    "rolesetup": ("Role setup", "🧩", _enable_role_setup_wizard, None,
                  "Open the full self-role wizard — bulk-create preset roles and post a member panel."),
    "suggestions": ("Suggestions", "💡", _enable_suggestions, None,
                     "Let members submit ideas for staff and members to vote on."),
    "automod": ("Auto-moderation", "🛡️", _enable_automod, _AutomodOptionsView,
                "Filter spam, invite links, and mass-mention raids."),
    "birthdays": ("Birthdays", "🎂", _enable_birthdays, None,
                  "Members add their birthday and I announce it in a channel on the day."),
    "counting": ("Counting", "🔢", _open_counting_setup, None,
                 "A counting channel: members count up together, one number each. Free, with Premium extras. "
                 "Opens its setup panel."),
    "catch": ("Creature catching", "🐾", _enable_catch, None,
              "Wild creatures appear while your members chat — they catch, collect and trade them with /catch."),
}

# How many feature buttons show per page. Each feature is a
# discord.ui.Section (button as its accessory) inside the one shared
# Container, not a literal ActionRow — so unlike the nav row / bottom
# link row below, these are NOT subject to Discord's 5-action-row cap.
# The real ceiling here is Components V2's ~40-component-per-message
# limit and plain message length, not row count.
FEATURES_PER_PAGE = 5


class _FeatureToggleButton(discord.ui.DynamicItem[discord.ui.Button], template=_FEATURE_ID_RE.pattern):
    """One-tap "Turn on" button for a single quickstart feature. Applies
    sane defaults immediately (or, where a feature genuinely needs more
    input than we can safely guess, opens the same setup modal a slash
    command would) — the owner never has to type a command. DynamicItem +
    timeout=None on the parent view means this button works whenever it's
    tapped, minutes or months after the join DM was sent, and survives
    bot restarts."""

    def __init__(self, feature_key: str, guild_id: int, clone_id=None, row: int = None):
        self.feature_key = feature_key
        self.guild_id = guild_id
        self.clone_id = clone_id
        label, emoji, _, _, _ = FEATURE_TOGGLES.get(feature_key, ("Unavailable", "\N{NO ENTRY SIGN}", None, None, ""))
        # Go Premium isn't a "Turn on" toggle — plain label, blue button.
        is_premium = feature_key == "go_premium"
        # Creature catching is limited to the support server for now: dim the button everywhere
        # else (see modules/catch_gate.py; _enable_catch refuses too for stale, older DMs).
        locked = feature_key == "catch" and not _catch_guild_allowed(guild_id)
        gone = feature_key not in FEATURE_TOGGLES      # a button from an old DM for a removed option
        super().__init__(
            discord.ui.Button(
                label=(f"{label}" if gone else f"{label}: support server only" if locked else (label if (is_premium or feature_key == "build_bot") else f"Turn on: {label}")),
                style=(discord.ButtonStyle.secondary if (locked or gone) else discord.ButtonStyle.primary if is_premium else discord.ButtonStyle.success),
                emoji=emoji, custom_id=f"join_dm_feat:{feature_key}:{guild_id}:{'-' if clone_id is None else clone_id}",
                row=row, disabled=locked or gone,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        feature_key = match.group(1)
        guild_id = int(match.group(2))
        clone_part = match.group(3)
        clone_id = None if clone_part == "-" else int(clone_part)
        # Preserve the row the button was actually sent on (read off the
        # live component, `item`) rather than defaulting to row 0 — this
        # runs on every click/restart reconstruction, and dropping the row
        # here would snap the button back to the top row on the next
        # rebuild, undoing the per-feature row alignment.
        return cls(feature_key, guild_id, clone_id, row=item.row)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if self.feature_key not in FEATURE_TOGGLES:
            await interaction.followup.send("This option isn't available any more.", ephemeral=True)
            return
        # No interaction.guild_id sanity check here on purpose: this button
        # is only ever clicked from a DM, so interaction.guild_id is always
        # None — the real guild binding is self.guild_id from the
        # custom_id, verified below by actually fetching that guild and
        # checking the clicking user's membership/permissions in it.
        guild = interaction.client.get_guild(self.guild_id)
        if guild is None or not isinstance(interaction.user, discord.abc.User):
            await interaction.followup.send("I'm not in that server anymore.", ephemeral=True)
            return
        if not await user_can_manage_guild(guild, interaction.user.id):
            await interaction.followup.send(
                "You need Manage Server permission in that server to turn this on.", ephemeral=True,
            )
            return

        # Handlers take guild explicitly (interaction.guild is None here —
        # this button is clicked from a DM, and Interaction.guild has no
        # setter, so it can't be patched onto the interaction).
        label, _, handler, options_view_cls, _ = FEATURE_TOGGLES[self.feature_key]
        try:
            success, message = await handler(interaction, guild, self.clone_id)
        except Exception:
            # Nothing here logged errors at all before this — a handler
            # exception (DB hiccup, unexpected guild state, a Discord API
            # error the try/excepts inside the handler itself didn't
            # anticipate) used to just vanish into discord.py's default
            # stderr traceback with no guild/feature context, and the
            # owner's tap would silently do nothing. Log it with enough
            # context to actually find the guild/feature involved, and
            # tell the owner it failed instead of leaving the click
            # looking like it did nothing.
            logger.exception(
                "join_dm feature toggle '%s' failed for guild %s (clone_id=%s)",
                self.feature_key, self.guild_id, self.clone_id,
            )
            await interaction.followup.send(
                "Something went wrong turning that on — try again in a moment, "
                "or use the matching slash command directly.", ephemeral=True,
            )
            return
        if success is None:
            return  # handler already responded itself (e.g. opened a modal)

        if self.feature_key == "welcome" and success:
            # Welcome gets a full sub-screen (live preview + edit/change-
            # channel + Back) instead of just disabling the button —
            # swap the whole message in place, same edit_message the
            # generic path below uses for everything else.
            config = await db.get_welcome_config(self.guild_id, clone_id=self.clone_id)
            container, file = await _welcome_preview_container(guild, config, interaction.user)
            sub_view = build_welcome_sub_view(self.guild_id, self.clone_id, container, delivery_mode=config.get("delivery_mode", "channel"), dm_fallback=bool(config.get("dm_fallback_to_channel")))
            await interaction.edit_original_response(attachments=[file], view=sub_view)
            return

        def _patch_clicked(custom_id, component):
            is_this_one = custom_id == self.item.custom_id
            return discord.ui.Button(
                label=(f"On: {label}" if is_this_one and success else component.label),
                style=(discord.ButtonStyle.secondary if is_this_one and success else component.style),
                emoji=(None if is_this_one and success else component.emoji),
                custom_id=custom_id,
                disabled=(bool(component.disabled) or (is_this_one and bool(success))),
            )
        rebuilt = _RebuiltCopyView(interaction.message.components, _patch_clicked)
        await interaction.edit_original_response(view=rebuilt)

        if success and options_view_cls:
            await interaction.followup.send(message, view=options_view_cls(self.guild_id, self.clone_id), ephemeral=True)
        else:
            await interaction.followup.send(message, ephemeral=True)


def _drop_answered_pair(prefix: str):
    """Button-patch factory for _RebuiltCopyView: drops both buttons of
    whichever offer pair (listing or invite) was just answered, leaving
    every other join_dm_ button (the sibling pair, feature toggles, nav,
    remind/dismiss) exactly as shown."""
    def _patch(custom_id, component):
        if custom_id.startswith(prefix):
            return None
        return discord.ui.Button(
            label=component.label, style=component.style, emoji=component.emoji,
            custom_id=custom_id, disabled=component.disabled,
        )
    return _patch


class _JoinOfferInviteButton(discord.ui.DynamicItem[discord.ui.Button],
                              template=re.compile(r"^join_dm_offer:invite:(allow|decline):(\d+):(-|\d+)$").pattern):
    """Allow/No-thanks for the private-registry invite-creation consent
    ask, folded onto the join DM's last page — see JoinDMLayoutView.
    Business logic shared with _views_registry_invite_consent.py's
    Allow/Decline buttons (_create_invite_for_registry,
    db.set_guild_invite_url)."""

    def __init__(self, action: str, guild_id: int, clone_id=None):
        self.action = action
        self.guild_id = guild_id
        self.clone_id = clone_id
        is_allow = action == "allow"
        super().__init__(discord.ui.Button(
            label="Allow" if is_allow else "No thanks",
            style=discord.ButtonStyle.success if is_allow else discord.ButtonStyle.secondary,
            emoji="✅" if is_allow else None,
            custom_id=f"join_dm_offer:invite:{action}:{guild_id}:{'-' if clone_id is None else clone_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        action = match.group(1)
        guild_id = int(match.group(2))
        clone_part = match.group(3)
        clone_id = None if clone_part == "-" else int(clone_part)
        return cls(action, guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if self.action == "allow":
            try:
                invite_url = await _create_invite_for_registry(interaction.client, self.guild_id)
            except Exception:
                logger.exception("join_dm invite offer failed for guild %s", self.guild_id)
                await interaction.followup.send(
                    "Something went wrong creating the invite — check the bot logs.", ephemeral=True,
                )
                return
            if not invite_url:
                result_msg = (
                    "Thanks for saying yes — but I don't have permission to create an invite in any "
                    "channel there, so I couldn't make one."
                )
            else:
                await db.set_guild_invite_url(self.guild_id, invite_url, clone_id=self.clone_id)
                result_msg = "✅ Thanks — invite link saved to the registry."
        else:
            result_msg = "No problem — nothing was created, everything else works the same."

        rebuilt = _RebuiltCopyView(interaction.message.components, _drop_answered_pair("join_dm_offer:invite:"))
        await interaction.edit_original_response(view=rebuilt)
        await interaction.followup.send(result_msg, ephemeral=True)


# Registered in discord_bot/bot.py's setup_hook via bot.add_dynamic_items(...).
# ── "More features" screen + Cat button ──────────────────────────────────

class JoinDMMoreView(discord.ui.LayoutView):
    """The "More features" screen: Applications, Partnership (Bump), Advertise with us, Bot profile, Anime, Birthdays, Counting and Confessions,
    which used to crowd the first page. Same message, edited in place; Back returns to page 1.
    Each item is a Section (text + its own button) so a button can't drift from its text, and
    the buttons are the same DynamicItems (same custom_ids, same Manage Server checks) as before."""

    def __init__(self, guild_id: int, clone_id=None):
        super().__init__(timeout=None)
        container = discord.ui.Container(accent_colour=discord.Color.blurple())
        container.add_item(discord.ui.TextDisplay("## ➕ More features\nExtras for growing and running your server."))
        for text, button in (
            ("🛡️ **Verification**\nKeep bots and raiders out: new members verify by DM or in a verify channel. Free. "
             "Premium adds a custom look, a log channel, auto-kick, a minimum account age and a welcome DM.",
             _VerificationButton(guild_id, clone_id)),
            ("📝 **Applications**\nBuild an application form (staff, partners, anything) with accept/deny review buttons.",
             _ApplyFormButton(guild_id, clone_id)),
            ("🤝 **Partnership (Bump)**\nSet up the bump network so other servers can find yours.",
             _PartnershipButton(guild_id, clone_id)),
            ("📣 **Advertise with us**\nPromote your server or business to the servers I'm in.",
             _AdvertiseButton(guild_id, clone_id)),
            ("🤖 **Bot profile**\nRename me and change my avatar, banner and bio in your server. Free.",
             _BotProfileButton(guild_id, clone_id)),
            ("🎌 **Anime releases**\nPreview airing anime with real episode times and set up the anime channel. Free.",
             _AnimeButton(guild_id, clone_id)),
            ("🎂 **Birthdays**\nMembers add their birthday and I announce it in a channel on the day. Free to set up; "
             "Premium adds a styled post, a birthday role and extra messages.",
             _BirthdayButton(guild_id, clone_id)),
            ("🔢 **Counting**\nA counting channel: members count up together, one number each, no two in a row. Free. "
             "Premium adds maths counting, saves, milestone shout-outs and a bigger top list.",
             _CountingButton(guild_id, clone_id)),
            ("💬 **Confessions**\nMembers confess anonymously in a channel, with staff approval, anonymous replies and an optional "
             "network that shares confessions between servers. Free. Premium adds a custom look, role pings, threads and no daily "
             "network limit.",
             _ConfessionButton(guild_id, clone_id)),
            ("😂 **Memes**\nFresh memes posted in a channel on a schedule you pick. Set up is free; \
Premium turns on the automatic posting.",
             _MemeButton(guild_id, clone_id)),
            ("🎬 **Movies** 💎\nA Movies hub: plot, cast, trailers and where to watch legally, plus free public-domain classics. \
Premium feature.",
             _MovieButton(guild_id, clone_id)),
        ):
            section = discord.ui.Section(accessory=button)
            section.add_item(text)
            container.add_item(section)
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.ActionRow(_MoreBackButton(guild_id, clone_id)))
        self.add_item(container)


def build_join_dm_more_view(guild_id: int, clone_id=None) -> JoinDMMoreView:
    return JoinDMMoreView(guild_id, clone_id)


class _MoreFeaturesButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_more:(\d+):(-|\d+)$"):
    """Opens the More features screen by editing this same DM message."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="More features", style=discord.ButtonStyle.secondary, emoji="➕",
            custom_id=_encode("more", guild_id, clone_id), row=4,
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await interaction.edit_original_response(view=build_join_dm_more_view(self.guild_id, self.clone_id))


class _VerificationButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_verify:(\d+):(-|\d+)$"):
    """Opens the verification setup (Components V2, restart-proof) as its own message. Free; needs Manage Server like the
    other setup wizards. The setup itself lives in _views_verify_setup.py."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="🛡️",
            custom_id=_encode("verify", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        from discord_bot.cogs._views_verify_setup import open_verify_setup
        await open_verify_setup(interaction, self.guild_id, self.clone_id)


class _BotProfileButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_botprof:(\d+):(-|\d+)$"):
    """Opens the bot-profile wizard (rename, avatar, banner, bio) as its own message. Free. Needs Manage Server in that
    server; the wizard itself lives in _views_bot_profile.py and follows the welcome-card wizard's patterns."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Edit profile", style=discord.ButtonStyle.primary, emoji="🤖",
            custom_id=_encode("botprof", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access, open_profile_wizard
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        await open_profile_wizard(interaction, self.guild_id, self.clone_id)


class _AnimeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_anime:(\d+):(-|\d+)$"):
    """Anime releases. Needs Manage Server (same gate as the other setup wizards). Posts the anime setup wizard (channel, live
    previews, test post, on/off) in the server's default channel; the logic lives in _views_anime_feed.py."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="🎌",
            custom_id=_encode("anime", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** and "
                                            "**Embed Links** in one and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs._views_anime_feed import open_setup
            await open_setup(interaction.client, guild, self.clone_id, interaction.user.id, channel)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm anime setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the anime setup. Make sure I can **Send Messages** and "
                                            "**Embed Links** in your server.", ephemeral=True)
            return
        await interaction.followup.send(f"🎌 Anime setup is open in {channel.mention}. Preview what I'll post and pick the channel.",
                                        ephemeral=True)


class _BirthdayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_birthday:(\d+):(-|\d+)$"):
    """Birthdays. Needs Manage Server (same gate as the other setup wizards). Posts the birthday setup panel (channel,
    ping role, message, time, test, Premium style) in the server's default channel, because this DM has no server
    context; the panel itself lives in birthdays.py and re-checks Manage Server on every click, so posting it where
    others can see it is safe. Nothing is turned on until an admin picks a channel and presses Turn on."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="🎂",
            custom_id=_encode("birthday", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one "
                                            "and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs.birthdays import _is_premium, build_setup_view
            from modules import birthday_store
            cfg = await birthday_store.get_config(guild.id, self.clone_id)
            premium = await _is_premium(guild.id, self.clone_id)
            await channel.send(
                view=build_setup_view(guild, cfg, premium,
                                      note="Only people with **Manage Server** can use these controls."),
                allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm birthday setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the birthday setup. Make sure I can **Send Messages** in your "
                                            "server.", ephemeral=True)
            return
        await interaction.followup.send(f"🎂 Birthday setup is open in {channel.mention}. Pick the channel for announcements, "
                                        "then turn it on.", ephemeral=True)


class _CountingButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_counting:(\d+):(-|\d+)$"):
    """Counting. Needs Manage Server (same gate as the other setup wizards). Posts the counting setup panel (channel,
    on/off, stats, reset, Premium extras) in the server's default channel, because this DM has no server context; the
    panel lives in counting.py and re-checks Manage Server on every admin click. Nothing is turned on until an admin
    picks a channel and presses Turn on."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="🔢",
            custom_id=_encode("counting", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one "
                                            "and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs.birthdays import _is_premium
            from discord_bot.cogs.counting import build_setup_view
            from modules import counting_store
            cfg = await counting_store.get_config(guild.id, self.clone_id)
            premium = await _is_premium(guild.id, self.clone_id)
            await channel.send(
                view=build_setup_view(guild, cfg, premium,
                                      note="Only people with **Manage Server** can change these settings."),
                allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm counting setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the counting setup. Make sure I can **Send Messages** in your "
                                            "server.", ephemeral=True)
            return
        await interaction.followup.send(f"🔢 Counting setup is open in {channel.mention}. Pick the channel to count in, "
                                        "then turn it on.", ephemeral=True)


class _ConfessionButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_confess:(\d+):(-|\d+)$"):
    """Confessions. Needs Manage Server (same gate as the other setup wizards). Posts the confession setup panel (channel,
    review queue, network, roles, Premium extras) in the server's default channel, because this DM has no server
    context; the panel lives in confessions.py and re-checks Manage Server on every admin click. Nothing is turned on
    until an admin picks or creates a channel and presses Turn on."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="💬",
            custom_id=_encode("confess", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return                                    # it already told the person why
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one "
                                            "and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs.birthdays import _is_premium
            from discord_bot.cogs.confessions import setup_view
            from modules import confession_store
            cfg = await confession_store.get_config(guild.id, self.clone_id)
            premium = await _is_premium(guild.id, self.clone_id)
            await channel.send(
                view=setup_view(guild, cfg, premium,
                                note="Only people with **Manage Server** can change these settings."),
                allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm confession setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the confession setup. Make sure I can **Send Messages** in your "
                                            "server.", ephemeral=True)
            return
        await interaction.followup.send(f"💬 Confession setup is open in {channel.mention}. Tap **Create channel** to let me "
                                        "build it, then **Turn on**.", ephemeral=True)


class _MemeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_meme:(\d+):(-|\d+)$"):
    """Memes. Needs Manage Server. Posts the meme setup panel (channel, schedule, sources, ping role) in the server's
    default channel, because this DM has no server context; the panel lives in memes.py and re-checks Manage Server on
    every click. Anyone with Manage Server can set it up; turning the posting on needs Premium."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="😂",
            custom_id=_encode("meme", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one "
                                            "and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs.memes import open_setup
            await open_setup(interaction.client, guild, self.clone_id, interaction.user.id, channel)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm meme setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the meme setup. Make sure I can **Send Messages** and **Embed Links** "
                                            "in your server.", ephemeral=True)
            return
        await interaction.followup.send(f"😂 Meme setup is open in {channel.mention}. Tap ⚡ Quick setup or pick the channel and how often.",
                                        ephemeral=True)


class _MovieButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_movie:(\d+):(-|\d+)$"):
    """Movies (Premium). Needs Manage Server. Posts the Movies setup panel in the server's default channel, since this DM has
    no server context; the panel (movies.py) re-checks Manage Server and Premium on every click."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Set up", style=discord.ButtonStyle.primary, emoji="🎬",
            custom_id=_encode("movie", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        from discord_bot.cogs._views_bot_profile import _check_access
        if not await _check_access(interaction, self.guild_id):
            return
        await interaction.response.defer(ephemeral=interaction.guild is not None)
        guild = interaction.client.get_guild(self.guild_id)
        channel = _default_text_channel(guild) if guild is not None else None
        if channel is None:
            await interaction.followup.send("I couldn't find a channel I'm able to post in. Give me **Send Messages** in one "
                                            "and tap Set up again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs.birthdays import _is_premium
            if not await _is_premium(self.guild_id, self.clone_id):          # Movies is fully Premium
                from discord_bot.cogs._views_premium import send_premium_pitch
                await send_premium_pitch(interaction, self.guild_id, self.clone_id)
                return
            from discord_bot.cogs.movies import open_setup
            await open_setup(interaction.client, guild, self.clone_id, interaction.user.id, channel)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm movie setup failed for guild %s", self.guild_id)
            await interaction.followup.send("I couldn't post the Movies setup. Make sure I can **Send Messages** and **Embed Links** "
                                            "in your server.", ephemeral=True)
            return
        await interaction.followup.send(f"🎬 Movies setup is open in {channel.mention}. Tap ⚡ Quick setup or pick the channel.",
                                        ephemeral=True)


class _MoreBackButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_more_back:(\d+):(-|\d+)$"):
    """Back from More features to page 1 of the join DM (rebuilt live, so it works after a restart)."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Back", style=discord.ButtonStyle.secondary, emoji="⬅️",
            custom_id=_encode("more_back", guild_id, clone_id),
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        # Defer first: the lookups below can outrun Discord's 3-second window (see _PageNavButton).
        await interaction.response.defer()
        enabled = await _enabled_feature_keys(self.guild_id, self.clone_id)
        guild = interaction.client.get_guild(self.guild_id)
        intro, title, notices = await _build_main_join_dm_parts(interaction.client, self.guild_id, self.clone_id)
        main_view = build_join_dm_view(
            self.guild_id, clone_id=self.clone_id, feature_keys=list(FEATURE_TOGGLES.keys()), page=0,
            intro=intro, title=title, notices=notices, enabled_keys=enabled,
            guild_name=guild.name if guild else None,
        )
        await interaction.edit_original_response(view=main_view)


class _CatButton(discord.ui.DynamicItem[discord.ui.Button], template=r"^join_dm_cat:(\d+):(-|\d+)$"):
    """Cat. For someone with Manage Server it opens the Cat setup wizard in their server (pick the spawn channel and
    how often cats appear; Premium raises the limits). For anyone else it opens the cat menu with a cat picture, same as /cat
    (the picture logic lives in cogs/cat.py), with its own per-person cooldown."""

    def __init__(self, guild_id: int, clone_id=None):
        self.guild_id = guild_id
        self.clone_id = clone_id
        super().__init__(discord.ui.Button(
            label="Cat", style=discord.ButtonStyle.secondary, emoji="🐱",
            custom_id=_encode("cat", guild_id, clone_id), row=4,
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match: re.Match):
        guild_id, clone_id = _decode(match)
        return cls(guild_id, clone_id)

    async def callback(self, interaction: discord.Interaction):
        try:
            guild = interaction.client.get_guild(self.guild_id)
            if guild is not None and await user_can_manage_guild(guild, interaction.user.id):
                await self._open_setup(interaction, guild)
                return
            from discord_bot.cogs.cat import send_cat
            await send_cat(interaction)
        except Exception:
            logger.exception("join_dm cat failed for guild %s", self.guild_id)
            try:
                if interaction.response.is_done():
                    await interaction.followup.send("😿 Something went wrong with the cat. Try again in a moment.", ephemeral=True)
                else:
                    await interaction.response.send_message("😿 Something went wrong with the cat. Try again in a moment.", ephemeral=True)
            except Exception:
                logger.warning("swallowed exception in _CatButton.callback", exc_info=True)
                pass

    async def _open_setup(self, interaction: discord.Interaction, guild: discord.Guild):
        await interaction.response.defer(ephemeral=True)
        channel = _default_text_channel(guild)
        if channel is None:
            await interaction.followup.send(
                "I couldn't find a channel I'm able to post in. Give me **Send Messages** and **Embed Links** in one "
                "and tap Cat again.", ephemeral=True)
            return
        try:
            from discord_bot.cogs._views_cat_setup import open_setup
            await open_setup(interaction.client, guild, self.clone_id, interaction.user.id, channel)
        except (discord.Forbidden, discord.HTTPException):
            logger.exception("join_dm cat setup failed for guild %s", self.guild_id)
            await interaction.followup.send(
                "I couldn't post the Cat setup. Make sure I can **Send Messages** and **Embed Links** in your server.",
                ephemeral=True)
            return
        await interaction.followup.send(
            f"🐱 Cat setup is open in {channel.mention}. Pick the channel where cats appear and how often.",
            ephemeral=True)



DYNAMIC_ITEMS = (
    _RemindLaterButton, _AdvertiseButton, _ConnectButton, _PartnershipButton, _HoneypotButton, _WelcomeCardOptionsButton, _WelcomeCustomizeCardButton, _WelcomePreviewRefreshButton, _DontAskAgainButton, _FeatureToggleButton, _PageNavButton,
    _WelcomeEditButton, _WelcomeChannelButton, _WelcomeBackButton, _WelcomeDeliveryButton, _WelcomeDmFallbackButton,
    _JoinOfferInviteButton, _BuildBotPasteButton, _ReferralCodeButton, _AntiRaidButton, _ApplyFormButton,
    _MoreFeaturesButton, _MoreBackButton, _CatButton, _BotProfileButton, _AnimeButton, _BirthdayButton, _CountingButton, _ConfessionButton, _MemeButton, _MovieButton,
)
from discord_bot.cogs._views_bot_profile import DYNAMIC_ITEMS as _BOT_PROFILE_ITEMS  # noqa: E402
DYNAMIC_ITEMS = DYNAMIC_ITEMS + _BOT_PROFILE_ITEMS
from discord_bot.cogs._views_verify_setup import DYNAMIC_ITEMS as _VERIFY_SETUP_ITEMS  # noqa: E402
DYNAMIC_ITEMS = DYNAMIC_ITEMS + (_VerificationButton,) + _VERIFY_SETUP_ITEMS

# Scam Shield button + its sub-screen controls (replaced the "List your server" button).
from discord_bot.cogs._views_join_dm_scamshield import DYNAMIC_ITEMS as _SCAM_ITEMS  # noqa: E402
DYNAMIC_ITEMS = DYNAMIC_ITEMS + _SCAM_ITEMS

# Compact quick-start message buttons (Open server panel / Full setup guide).
from discord_bot.cogs._views_quickstart_pointer import DYNAMIC_ITEMS as _POINTER_ITEMS  # noqa: E402
DYNAMIC_ITEMS = DYNAMIC_ITEMS + _POINTER_ITEMS

# Anime Follow button on every anime card.
from discord_bot.cogs._views_anime_feed import DYNAMIC_ITEMS as _ANIME_ITEMS  # noqa: E402
DYNAMIC_ITEMS = DYNAMIC_ITEMS + _ANIME_ITEMS

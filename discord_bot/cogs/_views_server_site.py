"""My Server Site: the Server Owners Panel screens that run a server's public web page (docs/SERVER_PAGES_PLAN.md).

Same rules as every panel screen: access re-checked on every click and modal submit, only the opener can click, everything
scoped by (guild_id, clone_id), every change audited. All text is cleaned by modules/server_pages before it is stored."""
from __future__ import annotations

import logging
from typing import List

import discord

import config
from modules import server_pages as sp
from modules import server_pages_store as store
from modules import server_panel as panel
from discord_bot.cogs._views_server_panel import ServerPanelView, _btn, _onoff, clone_id_of, read_only_ok
from discord_bot.cogs._views_server_panel_p2 import _GuardedModal, _chan_select

logger = logging.getLogger(__name__)

P = discord.ButtonStyle.primary
S = discord.ButtonStyle.secondary
G = discord.ButtonStyle.success
D = discord.ButtonStyle.danger


def page_url(slug: str) -> str:
    return f"{config.SERVER_PAGES_URL}/s/{slug}"


async def save(interaction: discord.Interaction, **fields) -> None:
    gid, cid = interaction.guild_id, clone_id_of(interaction)
    premium = bool((await panel.premium_status(gid, cid))["active"]) if {"links", "theme"} & set(fields) else False
    await store.update_page(gid, cid, premium=premium, **fields)
    await panel.record_change(gid, cid, interaction.user.id, "server_site." + ",".join(fields), None, str(fields)[:200])


class _SiteScreen(ServerPanelView):
    """Loads the page row (creating the draft if it is missing)."""

    show_dash_link = False

    @classmethod
    async def load(cls, interaction):
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        page = await store.get_by_guild(gid, cid)
        if page is None:
            g = interaction.guild
            page = await store.ensure_page(gid, cid, g.name, g.icon.url if g.icon else None, g.member_count)
        premium = bool((await panel.premium_status(gid, cid))["active"])
        return {"page": page, "posts": await store.list_posts(gid, cid, 25), "premium": premium}

    @property
    def page(self) -> dict:
        return self.data.get("page") or {}

    @property
    def premium(self) -> bool:
        return bool(self.data.get("premium"))

    def select(self, placeholder: str, options: dict, current, on_pick) -> discord.ui.Select:
        sel = discord.ui.Select(placeholder=placeholder, options=[
            discord.SelectOption(label=f"{placeholder}: {label}"[:100], value=str(value), default=str(value) == str(current))
            for value, label in options.items()])

        async def cb(interaction: discord.Interaction):
            await interaction.response.defer()
            await on_pick(interaction, sel.values[0])
            await self.reload(interaction)
        sel.callback = cb
        return sel

    def go(self, view_cls):
        @read_only_ok
        async def cb(interaction: discord.Interaction):
            await interaction.response.defer()
            view = await view_cls.create(self._ctx(interaction))
            await interaction.edit_original_response(view=view)
        return cb


class SiteView(_SiteScreen):
    title = "🌐 My Server Site"

    def body(self) -> List[str]:
        p = self.page
        if p.get("taken_down"):
            state = "⛔ Taken down by the bot owner"
        else:
            state = f"Published: {_onoff(p.get('published'))}"
        return [
            state,
            f"Address: {page_url(p.get('slug', ''))}",
            "-# Anyone with the link can view it, no sign-up. It only works while published.",
            ("💎 **Premium**: 12 links, 30 announcements a day, 4 extra themes, short addresses, no PRIME-BOT footer"
             if self.premium else
             "-# 💎 Premium adds 12 links, 30 announcements a day, 4 extra themes, 3-4 letter addresses and removes the PRIME-BOT footer."),
            f"Theme: **{sp.ALL_THEMES[sp.valid_theme(p.get('theme'))]['name']}** · "
            f"Animation: **{sp.EFFECTS[sp.clean_animation(p.get('animation'))['effect']]}**",
            f"Announcements: {len(self.data.get('posts', []))} · Links: {len(p.get('links') or [])} · "
            f"Join button: {_onoff(p.get('invite_code'))}",
        ]

    def controls(self):
        on = self.page.get("published")
        return [
            self.select("Theme", {k: v["name"] + (" 💎" if k in sp.PREMIUM_THEMES else "") for k, v in sp.ALL_THEMES.items()},
                        sp.valid_theme(self.page.get("theme")), self._pick_theme),
            _btn("Unpublish" if on else "Publish", D if on else G, self._publish, disabled=bool(self.page.get("taken_down"))),
            _btn("Custom URL", P, self._url, "🔗"),
            _btn("Edit text", P, self._text, "✏️"),
            _btn("Accent colour", P, self._accent, "🎨"),
            _btn("Animations", P, self.go(AnimationView), "✨"),
            _btn("Announcements", P, self.go(PostsView), "📣"),
            _btn("Links", P, self._links, "🔗"),
            _btn("Join button", P, self.go(JoinView), "🚪"),
            _btn("Socials", P, self.go(SocialsView), "📱"),
            _btn("Terms & extra", P, self._terms, "📜"),
            self.back_button(),
        ]

    async def _publish(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await save(interaction, published=not self.page.get("published"))
        await self.reload(interaction)

    async def _pick_theme(self, interaction: discord.Interaction, value: str):
        if value in sp.PREMIUM_THEMES and not self.premium:
            await interaction.followup.send("💎 That theme is part of Premium. Pick one of the free themes, or get Premium for the extra four.",
                                            ephemeral=True)
            return
        await save(interaction, theme=value)

    async def _url(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CustomUrlModal(self.page, interaction.user.id, self.premium))

    async def _text(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TextModal(self.page, interaction.user.id))

    async def _accent(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AccentModal(self.page, interaction.user.id))

    async def _terms(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TermsModal(self.page, interaction.user.id))

    async def _links(self, interaction: discord.Interaction):
        await interaction.response.send_modal(LinksModal(self.page, interaction.user.id, self.premium))


async def _redraw(interaction: discord.Interaction, view_cls) -> None:
    await interaction.edit_original_response(view=await view_cls.create(interaction))


class TextModal(_GuardedModal):
    def __init__(self, page: dict, opener_id: int):
        super().__init__("Page text", opener_id)
        self.name_in = discord.ui.TextInput(label="Title (blank = server name)", required=False,
                                            max_length=sp.MAX_TITLE, default=page.get("title") or "")
        self.tag_in = discord.ui.TextInput(label="Tagline", required=False, max_length=sp.MAX_TAGLINE,
                                           default=page.get("tagline") or "")
        self.about_in = discord.ui.TextInput(label="About", required=False, max_length=sp.MAX_ABOUT,
                                             style=discord.TextStyle.paragraph, default=page.get("about") or "")
        for item in (self.name_in, self.tag_in, self.about_in):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        await save(interaction, title=self.name_in.value, tagline=self.tag_in.value, about=self.about_in.value)
        await _redraw(interaction, SiteView)


class AccentModal(_GuardedModal):
    def __init__(self, page: dict, opener_id: int):
        super().__init__("Accent colour", opener_id)
        self.theme = sp.valid_theme(page.get("theme"))
        self.hex_in = discord.ui.TextInput(label="Hex like #ff8800 (blank = theme colour)", required=False,
                                           max_length=7, default=page.get("accent") or "")
        self.add_item(self.hex_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        raw = self.hex_in.value.strip()
        accent = sp.normalize_accent(raw)
        if raw and (accent is None or not sp.accent_ok(accent, self.theme)):
            await interaction.response.send_message(
                "That colour isn't a valid hex code, or is too hard to see on this theme.", ephemeral=True)
            return
        await interaction.response.defer()
        await save(interaction, accent=accent)
        await _redraw(interaction, SiteView)


def parse_links(text: str, limit: int = sp.MAX_LINKS) -> list:
    """One 'Label | https://...' per line."""
    items = [dict(zip(("label", "url"), (part.strip() for part in line.split("|", 1)))) for line in text.splitlines() if "|" in line]
    return sp.clean_links(items, limit)


class LinksModal(_GuardedModal):
    def __init__(self, page: dict, opener_id: int, premium: bool = False):
        super().__init__("Links", opener_id)
        self.limit = sp.PREMIUM_MAX_LINKS if premium else sp.MAX_LINKS
        current = "\n".join(f"{l['label']} | {l['url']}" for l in sp.clean_links(page.get("links"), self.limit))
        self.links_in = discord.ui.TextInput(label="One per line: Label | https://address", required=False,
                                             style=discord.TextStyle.paragraph, max_length=1500, default=current[:1500])
        self.add_item(self.links_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        typed = [l for l in self.links_in.value.splitlines() if l.strip()]
        links = parse_links(self.links_in.value, self.limit)
        await interaction.response.defer()
        await save(interaction, links=links)
        await _redraw(interaction, SiteView)
        if len(links) < len(typed):
            await interaction.followup.send(
                f"Saved {len(links)} of {len(typed)} links. Each needs `Label | https://...` (max {self.limit}; Premium allows {sp.PREMIUM_MAX_LINKS}).", ephemeral=True)


# ── animations ───────────────────────────────────────────────────────────

class AnimationView(_SiteScreen):
    title = "✨ Animations"

    def _anim(self) -> dict:
        return sp.clean_animation(self.page.get("animation"))

    def body(self) -> List[str]:
        a = self._anim()
        lines = [f"Background: **{sp.EFFECTS[a['effect']]}** · Entrance: **{sp.ENTRANCES[a['entrance']]}**",
                 f"Speed {a['speed']}/5 · Amount {a['amount']}/5"]
        if a["effect"] == "custom":
            lines.append(f"Custom: {a['symbol']} · {sp.MOTIONS[a['motion']]}")
        return lines

    def _pick(self, key: str):
        async def on_pick(interaction, value):
            await save(interaction, animation={**self._anim(), key: value})
        return on_pick

    def controls(self):
        a = self._anim()
        levels = {n: f"{n}/5" for n in range(1, 6)}
        out = [
            self.select("Background", sp.EFFECTS, a["effect"], self._pick("effect")),
            self.select("Entrance", sp.ENTRANCES, a["entrance"], self._pick("entrance")),
            self.select("Speed", levels, a["speed"], self._pick("speed")),
            self.select("Amount", levels, a["amount"], self._pick("amount")),
        ]
        if a["effect"] == "custom":
            out.append(self.select("Motion", sp.MOTIONS, a["motion"], self._pick("motion")))
            out.append(_btn("Choose emoji", P, self._symbol, "😀"))
        out.append(_btn("Back", S, self.go(SiteView), "⬅️"))
        return out

    async def _symbol(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SymbolModal(self._anim(), interaction.user.id))


class SymbolModal(_GuardedModal):
    def __init__(self, anim: dict, opener_id: int):
        super().__init__("Custom animation", opener_id)
        self.anim = anim
        self.symbol_in = discord.ui.TextInput(label="Emoji or short symbol", max_length=8, default=anim["symbol"])
        self.add_item(self.symbol_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        await save(interaction, animation={**self.anim, "effect": "custom", "symbol": self.symbol_in.value})
        await _redraw(interaction, AnimationView)


# ── announcements ────────────────────────────────────────────────────────

class PostsView(_SiteScreen):
    title = "📣 Announcements"

    def body(self) -> List[str]:
        posts = self.data.get("posts", [])
        if not posts:
            return ["Nothing posted yet."]
        return [f"{'📌 ' if p.get('pinned') else '• '}{discord.utils.escape_markdown(p['title'])}" for p in posts[:10]]

    def controls(self):
        out = []
        posts = self.data.get("posts", [])
        if posts:
            async def remove(interaction, value):
                await store.delete_post(interaction.guild_id, clone_id_of(interaction), int(value))
                await panel.record_change(interaction.guild_id, clone_id_of(interaction), interaction.user.id,
                                          "server_site.post_removed", value, None)
            out.append(self.select("Delete", {p["id"]: p["title"] for p in posts[:25]}, None, remove))
        out += [_btn("New post", G, self._new, "➕"), _btn("Back", S, self.go(SiteView), "⬅️")]
        return out

    async def _new(self, interaction: discord.Interaction):
        await interaction.response.send_modal(PostModal(interaction.user.id, self.premium))


class PostModal(_GuardedModal):
    def __init__(self, opener_id: int, premium: bool = False):
        super().__init__("New announcement", opener_id)
        self.premium = premium
        self.title_in = discord.ui.TextInput(label="Title", max_length=sp.MAX_POST_TITLE)
        self.body_in = discord.ui.TextInput(label="Message", style=discord.TextStyle.paragraph, max_length=sp.MAX_POST_BODY)
        self.add_item(self.title_in)
        self.add_item(self.body_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        result = await store.add_post(gid, cid, interaction.user.id, self.title_in.value, self.body_in.value,
                                       premium=self.premium)
        if result == "ok":
            await panel.record_change(gid, cid, interaction.user.id, "server_site.post_added", None, self.title_in.value)
            await _redraw(interaction, PostsView)
        else:
            await interaction.followup.send(
                "You've reached today's announcement limit." if result == "limit" else "A title and message are both needed.",
                ephemeral=True)


# ── custom URL ───────────────────────────────────────────────────────────

URL_PROBLEMS = {
    "length": f"Use {sp.SLUG_MIN}-{sp.SLUG_MAX} letters, numbers or dashes.",
    "format": "Use only letters, numbers and single dashes (no dash at the start or end).",
    "reserved": "That address is reserved. Try another.",
    "premium_short": f"Addresses under {sp.FREE_SLUG_MIN} characters are a 💎 Premium perk.",
}


def url_result_message(status: str, detail) -> str:
    """Plain-language answer to a custom URL change (also used by tests)."""
    if status == "ok":
        return f"✅ Your page is now at {page_url(detail)}\nThe old address keeps working for {sp.REDIRECT_DAYS} days."
    if status == "same":
        return "That is already your address."
    if status == "taken":
        return "That address is taken. Try another."
    if status == "cooldown":
        days, hours = detail.days, detail.seconds // 3600
        wait = f"{days} day{'s' if days != 1 else ''}" if days else f"{max(hours, 1)} hour{'s' if hours > 1 else ''}"
        return f"You can change the address again in {wait}. (Premium servers can change it daily.)"
    if status == "invalid":
        return URL_PROBLEMS.get(detail, "That address can't be used.")
    return "Couldn't change the address. Open the panel again and retry."


class CustomUrlModal(_GuardedModal):
    def __init__(self, page: dict, opener_id: int, premium: bool = False):
        super().__init__("Custom URL", opener_id)
        self.premium = premium
        self.slug_in = discord.ui.TextInput(label="Your page address", placeholder="my-server", min_length=sp.SLUG_MIN,
                                            max_length=sp.SLUG_MAX, default=page.get("slug") or "")
        self.add_item(self.slug_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        status, detail = await store.set_slug(gid, cid, self.slug_in.value, self.premium)
        if status == "ok":
            await panel.record_change(gid, cid, interaction.user.id, "server_site.slug", None, detail)
            await _redraw(interaction, SiteView)
        await interaction.followup.send(url_result_message(status, detail), ephemeral=True)


# ── socials, terms and extra ─────────────────────────────────────────────

class SocialsView(_SiteScreen):
    title = "📱 Social buttons"

    def body(self) -> List[str]:
        current = sp.clean_socials(self.page.get("socials"))
        lines = ["Tap a platform to add your link or @username. Leave it blank to remove it."]
        lines += [f"✅ {sp.SOCIALS[k][0]}: <{v}>" for k, v in current.items()]
        return lines

    def controls(self):
        current = sp.clean_socials(self.page.get("socials"))
        out = [_btn(label, G if key in current else S, self._edit(key)) for key, (label, _, _) in sp.SOCIALS.items()]
        out.append(_btn("Back", S, self.go(SiteView), "⬅️"))
        return out

    def _edit(self, platform: str):
        async def cb(interaction: discord.Interaction):
            await interaction.response.send_modal(SocialModal(self.page, platform, interaction.user.id))
        return cb


class SocialModal(_GuardedModal):
    def __init__(self, page: dict, platform: str, opener_id: int):
        label, _, template = sp.SOCIALS[platform]
        super().__init__(f"{label} button", opener_id)
        self.platform = platform
        self.value_in = discord.ui.TextInput(
            label="Link or @username (blank = remove)" if template else "Full link (blank = remove)",
            required=False, max_length=sp.MAX_LINK_URL, default=sp.clean_socials(page.get("socials")).get(platform, ""))
        self.add_item(self.value_in)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        raw = self.value_in.value.strip()
        url = sp.clean_social(self.platform, raw) if raw else None
        if raw and url is None:
            await interaction.response.send_message(
                f"That isn't a valid {sp.SOCIALS[self.platform][0]} link.", ephemeral=True)
            return
        await interaction.response.defer()
        # Read again so two edits in a row don't overwrite each other.
        page = await store.get_by_guild(interaction.guild_id, clone_id_of(interaction)) or {}
        socials = sp.clean_socials(page.get("socials"))
        socials.pop(self.platform, None)
        if url:
            socials[self.platform] = url
        await save(interaction, socials=socials)
        await _redraw(interaction, SocialsView)


class TermsModal(_GuardedModal):
    def __init__(self, page: dict, opener_id: int):
        super().__init__("Terms & extra section", opener_id)
        self.terms_in = discord.ui.TextInput(label="Terms / rules", required=False, max_length=sp.MAX_TERMS,
                                             style=discord.TextStyle.paragraph, default=page.get("terms") or "")
        self.title_in = discord.ui.TextInput(label="Extra section title", required=False,
                                             max_length=sp.MAX_EXTRA_TITLE, default=page.get("extra_title") or "")
        self.body_in = discord.ui.TextInput(label="Extra section text", required=False, max_length=sp.MAX_EXTRA_BODY,
                                            style=discord.TextStyle.paragraph, default=page.get("extra_body") or "")
        for item in (self.terms_in, self.title_in, self.body_in):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer()
        await save(interaction, terms=self.terms_in.value, extra_title=self.title_in.value, extra_body=self.body_in.value)
        await _redraw(interaction, SiteView)


# ── join button ──────────────────────────────────────────────────────────

class JoinView(_SiteScreen):
    title = "🚪 Join button"

    def body(self) -> List[str]:
        code = self.page.get("invite_code")
        return [f"Invite: https://discord.gg/{code}" if code else "No Join button yet.",
                "Pick a channel and I'll create an invite that never expires (I need **Create Invite** there)."]

    def controls(self):
        out = [_chan_select("Channel new members land in", self._create)]
        if self.page.get("invite_code"):
            out.append(_btn("Remove Join button", D, self._remove))
        out.append(_btn("Back", S, self.go(SiteView), "⬅️"))
        return out

    async def _create(self, interaction: discord.Interaction, channel_id: int):
        channel = interaction.guild.get_channel(channel_id)
        # The admin must be allowed to invite there too, so the panel can't be used to get around channel permissions.
        if channel is None or not channel.permissions_for(interaction.user).create_instant_invite:
            await interaction.response.send_message("You can't create an invite for that channel.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            invite = await channel.create_invite(max_age=0, max_uses=0, reason=f"My Server Site ({interaction.user.id})")
        except discord.HTTPException:
            await interaction.followup.send("I couldn't create an invite there. Give me **Create Invite** in that channel.",
                                            ephemeral=True)
            return
        await save(interaction, invite_code=invite.code)
        await self.reload(interaction)

    async def _remove(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await save(interaction, invite_code=None)
        await self.reload(interaction)
        await interaction.followup.send("Removed from your page. The invite itself still works until you delete it in "
                                        "Server Settings → Invites.", ephemeral=True)

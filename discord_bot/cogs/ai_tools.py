"""
AI chat + image generation — Discord equivalent of handlers/ai_handler.py.

Reuses modules/ai_features.py (Groq chat, Fal/Gemini/Pollinations image gen,
per-tier daily caps) and modules/superbot_adapter.get_user_tier exactly
as-is — neither has any Telegram dependency.

DELIBERATELY NOT PORTED: handlers/utility_paywall.py's "2 free uses then
25 GHS/2mo via Paystack" gate. That's a Telegram-specific *global, per-user*
subscription tied to the Ghana-market payment flow — it doesn't compose
with how monetization already works on the Discord side (premium.py's
per-guild premium groups, priced and role-gated per server by each guild's
own admin). Bolting the old paywall on top would mean a user pays a guild
admin for one thing and Paystack for another, with no shared source of
truth. What's kept instead is the portable, platform-agnostic piece: the
per-tier daily caps from AI_USAGE_CAPS (basic/pro/elite/founder), same as
/aiimage always used. If you want AI chat/image gen to be a paid unlock on
Discord too, that's a real product decision (new premium-group perk? a
separate Paystack flow? tier granted some other way?) — happy to wire it
up once you pick a direction, rather than guessing.

UPDATE: chat no longer needs /aichat. Replying to any message from this bot
(or its clone) starts/continues a chat, and DMs to the bot chat with no
command at all — see AIToolsCog.on_bot_chat. That path has its own daily cap
per user per server (6, or 30 in a Premium server; DMs 6) tracked in
ai_chat_usage.guild_id/kind, separate from the /aichat tier limits above.

Characters, voice and links (all without any new command):
* The AI talks as the user's chosen character (Gen Z / Gentle / Sensei, see
  modules/ai_prefs.py). Users change it by asking ("switch to gentle",
  "change character" -> a picker).
* The AI can reply with a voice message by itself, or the user can ask for
  one ("reply with a voice note"). "No more voice notes" turns the automatic
  ones off for that user. Text is always sent alongside the audio, and any
  voice failure falls back to plain text (modules/ai_voice.py).
* Links in a message are read and used in the answer (modules/ai_web.py).

i18n: bot-authored strings go through discord_bot.i18n_helpers.tr().
"""

import asyncio
import time
import logging
import io
from modules import ai_bulk, ai_owner_warns, ai_plan, ai_private
from modules import ai_followup
from modules.ai_tool_schema import nullable
from modules.ai_tool_select import select_tools, select_tools_multi
from modules import ai_planner
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from database import db
import re

from modules import leveling, ai_prefs, ai_voice, scam_check, ai_memory, ai_skills, ai_scam_lookup, ai_agents, ai_trust
from modules.ai_features import (
    ai_chat, generate_image, check_ai_usage_limit, get_user_ai_usage, AI_USAGE_CAPS,
    get_or_create_active_session, mentions_other_bot, OTHER_BOT_REFUSAL,
    check_reply_limit, get_reply_usage, reply_cap_for,
    is_reply_chat_enabled, is_premium_question, premium_answer,
    is_bot_invite_question, is_support_invite_question, SUPPORT_BUTTON_MARKER,
    is_levelup_question, levelup_answer, is_admin_xp_action,
)
from modules.gif_replies import gif_for, is_gif_url, is_view_link
from modules import ai_attachments
from modules.superbot_adapter import get_user_tier
from modules.command_reference import build_context, is_command_question
from modules.confession_knowledge import guide as confession_guide, is_confession_question
from modules.ai_capabilities import is_capabilities_question
from modules.ai_command_guard import (
    get_qualifying_commands, resolve_and_check, execute_ai_command, _resolve_command,
    AICommandDenied, send_cap_reached_prompt, AIConfirmView, get_command_budget,
)
from modules.ai_command_allowlist import needs_confirmation, runnable_labels
from modules import ai_choice, ai_tool_args
from discord_bot.cogs._views_ai_choice import AIChoiceView
from discord_bot.cogs._ai_interaction_proxy import ProxyInteraction
from discord_bot.cogs._views_shared import ActionButton, NavView, NavCardView, refresh_button
from discord_clone_service import build_invite_url

logger = logging.getLogger(__name__)

IMAGE_STYLES = ["anime", "realistic", "3d"]


class NewChatButton(discord.ui.Button):
    def __init__(self, owner_id: int):
        super().__init__(label="New chat", style=discord.ButtonStyle.secondary, emoji="🆕")
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the person who started this chat can reset it.", ephemeral=True)
            return
        await db.start_ai_chat_session(interaction.user.id)
        await interaction.response.send_message("🆕 Started a new conversation. Use `/aichat` to keep chatting.", ephemeral=True)


class QuitChatButton(discord.ui.Button):
    """Red 'Quit Chat' button attached to every AI reply. Ends the user's
    active session on tap; if they never tap it, replying to the message
    (on_reply_continue) just keeps the conversation going — no /endchat
    needed either way. Kept generic (no cog callback) so it works whether
    session_id came from /aichat or the reply-to-continue listener.
    Locked to the original asker — anyone else tapping it gets a rejection
    instead of silently ending someone else's session."""

    def __init__(self, owner_id: int):
        super().__init__(label="Quit Chat", style=discord.ButtonStyle.danger, emoji="🛑")
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the person who started this chat can end it.", ephemeral=True)
            return
        await db.end_ai_chat_session(interaction.user.id)
        for child in self.view.children:
            child.disabled = True
        await interaction.response.edit_message(view=self.view)
        await interaction.followup.send("👋 Conversation ended — reply or use `/aichat` to start fresh.", ephemeral=True)


def premium_view() -> discord.ui.View:
    """Blue 'Go Premium' button (same one /help uses) for premium/credits questions."""
    from discord_bot.cogs.help import _HelpGoPremiumButton
    view = discord.ui.View(timeout=None)
    view.add_item(_HelpGoPremiumButton())
    return view


def ai_reply_view(cog, owner_id: int) -> NavView:
    view = NavView([ActionButton("Usage", discord.ButtonStyle.secondary, cog, "aistatus", emoji="📊")])
    view.add_item(NewChatButton(owner_id))
    view.add_item(QuitChatButton(owner_id))
    return view


def _support_button() -> Optional[discord.ui.Button]:
    """Same shape as the bot-invite button in _quick_answer: a link-style
    button, never a URL/markdown link inside the message text."""
    from config import DISCORD_SUPPORT_SERVER_INVITE
    if not DISCORD_SUPPORT_SERVER_INVITE:
        return None
    return discord.ui.Button(
        label="Support server", style=discord.ButtonStyle.link,
        emoji="🆘", url=DISCORD_SUPPORT_SERVER_INVITE,
    )


def dashboard_button(bot, path: str = "/me/rank", label: str = "Open dashboard") -> Optional[discord.ui.Button]:
    """Link-style button to the member dashboard (needs a Discord sign-in
    there). Shown on the main bot AND on clones: the account pages list the
    asker's levels/ranks from clone bots too. Hidden only when no dashboard
    URL is configured."""
    import config
    base = str(config.DASH_PAGES_URL or "").strip().rstrip("/")
    if not base:
        return None
    if not base.startswith(("https://", "http://")):
        # Discord rejects a link button whose URL has no scheme, and that rejection fails the WHOLE AI reply.
        logger.warning("[aichat] DASH_PAGES_URL has no http(s):// scheme; not attaching the dashboard button")
        return None
    return discord.ui.Button(
        label=label, style=discord.ButtonStyle.link, emoji="📈",
        url=f"{base}/#{path}",
    )


def strip_dashboard_marker(text):
    """Strip internal dashboard sentinels/identifiers before any AI reply is sent.

    Discord can normalize control characters in message content, turning our
    NUL-delimited sentinel into the visible string DASH_BTN on a fallback or
    unexpected send path. Also defensively remove the bare identifier if the
    model ever echoes it. Return whether a dashboard marker was present so the
    caller can attach the real link button.
    """
    from modules.ai_features import DASHBOARD_BUTTON_MARKER
    if text is None or text == "":
        return text, False
    raw = str(text)
    had_marker = DASHBOARD_BUTTON_MARKER in raw or bool(
        re.search(r"(?i)\bDASH(?:BOARD)?[_ ]?BTN\b", raw)
    )
    cleaned = raw.replace(DASHBOARD_BUTTON_MARKER, "")
    cleaned = re.sub(r"(?i)\bDASH(?:BOARD)?[_ ]?BTN\b", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned).strip()
    # Avoid leaving awkward punctuation after removing an internal token.
    cleaned = re.sub(r"(?i)\b(button|marker)\s*[:=-]?\s*$", r"\1", cleaned).strip()
    return (cleaned or "Here you go, tap the button below."), had_marker


async def send_with_fallbacks(send, view, dash_btn, file=None):
    """Send an AI reply so an optional extra can never make it vanish. `send(**kw)` is the real send. Tries everything
    first, then without the dashboard button, then also without the voice file; raises the last error only when even the
    plain reply is refused. `view` may be None."""
    tries = [(True, file)]
    if dash_btn is not None:
        tries.append((False, file))
    if file is not None:
        tries.append((False, None))
    last = None
    for keep_btn, f in tries:
        if not keep_btn and dash_btn is not None and view is not None and dash_btn in view.children:
            view.remove_item(dash_btn)
        kw = {}
        if view is not None:
            kw["view"] = view
        if f is not None:
            kw["file"] = f
        try:
            return await send(**kw)
        except (discord.Forbidden, discord.HTTPException) as e:
            last = e
            logger.warning("[aichat] reply send failed (%s); retrying with fewer extras", type(e).__name__)
    raise last


def extract_support_marker(text: str, view: discord.ui.View) -> str:
    """If the AI's free-form answer wanted to point the user to the support
    server (SUPPORT_BUTTON_MARKER from modules.ai_features), strip the marker
    out of the text and drop a real link button onto `view` instead — so the
    support link is masked by construction, exactly like the bot's own invite
    link, rather than relying on markdown link-masking inside the text."""
    if SUPPORT_BUTTON_MARKER not in text:
        return text
    text = text.replace(SUPPORT_BUTTON_MARKER, "").rstrip()
    btn = _support_button()
    if btn is not None:
        view.add_item(btn)
    return text


class CharacterPickView(discord.ui.View):
    """Dropdown to choose the AI's character. Only the person it was shown to can use it."""

    def __init__(self, owner_id: int, current: str):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        select = discord.ui.Select(
            placeholder="Choose a character",
            options=[
                discord.SelectOption(label=c["label"], value=key, emoji=c["emoji"],
                                     description=c["blurb"], default=(key == current))
                for key, c in ai_prefs.CHARACTERS.items()
            ],
        )
        select.callback = self._picked
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "That picker is for someone else — ask me to change character to get your own.", ephemeral=True)
            return False
        return True

    async def _picked(self, interaction: discord.Interaction):
        key = interaction.data["values"][0]
        if await ai_prefs.set_character(interaction.user.id, key):
            await interaction.response.edit_message(content=ai_prefs.CHARACTERS[key]["intro"], view=None)
        else:
            await interaction.response.send_message(
                "Couldn't save that right now — try again in a moment.", ephemeral=True)

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True


def _gif_embed(text) -> Optional[discord.Embed]:
    """Fixed GIF replies must go out as an embed image: every AI reply is sent
    with suppress_embeds=True, so a bare media link only ever showed as text.
    tenor.com/view page links can't be embedded; those are sent as a plain link
    (see _gif_is_link) and Discord unfurls them."""
    if is_gif_url(text) and not is_view_link(text):
        return discord.Embed(color=discord.Color.dark_grey()).set_image(url=str(text).strip())
    return None


def _gif_is_link(text) -> bool:
    return is_gif_url(text) and is_view_link(text)


PUBLIC_REPLY_MAX = 900     # longer AI answers are not posted in the channel; the asker opens them privately


class _ReadFullButton(discord.ui.Button):
    def __init__(self, full_text: str, owner_id: int):
        super().__init__(label="Read answer", style=discord.ButtonStyle.primary, emoji="🔒")
        self._full = full_text
        self._owner = owner_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self._owner:
            await interaction.response.send_message("This answer is only for the person who asked.", ephemeral=True)
            return
        chunks = [self._full[i:i + 1900] for i in range(0, len(self._full), 1900)] or ["(empty)"]
        await interaction.response.send_message(chunks[0], ephemeral=True, suppress_embeds=True)
        for extra in chunks[1:3]:
            await interaction.followup.send(extra, ephemeral=True, suppress_embeds=True)


def hide_long_reply(text, owner_id: int, view):
    """A long answer would make the channel messy: post a one-line note with a button and show the
    full text only to the asker (ephemeral). Short answers and DMs are returned unchanged.
    Returns (text, view). Link-style buttons already on `view` (support, dashboard) are kept."""
    if not text or len(str(text)) <= PUBLIC_REPLY_MAX:
        return text, view
    new_view = discord.ui.View(timeout=3600)
    new_view.add_item(_ReadFullButton(str(text), owner_id))
    for child in list(getattr(view, "children", []) or []):
        if getattr(child, "style", None) == discord.ButtonStyle.link:
            new_view.add_item(child)
    note = "📨 That's a long one, so I'm keeping the channel tidy. Tap below and I'll show it just to you."
    return note, new_view


async def _message_attachments(message: discord.Message) -> list:
    """Files on the message itself, plus files on the message it replies to (so 'reply to a file and ask' works)."""
    atts = list(message.attachments or [])
    ref = message.reference
    if ref is not None and isinstance(ref.resolved, discord.Message):
        atts += list(ref.resolved.attachments or [])
    return atts[:ai_attachments.MAX_FILES]


class PlanCancelView(discord.ui.View):
    """Shown while a plan runs. Cancel stops it before the NEXT step; the step already running finishes."""

    def __init__(self, owner_id: int, plan):
        super().__init__(timeout=None)
        self.owner_id, self.plan = owner_id, plan

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your plan.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Cancel after this step", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.plan.cancel.set()
        button.disabled = True
        await interaction.response.edit_message(view=self)


async def run_plan_with_progress(interaction: discord.Interaction, plan, exec_factory) -> None:
    """Runs the plan with a live progress message + Cancel button, then replaces it with the final report.
    Progress edits are throttled (a 20-step plan would otherwise hit Discord's message-edit rate limit); the final report is
    never throttled and is never cut off (extra pages follow as new messages)."""
    plan.cancel.clear()
    cancel_view = PlanCancelView(interaction.user.id, plan)
    msg = await interaction.followup.send(plan.progress()[:1900], view=cancel_view, ephemeral=True, wait=True)
    throttle = ai_plan.EditThrottle()
    throttle.ready()                                    # the message just sent counts as the first edit

    async def _on_update(run) -> None:
        if throttle.ready():
            await msg.edit(content=run.progress()[:1900], view=cancel_view)

    await ai_plan.run_plan(plan, await exec_factory(interaction), pause=ai_bulk.BATCH_PAUSE_SECONDS, on_update=_on_update)
    cancel_view.stop()
    pages = plan.report_pages()
    view = PlanRetryView(interaction.user.id, plan, exec_factory) if plan.retryable() else None
    await msg.edit(content=pages[0], view=None if len(pages) > 1 else view)
    for i, page in enumerate(pages[1:], 1):
        await interaction.followup.send(page, view=view if i == len(pages) - 1 else discord.utils.MISSING, ephemeral=True)


class PlanPreviewView(discord.ui.LayoutView):
    """Components V2 preview of a plan BEFORE it runs: every step is listed (paged, nothing cut off) and nothing runs until
    Confirm is pressed. Only the person who asked can use it."""
    PAGE = 8

    def __init__(self, owner_id: int, head: str, lines: list, on_confirm, *, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.owner_id, self.head, self.lines, self.on_confirm = owner_id, head, list(lines), on_confirm
        self.page = 0
        self.pages = max(1, -(-len(self.lines) // self.PAGE))
        self._render()

    def _render(self, disabled: bool = False) -> None:
        self.clear_items()
        chunk = self.lines[self.page * self.PAGE:(self.page + 1) * self.PAGE]
        body = "\n".join(str(x)[:300] for x in chunk)
        foot = f"-# page {self.page + 1}/{self.pages} \u2022 {len(self.lines)} steps" if self.pages > 1 else f"-# {len(self.lines)} steps"
        box = discord.ui.Container(discord.ui.TextDisplay(f"### {self.head}"[:300]), discord.ui.Separator(),
                                   discord.ui.TextDisplay(body[:3000]), discord.ui.TextDisplay(foot),
                                   accent_colour=discord.Colour.orange())
        prev = discord.ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=disabled or self.page == 0)
        nxt = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                                disabled=disabled or self.page >= self.pages - 1)
        ok = discord.ui.Button(label="Confirm & run all", style=discord.ButtonStyle.danger, emoji="\u2705", disabled=disabled)
        no = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary, disabled=disabled)
        prev.callback, nxt.callback, ok.callback, no.callback = self._prev, self._next, self._confirm, self._cancel
        row = discord.ui.ActionRow(*(([prev, nxt] if self.pages > 1 else []) + [ok, no]))
        box.add_item(row)
        self.add_item(box)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This confirmation isn't for you.", ephemeral=True)
            return False
        return True

    async def _prev(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self._render()
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction):
        self.page = min(self.pages - 1, self.page + 1)
        self._render()
        await interaction.response.edit_message(view=self)

    async def _confirm(self, interaction: discord.Interaction):
        self._render(disabled=True)
        await interaction.response.edit_message(view=self)
        await self.on_confirm(interaction)
        self.stop()

    async def _cancel(self, interaction: discord.Interaction):
        self.clear_items()
        self.add_item(discord.ui.Container(discord.ui.TextDisplay("Cancelled \u2014 nothing was run.")))
        await interaction.response.edit_message(view=self)
        self.stop()


class PlanRetryView(discord.ui.View):
    """Offered after a plan with failed/skipped steps. Re-runs ONLY those; finished steps are never repeated."""

    def __init__(self, owner_id: int, plan, exec_factory):
        super().__init__(timeout=300)
        self.owner_id, self.plan, self.exec_factory = owner_id, plan, exec_factory

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your plan.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Retry failed", style=discord.ButtonStyle.primary)
    async def retry(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        if not self.plan.prepare_retry():
            await interaction.followup.send("No more retries for this plan.", ephemeral=True)
            return
        await run_plan_with_progress(interaction, self.plan, self.exec_factory)
        self.stop()


MAX_AICHAT_CHARS = 2000      # room for a 20+ task request (was 1000)


class ArgUnresolved(Exception):
    """A channel/role the person NAMED could not be matched to exactly one real one. The command is not run: dropping the argument
    would make it fall back to a default (the channel they are typing in, or @everyone) and act on the wrong thing."""


_NAMEABLE = {discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.news,
             discord.ChannelType.forum, discord.ChannelType.stage_voice}


def find_channel_by_name(channels, label: str, prefer=None):
    """(channel_or_None, candidates). Exact name, then exact plain name (fonts/brackets/emoji folded away), then ONE channel whose plain
    name contains the words. More than one match -> (None, matches) so the caller can ask which one.
    A category and a channel sharing a name are NOT a tie (modules/ai_names.py): "category gallo" means the category,
    "#gallo" or plain "gallo" means the channel. `prefer` ("category"/"channel") overrides the wording."""
    from modules.text_styles import plain_name
    from modules import ai_names
    label, hint = ai_names.split_kind_hint(label)
    hint = prefer or hint
    want_raw = (label or "").strip().lstrip("#").lower()
    want = plain_name(want_raw)
    channels = list(channels)
    exact = ai_names.narrow([c for c in channels if c.name.lower() == want_raw], hint)
    if len(exact) == 1:
        return exact[0], exact
    plain = ai_names.narrow([c for c in channels if want and plain_name(c.name) == want], hint)
    if len(plain) == 1:
        return plain[0], plain
    pool = plain or exact
    if not pool and want:
        kinds = _NAMEABLE | ({discord.ChannelType.category} if hint == "category" else set())
        pool = ai_names.narrow([c for c in channels if getattr(c, "type", None) in kinds and want in plain_name(c.name)], hint)
        if len(pool) == 1:
            return pool[0], pool
    return None, pool


def unresolved_message(kind: str, label: str, candidates) -> str:
    base = f"I couldn't tell which {kind} you mean by **{label}**, so I didn't run that."
    if candidates:
        from modules import ai_names
        base += " Did you mean: " + ", ".join((f"<#{c.id}> ({ai_names.kind_label(c)})" if kind == "channel" else f"`{c.name}`") for c in list(candidates)[:5]) + "? Mention it with # (or say \"category <name>\") and try again."
    else:
        base += " Mention it with # (or use its exact name) and try again."
    return base


# Words the model uses when it means "the person I was just told about" rather than naming anyone. Only these may fall back to the
# single @mentioned member; a real name that matches nobody is never turned into someone else.
_VAGUE_PERSON_WORDS = frozenset({
    "", "him", "her", "them", "they", "he", "she", "member", "user", "person", "target", "someone", "mention", "mentioned",
    "the member", "the user", "the person", "this member", "this user", "this person", "that member", "that user", "that person",
    "mentioned member", "mentioned user", "mentioned person", "the mentioned member", "the mentioned user", "the mentioned person",
    "the member mentioned", "the user mentioned", "the person mentioned",
})


class AIToolsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def _is_privileged(user, interaction=None) -> bool:
        """Bot owner (main bot only) or a member holding Administrator in this server. Real IDs/permissions only."""
        try:
            from modules.admin_cmds import is_bot_owner
            clone_id = getattr(getattr(interaction, "client", None), "clone_id", None) if interaction is not None else None
            if is_bot_owner(getattr(user, "id", None), clone_id):
                return True
            return bool(getattr(getattr(user, "guild_permissions", None), "administrator", False))
        except Exception:
            return False

    def _retirement_notice(self, guild_id: Optional[int]) -> str:
        """Append the approved replacement invite to normal AI replies in this server.

        The AI still answers the member's actual question; this is a deterministic
        footer, not a prompt instruction, so the invite cannot be hallucinated.
        """
        clone_id = getattr(self.bot, "clone_id", None)
        # Test doubles and non-clone clients may expose a non-integer attribute.
        if guild_id is None or not isinstance(clone_id, int):
            return ""
        try:
            from modules import clone_redirect
            notice = clone_redirect.current("commands", guild_id)
            if not notice:
                return ""
            match = re.search(r"https://discord\.com/oauth2/authorize\?[^\s<>]+", notice)
            if not match:
                return ""
            return ("\n\n🔄 This bot is being replaced. Add the new bot to your server here: "
                    + match.group(0))
        except Exception:
            logger.debug("[aichat] replacement invite unavailable", exc_info=True)
            return ""

    async def _tier(self, user_id: int) -> str:
        tier = await get_user_tier(user_id)
        return tier if tier in AI_USAGE_CAPS else "basic"

    def _quick_answer(self, text: str, in_server: bool, guild: Optional[discord.Guild] = None, privileged: bool = False):
        """Fixed answers that skip the AI call (and cost no daily cap):
        premium/credits -> Go Premium button, "add the bot to my server" -> this
        bot's own generated invite link, "support server link" -> the support
        link, "how do I level up / get XP" -> short explanation (the AI never
        advertises the XP boost). Returns (text, view_or_None) or None."""
        gif = gif_for(text)
        if gif:
            return gif, None
        if is_premium_question(text):
            return premium_answer(in_server), (premium_view() if in_server else None)
        # privileged = the bot owner or a server Administrator: their XP/level/boost ACTION requests go to the admin tools.
        if is_levelup_question(text) and not (privileged and is_admin_xp_action(text)):
            return levelup_answer(in_server), None
        if is_support_invite_question(text):
            from config import DISCORD_SUPPORT_SERVER_INVITE, DISCORD_SUPPORT_SERVER_ID
            if guild is not None and DISCORD_SUPPORT_SERVER_ID and guild.id == DISCORD_SUPPORT_SERVER_ID:
                # Asking for the support server's own invite link while
                # already inside it doesn't add up — no join button.
                return "You're already in it — this is the support server.", None
            if not DISCORD_SUPPORT_SERVER_INVITE:
                return "We don't have a support server link set up right now.", None
            view = discord.ui.View()
            view.add_item(discord.ui.Button(
                label="Join our support server", style=discord.ButtonStyle.link,
                emoji="🆘", url=DISCORD_SUPPORT_SERVER_INVITE,
            ))
            return "Here you go — tap below to join the support server.", view
        if is_bot_invite_question(text):
            app_id = getattr(self.bot, "application_id", None)
            if app_id is None:
                return "I couldn't work out my invite link just now. Try `/invite` in a moment.", None
            view = discord.ui.View()
            view.add_item(discord.ui.Button(
                label="Add me to your server", style=discord.ButtonStyle.link,
                emoji="➕", url=build_invite_url(app_id),
            ))
            return "➕ Tap below to add me to your server.", view
        return None

    async def _prefs_quick_answer(self, text: str, user_id: int):
        """"switch to gentle" / "change character" / "no more voice notes" —
        handled in chat, no AI call, costs no daily cap. (text, view) or None."""
        change = ai_voice.voice_preference_change(text)
        if change:
            if await ai_prefs.set_voice_mode(user_id, change):
                if change == ai_prefs.VOICE_OFF:
                    return ("🔇 Got it — no more voice notes unless you ask for one. "
                            "(Say \"you can use voice notes again\" to switch them back on.)"), None
                return "🔊 Voice notes are back on. I might reply with one when it fits, or just ask me for one.", None
            return "Couldn't save that right now — try again in a moment.", None
        req = ai_prefs.detect_character_request(text)
        if req == "menu":
            current, _ = await ai_prefs.get_prefs(user_id)
            return "🎭 Pick the character you want me to chat as:", CharacterPickView(user_id, current)
        if req:
            if await ai_prefs.set_character(user_id, req):
                return ai_prefs.CHARACTERS[req]["intro"], None
            return "Couldn't save that right now — try again in a moment.", None
        return None

    async def _memory_quick_answer(self, text: str, user_id: int, guild_id, can_manage_server: bool):
        """"remember that I like short answers" / "what do you remember about me" / "forget everything" -- handled in chat,
        no AI call, no daily cap. Server-scope changes need Manage Server. (text, None) or None."""
        req = ai_memory.detect_memory_request(text)
        if not req:
            return None
        action, scope = req[0], req[1]
        if scope == ai_memory.SERVER and not guild_id:
            return "Server memories only exist inside a server.", None
        owner = user_id if scope == ai_memory.USER else guild_id
        if action != "list" and scope == ai_memory.SERVER and not can_manage_server:
            return "Changing the server's memories needs the **Manage Server** permission.", None
        try:
            if action == "add":
                ok, msg = await ai_memory.add_memory(scope, owner, user_id, req[2])
                return ("\U0001f9e0 " if ok else "\u26a0\ufe0f ") + msg, None
            if action == "list":
                return ai_memory.format_list(await ai_memory.list_memories(scope, owner), scope), None
            if action == "clear":
                n = await ai_memory.clear_memories(scope, owner)
                return f"\U0001f9f9 Forgot {n} memor{'y' if n == 1 else 'ies'}.", None
            if action == "forget_id":
                ok = await ai_memory.delete_memory(scope, owner, req[2])
                return ("\U0001f9f9 Forgotten." if ok else f"I have no memory #{req[2]} for you."), None
            if action == "forget_text":
                n = await ai_memory.delete_matching(scope, owner, req[2])
                if not n:
                    return None                       # nothing matched: let normal chat handle the sentence
                return f"\U0001f9f9 Forgot {n} memor{'y' if n == 1 else 'ies'} matching that.", None
        except Exception:
            logger.exception("[ai-memory] chat control failed")
            return "Couldn't do that right now. Try again in a moment.", None
        return None

    async def _voice_setting(self, user_id: int, text: str, *, spoke: bool = False) -> Optional[str]:
        """What to tell ai_chat about voice for this message: "forced" if they
        asked for it (or sent a voice note, so we answer in kind), "auto" if the
        AI may choose, None if they turned it off."""
        if ai_voice.wants_voice(text):
            return "forced"
        _, mode = await ai_prefs.get_prefs(user_id)
        if mode == ai_prefs.VOICE_OFF:
            return None
        return "forced" if spoke else "auto"

    async def _voice_file(self, user_id: int, text: str, *, explicit: bool) -> Optional[discord.File]:
        """Audio attachment for a voice reply, or None (caller sends text only)."""
        try:
            character, _ = await ai_prefs.get_prefs(user_id)
            wav = await ai_voice.render_voice(user_id, text, ai_prefs.tts_voice(character), explicit=explicit)
            return discord.File(io.BytesIO(wav), filename="voice.wav") if wav else None
        except Exception:
            logger.exception("[aichat] voice render failed; falling back to text")
            return None

    @staticmethod
    def _perm_set(perms: Optional[discord.Permissions]) -> set:
        """Turns a discord.Permissions object into the set of attribute
        names that are True for this user in this channel — the same
        source moderation.py's _require_perm checks against, so a user
        only ever gets told about commands they could actually run."""
        if perms is None:
            return set()
        return {name for name, value in perms if value}

    _XP_WORDS = re.compile(r"\b(xp|level|levels|rank|ranking|exp)\b", re.IGNORECASE)

    async def _xp_facts(self, message: str, user_id: int, guild: Optional[discord.Guild]) -> Optional[str]:
        """Real leveling numbers for the asker (and anyone they @mention)
        when the message is about XP / level / rank, so the AI quotes the
        database instead of guessing. Leaderboards are public, so
        mentioned members are fine to include."""
        if not self._XP_WORDS.search(message):
            return None
        clone_id = getattr(self.bot, "clone_id", None)
        lines = []
        if clone_id is None:
            # The asker's OWN global numbers only (summed over every server).
            try:
                g = await db.get_global_xp_rank(user_id)
            except Exception:
                logger.debug("[aichat] global xp lookup failed", exc_info=True)
                g = None
            if g:
                total = int(g["total_xp"] or 0)
                lines.append(
                    f"- the person asking (GLOBAL, all servers combined): level {leveling.compute_level(total)}, "
                    f"{total} total XP, global rank #{g['rank']} of {g['total_players']}"
                )
            else:
                lines.append("- the person asking (GLOBAL, all servers combined): not ranked yet")
        if guild is None:
            if not lines:
                return "FACT: XP and levels are per-server, so tell the user to ask this in a server (or use /rank there)."
            return (
                "FACTS about the asker's global leveling — quote these numbers exactly, share only this person's "
                "stats, and tell them their dashboard has more analysis (per-server ranks, global leaderboard):\n"
                + "\n".join(lines)
            )
        ids = [user_id] + [int(i) for i in re.findall(r"<@!?(\d+)>", message)]
        seen, server_lines = set(), []
        for uid in ids[:4]:
            if uid in seen:
                continue
            seen.add(uid)
            try:
                row = await db.get_xp(guild.id, uid, clone_id=clone_id)
                p = leveling.xp_progress(row["total_xp"])
                rk = await db.get_xp_rank(guild.id, uid, clone_id=clone_id)
            except Exception:
                logger.debug("[aichat] xp lookup failed", exc_info=True)
                continue
            member = guild.get_member(uid)
            who = "the person asking (THIS SERVER)" if uid == user_id else (member.display_name if member else f"user {uid}")
            rank_txt = f", rank #{rk['rank']} of {rk['total_players']}" if rk else ", not ranked yet"
            server_lines.append(
                f"- {who}: level {p['level']}, {p['total_xp']} total XP "
                f"({p['current_xp_in_level']}/{p['xp_needed_for_next_level']} toward next level){rank_txt}"
            )
        lines = server_lines + lines
        if not lines:
            return None
        return (
            "FACTS from the leveling data — quote these numbers exactly, share only these people's "
            "stats, and tell them /rank shows the full card"
            + (" and their dashboard shows their ranks across servers" if clone_id is not None
               else " and their dashboard has more analysis (per-server ranks, global leaderboard)")
            + ":\n" + "\n".join(lines)
        )

    def _is_xp_question(self, message: str) -> bool:
        return bool(self._XP_WORDS.search(message or ""))

    _DASH_WORDS = re.compile(r"\bdashboard\b", re.IGNORECASE)

    def _dashboard_path(self, message: str):
        """Where the 'Open dashboard' button should go for this message, or None for no button: the rank page for XP
        questions, the account home when the person just asks about the dashboard."""
        if self._is_xp_question(message):
            return "/me/rank"
        if self._DASH_WORDS.search(message or ""):
            return "/me"
        return None

    _CLAN_WORDS = re.compile(r"\bclan(s)?\b", re.IGNORECASE)

    async def _clan_facts(self, message: str, user_id: int, guild: Optional[discord.Guild]) -> Optional[str]:
        """Real clan-roster facts for the asker when the message mentions
        clans, so the AI quotes the database instead of inventing members.
        Mirrors _xp_facts. Any user can ask this (not just existing
        members) — if a named clan is mentioned that clan's roster is
        shown; otherwise it resolves to the asker's OWN clan. If the
        asker hasn't been locked into a clan yet (no discord_clan_cards
        row — see database.py's get_clan_card_if_assigned, which is
        read-only and never auto-assigns), a FACT is returned telling the
        model to explain how to get one instead of guessing."""
        if not self._CLAN_WORDS.search(message):
            return None
        if guild is None:
            return "FACT: Clans are per-server, so tell the user to ask this in a server (or use /clan view there)."
        from modules import clan_cards
        clone_id = getattr(self.bot, "clone_id", None)
        filename = clan_cards.resolve_clan_filename(message)
        if filename is None:
            filename = await db.get_clan_card_if_assigned(guild.id, user_id, clone_id=clone_id)
            if filename is None:
                return (
                    "FACT: This user hasn't been locked into a clan on this server yet. Clans are assigned "
                    "automatically the first time someone runs /clan view, or automatically every 3 levels "
                    "gained. Tell them to run /clan view (or just keep chatting to gain XP) to get locked "
                    "into a clan, then ask again to see its members."
                )
        label = clan_cards.get_clan_label(filename)
        try:
            members = await db.get_clan_members(guild.id, filename, clone_id=clone_id, limit=10, offset=0)
            total = await db.get_clan_member_count(guild.id, filename, clone_id=clone_id)
        except Exception:
            logger.debug("[aichat] clan lookup failed", exc_info=True)
            return None
        if not members:
            return f"FACT: The **{label}** clan has no members locked in on this server yet."
        lines = []
        for i, m in enumerate(members, start=1):
            member_obj = guild.get_member(m["user_id"])
            name = member_obj.display_name if member_obj else f"user {m['user_id']}"
            lines.append(f"{i}. {name} — level {m['level']} ({m['total_xp']} xp)")
        more = f" (+{total - len(members)} more not shown)" if total > len(members) else ""
        fact = (
            f"FACT — **{label}** clan roster on this server, {total} member(s) total, ranked by XP{more}:\n"
            + "\n".join(lines) + "\nQuote this list as-is; mention /clan members shows the full paginated list."
        )
        # If the asker themselves holds a chief seat whose clan_slug differs
        # from their own locked clan, surface both explicitly — this is the
        # exact situation BOT_RULES rule 10 tells the model to explain
        # instead of calling a bug, so give it the real numbers to do that
        # with instead of relying on the general rule alone.
        try:
            own_locked = await db.get_clan_card_if_assigned(guild.id, user_id, clone_id=clone_id)
            chief_seat = await db.get_chief_seat_for_user(guild.id, user_id, clone_id=clone_id)
        except Exception:
            logger.warning("swallowed exception in AIToolsCog._clan_facts", exc_info=True)
            own_locked, chief_seat = None, None
        if chief_seat and own_locked:
            own_label = clan_cards.get_clan_label(own_locked)
            if chief_seat["clan_slug"] != own_label:
                fact += (
                    f"\nFACT — this asker's own locked clan is **{own_label}**, but they currently hold the "
                    f"Chief seat for **{chief_seat['clan_slug']}** (a different clan) because they're rank "
                    f"#{chief_seat['seat_rank']} on this server's leaderboard. Their level-up messages will "
                    f"say \"{chief_seat['clan_slug']}\" while they hold that seat — that's expected, not a bug."
                )
        return fact

    _GODHOOD_WORDS = re.compile(r"\bgod(hood|s)?\b|\btrial(s)?\b|\bchosen\b|\bascen(d|sion)\b", re.IGNORECASE)

    async def _godhood_facts(self, message: str, user_id: int, guild: Optional[discord.Guild]) -> Optional[str]:
        """Real godhood-gauntlet facts for the asker when the message
        mentions gods/trials/chosen/ascension, so the AI quotes the
        database instead of inventing trial progress or a deadline.
        Mirrors _clan_facts. Only ever looks at the ASKER's own row —
        unlike clans there's no "show me someone else's gauntlet" case in
        BOT_RULES, so this doesn't try to resolve a named user."""
        if not self._GODHOOD_WORDS.search(message):
            return None
        if guild is None:
            return "FACT: Godhood trials are per-server, so tell the user to ask this in a server."
        from modules import godhood_cards
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            active = await db.get_active_godhood_trial(guild.id, user_id, clone_id=clone_id)
        except Exception:
            logger.debug("[aichat] godhood lookup failed", exc_info=True)
            return None
        if active is None:
            return (
                "FACT: This user has not been chosen by a god yet (or their last gauntlet already ended). "
                "Tell them it's a random 20% chance that triggers automatically on hitting level 10, 11, 20, "
                "21, 30, or 31 — there's no command to request it, just keep leveling up."
            )
        label = godhood_cards.get_godhood_label(active["god_filename"])
        trial_no = active["current_trial_no"]
        target_type = active["trial_target_type"]
        progress = active["trial_progress_amount"]
        target = active["trial_target_amount"]
        deadline = active["trial_deadline_at"]
        deadline_txt = f"<t:{int(deadline.timestamp())}:R>" if deadline else "no deadline set yet"
        target_desc = (
            f"{progress}/{target} combined messages+XP"
            if target_type == "activity_combined"
            else f"reach level {target} (currently tracked at {progress})"
        )
        return (
            f"FACT — this user was chosen by **{label}** and is on **Trial {trial_no} of 5**: "
            f"{target_desc}. Deadline: {deadline_txt}. Quote this as-is; don't invent a different god, "
            f"trial number, or deadline."
        )

    async def _command_context(self, message: str, user_id: int,
                                perms: Optional[discord.Permissions],
                                guild: Optional[discord.Guild],
                                runnable: Optional[set] = None) -> Optional[str]:
        """Only inject the full command list when the message actually looks
        like it's asking about the bot's commands — otherwise it drowns
        out the normal chat system prompt and the AI answers like a
        command-lookup tool for every message, including plain chat. XP
        facts (real leveling numbers) are appended when relevant.
        `runnable` (command names this user can actually have the AI run
        right now — see _build_command_tools) is threaded through to
        build_context so the "I can run this" framing lines up with what
        the tool schema actually offers this turn; without it, the model
        gets told "you cannot run commands yourself" even while a matching
        tool sits right there, and it'll describe instead of act."""
        command_context = build_context(self._perm_set(perms), self.bot, runnable=runnable) if is_command_question(message) else None
        if is_confession_question(message):
            command_context = f"{command_context}\n\n{confession_guide()}" if command_context else confession_guide()
        xp_facts = await self._xp_facts(message, user_id, guild)
        if xp_facts:
            command_context = f"{command_context}\n\n{xp_facts}" if command_context else xp_facts
        clan_facts = await self._clan_facts(message, user_id, guild)
        if clan_facts:
            command_context = f"{command_context}\n\n{clan_facts}" if command_context else clan_facts
        godhood_facts = await self._godhood_facts(message, user_id, guild)
        if godhood_facts:
            command_context = f"{command_context}\n\n{godhood_facts}" if command_context else godhood_facts
        return command_context

    # ── AI-executed commands (natural-language tool calling) ───────────────
    # Only wired into /aichat below, where a real discord.Interaction exists
    # (execute_ai_command/_do_call and the Premium confirm button both need
    # one). The reply/DM listener runs off a plain discord.Message and is
    # deliberately left out — not a regression, that path never called
    # execute_ai_command before either.

    _OPTION_TYPE_JSON = {
        # discord.AppCommandOptionType name -> JSON schema type. user/member/
        # channel/role/mentionable/attachment all come back from the model as
        # plain text (an ID or a "<@id>"/"<#id>" mention) and get resolved to
        # real Discord objects in _resolve_tool_args below, since Groq's tool
        # schema has no native Discord types.
        "string": "string", "integer": "integer", "number": "number",
        "boolean": "boolean", "user": "string", "channel": "string",
        "role": "string", "mentionable": "string", "attachment": "string",
    }

    @staticmethod
    def _param_defs(command: discord.app_commands.Command) -> list:
        """Parameter definitions the AI may fill in. A cog can declare them
        itself via AI_TOOL_PARAMS = {command_name: [{name, type, description,
        enum?, required?}]} for commands that deliberately have NO slash
        options (e.g. /style, which just opens a wizard) but still accept
        arguments from the AI."""
        cog = getattr(command, "binding", None)
        declared = (getattr(cog, "AI_TOOL_PARAMS", None) or {}).get(command.name)
        if declared:
            return list(declared)
        return [
            {
                "name": p.name,
                "type": getattr(p.type, "name", "string"),
                "description": p.description or p.display_name or p.name,
                "enum": [c.value for c in p.choices] if getattr(p, "choices", None) else None,
                "required": bool(p.required),
            }
            for p in command.parameters
        ]

    def _command_tool_schema(self, spec, command: discord.app_commands.Command) -> dict:
        properties, required = {}, []
        for d in self._param_defs(command):
            json_type = self._OPTION_TYPE_JSON.get(d.get("type", "string"), "string")
            prop = {"type": json_type, "description": str(d.get("description") or d["name"])[:200]}
            if d.get("enum"):
                prop["enum"] = list(d["enum"])
            if not d.get("required"):
                nullable(prop)                      # models send null for fields they skip; Groq rejects the WHOLE call if null isn't allowed
            properties[d["name"]] = prop
            if d.get("required"):
                required.append(d["name"])
        return {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": {"type": "object", "properties": properties, "required": required},
            },
        }

    async def _build_command_tools(self, interaction: discord.Interaction) -> list:
        """Tool schema list for whatever this user actually qualifies to run
        right now (get_qualifying_commands already applies the live
        permission + daily-cap check) — empty outside a guild."""
        if interaction.guild is None:
            return []
        specs = await get_qualifying_commands(interaction)
        tools = []
        for spec in specs:
            command = _resolve_command(interaction.client, spec.command_path)
            if command is not None:
                tools.append(self._command_tool_schema(spec, command))
        if getattr(interaction.permissions, ai_scam_lookup.REQUIRED_PERMISSION, False):
            tools.append(ai_scam_lookup.tool_schema())      # admin-only AI tool (not a slash command)
        try:    # skills the person may use here (enabled in this server + skill permission held); see modules/ai_skills.py
            tools.extend(await ai_skills.tools_for(interaction.guild.id, interaction.permissions))
        except Exception:
            logger.debug("[ai_skills] couldn't add skill tools", exc_info=True)
        try:    # specialist agents enabled here that the person may use (OFF by default); see modules/ai_agents.py
            tools.extend(await ai_agents.tools_for(interaction.guild.id, interaction.permissions))
        except Exception:
            logger.debug("[ai_agents] couldn't add agent tools", exc_info=True)
        return tools

    async def _audit_lookup(self, guild, ctx, args, *, allowed: bool, reason: Optional[str] = None) -> None:
        """Audit row for the admin-only scam lookup (it is not a slash command, so the command guard never logs it)."""
        try:
            from database import db
            await db.log_ai_command(getattr(guild, "id", None), ctx.user.id, ai_scam_lookup.TOOL_NAME, None,
                                    allowed=allowed, denial_reason=reason)
        except Exception:
            logger.debug("[ai_scam_lookup] audit row failed", exc_info=True)

    async def _handle_scam_lookup(self, ctx, args: dict) -> None:
        """Admin-only, public. Permission is re-checked HERE (offering the tool is not the gate). The report is built from the
        database by modules/ai_scam_lookup.py -- the model never writes the evidence."""
        guild = getattr(ctx, "guild", None)
        if guild is None or not getattr(ctx.permissions, ai_scam_lookup.REQUIRED_PERMISSION, False):
            await self._audit_lookup(guild, ctx, args, allowed=False, reason="missing admin permission")
            logger.info("[ai_scam_lookup] refused for %s (not %s)", getattr(ctx.user, "id", "?"), ai_scam_lookup.REQUIRED_PERMISSION)
            await ctx.followup.send("\u26d4 Only server admins can ask me for scam evidence.", ephemeral=True)
            return
        target_id = ai_scam_lookup.parse_user_id((args or {}).get("user_id"))
        if target_id is None:
            await ctx.followup.send("Give me the user's Discord ID (the long number) or an @mention.", ephemeral=True)
            return
        await self._audit_lookup(guild, ctx, {"user_id": target_id}, allowed=True)
        wait = ai_scam_lookup.on_cooldown(ctx.user.id)
        if wait:
            await ctx.followup.send(f"Please wait {wait}s before another scam lookup.", ephemeral=True)
            return
        facts = {"created_at": discord.utils.snowflake_time(target_id), "in_server": False, "banned": None}
        member = guild.get_member(target_id)
        if member is not None:
            facts.update(in_server=True, joined_at=member.joined_at, display=member.display_name,
                         timed_out=bool(member.is_timed_out()))
        else:
            try:
                await guild.fetch_ban(discord.Object(id=target_id))
                facts["banned"] = True
            except discord.NotFound:
                facts["banned"] = False
            except discord.HTTPException:
                pass
        data = await ai_scam_lookup.gather(guild.id, target_id)
        evidence = await ai_scam_lookup.load_evidence(getattr(self, "bot", None), guild.id, target_id, data["hits"])
        embed = ai_scam_lookup.build_embed(target_id, data, facts, evidence)
        extra = ai_scam_lookup.image_embeds(data, evidence)
        logger.info("[ai_scam_lookup] %s looked up %s in guild %s (here=%s)", ctx.user.id, target_id, guild.id, data["here_total"])
        if extra:
            await ctx.followup.send(embeds=[embed] + extra, ephemeral=False)      # public by design
        else:
            await ctx.followup.send(embed=embed, ephemeral=False)      # public by design

    async def _delegate_agent_calls(self, ctx, calls: list) -> list:
        """Replaces an `agent__x` delegation with the (vetted) command calls that agent proposes. Those then take the normal
        path (allowlist, real permission, hierarchy, daily cap, Confirm, plan runner) -- an agent adds no power. One agent per
        message, one bounded model call per task, never nested."""
        agent_calls = [c for c in calls if ai_agents.is_agent_call(c.get("name"))]
        if not agent_calls:
            return calls
        out = [c for c in calls if not ai_agents.is_agent_call(c.get("name"))]
        first, extra = agent_calls[0], len(agent_calls) - 1
        agent, msg = ai_agents.get_agent(first.get("name")), None
        guild = getattr(ctx, "guild", None)
        task = None
        if agent is None or guild is None:
            msg = "I don't know that agent."
        elif not await ai_agents.is_enabled(guild.id, agent):
            msg = f"The **{agent.name}** agent is turned off in this server (admins: `/aiagents enable`)."
        elif not ai_agents.has_needed_perms(agent, ctx.permissions):
            msg = f"You don't have the permissions the **{agent.name}** agent needs."
        else:
            task, bad = ai_agents.clean_task(first.get("arguments"))
            ok, wait = ai_agents.check_cooldown(ctx.user.id, agent)
            if task is None:
                msg = bad
            elif not ok:
                msg = f"Please wait {wait}s before using **{agent.name}** again."
            else:
                recent = await ai_agents.recent_task_count(guild.id)
                if recent is None or recent >= ai_agents.SERVER_HOURLY_LIMIT:
                    msg = "This server has used its agent limit for the hour. Try again later."
        proposed = []
        if msg is None:
            ai_agents.mark_used(ctx.user.id, agent)
            proposed, msg = await self._run_agent(ctx, agent, task)
        if msg:
            logger.info("[ai_agents] %s not run for %s: %s", first.get("name"), getattr(ctx.user, "id", "?"), msg)
            try:
                await ctx.followup.send(f"\u26a0\ufe0f {msg}"[:1900], ephemeral=True)
            except Exception:
                logger.debug("[ai_agents] couldn't send note", exc_info=True)
        if extra:
            try:
                await ctx.followup.send("\u2139\ufe0f One agent per message -- ask for the rest in a new message.", ephemeral=True)
            except Exception:
                logger.debug("[ai_agents] couldn't send the extra-agent note", exc_info=True)
        return out + proposed

    async def _run_agent(self, ctx, agent, task: str):
        """(vetted command calls, note-for-the-person-or-None). ONE model call with only this agent's tools."""
        task_id = await ai_agents.start_task(ctx.guild.id, ctx.user.id, agent, task)
        try:
            tools = ai_agents.restricted_tools(agent, await self._build_command_tools(ctx))
            if not tools:
                await ai_agents.finish_task(task_id, "refused", note="no usable tools for this person")
                return [], f"You can't run any of the **{agent.name}** agent's commands right now."
            tier = await self._tier(ctx.user.id)
            response = await asyncio.wait_for(
                ai_chat(ctx.user.id, f"TASK: {task}", tier=tier, history_override=[], guild_id=ctx.guild.id,
                        command_context=ai_agents.system_context(agent), tools=tools),
                timeout=ai_agents.TASK_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            await ai_agents.finish_task(task_id, "timeout")
            return [], f"The **{agent.name}** agent took too long. Nothing was run."
        except Exception:
            logger.exception("[ai_agents] %s failed", agent.name)
            await ai_agents.finish_task(task_id, "error")
            return [], f"The **{agent.name}** agent hit an error. Nothing was run."
        if isinstance(response, dict):
            kept, dropped = ai_agents.vet_calls(agent, response.get("tool_calls"))
            note = f"{dropped} proposed action(s) outside the agent's tools were dropped." if dropped else ""
            await ai_agents.finish_task(task_id, "proposed" if kept else "nothing", kept, note)
            return kept, (note or ("The agent had nothing it could do for that." if not kept else None))
        await ai_agents.finish_task(task_id, "answered", note=str(response or "")[:200])
        return [], (str(response)[:1800] if response else f"The **{agent.name}** agent couldn't answer.")

    async def _expand_skill_calls(self, ctx, calls: list) -> list:
        """Replaces each `skill__x` call with the ordinary allow-listed command calls the skill stands for. Those then take
        the normal path (allowlist, real permission, hierarchy, daily cap, Confirm, plan runner) -- a skill adds no power."""
        if not any(ai_skills.is_skill_call(c.get("name")) for c in calls):
            return calls
        out = []
        for c in calls:
            name = c.get("name")
            if not ai_skills.is_skill_call(name):
                out.append(c)
                continue
            skill, msg = ai_skills.get_skill(name), None
            guild_id = getattr(ctx, "guild_id", None) or (ctx.guild.id if getattr(ctx, "guild", None) else None)
            if skill is None or guild_id is None:
                msg = "I don't know that skill."
            elif not await ai_skills.is_enabled(guild_id, skill):
                msg = f"The **{skill.name}** skill is turned off in this server."
            else:
                ok, wait = ai_skills.check_cooldown(ctx.user.id, skill)
                if not ok:
                    msg = f"Please wait {wait}s before using **{skill.name}** again."
                else:
                    expanded, err = ai_skills.expand(skill, c.get("arguments") or {}, ctx.permissions)
                    if expanded is None:
                        msg = err
                    else:
                        ai_skills.mark_used(ctx.user.id, skill)
                        out.extend(expanded)
            if msg:
                logger.info("[ai_skills] %s not run for %s: %s", name, getattr(ctx.user, "id", "?"), msg)
                try:
                    await ctx.followup.send(f"\u26a0\ufe0f {msg}", ephemeral=True)
                except Exception:
                    logger.debug("[ai_skills] couldn't send refusal", exc_info=True)
        return out

    @staticmethod
    def _extract_id(value) -> Optional[int]:
        if value is None:
            return None
        m = re.match(r"^<[@#][!&]?(\d+)>$", str(value).strip())
        if m:
            return int(m.group(1))
        try:
            return int(str(value).strip())
        except ValueError:
            return None

    @staticmethod
    async def _blacklisted_author(user, guild=None) -> bool:
        """True when the bot owner blacklisted this person (owners themselves are never blocked). Fails open.
        Never true in the support server: that is where blacklisted people are sent to appeal, so the AI talks to them there."""
        try:
            import config
            from modules import admin_controls
            if admin_controls.is_support_server(getattr(guild, "id", None)):
                return False
            return user.id not in config.DISCORD_CLONE_ADMIN_IDS and await admin_controls.user_blocked(user.id)
        except Exception:
            return False

    @staticmethod
    def _match_mentioned(value, mentioned: dict, single_ok: bool = False):
        """The one @mentioned member that a plain-text name refers to, or None. Exact name / nickname first, then a single
        'contains' match. If the command takes exactly ONE person and the asker mentioned exactly one, a vague word
        ('him', 'the member') means that person."""
        people = list(mentioned.values())
        label = str(value or "").strip().lstrip("@").strip().lower()
        if not people:
            return None
        if label:
            def names(m):
                return {str(getattr(m, a, "") or "").lower() for a in ("name", "display_name", "global_name")} - {""}
            exact = [m for m in people if label in names(m)]
            if len(exact) == 1:
                return exact[0]
            loose = [m for m in people if any(label in n or n in label for n in names(m))]
            if len(exact) == 0 and len(loose) == 1:
                return loose[0]
        return people[0] if (single_ok and len(people) == 1 and label in _VAGUE_PERSON_WORDS) else None

    def _resolve_tool_args(self, interaction: discord.Interaction, command: discord.app_commands.Command, args: dict) -> dict:
        """Turns the model's plain-text args into the real objects the
        command's own callback expects, for the Discord-entity parameter
        types. Anything that fails to resolve is left out — the command's
        own parameter validation (required-arg check inside _do_call) is
        what ultimately catches that, same as a human leaving a field
        blank in the slash-command UI."""
        resolved = {}
        by_name = {d["name"]: d for d in self._param_defs(command)}
        # Reply/mention chat (ProxyInteraction) feeds the model the reply chain,
        # which can contain OTHER people's @mentions (e.g. the bot's own
        # "🎉 @Coachjay leveled up!" message). The model could then pick that
        # person as the target of "what's my level" and show THEIR card. So a
        # user-type argument is only honoured if it's the asker themself or
        # was actually @mentioned in the asker's own message; otherwise it's
        # dropped and the command falls back to its default (the asker).
        proxy_message = getattr(interaction, "message", None)
        allowed_user_ids = None
        mentioned = {}          # id -> the member the asker really @mentioned in their own message (the bot itself excluded)
        if proxy_message is not None:
            raw_ids = {int(i) for i in re.findall(r"<@!?(\d+)>", proxy_message.content or "")}
            allowed_user_ids = {interaction.user.id} | raw_ids
            bot_user = getattr(getattr(interaction, "client", None), "user", None)
            bot_id = getattr(bot_user, "id", None)
            for m in (getattr(proxy_message, "mentions", None) or []):
                # Discord sends the mentioned member WITH the message, so this works for offline / uncached members too.
                if m.id in raw_ids and m.id != bot_id and hasattr(m, "roles"):
                    mentioned[m.id] = m
        user_params = [n for n, d in by_name.items() if d.get("type") in ("user", "mentionable")]
        for key, value in (args or {}).items():
            p = by_name.get(key)
            type_name = (p or {}).get("type")
            if type_name in ("user", "mentionable"):
                uid = self._extract_id(value)
                if allowed_user_ids is not None and uid is not None and uid not in allowed_user_ids:
                    continue
                obj = interaction.guild.get_member(uid) if (uid and interaction.guild) else None
                if obj is None and uid is not None:
                    obj = mentioned.get(uid)             # not in the bot's cache, but the asker did @mention them
                if obj is None and uid is None and allowed_user_ids is not None:
                    # Mention chat ("@Bot mute @Sam"): the model often answers with a NAME instead of the <@id>. Match it only
                    # against the people the asker really @mentioned, so it can never pick someone from the reply chain.
                    obj = self._match_mentioned(value, mentioned, single_ok=len(user_params) == 1)
                if obj is None and uid is None and allowed_user_ids is None and interaction.guild is not None:
                    # The model usually can't see user IDs, so accept a plain
                    # name/nickname too (only when it matches exactly one member).
                    label = str(value).strip().lstrip("@").lower()
                    hits = [m for m in interaction.guild.members
                            if label in (m.name.lower(), m.display_name.lower(), (m.global_name or "").lower())]
                    obj = hits[0] if len(hits) == 1 else None
                if obj is not None:
                    resolved[key] = obj
            elif type_name == "channel":
                cid = self._extract_id(value)
                obj = interaction.guild.get_channel(cid) if (cid and interaction.guild) else None
                label = str(value).strip().lstrip("#")
                if obj is None and cid is None and interaction.guild is not None:
                    # The model often can't see a channel ID: accept "this"/"here" (the channel the user is chatting in) or a #name.
                    if label.lower() in ("this", "here", "current", "this channel", "current channel"):
                        obj = getattr(interaction, "channel", None)
                    else:
                        obj, cands = find_channel_by_name(interaction.guild.channels, label)
                        if obj is None:
                            raise ArgUnresolved(unresolved_message("channel", f"#{label}", cands))
                if obj is None and label and interaction.guild is not None:
                    raise ArgUnresolved(unresolved_message("channel", f"#{label}", []))
                if obj is not None:
                    resolved[key] = obj
            elif type_name == "role":
                rid = self._extract_id(value)
                obj = interaction.guild.get_role(rid) if (rid and interaction.guild) else None
                label = str(value).strip().lstrip("@")
                if obj is None and rid is None and interaction.guild is not None:
                    if label.lower() == "everyone":
                        obj = interaction.guild.default_role
                    else:
                        hits = [r for r in interaction.guild.roles if r.name.lower() == label.lower()]
                        obj = hits[0] if len(hits) == 1 else None
                        if obj is None:
                            raise ArgUnresolved(unresolved_message("role", f"@{label}", hits))
                if obj is None and label and interaction.guild is not None:
                    raise ArgUnresolved(unresolved_message("role", f"@{label}", []))
                if obj is not None:
                    resolved[key] = obj
            else:
                resolved[key] = value
        return resolved

    @staticmethod
    def _clip_args(args: dict) -> dict:
        """The model's arguments, with any runaway string cut down (bulk commands take lists, not essays) and nulls dropped
        (null means 'not given', never a value)."""
        return {k: (v[:1000] if isinstance(v, str) else v) for k, v in (args or {}).items() if v is not None}

    @staticmethod
    def _with_choice_tool(tools, command_context, choice_depth: int):
        """Adds the 'ask the person to choose' tool and the command rules, only when real command tools are in play
        (a plain chat message still goes out with no tools) and the question chain isn't already too deep."""
        if not tools or choice_depth >= ai_choice.MAX_CHOICE_DEPTH:
            return tools, command_context
        rules = ai_choice.TOOL_RULES
        return (list(tools) + [ai_choice.choice_tool_schema()],
                f"{command_context}\n\n{rules}" if command_context else rules)

    async def _ask_choice(self, ctx, args: dict, *, origin_message: str, real_interaction: bool, choice_depth: int) -> None:
        spec = ai_choice.sanitize(args)
        if spec is None:
            await ctx.followup.send("I wasn't sure what you meant -- could you say it again with a bit more detail?",
                                    ephemeral=True)
            return

        async def _on_submit(interaction: discord.Interaction, answers: dict) -> None:
            await self._continue_after_choice(interaction, ai_choice.followup_message(spec, answers, origin_message),
                                              choice_depth + 1)

        await ctx.followup.send(view=AIChoiceView(spec, ctx.user.id, _on_submit), ephemeral=real_interaction)

    async def _continue_after_choice(self, interaction: discord.Interaction, text: str, depth: int) -> None:
        """The person picked: hand the pick back to the AI as its next message (a real interaction, so commands it
        then chooses go through the normal checks and Confirm prompts)."""
        try:
            out, _w, _sid = await self._run_chat_turn(
                interaction.user.id, text, perms=interaction.permissions if interaction.guild else None,
                guild=interaction.guild, interaction=interaction, choice_depth=depth)
        except Exception:
            logger.exception("[ai_choice] follow-up turn failed")
            await interaction.followup.send("Something went wrong carrying on -- please ask again.", ephemeral=True)
            return
        if out:
            await interaction.followup.send(str(out)[:1900], suppress_embeds=True)

    def _validate_tool_args(self, spec, command, raw: dict):
        """(clean_args, None) when the model's arguments fit the command, or (None, message) when something required
        is missing or invalid. Never blocks on its own failure: if the schema can't be built, the old path runs."""
        try:
            params = self._command_tool_schema(spec, command)["function"]["parameters"]
        except Exception:
            logger.debug("swallowed exception in AIToolsCog._validate_tool_args", exc_info=True)
            return raw, None
        res = ai_tool_args.clean_args(raw, params)
        if res.problems:
            return None, res.message(spec.command_path)
        return res.args, None

    async def _run_tool_calls(self, ctx, calls: list, *, real_interaction: bool,
                              origin_message: str = "", choice_depth: int = 0) -> None:
        """Runs what the model asked for in ONE reply: up to ai_bulk.MAX_COMMANDS_PER_MESSAGE different commands.
        One command goes the normal way. Several run as a batch: read-only ones right away, in order, and every
        command that needs confirming is gathered under ONE Confirm prompt (one click runs them all, in order,
        with a pause between). Each command is still re-checked (allowlist, real permission, daily cap)."""
        calls = [c for c in (calls or []) if isinstance(c, dict)]
        lookups = [c for c in calls if c.get("name") == ai_scam_lookup.TOOL_NAME]
        if lookups:
            calls = [c for c in calls if c.get("name") != ai_scam_lookup.TOOL_NAME]
            await self._handle_scam_lookup(ctx, lookups[0].get("arguments") or {})      # one lookup per message
        calls = await self._delegate_agent_calls(ctx, calls)
        calls = await self._expand_skill_calls(ctx, calls)
        asks = [c for c in calls if c.get("name") == ai_choice.CHOICE_TOOL_NAME]
        if asks:
            # The AI needs an answer first; anything else it asked for in the same reply may depend on that answer, so it
            # is re-planned from the person's pick (the original request travels with it) instead of run half-blind.
            await self._ask_choice(ctx, asks[0].get("arguments") or {}, origin_message=origin_message,
                                   real_interaction=real_interaction, choice_depth=choice_depth)
            return
        picked, dropped = ai_bulk.pick_tool_calls(calls)
        if not picked:
            return
        if len(picked) == 1:
            call = picked[0]
            await self._dispatch_tool_call(ctx, call["name"], self._clip_args(call.get("arguments") or {}),
                                           real_interaction=real_interaction)
        else:
            await self._run_command_batch(ctx, picked, real_interaction=real_interaction)
        if dropped:
            try:
                await ctx.followup.send(
                    f"\u2139\ufe0f I can run up to {ai_bulk.MAX_COMMANDS_PER_MESSAGE} commands per message -- I skipped "
                    f"{dropped} other request(s). Ask for them in a new message.", ephemeral=True)
            except Exception:
                logger.debug("[ai_command] couldn't send the skipped-calls note", exc_info=True)

    async def _run_command_batch(self, ctx, picked: list, *, real_interaction: bool) -> None:
        immediate, confirm, notes = [], [], []
        confirm_meta, dropped_tids, satisfied_tids = [], set(), set()      # Phase 2: task links of the planner's calls
        for call in picked:
            name = call["name"]
            tid = call.get("task_id")
            drop = (lambda: dropped_tids.add(tid)) if tid else (lambda: None)
            raw = self._clip_args(call.get("arguments") or {})
            spec, command, reason, cap_reached = await resolve_and_check(ctx, name, raw)
            if spec is None:
                if cap_reached:
                    await send_cap_reached_prompt(ctx)
                    break                                   # daily cap hit: nothing after this one can run either
                notes.append(f"\u2022 `{name}` skipped: {reason}")
                drop()
                continue
            raw, problem = self._validate_tool_args(spec, command, raw)
            if problem:
                notes.append(f"\u2022 {problem}")
                drop()
                continue
            try:
                args = self._resolve_tool_args(ctx, command, raw)
            except ArgUnresolved as exc:
                notes.append(f"\u2022 {exc}")
                drop()
                continue
            if not needs_confirmation(spec, args):
                immediate.append((name, raw))
                if tid:
                    satisfied_tids.add(tid)
                continue
            if ai_bulk.DEDUPER.is_duplicate(ctx.user.id, name, args):
                notes.append(f"\u2022 `{name}` skipped: I already asked you to confirm exactly that.")
                drop()
                continue
            line = f"**/{spec.command_path}** `{args}`"
            hook = ((getattr(command.binding, "AI_CONFIRM_PROMPTS", None) or {}).get(name)
                    if command.binding is not None else None)
            if hook:
                ok, text = await getattr(command.binding, hook)(ctx, **args)
                if not ok:
                    notes.append(f"\u2022 `{name}` skipped: {text}")
                    drop()
                    continue
                line = text
            confirm.append((spec, name, args, line))
            confirm_meta.append((tid, call.get("depends_on_tasks")))

        # Phase 4: check the WHOLE plan first (daily cap left, too many destructive steps) so it never runs halfway.
        budget = (None, None, None)
        try:
            budget = await get_command_budget(ctx.user.id)
        except Exception:
            logger.debug("[ai_command] couldn't read the daily budget; the per-step cap check still applies", exc_info=True)
        refusal = ai_plan.preflight(len(immediate) + len(confirm), [spec.command_path for (spec, *_r) in confirm],
                                    used=budget[2], cap=budget[1], tier=budget[0] or "")
        if refusal:
            await ctx.followup.send(refusal, ephemeral=True)
            if notes:
                await ctx.followup.send("\n".join(notes)[:1900], ephemeral=True)
            return

        for name, raw in immediate:                         # read-only commands: run now, one after another
            await self._dispatch_tool_call(ctx, name, raw, real_interaction=real_interaction)
            await asyncio.sleep(ai_bulk.BATCH_PAUSE_SECONDS)

        if confirm:
            plan_keys = {t for t, _d in confirm_meta if t}
            links = ai_plan.link_dependencies(confirm_meta, dropped_tids, satisfied_tids, plan_keys)
            plan = ai_plan.PlanRun.from_calls(
                [{"name": name, "label": f"/{spec.command_path}", "args": args, "key": meta[0] or "", "depends_on": link[0]}
                 for (spec, name, args, _l), meta, link in zip(confirm, confirm_meta, links)])
            for step, link in zip(plan.steps, links):
                if link[1]:                                 # a task it needs never made it into the plan
                    step.status, step.detail = ai_plan.SKIPPED, "a step it depends on was refused before it could run"

            async def _exec_for(ci: discord.Interaction):
                async def _exec(step: ai_plan.PlanStep) -> None:
                    # execute_ai_command re-checks allowlist, the asker's real permission, role hierarchy (inside
                    # each command) and the daily cap at the moment THIS step runs.
                    try:
                        await execute_ai_command(ci, step.name, **step.args)
                    except AICommandDenied as exc:
                        if exc.cap_reached:
                            await send_cap_reached_prompt(ci)
                            raise ai_plan.StepFailed("daily limit reached", stop_all=True)
                        raise ai_plan.StepFailed(str(exc))
                    except ai_plan.StepFailed:
                        raise
                    except discord.HTTPException as exc:
                        logger.warning("[ai_command] plan step '%s' HTTP %s", step.name, exc.status)
                        raise ai_plan.classify_http_status(exc.status, text=getattr(exc, "text", "") or "")
                    except (asyncio.TimeoutError, ConnectionError, OSError):
                        raise ai_plan.StepFailed("network problem talking to Discord", transient=True)
                    except Exception:
                        logger.exception("[ai_command] plan step '%s' failed", step.name)
                        raise ai_plan.StepFailed("failed (see logs)")
                return _exec

            async def _run_all(ci: discord.Interaction):
                await run_plan_with_progress(ci, plan, _exec_for)

            lines = [f"{i}. {str(line).replace(chr(10) + 'Go ahead?', '').strip()}" + (" -- _will be skipped: a step it needs was refused_" if link[1] else "")
                     for i, ((_s, _n, _a, line), link) in enumerate(zip(confirm, links), 1)]
            head = f"I'd run these {len(confirm)} commands, in order -- confirm?"
            await ctx.followup.send(view=PlanPreviewView(ctx.user.id, head, lines, _run_all, timeout=180), ephemeral=True)
        if notes:
            try:
                await ctx.followup.send("\n".join(notes)[:1900], ephemeral=True)
            except Exception:
                logger.debug("[ai_command] couldn't send the batch notes", exc_info=True)

    async def _dispatch_tool_call(self, ctx, name: str, raw_args: dict, *, real_interaction: bool) -> None:
        """Runs one AI-chosen command end to end, from either a real
        discord.Interaction (/aichat) or a ProxyInteraction (reply/mention
        chat — real_interaction=False). Always re-checks allowlist + real
        permission + daily cap via resolve_and_check (never trusts the
        earlier qualifying-commands filter alone), then either asks for
        confirmation or executes, and always turns AICommandDenied into
        the right user-facing response — the real Premium button for a
        cap hit, plain text for anything else.

        A confirmation-required command ALWAYS runs off a genuine
        Interaction: the Confirm button click itself, which Discord issues
        for real regardless of whether the original request was a slash
        command or a plain reply. Only a non-confirmation (read-only)
        command reached via reply/mention chat runs through the
        ProxyInteraction, since there's no button click to get a real one
        from and nothing here can mutate server/member state anyway.
        """
        spec, command, reason, cap_reached = await resolve_and_check(ctx, name, raw_args)
        if spec is None:
            if cap_reached:
                await send_cap_reached_prompt(ctx)
            else:
                await ctx.followup.send(reason, ephemeral=True)
            return

        raw_args, problem = self._validate_tool_args(spec, command, raw_args)
        if problem:
            await ctx.followup.send(problem, ephemeral=True)
            return
        try:
            resolved_args = self._resolve_tool_args(ctx, command, raw_args)
        except ArgUnresolved as exc:
            await ctx.followup.send(str(exc), ephemeral=True)
            return

        async def _run(confirm_interaction: discord.Interaction):
            # confirm_interaction is always a real Interaction (the button
            # click), so this always uses the default invoke_directly=False.
            try:
                await execute_ai_command(confirm_interaction, name, **resolved_args)
            except AICommandDenied as exc:
                if exc.cap_reached:
                    await send_cap_reached_prompt(confirm_interaction)
                else:
                    await confirm_interaction.followup.send(str(exc), ephemeral=True)
            except discord.app_commands.CommandSignatureMismatch:
                # Discord's global command cache on THIS guild/shard hasn't
                # picked up a just-deployed signature change yet (global
                # syncs propagate on Discord's own schedule, not instantly
                # — see bot.py's startup sync log). Nothing wrong with the
                # command itself; it resolves on its own shortly after
                # deploy. Surface something the user can act on instead of
                # letting discord.py's unhandled-exception logger eat it.
                logger.warning(f"[ai_command] signature mismatch for '{name}' — Discord's command cache is stale post-deploy")
                await confirm_interaction.followup.send(
                    "That command was just updated and Discord hasn't finished syncing it yet — "
                    "give it a few minutes and try again.", ephemeral=True,
                )

        if needs_confirmation(spec, resolved_args) and ai_bulk.DEDUPER.is_duplicate(ctx.user.id, name, resolved_args):
            # Same confirm-needing command, same arguments, moments ago (model retry / double message): the first
            # prompt is still waiting, so don't stack a second one.
            await ctx.followup.send("I already asked you to confirm exactly that -- use the buttons on that message.",
                                    ephemeral=True)
            return

        if needs_confirmation(spec, resolved_args):
            prompt = f"I'd run **/{spec.command_path}** with `{resolved_args}` — confirm?"
            # A cog can supply a clearer confirm message (and refuse early,
            # before any confirm button) via AI_CONFIRM_PROMPTS = {"cmd": "method"};
            # the method returns (ok, text).
            hook = ((getattr(command.binding, "AI_CONFIRM_PROMPTS", None) or {}).get(name)
                    if command.binding is not None else None)
            if hook:
                ok, prompt = await getattr(command.binding, hook)(ctx, **resolved_args)
                if not ok:
                    await ctx.followup.send(prompt, ephemeral=True)
                    return
            view = AIConfirmView(ctx.user.id, _run)
            await ctx.followup.send(prompt, view=view, ephemeral=True)
        elif real_interaction:
            await _run(ctx)
        else:
            try:
                await execute_ai_command(ctx, name, invoke_directly=True, **resolved_args)
            except AICommandDenied as exc:
                if exc.cap_reached:
                    await send_cap_reached_prompt(ctx)
                else:
                    await ctx.followup.send(str(exc))

    async def _run_chat_turn(self, user_id: int, message: str,
                              perms: Optional[discord.Permissions] = None,
                              guild: Optional[discord.Guild] = None,
                              interaction: Optional[discord.Interaction] = None,
                              voice: Optional[str] = None,
                              attachments: Optional[list] = None,
                              choice_depth: int = 0) -> tuple[str, str, Optional[int]]:
        """Shared by /aichat and the reply-to-continue listener. Returns
        (reply_text, warning, session_id). session_id is None only if
        usage was denied (caller should stop before sending anything).
        `perms` scopes which commands the AI is even told about — see
        modules/command_reference.py. `interaction`, when given (/aichat
        only), also lets the model itself pick and run a real command; if
        it does, this handles that fully and returns ("", warning,
        session_id) so the caller sends nothing further."""
        if mentions_other_bot(message):
            # Refused before any AI call, so it doesn't spend the user's daily cap.
            return OTHER_BOT_REFUSAL, "", None
        tier = await self._tier(user_id)
        allowed, warning = await check_ai_usage_limit(user_id, tier, "messages")
        if not allowed:
            return f"❌ {warning}", warning, None

        session_id = await get_or_create_active_session(user_id)

        anime_keywords = ("anime", "manga", "character", "episode", "series", "watch", "recommend")
        is_anime = any(kw in message.lower() for kw in anime_keywords)

        file_block, image_urls = await ai_attachments.build_attachment_context(attachments) if attachments else (None, [])
        tools = await self._build_command_tools(interaction) if (interaction is not None and not attachments) else None
        if tools and not choice_depth and ai_planner.should_plan(message):
            planned = await self._plan_and_resolve(user_id, message, tools, interaction)
            if planned:                                     # a many-part request: planned, resolved in chunks, run on the guarded path
                await self._run_tool_calls(interaction, planned, real_interaction=True, origin_message=message, choice_depth=choice_depth)
                return "", warning, session_id
        tools = select_tools_multi(tools, message) if tools else None   # best tools for EACH part of the sentence (Groq token cap)
        runnable = runnable_labels([t["function"]["name"] for t in tools]) if tools else None
        command_context = await self._command_context(message, user_id, perms, guild, runnable=runnable)
        tools, command_context = self._with_choice_tool(tools, command_context, choice_depth)
        response = await ai_chat(user_id, message, is_anime_question=is_anime, tier=tier,
                                  session_id=session_id, command_context=command_context, tools=tools or None,
                                  guild_id=getattr(guild, "id", None),     # server memory + the server's own AI name, same as replies
                                  voice=voice, file_block=file_block, image_urls=image_urls or None)
        if not response:
            return "AI service error. Try again later.", warning, session_id

        if isinstance(response, dict):
            first_calls = response["tool_calls"]
            await self._run_tool_calls(interaction, first_calls, real_interaction=True,
                                       origin_message=message, choice_depth=choice_depth)
            await self._second_turn(user_id, message, first_calls, interaction, tools=tools,
                                    command_context=command_context, choice_depth=choice_depth)
            return "", warning, session_id

        if tools and ai_planner.claims_unrun_actions(str(response)):
            response = ai_planner.UNRUN_NOTICE             # no command ran: never show an invented "done" list as a result
        prefix = f"⚠️ {warning}\n\n" if warning else ""
        out = f"{prefix}{response}{self._retirement_notice(getattr(guild, 'id', None))}"
        if getattr(response, "voice", False):
            out = ai_voice.VoiceReply(out)
        return out, warning, session_id

    async def _plan_and_resolve(self, user_id: int, message: str, all_tools: list, interaction) -> list:
        """Phase 1 planner for a request with MANY parts: decompose into tasks, then resolve them a few at a time, each
        chunk with its own short tool list. Returns the resolved tool calls in order, or [] (so the caller falls back to the
        normal single-reply path). It only PLANS: every call still goes through _run_tool_calls (allowlist, permission,
        daily cap, one Confirm, plan runner)."""
        started = time.monotonic()
        try:
            tasks, info = await ai_planner.decompose(message)
            if len(tasks) < 2:
                return []
            try:
                await interaction.followup.send(f"\U0001f9e0 Planning {len(tasks)} task(s)\u2026 (a big plan can take a minute or two)", ephemeral=True)
            except Exception:
                logger.debug("[ai_planner] couldn't send the planning note", exc_info=True)
            calls, per_chunk, earlier = [], [], []
            guild_id = getattr(interaction.guild, "id", None)

            async def _resolve(task_list: list) -> list:
                """One model call for these tasks with their own short tool list; only well-formed calls come back."""
                prompt = ai_planner.chunk_prompt(message, task_list, earlier)
                tools_for = select_tools(all_tools, " ; ".join(t["task"] for t in task_list), limit=ai_planner.CHUNK_TOOLS)
                if not tools_for:
                    return []
                got_calls = await ai_planner.resolve_calls(prompt, tools_for)
                return [c for c in got_calls if isinstance(c, dict) and c.get("name")]

            def _link(call_list: list, task_list: list) -> list:
                return [{**c, "task_id": str(t["id"]), "depends_on_tasks": [str(d) for d in t["depends_on"]]}
                        for c, t in zip(call_list, task_list)]

            for n, chunk in enumerate(ai_planner.chunk_tasks(tasks)):
                if time.monotonic() - started > ai_planner.MAX_PLANNING_SECONDS:
                    per_chunk.append((chunk, 0))
                    continue
                if n:
                    await asyncio.sleep(ai_planner.CHUNK_PAUSE_SECONDS)
                got = await _resolve(chunk)
                if len(got) == len(chunk):                  # one call per task: remember which task each came from (Phase 2)
                    calls.extend(_link(got, chunk))
                    per_chunk.append((chunk, len(got)))
                else:
                    # The model made too few (or too many) calls for this chunk -- it used to be accepted as is, which silently
                    # dropped tasks. Resolve each task on its own instead: slower, but one task per call is the reliable shape,
                    # and it restores the task -> step link that dependencies need.
                    logger.info("[ai_planner] chunk %s: %s call(s) for %s task(s); resolving them one by one", n, len(got), len(chunk))
                    for k, task in enumerate(chunk):
                        if time.monotonic() - started > ai_planner.MAX_PLANNING_SECONDS:
                            per_chunk.append(([task], 0))
                            continue
                        if k:
                            await asyncio.sleep(ai_planner.TASK_PAUSE_SECONDS)
                        one = await _resolve([task])
                        one = one[:1]
                        calls.extend(_link(one, [task]))
                        per_chunk.append(([task], len(one)))
                earlier.extend(chunk)
            missed = ai_planner.unresolved(tasks, per_chunk)
            if missed:
                try:
                    await interaction.followup.send(
                        "\u2139\ufe0f I couldn't match these to a command, so I left them out:\n"
                        + "\n".join(f"\u2022 {t['task']}" for t in missed)[:1800], ephemeral=True)
                except Exception:
                    logger.debug("[ai_planner] couldn't send the unmatched-tasks note", exc_info=True)
            if info.get("dropped_over_limit"):
                try:
                    await interaction.followup.send(
                        f"\u2139\ufe0f I plan up to {ai_planner.MAX_TASKS} tasks per message -- {info['dropped_over_limit']} more were left out. "
                        "Ask for them in a new message.", ephemeral=True)
                except Exception:
                    logger.debug("[ai_planner] couldn't send the over-limit note", exc_info=True)
            return calls
        except Exception:
            logger.exception("[ai_planner] planning failed; falling back to the normal path")
            return []

    async def _second_turn(self, user_id: int, message: str, first_calls: list, interaction, *, tools,
                           command_context, choice_depth: int, real_interaction: bool = True,
                           ai_kwargs: Optional[dict] = None) -> None:
        """ONE extra model turn when a several-part request got a single tool call (see modules/ai_followup.py).
        Never raises: a failure here must not hurt the first call's result. The new calls take the normal guarded path."""
        try:
            if choice_depth or not tools or not ai_followup.needs_followup(message, first_calls):
                return
            done = ai_followup.done_names(first_calls)
            prompt = ai_followup.followup_prompt(message, done)
            more = await ai_chat(user_id, prompt, command_context=command_context, tools=tools,
                                 history_override=[{"role": "user", "content": message}], **(ai_kwargs or {}))
            if not isinstance(more, dict):
                return
            calls = ai_followup.remaining_calls(more.get("tool_calls"), done, first_calls=first_calls)
            if calls:
                await self._run_tool_calls(interaction, calls, real_interaction=real_interaction,
                                           origin_message=message, choice_depth=choice_depth)
        except Exception:
            logger.exception("[aichat] second turn for remaining steps failed")

    @app_commands.command(name="aichat", description="Chat with the AI (anime questions, recommendations, or anything)")
    @app_commands.describe(message="What do you want to ask or say?",
                           file="Optional: an image, PDF, Word (.docx) or text/code file for me to read")
    async def aichat(self, interaction: discord.Interaction, message: str, file: Optional[discord.Attachment] = None):
        message = message.strip()
        if not message or len(message) > MAX_AICHAT_CHARS:
            await interaction.response.send_message(f"Message must be 1-{MAX_AICHAT_CHARS} characters.", ephemeral=True)
            return

        quick = self._quick_answer(message, interaction.guild is not None, interaction.guild,
                                   privileged=self._is_privileged(interaction.user, interaction))
        if quick:
            quick_text, quick_view = quick
            kwargs = {"view": quick_view} if quick_view else {}
            gif = _gif_embed(quick_text)
            if gif is not None:
                await interaction.response.send_message(embed=gif, **kwargs)
                return
            if _gif_is_link(quick_text):
                await interaction.response.send_message(quick_text, **kwargs)
                return
            await interaction.response.send_message(quick_text, suppress_embeds=True, **kwargs)
            return

        if is_capabilities_question(message) and not mentions_other_bot(message):
            panel = await self._capabilities_view(interaction.user, interaction.guild, interaction)
            await interaction.response.send_message(view=panel, ephemeral=True)
            return

        pref = await self._prefs_quick_answer(message, interaction.user.id)
        if not pref:
            pref = await self._memory_quick_answer(
                message, interaction.user.id, interaction.guild_id, bool(getattr(interaction.permissions, "manage_guild", False)))
        if pref:
            pref_text, pref_view = pref
            await interaction.response.send_message(
                pref_text, suppress_embeds=True, **({"view": pref_view} if pref_view else {}))
            return

        user_id = interaction.user.id
        allowed, warning = await check_ai_usage_limit(user_id, await self._tier(user_id), "messages")
        if not allowed:
            await interaction.response.send_message(f"❌ {warning}", ephemeral=True)
            return

        try:
            await interaction.response.defer()
        except discord.HTTPException as e:
            # error code 40060 = "Interaction has already been acknowledged".
            # Seen in prod when two bot processes briefly overlap (a
            # redeploy where the old container hadn't fully exited) and
            # Discord dispatches the same interaction to both — one
            # process's defer() wins, the other's throws this instead of
            # a normal exception the user could recover from. There's no
            # valid interaction left for THIS process to respond on if
            # that's what happened, so just stop instead of letting an
            # unhandled CommandInvokeError surface as "the app didn't
            # respond" with no explanation in the logs.
            if getattr(e, "code", None) == 40060:
                logger.warning(f"[aichat] interaction already acknowledged (likely duplicate dispatch), user={user_id}")
                return
            raise

        # interaction.permissions (not interaction.user.guild_permissions) —
        # same reasoning as moderation.py's _require_perm: stays correct
        # even for user-installed contexts where guild_permissions is
        # unreachable.
        perms = interaction.permissions if interaction.guild else None
        text, _warning, session_id = await self._run_chat_turn(
            user_id, message, perms=perms, guild=interaction.guild, interaction=interaction,
            voice=await self._voice_setting(user_id, message),
            attachments=[file] if file is not None else None,
        )
        if not text:
            # A tool call was made instead of a text reply — _run_chat_turn
            # (via _dispatch_tool_call) already sent the confirm prompt,
            # the command's own result, or a denial/Premium pitch.
            return
        view = ai_reply_view(self, user_id)
        is_voice = getattr(text, "voice", False)
        text = extract_support_marker(text, view)
        dash_btn = None
        text, wrote_dash = strip_dashboard_marker(text)
        dash_path = self._dashboard_path(message) or ("/me" if wrote_dash else None)
        if dash_path:
            dash_btn = dashboard_button(self.bot, dash_path)
            if dash_btn is not None:
                view.add_item(dash_btn)
        voice_file = None
        if is_voice:
            voice_file = await self._voice_file(user_id, text, explicit=ai_voice.wants_voice(message))

        if interaction.guild is not None:
            text, view = hide_long_reply(text, user_id, view)

        async def _send(**kw):
            async def _go(embed=None):
                if embed is not None:
                    return await interaction.followup.send(text, wait=True, embed=embed, **kw)
                return await interaction.followup.send(text, wait=True, suppress_embeds=True, **kw)
            return await _go()
        sent = await send_with_fallbacks(_send, view, dash_btn, voice_file)

        # Remember this message's id so a reply to it continues the same
        # session without the user having to retype /aichat.
        if session_id and sent is not None:
            await db.set_ai_chat_session_last_bot_message(session_id, sent.id)

    @app_commands.command(name="newchat", description="Start a fresh AI conversation (clears prior context)")
    async def newchat_cmd(self, interaction: discord.Interaction):
        session_id = await db.start_ai_chat_session(interaction.user.id)
        await interaction.response.send_message(
            "🆕 Started a new conversation — I won't recall anything before this. "
            "Use `/aichat` to keep chatting. (Replying to my messages works too, with its own daily cap.)",
            ephemeral=True,
        )

    @app_commands.command(name="endchat", description="End your active AI conversation")
    async def endchat_cmd(self, interaction: discord.Interaction):
        ended = await db.end_ai_chat_session(interaction.user.id)
        if ended:
            await interaction.response.send_message("👋 Conversation ended — your next `/aichat` will start fresh.", ephemeral=True)
        else:
            await interaction.response.send_message("You don't have an active conversation right now.", ephemeral=True)

    # ── Reply / DM chat ──────────────────────────────────────────────────
    REPLY_CHAIN_MAX = 6      # messages of reply-chain context (incl. the one replied to)
    DM_CONTEXT_MAX = 6       # recent DM messages used as context
    CHANNEL_CONTEXT_MAX = 4  # extra channel messages prepended before the reply chain

    async def _is_premium(self, guild_id: int) -> bool:
        """Premium is bought per server AND per bot (main vs. clone), so count
        the server as premium if this bot OR the main bot has it active."""
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            if await db.is_guild_premium_active(guild_id, clone_id):
                return True
            if clone_id is not None:
                return await db.is_guild_premium_active(guild_id, None)
        except Exception:
            logger.debug("[aichat] premium lookup failed", exc_info=True)
        return False

    async def _is_plus(self, guild_id: int) -> bool:
        """Premium Plus, same rule as _is_premium: this bot OR the main bot has it active for the server."""
        clone_id = getattr(self.bot, "clone_id", None)
        try:
            if await db.is_guild_plus_active(guild_id, clone_id):
                return True
            if clone_id is not None:
                return await db.is_guild_plus_active(guild_id, None)
        except Exception:
            logger.debug("[aichat] plus lookup failed", exc_info=True)
        return False

    async def _roast_active_in(self, channel: discord.abc.GuildChannel) -> bool:
        """True while a roast battle is live in THIS channel — the roast cog
        answers there, so the AI stays silent to avoid answering twice."""
        roast = self.bot.get_cog("RoastCog")
        if roast is not None and channel.id in getattr(roast, "_active_by_channel", {}):
            return True
        try:
            return bool(await db.fetchval(
                "SELECT 1 FROM discord_roast_arena_challenges "
                "WHERE status = 'active' AND battleground_channel_id = $1 LIMIT 1",
                channel.id,
            ))
        except Exception:
            logger.debug("[aichat] arena channel lookup failed", exc_info=True)
            return False

    @staticmethod
    def _msg_text(m: discord.Message) -> str:
        text = (m.content or "").strip()
        if not text and m.embeds:
            e = m.embeds[0]
            text = " — ".join(x for x in (e.title, e.description) if x)
        return text[:500]

    def _as_chat_message(self, m: discord.Message) -> Optional[dict]:
        # Drop messages from other bots / webhooks entirely — their content
        # (including embed text pulled by _msg_text) must never reach the AI
        # as context because it is an untrusted prompt-injection vector.
        if m.author.bot and m.author.id != self.bot.user.id:
            return None
        if m.webhook_id is not None and m.author.id != self.bot.user.id:
            return None
        text = self._msg_text(m)
        if not text:
            return None
        role = "assistant" if m.author.id == self.bot.user.id else "user"
        return {"role": role, "content": text}

    async def _reply_chain(self, replied: discord.Message) -> list:
        """Build history from the reply chain (oldest first, up to
        REPLY_CHAIN_MAX), then prepend recent channel messages that came
        before the root of the chain. This means a third person jumping in
        and replying to the AI inherits the conversation's context rather
        than starting fresh — the AI sees what the channel was discussing."""
        chain, cur = [], replied
        for _ in range(self.REPLY_CHAIN_MAX):
            chain.append(cur)
            ref = cur.reference
            if not ref or not ref.message_id:
                break
            nxt = ref.resolved if isinstance(ref.resolved, discord.Message) else None
            if nxt is None:
                try:
                    nxt = await cur.channel.fetch_message(ref.message_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    break
            cur = nxt
        chain.reverse()
        chain_ids = {m.id for m in chain}

        # Pull a few channel messages that predate the oldest chain message
        # so the AI isn't blind to what triggered the conversation. We
        # de-dup against chain_ids to avoid repeating messages already
        # in the reply chain.
        channel_ctx: list[dict] = []
        human_authors: set = set()      # who wrote the human turns (ai_trust: tools only if it is just the asker)
        root = chain[0] if chain else replied
        try:
            async for m in replied.channel.history(
                limit=self.CHANNEL_CONTEXT_MAX + 5, before=root
            ):
                is_other_bot = (m.author.bot or m.webhook_id is not None) and m.author.id != self.bot.user.id
                if m.id in chain_ids or is_other_bot:
                    continue
                c = self._as_chat_message(m)
                if c:
                    channel_ctx.append(c)
                    if c["role"] == "user":
                        human_authors.add(m.author.id)
                if len(channel_ctx) >= self.CHANNEL_CONTEXT_MAX:
                    break
        except (discord.Forbidden, discord.HTTPException):
            pass
        channel_ctx.reverse()

        chain_msgs = []
        for m in chain:
            c = self._as_chat_message(m)
            if c:
                chain_msgs.append(c)
                if c["role"] == "user":
                    human_authors.add(m.author.id)
        return ai_trust.ChatHistory(channel_ctx + chain_msgs, human_authors)

    async def _dm_context(self, message: discord.Message) -> list:
        out = []
        human_authors: set = set()
        try:
            async for m in message.channel.history(limit=self.DM_CONTEXT_MAX, before=message):
                # Skip other bots in DM history (shouldn't normally appear,
                # but defence-in-depth: _as_chat_message also filters them).
                if m.author.bot and m.author.id != self.bot.user.id:
                    continue
                c = self._as_chat_message(m)
                if c:
                    out.append(c)
                    if c["role"] == "user":
                        human_authors.add(m.author.id)
        except (discord.Forbidden, discord.HTTPException):
            return []
        out.reverse()
        return ai_trust.ChatHistory(out, human_authors)

    async def _capabilities_view(self, user, guild, source):
        """The "what can you do?" panel (Components V2) for THIS asker. `source` is the interaction (/aichat) or the
        ProxyInteraction (mention/reply chat). Only commands the asker can really run are listed -- same permission
        filter the AI's tool list uses -- and the panel only answers to the person who asked."""
        from discord_bot.cogs._views_ai_capabilities import CapabilitiesView
        specs = await get_qualifying_commands(source, ignore_cap=True) if guild is not None else []
        return CapabilitiesView(specs, asker_id=user.id, in_server=guild is not None)

    async def _run_reply_turn(self, message: discord.Message, content: str, history: list, peer_turn: bool = False,
                              private: bool = False):
        """Returns (text, view_or_None). peer_turn=True (another test bot wrote it): plain chat only, never tools or writes."""
        if mentions_other_bot(content):
            return OTHER_BOT_REFUSAL, None  # refused before any AI call, costs no cap
        quick = None if peer_turn else self._quick_answer(content, message.guild is not None, message.guild,
                                                         privileged=self._is_privileged(message.author))
        if quick:
            return quick  # fixed answer (premium button / invite link), no AI call, costs no cap
        owner_warns = None if (peer_turn or getattr(message.author, "bot", False)) else await ai_owner_warns.quick_answer(content, message.author.id)
        if owner_warns:
            return owner_warns   # "remove my warns": owner clears their warns in every server; anyone else is told no. No AI call, no cap
        pref = None if (peer_turn or private) else await self._prefs_quick_answer(content, message.author.id)
        if not pref and not peer_turn and not private:
            pref = await self._memory_quick_answer(
                content, message.author.id, message.guild.id if message.guild else None,
                bool(message.guild and message.author.guild_permissions.manage_guild))
        if pref:
            return pref   # character / voice / memory change, no AI call, costs no cap
        user_id = message.author.id
        guild = message.guild
        guild_id = guild.id if guild else None
        premium = await self._is_premium(guild_id) if guild_id else False
        plus = await self._is_plus(guild_id) if (guild_id and premium) else False
        allowed, cap_msg = await check_reply_limit(user_id, guild_id, premium, plus)
        if not allowed:
            return cap_msg, None

        is_anime = any(kw in content.lower() for kw in ("anime", "manga", "character", "episode", "series", "watch", "recommend"))
        perms = message.channel.permissions_for(message.author) if guild else None

        proxy = ProxyInteraction(message, self.bot) if guild else None
        trusted = ai_trust.tools_allowed(history, message.author.id) and not peer_turn and not private   # Phase 7: other people's text never drives commands; a bot's never does
        if not trusted:
            logger.info("[ai_trust] command tools withheld for %s: the context holds other people's messages", message.author.id)
        tools = await self._build_command_tools(proxy) if (proxy is not None and trusted) else []
        if tools and ai_planner.should_plan(content):         # a many-part request: same planner as /aichat (chunked, guarded, ONE confirm)
            planned = await self._plan_and_resolve(user_id, content, tools, proxy)
            if planned:
                await self._run_tool_calls(proxy, planned, real_interaction=False, origin_message=content)
                return "", None
        tools = select_tools_multi(tools, content) if tools else []     # best tools for EACH part of the sentence
        runnable = runnable_labels([t["function"]["name"] for t in tools]) if tools else None
        command_context = await self._command_context(content, user_id, perms, guild, runnable=runnable)
        tools, command_context = self._with_choice_tool(tools, command_context, 0)
        atts = [a for a in (await _message_attachments(message) or []) if not ai_voice.is_voice_note(a)]  # voice notes were already transcribed into `content`
        spoke = ai_voice.find_voice_note(message.attachments) is not None
        file_block, image_urls = await ai_attachments.build_attachment_context(atts) if atts else (None, [])
        response = await ai_chat(
            user_id, content, is_anime_question=is_anime, tier="basic", session_id=None,
            command_context=command_context, history_override=history,
            guild_id=guild_id, kind="reply", tools=None if atts else (tools or None),
            voice=await self._voice_setting(user_id, content, spoke=spoke),
            file_block=file_block, image_urls=image_urls or None, private=private,
        )
        if isinstance(response, dict):
            first_calls = response["tool_calls"]
            await self._run_tool_calls(proxy, first_calls, real_interaction=False, origin_message=content)
            # Replying to / mentioning the bot is the common way to chat: it needs the same extra turn as /aichat.
            await self._second_turn(user_id, content, first_calls, proxy, tools=tools, command_context=command_context,
                                    choice_depth=0, real_interaction=False,
                                    ai_kwargs={"guild_id": guild_id, "kind": "reply"})
            return "", None
        if tools and response and ai_planner.claims_unrun_actions(str(response)):
            return ai_planner.UNRUN_NOTICE, None             # no command ran: never show an invented "done" list as a result
        answer = response or "AI service error. Try again later."
        notice = self._retirement_notice(guild_id)
        if notice:
            answer = ai_voice.VoiceReply(f"{answer}{notice}") if getattr(answer, "voice", False) else f"{answer}{notice}"
        return answer, None

    _PEERS = None            # (when, ids): who counts as one of our test bots, cached a minute

    async def _peer_ids(self):
        import time as _t
        now = _t.monotonic()
        if self._PEERS is None or now - self._PEERS[0] > 60:
            from modules import test_harness as _th
            ids = await db.get_harness_peer_ids(_th.test_clone_ids(), all_clones=_th.all_clones())
            self._PEERS = (now, set(ids))
        return self._PEERS[1]

    async def _peer_chat_ok(self, message: discord.Message) -> bool:
        """May this bot answer a message written by another BOT? Never raises (any doubt means no)."""
        try:
            from modules import test_harness as th
            from modules import th_botchat as bc
            guild = message.guild
            if guild is None or self.bot.user is None:
                return False
            if th.check_guild(guild.id, getattr(self.bot, "clone_id", None)) is not None:
                return False                                       # not the test server, or this bot is not a harness bot
            if not bc.peer_ok(in_test_guild=True, this_bot_is_harness=True, author_id=message.author.id,
                              my_id=self.bot.user.id, peer_ids=await self._peer_ids()):
                return False
            flags, cur = [], message                               # depth = consecutive bot-authored messages up the reply chain
            for _ in range(bc.BOT_CHAIN_MAX + 1):
                flags.append(bool(cur.author.bot))
                ref = cur.reference
                if not ref or not ref.message_id:
                    break
                nxt = ref.resolved if isinstance(ref.resolved, discord.Message) else None
                if nxt is None:
                    nxt = await cur.channel.fetch_message(ref.message_id)
                cur = nxt
            return bc.may_answer(bc.chain_depth(flags))
        except Exception:
            return False

    @commands.Cog.listener("on_message")
    async def on_bot_chat(self, message: discord.Message):
        """Chat without /aichat: DM the bot, reply to one of its own messages
        in a server, or @mention it anywhere in a server. Stays silent in a
        channel with a live roast battle (the roast cog owns replies there)
        and when the per-server switch is off. Answers are short (see
        BOT_RULES / trim_reply in modules/ai_features.py)."""
        peer_turn = False
        if message.author.bot:
            # Only a harness clone, in the test server, answers one of its own test peers, and only up to a hard chain cap
            # (modules/th_botchat.py). Everything else about a bot-authored message is still ignored.
            if not await self._peer_chat_ok(message):
                return
            peer_turn = True
        if not peer_turn and await AIToolsCog._blacklisted_author(message.author, message.guild):
            return                          # the owner's blacklist: no chat, no commands (discord_bot/cogs/blacklist_watch.py flags and points to support)
        get_cog = getattr(self.bot, "get_cog", None)
        router = get_cog("WordRouterCog") if (get_cog and not peer_turn) else None   # one-word panels own their message: no chat on top
        if router is not None and router.claims(message):
            return
        if peer_turn and message.attachments:
            return                                                   # no attachments, voice notes or files from a bot
        content = (message.content or "").strip()
        if (not content and not message.attachments) or len(content) > MAX_AICHAT_CHARS or content.startswith(("!", "/")):
            return
        # "reply to a message + @mention + scam shield" belongs to Scam Shield (discord_bot/cogs/scam_shield.py), always:
        # even if the replied-to message can't be loaded, this must never fall through to AI chat.
        if (message.guild is not None and message.reference is not None and self.bot.user in message.mentions
                and scam_check.is_check_request(content)):
            return
        try:
            if message.guild is None:
                history = await self._dm_context(message)
            else:
                is_mention = self.bot.user in message.mentions
                replied = None
                ref = message.reference
                if ref and ref.message_id:
                    replied = ref.resolved if isinstance(ref.resolved, discord.Message) else None
                    if replied is None:
                        try:
                            replied = await message.channel.fetch_message(ref.message_id)
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            replied = None
                if replied is not None:
                    # Only THIS bot's own messages: each clone is its own
                    # process and answers replies to itself, so nothing
                    # answers twice.
                    if replied.author.id != self.bot.user.id:
                        return
                elif not is_mention:
                    return
                if await self._roast_active_in(message.channel):
                    return
                if not await is_reply_chat_enabled(message.guild.id):
                    return
                history = await self._reply_chain(replied) if replied is not None else []
                if is_mention:
                    # Strip the "<@bot_id>" / "<@!bot_id>" mention token so
                    # the AI only sees the actual question, not raw mention
                    # markup.
                    content = re.sub(rf"<@!?{self.bot.user.id}>", "", content).strip()
                    if not content and not message.attachments:
                        return
                    if not peer_turn and not message.attachments:
                        # "@Bot warn @user spam" / "@Bot xp @user 500": owner + Administrator only, answered here with no AI
                        # call (modules/admin_cmds.py holds the rules). Anything that is not a well-formed command falls through.
                        from discord_bot.cogs._views_admin_cmds import handle_message as _admin_cmd
                        if await _admin_cmd(self.bot, message, content):
                            return

            heard_voice = False
            note = ai_voice.find_voice_note(message.attachments)
            if note is not None:
                # A voice note IS the user's message: transcribe it and answer it like typed text.
                async with message.channel.typing():
                    heard = await ai_voice.transcribe_attachment(note)
                if heard:
                    content = f"{content} {heard}".strip() if content else heard
                    heard_voice = True
                elif not content:
                    await message.reply(
                        "\U0001f399\ufe0f I couldn't make out that voice note. Try again a bit closer to the mic, or type it out.",
                        mention_author=False, allowed_mentions=discord.AllowedMentions.none())
                    return
            private, content = ai_private.detect(content)        # "private mode": answer only the asker sees, nothing stored
            if private and not content and not message.attachments:
                await message.reply(ai_private.PRIVATE_EMPTY, mention_author=False,
                                    allowed_mentions=discord.AllowedMentions.none())
                return
            if not content:
                content = "Look at what I attached and tell me what it is, or summarise it."
            if is_capabilities_question(content) and not mentions_other_bot(content) and not peer_turn:
                # "what can you do / show your commands": a fixed component panel, no AI call, costs no daily cap.
                src = ProxyInteraction(message, self.bot) if message.guild is not None else None
                panel = await self._capabilities_view(message.author, message.guild, src)
                await message.reply(view=panel, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
                return

            voice_file = None
            async with message.channel.typing():
                text, view = await self._run_reply_turn(message, content, history, **({"peer_turn": True} if peer_turn else {}), **({"private": True} if private else {}))
                if text and getattr(text, "voice", False):
                    voice_file = await self._voice_file(
                        message.author.id, str(text), explicit=heard_voice or ai_voice.wants_voice(content))
            if not text:
                return
            if SUPPORT_BUTTON_MARKER in text:
                view = view or discord.ui.View()
                text = extract_support_marker(text, view)
            dash_btn = None
            text, wrote_dash = strip_dashboard_marker(text)
            dash_path = self._dashboard_path(content) or ("/me" if wrote_dash else None)
            if dash_path:
                dash_btn = dashboard_button(self.bot, dash_path)
                if dash_btn is not None:
                    view = view or discord.ui.View()
                    view.add_item(dash_btn)
            none = discord.AllowedMentions.none()
            if message.guild is not None:
                if private and text:
                    pview = discord.ui.View(timeout=3600)
                    pview.add_item(_ReadFullButton(str(text), message.author.id))   # ephemeral: only the asker can open it
                    text, view = ai_private.PRIVATE_NOTE, pview
                else:
                    text, view = hide_long_reply(text, message.author.id, view)

            async def _send(**kw):
                async def _go(embed=None):
                    if _gif_is_link(text):
                        if message.guild is None:
                            return await message.channel.send(text, allowed_mentions=none, **kw)
                        return await message.reply(text, mention_author=False, allowed_mentions=none, **kw)
                    gif = _gif_embed(text)
                    if gif is not None:
                        if message.guild is None:
                            return await message.channel.send(embed=gif, allowed_mentions=none, **kw)
                        return await message.reply(embed=gif, mention_author=False, allowed_mentions=none, **kw)
                    extra = {"embed": embed} if embed is not None else {"suppress_embeds": True}
                    if message.guild is None:
                        return await message.channel.send(text, allowed_mentions=none, **extra, **kw)
                    return await message.reply(text, mention_author=False, allowed_mentions=none, **extra, **kw)
                return await _go()
            await send_with_fallbacks(_send, view if view else None, dash_btn, voice_file)
        except Exception:
            logger.exception("[aichat] reply/DM chat failed")

    @app_commands.command(name="aiimage", description="Generate an image from a text prompt")
    @app_commands.describe(prompt="Describe the image you want", style="Art style (default: anime)")
    @app_commands.choices(style=[app_commands.Choice(name=s, value=s) for s in IMAGE_STYLES])
    async def aiimage(self, interaction: discord.Interaction, prompt: str, style: app_commands.Choice[str] = None):
        prompt = prompt.strip()
        if not prompt or len(prompt) > 500:
            await interaction.response.send_message("Prompt must be 1-500 characters.", ephemeral=True)
            return
        style_value = style.value if style else "anime"

        user_id = interaction.user.id
        tier = await self._tier(user_id)

        # Guard against a duplicate INTERACTION_CREATE dispatch (Discord can
        # occasionally redeliver the same interaction across a gateway
        # resume/reconnect — this previously crashed with "Interaction has
        # already been acknowledged" when a second, concurrent invocation of
        # this same callback reached defer() after the first had already
        # acknowledged it). If it's already been responded to, there's
        # nothing more for this invocation to do — the other one owns it.
        if interaction.response.is_done():
            return
        try:
            await interaction.response.defer()
        except discord.HTTPException:
            return

        allowed, warning = await check_ai_usage_limit(user_id, tier, "images")
        if not allowed:
            await interaction.followup.send(f"❌ {warning}\n\n💎 Higher tiers get more daily images.", ephemeral=True)
            return

        result = await generate_image(user_id, prompt, style_value)
        if not result or "error" in result:
            err = (result or {}).get("error", "Image generation failed. Try again.")
            await interaction.followup.send(f"❌ {err}")
            return

        prefix = f"⚠️ {warning}\n\n" if warning else ""
        buttons = [ActionButton("Usage", discord.ButtonStyle.secondary, self, "aistatus", emoji="📊")]
        caption = (result.get("prompt") or prompt)[:200]
        text_lines = [prefix + "### ✨ Generated image" if prefix else "### ✨ Generated image", caption,
                      f"-# Model: {result.get('model', 'Unknown')}"]
        text = discord.ui.TextDisplay("\n".join(text_lines))

        file = None
        if result.get("url"):
            # Fal AI: a stable hosted URL — MediaGalleryItem takes it directly.
            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(result["url"]))
        elif result.get("image_bytes"):
            # Gemini/Pollinations: raw bytes with no hosted URL of their own.
            # MediaGalleryItem(file) builds the attachment://<filename>
            # reference for us, but the File itself still has to be passed
            # to followup.send(file=...) below — it is NOT auto-attached
            # just by living inside the view/gallery item.
            ext = "png" if "png" in (result.get("mime_type") or "") else "jpg"
            filename = f"generated.{ext}"
            file = discord.File(io.BytesIO(result["image_bytes"]), filename=filename)
            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(file))
        else:
            await interaction.followup.send("Image generation failed. Try again.")
            return

        row = discord.ui.ActionRow()
        for b in buttons:
            row.add_item(b)
        view = discord.ui.LayoutView()
        view.add_item(discord.ui.Container(text, gallery, discord.ui.Separator(), row, accent_colour=discord.Color.purple()))
        # MediaGalleryItem(file) only builds the attachment://<filename>
        # reference inside the component tree — discord.py does not walk
        # the view to auto-upload File objects, so the actual bytes must
        # still be attached explicitly or Discord rejects the whole
        # message with "referenced attachment was not found".
        try:
            if file is not None:
                await interaction.followup.send(view=view, file=file)
            else:
                await interaction.followup.send(view=view)
        except discord.HTTPException as e:
            # Discord's own explicit-content classifier can reject a
            # generated image after we've already rendered it (error code
            # 20009, "Explicit content cannot be sent to the desired
            # recipient(s)") — most often because age-restricted content
            # can't go to a non-age-gated channel/DM. This was previously
            # unhandled and surfaced to the user as a generic command
            # error instead of an explanation.
            if e.code == 20009:
                await interaction.followup.send(
                    "That image was flagged as explicit content and can't be sent here "
                    "(try an age-restricted channel, or adjust the prompt)."
                )
            else:
                raise

    @app_commands.command(name="aistatus", description="Check your daily AI usage")
    async def aistatus(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        tier = await self._tier(user_id)
        caps = AI_USAGE_CAPS[tier]

        messages_used = await get_user_ai_usage(user_id, "messages")
        images_used = await get_user_ai_usage(user_id, "images")

        gid = interaction.guild.id if interaction.guild else None
        reply_used = await get_reply_usage(user_id, gid)
        _prem = await self._is_premium(gid) if gid else False
        reply_cap = reply_cap_for(gid, _prem, await self._is_plus(gid) if (gid and _prem) else False)
        where = "in this server" if gid else "in DMs"
        line = (
            f"Tier: {tier.upper()}\n"
            f"/aichat messages today: {messages_used}/{caps['daily_messages']}\n"
            f"Reply chats today {where}: {reply_used}/{reply_cap}\n"
            f"Images today: {images_used}/{caps['daily_images']}\n"
            f"-# Limits reset daily at midnight UTC. Reply to me or DM me to chat; /aichat and /aiimage also work."
        )
        buttons = [refresh_button(self, "aistatus")]
        card = NavCardView("🤖 AI usage status", [line], discord.Color.blurple(), buttons)
        await interaction.response.send_message(view=card, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AIToolsCog(bot))

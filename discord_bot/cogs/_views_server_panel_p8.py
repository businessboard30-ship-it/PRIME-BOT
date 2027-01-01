"""
Server Owners Panel — Phase 12: "More admin tools" hub.

Gives the panel a button for every admin-facing feature that used to be reachable only by typing
its slash command (anti-nuke, auto-responders, voice XP, announcements, economy, heist, clans,
auto-roast, download hub, analytics, AI usage, Christmas events, referrals, bot manager, language,
my data, mention/account-age automod limits).

A button either runs the command straight away (commands that take no options) or opens a private
Components V2 card listing the command's sub-commands and what each one does, so nothing needs to be
remembered. Commands are looked up live from the bot's command tree, so the descriptions can never
drift from the real commands. Same access rules as every other panel screen: only the opener can
click, and everything is scoped by (guild_id, clone_id).
"""

from __future__ import annotations

import logging
from typing import List, Optional

import discord
from discord import app_commands

from discord_bot.cogs._views_server_panel import ServerPanelView, HomeView, _btn
from discord_bot.cogs._views_shared import NavCardView

logger = logging.getLogger(__name__)

P = discord.ButtonStyle.primary
S = discord.ButtonStyle.secondary

# (button label, emoji, command path, style)
TOOLS = (
    ("Anti-nuke", "☢️", "antinuke", P),
    ("Auto-responders", "💬", "autoresponder", P),
    ("Voice XP", "🎙️", "voicexp", P),
    ("Announcements", "📢", "announce create", P),
    ("Economy", "💰", "economy", P),
    ("Clans", "🏰", "clan", P),
    ("Heist Wars", "🕵️", "heist", P),
    ("Auto-roast", "🔥", "setup roast", P),
    ("Download hub", "⬇️", "setup downloadhub", P),
    ("Mention limit", "📛", "automod mentionthreshold", S),
    ("Min account age", "🕰️", "automod minaccountage", S),
    ("Server analytics", "📈", "serveranalytics", S),
    ("AI usage", "🤖", "aistatus", S),
    ("Christmas events", "🎄", "christmas", S),
    ("Referrals", "🎯", "referral", S),
    ("Bot manager", "🛠️", "botmanager", S),
    ("Language", "🌍", "language", S),
    ("My data", "🔐", "mydata", S),
)


def _resolve(tree: app_commands.CommandTree, path: str):
    """'setup roast' -> the Command object, walking groups. None when the command isn't loaded here."""
    parts = path.split()
    node = tree.get_command(parts[0])
    for p in parts[1:]:
        if node is None or not isinstance(node, app_commands.Group):
            return None
        node = node.get_command(p)
    return node


def _usage(path: str, cmd) -> List[str]:
    params = getattr(cmd, "parameters", [])
    opts = " ".join(f"`{p.display_name}`" + ("" if p.required else " (optional)") for p in params)
    line = f"`/{path}`" + (f" — {cmd.description}" if cmd.description else "")
    return [line] + ([f"-# options: {opts}"] if opts else [])


def describe(path: str, cmd) -> List[str]:
    """Lines for the info card: every sub-command of a group, or the usage of a single command."""
    if isinstance(cmd, app_commands.Group):
        lines = [cmd.description or "", "**Sub-commands**"]
        for sub in sorted(cmd.commands, key=lambda c: c.name):
            if isinstance(sub, app_commands.Group):
                for leaf in sorted(sub.commands, key=lambda c: c.name):
                    lines += _usage(f"{path} {sub.name} {leaf.name}", leaf)
            else:
                lines += _usage(f"{path} {sub.name}", sub)
        return [l for l in lines if l]
    return _usage(path, cmd)


class MoreToolsView(ServerPanelView):
    title = "🧰 More admin tools"

    def body(self) -> List[str]:
        return [
            "Every feature that used to live only behind a slash command, in one place.",
            "Tap a tool: simple ones open straight away, the others show what you can do with them.",
        ]

    def controls(self):
        out = [_btn(label, style, self._tool(path), emoji) for label, emoji, path, style in TOOLS]
        out.append(self.back_button())
        return out

    def _tool(self, path: str):
        async def cb(interaction: discord.Interaction):
            cmd = _resolve(interaction.client.tree, path)
            if cmd is None:
                await interaction.response.send_message(
                    f"`/{path}` isn't available on this bot right now.", ephemeral=True)
                return
            # Option-less single commands are run directly; they answer the interaction themselves.
            if not isinstance(cmd, app_commands.Group) and not getattr(cmd, "parameters", []):
                try:
                    binding = getattr(cmd, "binding", None)
                    await (cmd.callback(binding, interaction) if binding is not None else cmd.callback(interaction))
                except Exception:
                    logger.warning("[server panel] could not run /%s from More admin tools", path, exc_info=True)
                    if not interaction.response.is_done():
                        await interaction.response.send_message(f"Run `/{path}` to open this.", ephemeral=True)
                return
            await interaction.response.send_message(
                view=NavCardView(f"/{path}", describe(path, cmd), discord.Color.blurple(), []),
                ephemeral=True)
        return cb

"""Server Owners Panel: Premium custom prefix commands (same data as the dashboard page).

Rules and storage live in modules/prefix_commands.py. Premium is checked when the screen loads and
again on every write, so a lapsed server can't keep editing from a panel left open.
"""

from __future__ import annotations

from typing import List

import discord

from discord_bot.cogs._views_server_panel import ServerPanelView, PremiumView, _btn, clone_id_of
from discord_bot.cogs._views_server_panel_p2 import _GuardedModal
from modules import server_panel as sp

P = discord.ButtonStyle.primary
S = discord.ButtonStyle.secondary
PAGE = 25  # Discord's limit for one select menu


def _pc():
    from modules import prefix_commands
    return prefix_commands


async def _may_write(interaction: discord.Interaction) -> bool:
    if await _pc().is_premium(interaction.guild_id, clone_id_of(interaction)):
        return True
    await interaction.response.send_message("Custom commands are a Premium feature.", ephemeral=True)
    return False


def _forget_cache(interaction: discord.Interaction) -> None:
    """Make the bot use the change on the next message instead of after its cache expires."""
    cog = interaction.client.get_cog("PrefixCommandsCog")
    if cog is not None:
        cog._cache.pop(interaction.guild_id, None)


class PrefixModal(_GuardedModal):
    prefix = discord.ui.TextInput(label="Prefix (1-5 characters, such as ! or ?)", max_length=5)

    def __init__(self, current: str, opener_id: int):
        super().__init__("Command prefix", opener_id)
        self.prefix.default = current

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction) or not await _may_write(interaction):
            return
        pc = _pc()
        value, err = pc.validate_prefix(self.prefix.value)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.defer()
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        old = await pc.get_prefix(gid, cid)
        await pc.set_prefix(gid, cid, value)
        await sp.record_change(gid, cid, interaction.user.id, "custom_commands.prefix", old, value)
        _forget_cache(interaction)
        await interaction.edit_original_response(view=await CustomCommandsView.create(interaction))


class CommandModal(_GuardedModal):
    command = discord.ui.TextInput(label="Name, without the prefix", max_length=32, placeholder="rules")
    reply = discord.ui.TextInput(label="Reply", style=discord.TextStyle.paragraph, max_length=1500)

    def __init__(self, opener_id: int):
        super().__init__("Add or edit a command", opener_id)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.allowed(interaction) or not await _may_write(interaction):
            return
        pc = _pc()
        clean, err = pc.validate_command(self.command.value, self.reply.value)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.defer()
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        name, response = clean
        cmds = await pc.list_commands(gid, cid)
        if name not in cmds and len(cmds) >= pc.MAX_COMMANDS:
            await interaction.followup.send(
                f"You can have up to {pc.MAX_COMMANDS} commands. Delete one first.", ephemeral=True)
            return
        await pc.save_command(gid, cid, name, response, interaction.user.id)
        await sp.record_change(gid, cid, interaction.user.id, f"custom_commands.{name}", cmds.get(name), response)
        _forget_cache(interaction)
        await interaction.edit_original_response(view=await CustomCommandsView.create(interaction))


class CustomCommandsView(ServerPanelView):
    title = "⌨️ Custom commands"
    dash_module = "commands"

    @classmethod
    async def load(cls, interaction):
        pc = _pc()
        gid, cid = interaction.guild_id, clone_id_of(interaction)
        if not await pc.is_premium(gid, cid):
            return {"premium": False}
        return {"premium": True, "prefix": await pc.get_prefix(gid, cid),
                "commands": await pc.list_commands(gid, cid), "limit": pc.MAX_COMMANDS}

    def body(self) -> List[str]:
        if not self.data.get("premium"):
            return ["💎 Custom commands are a Premium feature.",
                    "Make your own commands with your own prefix."]
        prefix, cmds = self.data["prefix"], self.data["commands"]
        lines = [f"Prefix: `{prefix}`  ·  {len(cmds)} of {self.data['limit']} commands used"]
        if not cmds:
            return lines + ["No commands yet. Tap **Add or edit** to make one."]
        # Names only: 50 replies would not fit in one message.
        names = ", ".join(f"`{prefix}{n}`" if "`" not in prefix else f"{prefix}{n}" for n in cmds)
        return lines + [names, "-# To change a reply, add a command with the same name."]

    def controls(self):
        if not self.data.get("premium"):
            return [_btn("Premium", P, self.nav(PremiumView), "💎"), self._back()]
        out = []
        names = list(self.data["commands"])
        for start in range(0, len(names), PAGE):
            chunk = names[start:start + PAGE]
            label = "Delete a command" if len(names) <= PAGE else f"Delete a command ({chunk[0]} to {chunk[-1]})"
            select = discord.ui.Select(placeholder=label[:150],
                                       options=[discord.SelectOption(label=n, value=n) for n in chunk])
            select.callback = self._delete(select)
            out.append(select)
        out += [_btn("Add or edit", P, self._add, "➕"), _btn("Change prefix", S, self._prefix, "✏️"), self._back()]
        return out

    def _back(self):
        return _btn("Back", S, self.nav_p6("FeaturesView"), "⬅️")

    async def _add(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CommandModal(self.opener_id))

    async def _prefix(self, interaction: discord.Interaction):
        await interaction.response.send_modal(PrefixModal(self.data["prefix"], self.opener_id))

    def _delete(self, select: discord.ui.Select):
        async def cb(interaction: discord.Interaction):
            if not await _may_write(interaction):
                return
            await interaction.response.defer()
            gid, cid = interaction.guild_id, clone_id_of(interaction)
            name = select.values[0]
            await _pc().delete_command(gid, cid, name)
            await sp.record_change(gid, cid, interaction.user.id, f"custom_commands.{name}",
                                   self.data["commands"].get(name), None)
            _forget_cache(interaction)
            await self.reload(interaction)
        return cb

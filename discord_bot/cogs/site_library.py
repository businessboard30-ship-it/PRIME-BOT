# path: discord_bot/cogs/site_library.py
"""/music: what's on the website's Music page, with stream links. Read-only, nothing plays in voice.

Kept out of discord_bot/cogs/music.py on purpose: that cog holds the payment-confirmation command, so the AI
allowlist bans the whole module. This one is safe to expose, so the AI can answer "what music do you have?".
"""
import discord
from discord import app_commands
from discord.ext import commands

import config
from modules import site_music


class SiteLibraryCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="music", description="See the music you can stream on our website")
    @app_commands.guild_only()
    async def music_list(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        tracks = await site_music.get_tracks()
        page = f"{config.WEBSITE_URL}/music/"
        if not tracks:
            await interaction.followup.send(f"\U0001f3b6 No tracks yet. New music appears at {page}", ephemeral=True)
            return
        lines = []
        for t in tracks[:20]:
            who = f" \u2014 {t['artist']}" if t["artist"] else ""
            lines.append(f"\u2022 **{t['title']}**{who} \u00b7 [stream]({t['link']})")
        await interaction.followup.send(
            ("\U0001f3b6 **Music you can stream**\n" + "\n".join(lines) + f"\n\nAll tracks: {page}")[:1900], ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(SiteLibraryCog(bot))

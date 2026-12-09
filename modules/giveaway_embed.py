"""The giveaway message embed, shared by the cog and the web dashboard so both post an identical message."""
from datetime import datetime

import discord


def giveaway_embed(prize: str, winner_count: int, ends_at: datetime, host, entrant_count: int,
                   ended: bool = False, role_requirement_id: int = None, color=None) -> discord.Embed:
    """`host` is anything with a display_name (a Discord user, or a stand-in for the dashboard user)."""
    requirement_line = f"**Requires role:** <@&{role_requirement_id}>\n" if role_requirement_id else ""
    embed = discord.Embed(
        title=f"🎉 Giveaway: {prize}",
        description=(
            f"Click 🎉 **Enter** below to join!\n\n"
            f"{requirement_line}"
            f"**Winners:** {winner_count}\n"
            f"**Ends:** <t:{int(ends_at.timestamp())}:R>\n"
            f"**Entries:** {entrant_count}"
        ),
        color=(color or discord.Color.gold()) if not ended else discord.Color.dark_grey(),
    )
    embed.set_footer(text=f"Hosted by {host.display_name}")
    return embed

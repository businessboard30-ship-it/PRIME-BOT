"""Registry of named gateway operations. Clones can only run what is listed here (no arbitrary SQL).

Each read op: fixed narrow SELECT, guild_id and clone scope always taken from the authenticated request,
never from free-form client SQL. Add ops here as cogs migrate."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ReadOp:
    name: str
    ttl_cat: str
    sql: str  # $1 = guild_id, $2 = clone_id (int or NULL)
    namespace: str


OPS = {
    "leveling.config.get": ReadOp(
        name="leveling.config.get",
        ttl_cat="leveling_config",
        namespace="leveling",
        sql=("SELECT guild_id, clone_id, announce_channel_id, announce_auto_created, xp_rate, card_style, "
             "leaderboard_autopost_channel_id FROM discord_leveling_config "
             "WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2"),
    ),
}

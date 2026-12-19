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
    kind: str = "row"  # "row" -> one dict or None; "rows" -> list of dicts


OPS = {
    "leveling.config.get": ReadOp(
        name="leveling.config.get",
        ttl_cat="leveling_config",
        namespace="leveling",
        # Stable settings only. leaderboard_last_* change on every level-up and are only used inside SQL, so they stay out.
        sql=("SELECT guild_id, clone_id, announce_channel_id, announce_auto_created, xp_rate, card_style, "
             "wizard_channel_id, wizard_message_id, wizard_invoker_id, leaderboard_autopost_channel_id "
             "FROM discord_leveling_config "
             "WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2"),
    ),
    # Read on every message by the automation cog. Only the columns consumers use (no created_at).
    "automation.autoresponders.get": ReadOp(
        name="automation.autoresponders.get",
        ttl_cat="guild_config",
        namespace="automation",
        kind="rows",
        sql=("SELECT id, guild_id, clone_id, trigger, response, created_by "
             "FROM discord_autoresponders "
             "WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 ORDER BY id ASC"),
    ),
}

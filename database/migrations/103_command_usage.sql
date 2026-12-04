-- path: database/migrations/103_command_usage.sql
-- Owner panel "Top commands" screen: one row per (UTC day, command, server, bot) with how many times the command
-- ran and how many of those runs crashed. Counts only: no user ids, no message content. guild_id 0 = used in DMs.
-- clone_key -1 = the main bot, otherwise the clone's id. Rows older than ~120 days are pruned by the tracker cog.
-- Additive and idempotent like 001-102.
CREATE TABLE IF NOT EXISTS command_usage_daily (
    day       DATE    NOT NULL,
    command   TEXT    NOT NULL,
    guild_id  BIGINT  NOT NULL DEFAULT 0,
    clone_key INTEGER NOT NULL DEFAULT -1,
    uses      INTEGER NOT NULL DEFAULT 0,
    errors    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, command, guild_id, clone_key)
);
CREATE INDEX IF NOT EXISTS idx_command_usage_daily_day ON command_usage_daily (day);

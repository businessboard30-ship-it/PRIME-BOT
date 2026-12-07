-- Build Bot reminder: a server gets ONE reminder (mod-log channel, with a Build Bot button). This table records that it was sent so it is
-- never repeated. Additive and idempotent.
CREATE TABLE IF NOT EXISTS build_bot_nudge (
    guild_id   BIGINT NOT NULL,
    clone_key  BIGINT NOT NULL DEFAULT -1,
    nudged_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, clone_key)
);

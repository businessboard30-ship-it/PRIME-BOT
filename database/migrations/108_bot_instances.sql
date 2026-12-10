-- Which live processes are logged in as each bot (clone_key 0 = the main bot), so a clone running twice (two hosts, same token)
-- can be spotted and the owner told. One row per running process; stale rows are pruned. Additive and idempotent.
CREATE TABLE IF NOT EXISTS bot_instances (
    clone_key   INTEGER NOT NULL,
    instance_id TEXT NOT NULL,
    service     TEXT NOT NULL DEFAULT '',
    host        TEXT NOT NULL DEFAULT '',
    pid         INTEGER NOT NULL DEFAULT 0,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (clone_key, instance_id)
);
-- When the owner was last told about a duplicate, so the alert is rate limited across every process.
CREATE TABLE IF NOT EXISTS bot_instance_alerts (
    clone_key  INTEGER PRIMARY KEY,
    alerted_at TIMESTAMPTZ NOT NULL
);

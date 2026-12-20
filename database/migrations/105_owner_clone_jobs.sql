-- path: database/migrations/105_owner_clone_jobs.sql
-- Small job queue the owner dashboard (web process) uses to ask ONE clone bot to do something with its own token,
-- so clone tokens never reach the web process: "leave" a server, or report its "permissions" there. The clone's own
-- process claims its pending jobs (discord_bot/cogs/owner_clone_jobs.py) and writes the result back as JSON text.
-- Additive and idempotent like 001-104.
CREATE TABLE IF NOT EXISTS owner_clone_jobs (
    id          BIGSERIAL PRIMARY KEY,
    clone_id    INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    guild_id    BIGINT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    result      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at  TIMESTAMPTZ,
    done_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_owner_clone_jobs_pending ON owner_clone_jobs (clone_id, status, id);

-- Owner Support Access: a server admin asks the bot owner for setup help, explicitly consents for a limited time, and the owner
-- configures that one server from the central owner dashboard. Additive and idempotent (CREATE ... IF NOT EXISTS only).
-- clone_id 0 = the main bot (same convention as bot_instances.clone_key); a real clone uses its clone_id.

-- One row per help request. Consent lives on the request so it is always visible next to what it covers.
CREATE TABLE IF NOT EXISTS support_requests (
    id                  BIGSERIAL PRIMARY KEY,
    clone_id            INTEGER     NOT NULL DEFAULT 0,
    guild_id            BIGINT      NOT NULL,
    guild_name          TEXT        NOT NULL DEFAULT '',
    customer_id         TEXT        NOT NULL,
    customer_name       TEXT        NOT NULL DEFAULT '',
    bot_name            TEXT        NOT NULL DEFAULT '',
    description         TEXT        NOT NULL,
    status              TEXT        NOT NULL DEFAULT 'open',   -- open | in_progress | resolved | closed
    consent_granted_at  TIMESTAMPTZ,
    consent_expires_at  TIMESTAMPTZ,
    consent_revoked_at  TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_activity_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS support_requests_status_idx ON support_requests (status, last_activity_at DESC);
CREATE INDEX IF NOT EXISTS support_requests_guild_idx ON support_requests (guild_id, clone_id, id DESC);
CREATE INDEX IF NOT EXISTS support_requests_customer_idx ON support_requests (customer_id, id DESC);
-- A server can have only one live request per bot, so a customer can't flood the queue.
CREATE UNIQUE INDEX IF NOT EXISTS support_requests_one_live_idx ON support_requests (guild_id, clone_id)
    WHERE status IN ('open', 'in_progress');

-- One row per support session (the thing the owner enters). The random id is NOT a login credential: the browser holds a
-- separate dashboard session id, and every request re-checks this row, so ending it here ends access at once.
CREATE TABLE IF NOT EXISTS support_sessions (
    id           TEXT PRIMARY KEY,
    request_id   BIGINT      NOT NULL REFERENCES support_requests (id),
    owner_id     TEXT        NOT NULL,
    owner_name   TEXT        NOT NULL DEFAULT '',
    customer_id  TEXT        NOT NULL,
    guild_id     BIGINT      NOT NULL,
    clone_id     INTEGER     NOT NULL DEFAULT 0,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at   TIMESTAMPTZ NOT NULL,
    ended_at     TIMESTAMPTZ,
    end_reason   TEXT                                            -- exit | expired | consent_ended | revoked_by_customer | revoked_by_owner | superseded | owner_lost_access
);
CREATE INDEX IF NOT EXISTS support_sessions_request_idx ON support_sessions (request_id, started_at DESC);
CREATE INDEX IF NOT EXISTS support_sessions_live_idx ON support_sessions (guild_id, clone_id) WHERE ended_at IS NULL;

-- Everything done in support mode, one row per action. previous/new values are in `changes` ({key: [old, new]}).
-- No foreign keys: denied attempts and rows for ended sessions must always be insertable and kept.
CREATE TABLE IF NOT EXISTS support_audit (
    id           BIGSERIAL PRIMARY KEY,
    session_id   TEXT        NOT NULL,
    request_id   BIGINT,
    owner_id     TEXT        NOT NULL DEFAULT '',
    owner_name   TEXT        NOT NULL DEFAULT '',
    customer_id  TEXT        NOT NULL DEFAULT '',
    guild_id     BIGINT,
    clone_id     INTEGER     NOT NULL DEFAULT 0,
    event        TEXT        NOT NULL,                           -- session_start | session_end | action | denied
    action       TEXT        NOT NULL DEFAULT '',
    module       TEXT        NOT NULL DEFAULT '',
    result       TEXT        NOT NULL DEFAULT 'started',         -- started | ok | denied | error
    changes      JSONB       NOT NULL DEFAULT '{}'::jsonb,
    detail       JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS support_audit_request_idx ON support_audit (request_id, id DESC);
CREATE INDEX IF NOT EXISTS support_audit_session_idx ON support_audit (session_id, id);
CREATE INDEX IF NOT EXISTS support_audit_guild_idx ON support_audit (guild_id, clone_id, id DESC);

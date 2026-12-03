-- path: database/migrations/099_server_pages.sql

-- Server Pages (docs/SERVER_PAGES_PLAN.md, Phase 1): one public web page per server, created as an UNPUBLISHED draft.
-- Additive / idempotent. All tables carry guild_id (+ clone_id) so modules/data_purge.py wipes them on server removal.
CREATE TABLE IF NOT EXISTS server_pages (
    guild_id BIGINT NOT NULL,
    clone_id INTEGER,
    slug TEXT NOT NULL,
    published BOOLEAN NOT NULL DEFAULT FALSE,
    bot_present BOOLEAN NOT NULL DEFAULT TRUE,
    taken_down BOOLEAN NOT NULL DEFAULT FALSE,
    takedown_reason TEXT,
    theme TEXT NOT NULL DEFAULT 'midnight',
    accent TEXT,
    title TEXT,
    tagline TEXT,
    about TEXT,
    invite_code TEXT,
    links JSONB NOT NULL DEFAULT '[]'::jsonb,
    guild_name TEXT,
    icon_url TEXT,
    member_count INTEGER,
    synced_at TIMESTAMPTZ,
    slug_changed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS server_pages_slug_key ON server_pages (slug);
CREATE UNIQUE INDEX IF NOT EXISTS server_pages_guild_clone_key ON server_pages (guild_id, COALESCE(clone_id, -1));

CREATE TABLE IF NOT EXISTS server_page_posts (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    clone_id INTEGER,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    pinned BOOLEAN NOT NULL DEFAULT FALSE,
    author_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS server_page_posts_guild_idx ON server_page_posts (guild_id, created_at DESC);

CREATE TABLE IF NOT EXISTS server_page_reports (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    clone_id INTEGER,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS server_page_reports_guild_idx ON server_page_reports (guild_id, created_at DESC);

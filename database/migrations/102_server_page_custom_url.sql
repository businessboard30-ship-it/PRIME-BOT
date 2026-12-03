-- path: database/migrations/102_server_page_custom_url.sql

-- My Server Site: custom URLs. When an admin renames their page address, the old one keeps redirecting for 90 days.
-- Additive / idempotent. guild_id + clone_id present so modules/data_purge.py wipes it on server removal.
CREATE TABLE IF NOT EXISTS server_page_redirects (
    old_slug TEXT PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    clone_id INTEGER,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS server_page_redirects_guild_idx ON server_page_redirects (guild_id);

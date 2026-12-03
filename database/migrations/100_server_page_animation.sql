-- My Server Site: per-page animation setting (modules/server_pages.clean_animation). Additive / idempotent.
ALTER TABLE server_pages ADD COLUMN IF NOT EXISTS animation JSONB NOT NULL DEFAULT '{}'::jsonb;

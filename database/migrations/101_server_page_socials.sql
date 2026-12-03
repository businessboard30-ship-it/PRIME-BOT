-- My Server Site: social buttons, terms and one extra section. Additive / idempotent.
ALTER TABLE server_pages ADD COLUMN IF NOT EXISTS socials JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE server_pages ADD COLUMN IF NOT EXISTS terms TEXT;
ALTER TABLE server_pages ADD COLUMN IF NOT EXISTS extra_title TEXT;
ALTER TABLE server_pages ADD COLUMN IF NOT EXISTS extra_body TEXT;

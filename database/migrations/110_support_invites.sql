-- The customer's separate, opt-in permission for owner support to create an invite and join their server.
ALTER TABLE support_requests ADD COLUMN IF NOT EXISTS invite_allowed BOOLEAN NOT NULL DEFAULT FALSE;

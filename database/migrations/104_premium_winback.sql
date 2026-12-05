-- path: database/migrations/104_premium_winback.sql
-- One-time "Premium ended" win-back DM. winback_for stores the expires_at value the DM was already sent for, exactly
-- like reminded_for does for the pre-expiry reminder, so a renewal (new expires_at) makes the server eligible again
-- for its next lapse. Additive and idempotent like 001-103.
ALTER TABLE discord_guild_subscriptions ADD COLUMN IF NOT EXISTS winback_for TIMESTAMPTZ;

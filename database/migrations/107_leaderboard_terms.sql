-- Website leaderboard: one row per (signed-in Discord user, Terms version they accepted). Acceptance lives here, never only in the browser.
-- A new Terms version has no row yet, so the user is asked again. Additive and idempotent.
CREATE TABLE IF NOT EXISTS leaderboard_terms_acceptances (
    user_id       TEXT NOT NULL,
    terms_version TEXT NOT NULL,
    accepted_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, terms_version)
);

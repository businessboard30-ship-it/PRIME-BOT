-- Owner payments: a built bot's owner connects their OWN payment account(s) and prices their functions. Buyers pay the owner directly;
-- we never hold the money. Secrets are stored encrypted (ENCRYPTION_KEY), never returned to the browser. Additive and idempotent.
CREATE TABLE IF NOT EXISTS bot_payment_accounts (
    build_id    BIGINT NOT NULL,
    owner_id    BIGINT NOT NULL,
    provider    TEXT   NOT NULL,
    secret_enc  TEXT   NOT NULL,
    hint        TEXT   NOT NULL DEFAULT '',
    mode        TEXT   NOT NULL DEFAULT 'live',
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (build_id, provider)
);
CREATE TABLE IF NOT EXISTS bot_function_prices (
    build_id     BIGINT NOT NULL,
    function_key TEXT   NOT NULL,
    price_minor  INTEGER NOT NULL,
    currency     TEXT   NOT NULL DEFAULT 'USD',
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (build_id, function_key)
);
CREATE TABLE IF NOT EXISTS bot_sales (
    id           BIGSERIAL PRIMARY KEY,
    build_id     BIGINT NOT NULL,
    function_key TEXT   NOT NULL,
    buyer_id     BIGINT,
    guild_id     BIGINT,
    provider     TEXT   NOT NULL,
    provider_ref TEXT   NOT NULL,
    amount_minor INTEGER NOT NULL,
    currency     TEXT   NOT NULL,
    status       TEXT   NOT NULL DEFAULT 'paid',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (provider, provider_ref)
);
CREATE INDEX IF NOT EXISTS bot_sales_build_idx ON bot_sales (build_id, created_at DESC);

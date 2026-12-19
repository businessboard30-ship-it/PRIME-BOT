# PRIME-BOT Data Gateway (core, PR 2)

Inert until `GATEWAY_CLONE_KEYS` is set on the API service (`/api/gateway` answers 503 before that). No cog uses it yet.

## Request flow
Clone -> `POST /api/gateway` (HMAC-signed) -> auth (clone + key id, 60 s clock window, nonce replay check)
-> guild check -> cache (Redis if configured) -> one narrow named query -> meter -> JSON (gzip when >1 KB).

## Environment variables
API service (runs `api_server.py`):
- `GATEWAY_CLONE_KEYS`: JSON `{"main":{"keys":{"k1":"<secret>"},"guilds":"*"},"12":{"keys":{"k1":"<secret>"},"guilds":[111]}}`
- `GATEWAY_REDIS_URL`: optional; without it each API process uses its own in-memory cache (fine for one instance only)
- `GATEWAY_ADMIN_TOKEN`: optional; enables `GET /api/gateway?stats=1[&day=YYYY-MM-DD]` with `Authorization: Bearer ...`
- `DATABASE_URL`: unchanged, stays on the API service

Each clone service: `GATEWAY_URL`, `GATEWAY_CLONE_ID`, `GATEWAY_KEY_ID`, `GATEWAY_KEY_SECRET` (no database URL needed
once its cogs are migrated). Generate secrets randomly; never commit them. Rotate by adding a second key id,
switching the clone to it, then removing the old one.

## Operations (v1)
- `leveling.config.get` (TTL 300 s): narrow replacement for `SELECT * FROM discord_leveling_config`.
- `cache.invalidate` `{namespace, guild_id}`: bump after any write to that config.

## TTLs
guild_config 300, welcome 300, moderation_config 120, leveling_config 300, economy_config 120, feature_flags 60,
dashboard_summary 30, clone_meta 300, leaderboard 60 (seconds). Keys are `pb:<ns>:<guild>:<clone>:v<version>:<hash>`.

## Guarantees and limits
- PostgreSQL is authoritative; any cache error falls through to the database. Identical concurrent misses share one query.
- Clone scope for SQL comes from the authenticated identity, never from the request body.
- Clients retry at most 3 times with backoff, open a circuit breaker after 5 failures, and never fall back to direct DB access.
- Writes are not gateway-backed yet; direct writers must call `cache.invalidate` once their cogs move.
- Metering is in-process (resets on restart, per API instance). Counts and byte sizes only; no contents or secrets.
- Not measured: real egress. Compare the database provider's usage dashboard before and after.

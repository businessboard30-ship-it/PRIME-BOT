# PRIME-BOT Data Gateway (core, PR 2)

Inert until **Gateway address** is saved in the database settings (`/api/gateway` answers 503 before that). No cog uses it yet.

## Request flow
Clone -> `POST /api/gateway` (HMAC-signed) -> auth (clone + key id, 60 s clock window, nonce replay check)
-> guild check -> cache (Redis if configured) -> one narrow named query -> meter -> JSON (gzip when >1 KB).

## Setup (no Railway variables)
Everything lives in the database settings, in the owner's `/admin envsetup` form, group **Data gateway**:
1. Set **Gateway address** to the API service's public URL. This one value turns the gateway on for the API and for
   every bot that starts afterwards (each reads it from the database at startup).
2. Restart. The API auto-creates the **master secret** and each clone derives its own key from it. Nothing else to type.
3. Optional: **Shared cache (Redis) URL** (without it each API process caches in memory), **usage page token**
   (enables `GET /api/gateway?stats=1[&day=YYYY-MM-DD]` with `Authorization: Bearer <token>`), and **Gateway only**
   (`1` = no direct-database fallback, use once a clone is fully migrated).

Turning it off: reset **Gateway address** in the same form. Railway env vars of the same names still work as a fallback.
`GATEWAY_CLONE_KEYS` (JSON) is now only for pinning a specific clone to a guild list or using hand-made keys.

Trust note: while clones still hold `DATABASE_URL` they can read the master secret, which is no more access than they
already have. Before removing a clone's database credentials, give it only its own key:
`python -m gateway.keys <clone_id>` prints it; set it as `GATEWAY_KEY_SECRET` (plus `GATEWAY_URL`) on that clone.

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

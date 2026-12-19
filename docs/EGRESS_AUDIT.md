# PRIME-BOT Egress Reduction - Stage A Audit

Status: audit only. No behavior changes. Figures below are counts from the code, not measured traffic.
Real egress must be read from the database provider's usage dashboard.

## Findings

1. **Hardcoded database credential in `config.py`.** `DATABASE_URL` is a literal connection string (it replaced the
   `os.getenv` read in commit `06acd4e`). Anyone with repo access has full DB access, and it is in git history.
   Action: rotate the DB password now, restore `os.getenv("DATABASE_URL")`, and set it per service on Railway.
   Do this before the gateway work, because a gateway is pointless while the credential is public.
2. **Provider mismatch.** The URL points at Neon (pooler endpoint), not Supabase. Confirm which provider the
   24.4 GB figure came from; Neon bills transfer differently and its dashboard is the measurement source.
3. **No Redis anywhere** in the repo. Shared caching is greenfield.
4. **Direct DB access is widespread.** 29 Python files import asyncpg; 16 of 246 files in `discord_bot/cogs/` touch
   the pool directly; `database.py` is ~20.9k lines and is the main access layer (`get_pool()`), so a
   compatible data-access layer can be inserted there instead of editing every cog.
5. **Per-process pools.** Every process (main bot, API, each clone with `--clone-id`) opens its own pool
   (max 20 pooled / 5 direct, 3 for clones). Clone count multiplies connections and repeated reads.
6. **322 `SELECT *` occurrences** outside tests: candidates for narrowing, prioritised by hot paths.

## Polling and loops found

| Location | Interval | Note |
|---|---|---|
| `dashboard/assets/dash.js:1754` | 20 s | refreshes only when tab visible; good candidate for ETag/304 |
| `app/unlock/unlock-status.tsx:101` | 5 s | unlock status poll; use backoff or SSE |
| `discord_bot/cogs/verification.py:901` | 5 s loop | check if it queries DB each tick |
| `discord_bot/cogs/log_channel.py:223` | 10 s loop | check DB per tick |
| `discord_bot/cogs/catch.py:872`, `guildatlas.py:313`, `antiraid.py:918`, `discord_bot/bot.py:1308` | 30 s loops | check DB per tick |
| `cat.py:613` | 60 s loop | |

The clone takeover/transfer code (`modules/clone_*`) is paused and must not be touched or resumed.

## Correction after PR 3 review

The background loops above are NOT unconditional pollers. Most already use `AdaptiveSkip`
(`discord_bot/cogs/_adaptive_skip.py`), which backs off when a check keeps coming back empty, and
`get_leveling_config` already has a 300 s per-process cache. So earlier egress work exists; the remaining gap is that
every clone process holds its own copy of these caches and its own pool. Real hot spots still need measuring with
`pg_stat_statements`, not guessing from loop intervals.

## Next steps (proposed PRs)

- PR 2: gateway service (per-clone HMAC auth, guild scoping, Redis cache, traffic accounting) and a client that
  plugs in behind `database.get_pool()`, off by default.
- PR 3+: migrate hot config reads and the 5/10/20/30 s loops in small batches, each with tests.
- Baseline: capture per-query counts via `pg_stat_statements` and the provider's usage page before and after.

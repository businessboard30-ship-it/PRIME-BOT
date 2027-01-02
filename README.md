# Welcome Bot

An all-in-one Discord bot built with `discord.py`: welcome cards and verification, moderation and raid
protection, leveling, tickets, giveaways, economy and games, AI tools, music and a web dashboard.
The repository is still called `PRIME-BOT`.

**Platform:** Discord (gateway) | **Host:** Railway or any always-on process host

- Website: <https://prime-bot-site.pages.dev>
- Invite: <https://discord.com/api/oauth2/authorize?client_id=1539561247299604610&permissions=1100317453398&scope=bot%20applications.commands>

Welcome Bot started as clone #1 and is now the primary bot
(see [docs/WELCOME_BOT_TAKEOVER.md](docs/WELCOME_BOT_TAKEOVER.md)).

---

## Why not Vercel / serverless

Discord bots need a persistent WebSocket (gateway) connection — there's no
incoming HTTP request to "wake up" for, unlike Telegram's webhook model.
That means this bot must run as a **long-lived process**: a Railway service,
a VPS with systemd, or a Docker container with a restart policy. It will
**not** work on Vercel or any request-driven serverless platform.

(The `api/` folder still contains a few genuinely request-driven pieces —
the Paystack webhook, OAuth callback routes, etc. — which *can* run
serverless. The bot's gateway connection itself cannot.)

---

## Quick Start

### 1. Database (5 min)
```bash
# Supabase, Neon, or Railway Postgres — any managed Postgres works.
# Tables are created automatically on first boot (database.py and
# modules/archive_adapter.py each run their own CREATE TABLE IF NOT
# EXISTS statements) — no manual migration needed.
#
# NOTE: sql/schema.sql and sql/supabase_migration.sql are STALE partial
# snapshots from early in development. Do not run them by hand — they
# will leave you with an incomplete schema. Treat the Python modules'
# own table-creation code as the source of truth.
```

### 2. Environment variables (5 min)
Set these in Railway (or your host)'s environment settings — there's no
`.env.example` checked in, so use the list below.

**Required:**
- `DISCORD_BOT_TOKEN` — from the Developer Portal → Bot tab. With Welcome Bot's token the process runs as clone #1, keeping its settings and premium
- `ENCRYPTION_KEY` — encrypts stored bot tokens and payment keys. The app will not start without it; use the same value on every service and never replace it
- `DATABASE_URL` — Postgres connection string
- `DISCORD_CLONE_ADMIN_IDS` — comma-separated Discord user IDs with owner/admin powers (archive review, clone admin commands, etc.)

**Recommended:**
- `GROQ_API_KEY` — enables AI features (recommendations, scam-risk classifier, category suggestions). Everything degrades gracefully without it.
- `AI_TTS_MODEL` — optional; text-to-speech model for AI voice replies (default `canopylabs/orpheus-v1-english`, uses the same `GROQ_API_KEY`)
- `DB_POOL_MAX` / `DB_POOL_MIN` — optional; Postgres connections per process (defaults: 5 direct / 20 via pooler, 3 for each clone process). Lower `DB_POOL_MAX` on a service if you see "too many clients already"
- `AI_STT_MODEL` — optional; speech-to-text model that transcribes voice notes sent to the AI (default `whisper-large-v3-turbo`, same `GROQ_API_KEY`)
- `PAYSTACK_SECRET_KEY` / `PAYSTACK_PUBLIC_KEY` — payments (premium, clone registration fees, boosts)
- The API address needs no variable: the API service saves its own Railway address to the database and other services read it at startup (`modules/api_url.py`)
- Many other keys can be saved in the owner dashboard (Environment variables) instead of on the host

- `DBL_TOKEN` — discordbotlist.com API token (owner dashboard → Bot lists). Welcome Bot sends its command list there, without `/admin`

**Vote boost (optional) — voting is on DiscordThings (discordthings.com):**
- `DTHINGS_API_KEY` — your DiscordThings API token (or paste it once through the DM modal; it's stored encrypted). Votes are checked with DiscordThings' `check-vote`, so no webhook is needed. `DTHINGS_BOT_ID` / `DTHINGS_VOTE_URL` set the listed bot and the vote page (the page is derived from the ID by default)
- Members vote, then run `/vote` and tap **I voted** (pressing **Bump** on cooldown also checks for a vote). A verified vote is recorded once and the boost runs from the vote's real time
- `TOPGG_VOTE_MULTIPLIER` (default `1.5`) / `TOPGG_VOTE_HOURS` (default `12`) — vote reward (the names keep their old prefix); applies in every server and clone, and never stacks with a paid boost (the larger one wins)
- `TOPGG_TOKEN` — Top.gg *project token* (Dashboard → API); makes the main bot post server/shard count every `TOPGG_POST_INTERVAL_MINUTES` (default 30) and push its slash-command list once per start, minus `TOPGG_HIDE_COMMANDS` (default `admin`). Optional: if it isn't set, the *listed* bot (the process whose application id equals `TOPGG_BOT_ID`, main bot or clone) DMs its owner a button + modal to paste the token once; it's then stored encrypted in the database. `DTHINGS_API_KEY` works the same way for DiscordThings
- `VOIDBOTS_TOKEN` — Void Bots API token (owner dashboard → Environment variables → Bot lists, or Railway); the bot whose application id equals `VOIDBOTS_BOT_ID` posts its server/shard count every `VOIDBOTS_POST_INTERVAL_MINUTES` (default 30) and when the count changes.

**Optional:**
- `SUPPORT_SESSION_MINUTES` / `SUPPORT_CONSENT_DEFAULT_HOURS` / `SUPPORT_CONSENT_MAX_HOURS` / `SUPPORT_REQUEST_COOLDOWN_MINUTES` — Owner Support Access limits (defaults 60 / 24 / 72 / 10); see [docs/OWNER_SUPPORT_ACCESS.md](docs/OWNER_SUPPORT_ACCESS.md)
- `DISCORD_DEV_GUILD_ID` — set during development for near-instant slash-command sync to one guild; leave unset for global sync (~1hr propagation)
- `DISCORD_OAUTH_CLIENT_ID` / `DISCORD_OAUTH_CLIENT_SECRET` — only needed for the Discord-login/dashboard OAuth flow (`api/discord_login_oauth.py`), separate from bot-invite OAuth
- `OWNER_GUILD_ID` / `OWNER_BROADCAST_CHANNEL_ID` — main bot's own support server broadcast target
- `YTDLP_COOKIES_B64` (or `YTDLP_COOKIES_FILE`) — base64-encoded `cookies.txt` for `/tools download` on sites that need a logged-in session. Must be valid base64 (a bad value logs `Failed to decode YTDLP_COOKIES_B64` at startup and downloads fall back to no cookies)
- `DISCORD_SUPPORT_SERVER_ID` — the support server's guild ID. While the creature-catching game is limited to the support server (the default, see [Catch game](#catch-game)), this is the only server where it works
- `CATCH_SUPPORT_SERVER_ONLY` (default `1`) — set to `0` / `false` / `no` / `off` to open the creature-catching game to every server. No code change or migration needed, just redeploy

See `config.py` for the full, current list — it's the single source of
truth for every variable this project reads.

### 3. Install & run
```bash
pip install -r requirements.txt
PYTHONPATH=. python -u discord_bot/bot.py      # the bot (gateway)
PYTHONPATH=. python -u api_server.py           # optional: webhooks / OAuth API
```
`ffmpeg` and `libopus` are needed for music/voice (see `nixpacks.toml` / `railpack.json`).

### 4. Deploy to Railway
Deploy from the repo and set the variables above. `start.sh` picks what each service runs from its name,
or from `SERVICE_ROLE`:

| `SERVICE_ROLE` | Runs |
|---|---|
| `bot` | the Discord bot |
| `api` | webhooks, OAuth and dashboard API |
| `all` | bot and API in one service (do not also run a separate bot service) |
| `clone` | the clone manager |
| `dashboard` | the web dashboard |

The scheduled jobs are a Cloudflare worker in `cron-worker/`.

### 5. Invite the bot
Use the OAuth2 URL Generator in the Developer Portal (scopes: `bot` +
`applications.commands`), or let `discord_clone_service.build_invite_url()`
generate one programmatically for any registered clone.

---

## First run: what happens when the bot joins a server

When Welcome Bot is added to a server it sends the owner one **combined join DM**
(re-sendable via "Remind me later") with a one-tap **Turn on** button per feature:
welcome messages, support tickets, join verification, invite tracker, downloadhub,
custom role, leveling/XP, server analytics, channel names & fonts, suggested
channels, starboard, role setup, suggestions and auto-moderation, plus Partnership
(bump) and the Honeypot trap channel. Each button applies sane defaults — no slash command required — and
only the server owner or someone with **Manage Server** can use them.

Everything the DM does is also reachable in-server:
- `/serversetup` — guided setup wizard / Server Owners Panel (welcome, goodbye &
  auto-roles, verification, automod, mod-log, leveling, tickets, protection);
  raid protection is set up with `/antiraid`
- `/start` — quickstart pointer, `/help` — every feature by category
- `/setup channels` — suggest and create commonly useful channels

---

## Project Structure

```
PRIME-BOT/
├── discord_bot/
│   ├── bot.py                    # Entry point — gateway client, setup_hook loads every cog
│   ├── clone_manager.py          # Process supervisor for Discord clone bots (own subprocess per clone)
│   ├── perm_check.py             # Permission/hierarchy checks + "needs attention" notices
│   └── cogs/                     # One cog per feature area; _views_*.py hold the UI
│       ├── _views_join_dm.py     # Combined owner join DM + "Turn on" feature buttons
│       ├── _views_shared.py      # Shared access checks (owner / Manage Server, DM-safe)
│       ├── verification.py, welcome.py, welcome_extras.py, ticket.py, invites.py
│       ├── antiraid.py, honeypot.py, automod.py, scam_shield.py, join_gate.py, quarantine.py
│       ├── leveling.py, voice_xp.py, economy.py, cards.py, heist.py, starboard.py, giveaways.py
│       ├── ai_tools.py, ai_store.py, music.py, external_tools.py, crypto_alerts.py
│       ├── archive.py, botstore.py, discover.py, submissions.py
│       ├── clone_admin.py, bot_manager.py, referrals.py, ads_marketplace.py, bump.py
│       ├── catch.py + _views_catch_*.py  # /catch — creature catching game (see Catch game below)
│       ├── admin.py, admin_panel.py  # Owner /admin console
│       └── ... (see discord_bot/bot.py's setup_hook for the full, current list)
│
├── modules/                      # Shared business logic — no Discord-specific UI code
│   ├── server_panel*.py          # Server Owners Panel data layer (audited settings changes)
│   ├── level_card.py, godhood_cards.py, clan_cards.py, welcome_card.py   # Pillow card renderers
│   ├── archive_adapter.py, botstore_adapter.py, superbot_adapter.py
│   ├── catch_*.py                # Creature catching game logic (schema, spawns, economy, gate, ...)
│   ├── ai_features.py, ai_store_*.py                                      # Groq + AI Store
│   └── ...
│
├── api/, api_server.py           # Request-driven endpoints (Paystack webhook, OAuth, Top.gg webhook)
├── app/, redirector/             # Web dashboard / landing pages
├── discord_clone_service.py      # Token validation + OAuth2 invite-link builder for clones
├── config.py                     # All environment variables — single source of truth
├── database.py                   # Core Postgres pool + primary schema
├── payments.py, payments_manual.py, gumroad_payments.py   # Paystack / manual / Gumroad payments
├── tier*.png, godhood_*.png, clan_*.png   # Level-up card art
├── handlers/                     # Legacy Telegram-era handlers — being phased out
├── tests/                        # unit, integration, security
├── sql/                          # STALE — do not run by hand, see Quick Start note
└── requirements.txt
```

---

## Features

The bot registers roughly 85 global slash commands (Discord's cap is 100), so new
features are folded into wizards and hubs instead of adding top-level commands.

Creature catching (`/catch`) is a hub with six categories; see [Catch game](#catch-game) below. It is currently limited to the support server.

### Server setup & community
- **Join DM wizard** and **`/serversetup`** panel — one-tap setup, see above
- **Welcome cards** (`/welcome`) with themes, avatar shapes and stickers, plus a
  **goodbye message** (channel, text, test post) and member/bot **auto-roles**
- **Join verification** (`/setupverification`) — auto-creates and positions
  Unverified/Verified roles below the bot, locks channels, posts the verify panel
- **Counting game** (`/counting`) and **announcements** (`/announce create`, `/announce cancel`)
- **Tickets** (`/ticket`), **suggestions**, **starboard**, **reaction roles**,
  **role setup**, **invite tracker** (`/invites`), **custom roles**, **link buttons**,
  **scheduled messages**, **auto-responders**, **mod-log** (`/modlog`), **server analytics**
- **Channel styling** (`/style`) — fancy fonts and brackets for channel names

### Protection
- **Auto-moderation** (`/automod`) — filters, banned words, guided wizard
- **Anti-raid** (`/antiraid`) — spike detection, lockdown and staff alerts
  **Anti-raid Pro** (premium extras): join-profile filter (account age / default avatar /
  suspicious name → flag, quarantine or kick), a raid report posted when each raid ends, and
  quarantine-for-review with Ban all / Release all / Review one-by-one buttons. Logic in
  `modules/antiraid_pro.py`, UI in `discord_bot/cogs/_views_antiraid_pro.py`. Saved Pro settings
  pause (not vanish) if premium lapses.
- **Honeypot** (`/honeypot`) — free trap channel that auto-actions spam bots and
  hacked accounts (premium extras: action, history window, log channel)
- **Scam shield**, **join gate**, **quarantine**, **moderation** (kick/ban/timeout)

### Leveling, economy & games
- **Leveling** (`/rank`, `/leaderboard`) with **illustrated level-up cards** across
  many tiers, level-role rewards, **clans** and chiefs, **voice XP**
- **Economy** (`/economy`, incl. `/economy shop` and `/economy config`), **trading cards** (`/card`),
  **Heist Wars**, **giveaways** (`/giveaway`), roast battles and ship

### AI & tools
- **AI chat and images** (`/aichat`, `/aiimage`) via Groq — degrades gracefully if unset.
  AI replies have **New chat** and **Quit Chat** buttons. Chat also works with no command: reply to the bot, @mention it, or DM it. Free
  users get 6 AI chats/day (30 in a Premium server).
  - **Characters** — Gen Z, Gentle or Sensei (`modules/ai_prefs.py`). Users switch by
    asking in chat ("switch to gentle", "change your character" opens a picker).
  - **Voice replies** — no command: the AI may answer with a voice note when it fits,
    or the user asks ("reply with a voice note"). "No more voice notes" turns the
    automatic ones off per user. Text is always sent alongside the audio and any TTS
    failure falls back to text (`modules/ai_voice.py`).
  - **Links** — http(s) links in a message are read and used in the answer
    (`modules/ai_web.py`; public sites only, SSRF-guarded). The AI never advertises the XP boost.
- **AI Store** (`/aistore`) — paid AI personas; sellers can connect their own key
- **Music**, `/tools` (`download`, `news`, `convert`, `stock`, `crypto`, `imagesearch`, `alert`), **price alerts**,
  **reverse image search**, **Media Connect** (your own Jellyfin / Plex library)
- **Anime discovery** (`/discover`, `/animecategory`) and community submissions

### Growth & monetization
- **Bots Archive** — verified bot submissions with automated risk
  scoring, human review queue, voting, trending, boosts and disputes
- **Bot Directory** and **Bump network** (`/bump`, `/bumpsetup`)
- **Discord bot cloning** — your own bot token runs as a clone
  via `clone_manager.py`, with its own invite link and premium groups
- **Referrals**, **referral giveaways**, **ads marketplace**, **premium** (Paystack,
  Selar manual payments, Gumroad), **per-server bot profile** (name/avatar/banner)
- **DiscordThings** vote boost and **Top.gg** / DiscordThings stats posting

### Owner admin
- `/admin` console — buttons, selects and forms for clones, subscribers, payments,
  referral giveaways, coupons and bot-wide controls; the original `/admin ...`
  slash commands remain as a fallback
- `/admin tools` — activate Music Pro for a server (bot owner only) and manage autopost content
- **Kill switches** (`/admin` → Kill switches) — turn features off instantly, including
  **Clone registration** (blocks new clones and the Build Bot button; owners exempt)

---

## Gumroad payments: setup & recovery

- **Env (Railway):** `GUMROAD_ACCESS_TOKEN` (Gumroad > Settings > Advanced > Applications > generate access token, needs `view_sales`) and `GUMROAD_WEBHOOK_SECRET` (any random string you choose).
- **Ping URL (Gumroad > Settings > Advanced):** `https://<your-web-host>/api/gumroad_webhook?secret=<GUMROAD_WEBHOOK_SECRET>`. The API can't edit this field, so set it by hand and keep the secret identical on both sides.
- **If the API was down and pings were lost:** open the admin panel > Money > Pending payments.
  - 🧾 **Paid check** lists every real Gumroad sale with its sale id and server, marked unlocked, missed, or no bot checkout. It changes nothing.
  - 🔓 **Unlock paid** replays missed sales through the normal ping checks (same product/price/claim rules), so it is safe to press repeatedly.
  - 🔧 **Fix ping** keeps an API-managed sale-ping subscription pointed at `PUBLIC_BASE_URL` (override with `GUMROAD_PING_BASE_URL`).
- The payment watch runs the same recovery and ping sync automatically every 30 minutes and DMs the owner when it fixes something.

## Technology Stack

- **Language:** Python 3.13
- **Bot Framework:** discord.py 2.6+
- **Database:** PostgreSQL (asyncpg)
- **AI:** Groq API (optional)
- **Payments:** Paystack (plus Selar manual and Gumroad flows)
- **Imaging:** Pillow-rendered welcome and level-up cards
- **Hosting:** Railway (or any always-on host — see note above)
- **APIs:** AniList (GraphQL) + Jikan (REST) for anime data; Discord's public RPC endpoint for bot-application lookups

---

## Database Schema

Tables are created automatically on first boot — `database.py`'s `init_db()`
handles the core schema, and each feature module (e.g.
`modules/archive_adapter.py`) creates and migrates its own tables the same
way. Do not run anything under `sql/` by hand; those files are stale
partial snapshots.

---

## Deployment Options

### Option 1: Railway (Recommended)
- Always-on process — required for Discord's gateway connection
- Free tier available, simple `git push` deploy

### Option 2: VPS + systemd / Docker
- Full control, same "always-on" requirement applies
- Use `discord_bot/clone_manager.py` as its own separate long-running service if you're running clone bots

### Option 3: Local (development)
```bash
python -m discord_bot.bot
```

---

## Tests

```bash
pip install pytest
pytest tests/
```

---

## License

MIT

---

## Project history

Old audit reports and handoff notes were removed from the tree to keep it tidy; they remain in git history.
[`docs/archive/`](docs/archive/) keeps the one note that code comments still point to. This README and `config.py`
are the source of truth.

## Catch game

A creature-catching game played with `/catch`: wild creatures spawn while members chat in a
server's catch channels, and players throw capsules to catch them, fill a Dex, earn coins and
shop. It is built in phases; Phase 1 is live and the rest is being added screen by screen.

**Availability.** For now the game works **only in the support server**
(`DISCORD_SUPPORT_SERVER_ID`). Everywhere else, including DMs, `/catch` replies that the game is only
open in the support server, and the "Creature catching" button in the join DM and the owner setup
panel's "Turn on" are greyed out. To open it to every server later, set
`CATCH_SUPPORT_SERVER_ONLY=0` and redeploy. It fails closed: if the support server ID is not
configured, nobody can use it.

**What works today** (`/catch` hub, six categories):

| Category | Live | Not built yet |
|---|---|---|
| Play | Encounter, Daily, Wild zone | |
| Collect | Collection (creature detail, lock, nickname, buddy, evolve, trainer card), Dex, Inventory | |
| Economy | Shop, Sell, Wallet | |
| Info | Guide, Rules, Status | |
| Social | | Trade, Gifts, Leaderboard |
| Battle | | Team, Battle, Moves |

The not-built buttons reply "is ready for this server" and do nothing else. Owners configure the
game from `/catch` setup (spawn channels, speed, encounter channels, join DMs) or the join-DM
quickstart; spawns only appear in channels the owner picked.

**Where things live**
- `modules/catch_*.py` — logic: schema, database access, species, spawns, throws, items, shop, sell,
  wild zone, status, creature actions, evolution, trainer profile, emoji table (`catch_emoji.py`: every
  emoji the game shows, edit there to restyle), scheduling, reminders, localization, rendering and the
  feature gate. No Discord UI.
- `discord_bot/cogs/catch.py` — the `/catch` command, hub, setup panel and spawn trigger;
  `discord_bot/cogs/_views_catch_*.py` — one file per screen.
- `data/catch/` — species roster (48 species, five rarities), drop tables, theme. `locales/en.json` — all
  player-facing text under `catch.*` keys.
- Tables (`catch_*`) are created on first boot by `database.py` through `modules/catch_schema.py`. That step
  is isolated: if it ever fails it is logged (`Catch game schema failed`) and the rest of the bot still
  starts. After fixing the cause, bump `SCHEMA_VERSION` in `database.py` so it runs again.

**Safety rules the code follows**
- Every screen answers the interaction first, then checks the feature gate, then reads or writes.
- Anything that moves coins or creatures (daily, shop, sell, catching) is one database transaction with
  row locks and an audit row; the client never sends a price.
- The gate (`modules/catch_gate.py`) is checked before every action: global kill switch, per-server
  flags, and the support-server restriction above.
- Buttons use restart-safe custom IDs, so old hub messages keep working after a restart.

**Tests**
```bash
python -m pytest -q                      # unit tests; the real-database tests are skipped
# Real PostgreSQL tests: point at a DISPOSABLE database. They drop and recreate every catch_* table.
CATCH_TEST_DSN=postgresql://user:pass@localhost:5432/scratch \
  python -m pytest -q tests/integration/test_catch_postgres_smoke.py
```
CI also lints the catch files; add any new `_views_catch_*.py` to the `ruff` line in
`.github/workflows/ci.yml`.

**More detail:** [`docs/catch/ARCHITECTURE.md`](docs/catch/ARCHITECTURE.md) (module boundaries, restart
behavior) and [`docs/catch/CATCH_GAME_PLAN.md`](docs/catch/CATCH_GAME_PLAN.md) (the full plan).


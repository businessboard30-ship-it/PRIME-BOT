# Build Your Own Bot: plan

Status: phases 1 and 2 are merged (#724, #726); phase 4 checkout is built on Gumroad only. Everything after it is below. Last updated 6 December 2026.

## 1. What we are building

Anyone can open **Leaderboard → Settings → Build your own bot**, pick up to **3 functions**, pay **$20 once**, and receive their own Discord bot made from PRIME BOT's modules.

Agreed rules:

| Rule | Value |
|---|---|
| Functions | Pick up to 3 of: Leveling, Welcome, Tickets, AutoMod, Confessions, Music |
| Price | $20 USD, one time |
| Covers | 5 years from payment |
| Ready | Within 6 hours of payment |
| Hosting | **Not hosted by us.** The owner gets a GitHub repo and deploys it on their own host |
| Bot token | Sent through a **secure web page**, never through Discord |
| Payments | The **$20** is paid to us (Gumroad / Paystack). **Owners can sell their bot's functions** to their own users through **their own** connected accounts (Stripe, PayPal, Paystack; more listed). Buyers pay the owner directly; we never hold or move that money |
| Database / credentials | Handled by us, or by the owner if they prefer |

Everything above is already encoded in `modules/bot_builder.py` (one place for every number).

## 2. Decisions

### 2.1 Database: one isolated database per bot (changed from my first suggestion)

> **Update 6 Dec 2026: zero setup.** No database variable is needed. By default the provisioner uses the bot's own `DATABASE_URL` server (the same way clones share it) and finds the public address itself (`DATABASE_URL`, Railway's TCP proxy variables, or `DATABASE_PUBLIC_URL`). Because that server is then reachable from owners' hosts, `harden_instance()` grants the admin role access and then removes PUBLIC connect from every other database, so a buyer's role can reach only its own `bb_<id>` database. A separate Postgres is still supported and still the safer choice later: save `BUILT_BOTS_ADMIN_DATABASE_URL` (and `BUILT_BOTS_PUBLIC_HOST`/`PORT`) in `/admin envsetup`. If `DATABASE_URL` is an internal address and Railway's TCP proxy is off, activation fails with a clear message instead of guessing.


My first suggestion was "the built bot calls our API with a key instead of touching our database". After reading the code that does not work: **128 of 237 cogs call the 20,000-line `database.py` directly** (asyncpg), and its schema is created by `database.py` itself. A gateway would mean rewriting that data layer, and your modules are the thing you want reused.

The same goal (a buyer can never read other servers' data, and we can switch a bot off) is reached another way:

- Each built bot gets **its own Postgres database and its own login role**. The role can connect to that one database only.
- The built bot runs the **same `database.py`**; on first start it creates its own tables in its own database. No code rewrite.
- At expiry we run `ALTER ROLE ... NOLOGIN` and terminate its connections. The bot stops working at the database, which the owner cannot undo from their repo.
- **Use a separate small Postgres instance just for built bots**, never the main PRIME BOT database. Built bots must reach it from the owner's host, so it has to be reachable from the internet; the main database must never be.
- Critical detail: by default every Postgres role may connect to every database. The provisioner must `REVOKE CONNECT ... FROM PUBLIC` on the main and shared databases, and set `CONNECTION LIMIT`, `statement_timeout` and a size alert per bot.

**Bring-your-own database** is allowed (you said you don't mind). Be clear-eyed: then we cannot switch the bot off from the database side. Expiry is only enforced by a signed licence check inside the repo, which the owner could edit out of their own copy. Fine for honest customers, not a hard lock. Managed database is the default and the only mode with a hard expiry.

### 2.2 Bot token: validated on the web page, never stored by us

- The secure page sends the token to Discord (`GET /users/@me`) from our server to check it is real, reads the application id and bot name, then **discards it**. We keep the application id and name only.
- The token goes into the owner's own host as the `DISCORD_TOKEN` environment variable. It is never written into the repo, an order row, or a log. (The `bot_builds` table has no token column and a test enforces that.)
- Why not store it? We are not hosting the bot, so we have no use for it, and holding other people's tokens makes us a target.
- If you ever want us to hold tokens, encrypt them with the existing `ENCRYPTION_KEY` mechanism used for clone tokens. Not the default.

### 2.3 Payments: Gumroad only (decided 6 December 2026)

- The $20 is collected through **Gumroad only**, using the bot's existing Gumroad flow. No Paystack, PayPal or Stripe for this.
- `gumroad_autocreate.py` creates the **"Build Your Own Bot"** one-time product by itself (or adopts one with that name). Needs `GUMROAD_ACCESS_TOKEN`, like the other products.
- Checkout gives the buyer that product's link with an **order reference**. The existing ping handler checks the secret, the product, that the price is at least $20, verifies the sale with Gumroad and claims it once, then marks the order paid.
- A repeated or simultaneous ping can never pay an order twice. A payment that cannot be matched, or arrives after the order was cancelled, is not applied and the owner is DMed to check and refund.
- Buyers must use the link the bot gives them (it carries the reference). A sale made without it cannot be matched and the owner is alerted.

### 2.4 The repo handed to the owner

- A **private GitHub repo** is created from a template, containing only the chosen functions' cogs plus the core they need, with **no secrets** (a `.env.example` lists `DISCORD_TOKEN`, `DATABASE_URL`, `LICENSE_KEY`).
- Delivery: ask for the buyer's **GitHub username** on the secure page, create the private repo under your org, and add them as a collaborator (or transfer it to them).
- Use a **fine-grained GitHub token** limited to repo creation for this job. The classic token pasted in chat should be rotated.
- **Build smoke test in CI**: for every combination of functions, generate the repo and confirm the bot imports and its cogs load. This is how we catch the coupling problem below before a customer does.

## 3. Risks to fix before launch

1. **Coupling.** Cogs lean on `database.py` and each other. The generator needs a per-function manifest (cogs, modules, assets, requirements, migrations) and the smoke test above.
2. **Premium gating.** Many features check "is this server Premium". A built bot's licence must count as Premium for the picked functions only (`BUILT_BOT=1` mode). We need a list of which features are Premium-gated in the six functions.
3. **Owner-only and secret code must not ship**: `/admin`, clone manager, payments, owner env, hard-coded PRIME BOT ids, support-server links. The generator needs an exclusion list and a scan for our ids and secrets.
4. **Public database exposure** (see 2.1): separate instance, TLS, strong random passwords, per-role limits.
5. **Support load.** Owners deploy on their own hosts. Decide now what support is included (suggest: repo works as delivered, hosting problems are theirs).
6. **Refunds and terms.** Digital product, delivered in hours. Write a refund rule and add it to the terms page before taking money (the legal pages already have unresolved copy; see the 7 known failing copy tests).
7. **Discord rules.** Each owner creates and owns their own Discord application, which is the permitted model. Remind them verification and intents are theirs to manage.
8. **Abuse.** One open order per person, rate limits on the web page, no token ever logged.

## 4. How an order flows

```
Settings → Build your own bot → pick ≤3 functions (draft saved)         [done, phase 1]
   → Continue → secure web page: sign in with Discord, enter bot token,
     GitHub username, DB choice (managed / own)                          [phase 3]
   → checkout $20 (Gumroad)                           [phase 4]
   → webhook marks order PAID, records paid_at, ready-by = +6h, expires = +5y
   → provisioning job: create DB + role, build repo, invite owner        [phases 2, 5]
   → order ACTIVE, owner gets repo link + env var instructions by DM
   → reminders at 30 and 7 days before expiry                            [phase 6]
   → expiry: role NOLOGIN, connections killed, 14-day grace, then data dropped
```

## 5. Phases

| Phase | What | Done when |
|---|---|---|
| 1 | Settings hub, picker (max 3), `bot_builds` table, rules module | **Merged (#724)** |
| 2 | **Database provisioner**: create DB + role, revoke public connect, limits, disable/drop. Tested against a real Postgres | **Built** (`modules/bot_builder_db.py`): a buyer's role cannot connect to or see any other database; disable and re-enable work |
| 3 | **Secure web page** on Cloudflare Pages (signed link from Discord, token check, GitHub username, DB choice); token never stored or logged | **Built**: `Continue` button sends a 30-minute signed link to `bot-builder-pages/`; `api/bot_builder_secure.py` checks the token with Discord, keeps only application id, bot name, GitHub username and DB choice, discards the token (max 10 checks per order), then starts the Gumroad checkout. Needs `BOT_BUILDER_PAGES_URL` + `VERIFY_SIGNING_SECRET` on Railway, and a Pages project `prime-bot-builder` (workflow `deploy-bot-builder-pages.yml`) |
| 4 | **Checkout: Gumroad only** (decided 6 Dec 2026; Paystack, PayPal and Stripe are NOT used for this) | **Built** (`modules/bot_builder_checkout.py` + the existing Gumroad flow): the bot auto-creates the "Build Your Own Bot" $20 product, the buyer pays through a link carrying their order reference, and the ping pays the order exactly once (real-Postgres test, 10 simultaneous pings). Not yet reachable by buyers: the Continue button and secure page are phase 3 |
| 5 | **Repo generator**: manifests, exclusion scan, template, GitHub API, smoke boot test per combination | **Folder generator built** (`modules/bot_builder_repo.py`): follows module-level imports of the chosen cogs, stubs owner-only modules, strips PRIME BOT ids and invites, scans for secrets, writes `bot.py`, `.env.example`, README; all 41 combinations build and every cog imports (`tests/unit/test_bot_builder_repo.py`). Still to do: push the folder to a private GitHub repo and add the buyer (GitHub API), and the licence check. **Premium gating done**: the generated `bot.py` sets `BUILT_BOT=1` before anything loads; `db.is_guild_premium_active` (the single check every Premium feature in the six functions goes through) then returns True, and PRIME BOT itself never sets it |
| 6 | **Activation and expiry jobs**: 6-hour target with retries, reminders, expiry, grace, drop, owner DMs | A paid order reaches ACTIVE; an expired one stops |
| 7 | **Hardening**: terms and refunds, abuse limits, monitoring, owner panel screen for orders | Launch checklist signed off |

## 6. Things I need from you

- Confirm `GUMROAD_ACCESS_TOKEN` and `GUMROAD_WEBHOOK_SECRET` are set on Railway (the bot then creates the product itself).
- The refund rule you want to offer.
- Whether the buyer owns the repo (transfer) or you keep it and add them as a collaborator.
- A small separate Postgres for built bots (on Railway this is a second Postgres service).
- A fine-grained GitHub token for repo creation (and please rotate the classic one used so far).

## 7. Owners' web dashboard (added 6 December 2026)

`#/bots` in the web dashboard ("My bots" under Builders) lists the signed-in owner's own orders: status, picked functions, dates, repo link, database mode. Owners can change the GitHub username that gets the repo invite (a new invite is sent when the bot is already active) and, for a running bot on a database we manage, get a **new database URL** (the answer to "I lost my DATABASE_URL"; shown once, needs the Discord step-up check and a confirmation, 3 per hour). Backend: `api/dash_builds.py`. Everything is scoped to the session user; no licence key, database URL or payment reference is ever listed.

## 8. The whole order on the web (added 6 December 2026)

The Discord buttons were timing out because each one read the database before answering, and Discord drops a click that is not answered within 3 seconds. Now: the Settings hub and the function picker acknowledge first and look things up after (with an 8-second cap on the database), and **Build your own bot** and **Continue** answer instantly with a link to the dashboard's `#/bots` page. The order itself (pick functions, bot token, GitHub username, database choice, checkout) happens there behind the dashboard's Discord sign-in: `build_save_functions` and `build_start` in `api/dash_builds.py` reuse the same token check, attempt cap and Gumroad checkout as the old secure page. The token is checked once with Discord and discarded, never stored or logged. The old signed-link page (`bot-builder-pages/`) still works for links already sent.

## 9. Owner view, site page and policy wording (added 7 December 2026)

- **Owner Built bots screen** (`api/dash_owner_builds.py`, owner dashboard, section Servers): every paid order with status, payment reference, last error and a plain-words flag (late past 6 hours, gave up after 8 tries, expires within 30 days). Controls, each behind step-up and a typed word: **Retry** (back in the activation queue) and **DB off / DB on** (managed databases only). Refunds are flagged, not paid from here: refund at Gumroad.
- **Website:** new `/build-your-own-bot/` page (price, how it works, 12-question FAQ with FAQPage data), a Build your own bot section on Pricing, a sitemap entry. Buttons open the dashboard's My bots page.
- **Refund rule (set by the owner, 7 December 2026):** the $20 is non-refundable, including when delivery is late. A late delivery is waited for: up to 2 days, and if it still has not arrived we run it again (up to another 2 days). Kept on purpose: duplicate, mistaken or unauthorized charges are refunded, a delivered repo that does not work as described because of our fault is fixed, and mandatory statutory consumer rights are not limited. The rule appears on `/refund/`, `/terms/`, the Build your own bot page and FAQ, the pricing note, the dashboard order form and the Discord terms text. The owner Built bots screen now flags orders past 2 days to deliver first.



## 7. Owner sales (added 7 December 2026, replaces "nothing inside built bots collects money")

Model: **owners connect their own accounts; we never hold the money.**

- **Connect and price** (merged #748): dashboard `#/bots` → "Get paid by your bot's users". Keys are encrypted (`ENCRYPTION_KEY`), checked with one real call, never shown back. Tables `bot_payment_accounts`, `bot_function_prices`, `bot_sales`.
- **Checkout** (`api/bot_shop.py`, `modules/owner_checkout.py`): the built bot calls our shop API with its own signed `LICENSE_KEY`; we create the checkout with the owner's key. The owner's key never leaves our server.
- **Confirmation without trusting links:** after the buyer returns (or presses "I've paid") we ask the provider whether it was paid, for this sale, amount and currency. A sale moves `pending -> paid` once; `(provider, provider_ref)` is unique.
- **In the built bot:** `/shop` (needs Manage Server) lists priced functions and starts the checkout. Slash commands of a priced function are locked for servers that haven't bought it; the bot's own owner is never locked out; if the shop is unreachable nothing locks.
- **Limits today:** Stripe, PayPal and Paystack only; the other 19 listed providers are "coming soon". Locking covers slash commands, not background features (e.g. XP gain).
- **Terms:** Build Bot terms and the website say owners may sell with their own accounts. Refunds of an owner's sales are between the owner and their buyer.
- **Still open:** a payout view is not needed (money goes straight to the owner); disputes and chargebacks are the owner's. Add the remaining provider adapters one at a time.

## 8b. Test payment (added 7 December 2026)

To test a whole order (token page, repo, activation, DMs) without real money: set `BOT_BUILDER_TEST_PAYMENTS=1` on Railway. For an account listed in `DASH_OWNER_IDS` only, **Continue** skips Gumroad and the order is paid at $0 through the same `mark_paid` path (provider `test`, reference `test_bot_builder_...`, a warning is logged). Anyone else still pays through Gumroad even with the flag on. Turn the flag off (or remove it) before launch; the owner Built bots screen shows provider `test` on those orders.

# Owner Support Access

One system that lets the bot owner configure a server for an administrator who can't, across the **main bot and every clone**, from the existing dashboard. Code: `api/dash_support.py`, `modules/support_access_store.py`, `database/migrations/109_owner_support_access.sql`, plus the dashboard UI (`dashboard/assets/dash.js`, `owner.js`, `dash.css`).

## Flow

1. **Administrator** opens *Setup help* in their server (any bot, main or clone) and sends a request (`support_request`). One live request per server per bot.
2. The request appears in **Owner → Customer Support** (customer, server, bot/clone, date, text, status, consent, last activity; search + status filter).
3. The administrator **explicitly allows access** for 1..72 hours (`support_consent`, requires an explicit confirmation). Nothing works before this.
4. The owner clicks **Access Dashboard** (`owner_support_start`, needs a recent Discord re-sign-in / step-up). The dashboard opens that server, on that bot, with a permanent red **OWNER SUPPORT MODE ACTIVE** banner (server, bot, customer, countdown, *Exit Support Mode*).
5. The owner can create an invite link directly from Channels without an extra invite checkbox. In support mode it is restricted to one use and one hour; normal channel and bot permissions still apply.
6. Changes use the **same save path a customer's save uses** (`_write_values` -> `db.set_*(guild, clone_id, ...)`), so the right bot's rows are written and whatever refresh/invalidation a customer save triggers is triggered identically. The customer sees the change in their own Audit log, labelled "(owner support)".
7. Exit, expiry, consent expiry, customer revocation, the owner ending it, or closing the request all end the session.

## Security model

| Requirement | How |
|---|---|
| Only the real owner | `dash_support.is_support_owner`: Discord id from the server-side session must be in `config.DISCORD_CLONE_ADMIN_IDS` (NOT the wider `DASH_OWNER_IDS`), plus the existing owner section/session-age rules, plus step-up to start. Nothing the browser sends is trusted. A support session itself is never an owner session (`_is_owner`/`_owner_sections` return nothing for it). |
| No owner token in the browser | The browser receives a **separate support session id** valid for one server. The owner's own session id and Discord tokens never leave the server. The support id is kept in `sessionStorage` (this tab only), the owner's own session stays untouched in `localStorage`. |
| Explicit consent, expiring, revocable | Consent is stored on the request with an expiry; the session is created by a single SQL statement that requires active consent and caps `expires_at` at the consent expiry. Customer can revoke or withdraw at any time. Invite creation does not require a separate checkbox; support-created invites are one-use and expire after one hour. |
| Checked on every request | `dash_support.guard` re-reads the session row + consent on each call. Revocation/expiry take effect on the very next request and delete the login session. |
| One server, one bot | Guild and clone come from the database row; the browser's `clone_id` is ignored in support mode; `_authorised_guild` rejects any other guild. |
| No IDOR | Customer routes require Manage Server for that guild via Discord, and the request must belong to that (guild, bot). Owner routes are owner-only. |
| Deny by default | Only `SUPPORT_GET` / `SUPPORT_POST` routes work in support mode. Server administration is allowed (member list/profiles, nick/role changes, kick/ban/unban/timeout, roles & permissions, channels, message cleanup; `GUILD_ADMIN_GET/POST`): the customer consents to exactly this in Setup help, the actor is the bot itself (its permissions and rank), the customer who requested support can never be the target, and every call is audited. Tickets, applications, XP records, moderation cases page, server audit logs, billing/payment details, checkout, Drop box, owner, member-account and developer routes are refused. `tests/unit/test_dash_support.py` fails if a new route isn't classified. |
| No credentials | Passwords, payment credentials, OAuth tokens and clone bot tokens are never exposed by any allowed route. Premium features follow the customer's real entitlement (no bypass). |
| Audit | `support_audit`: owner, customer, server, bot/clone, session id, action, module, previous/new values, result, timestamps; session start/end with reason; denied attempts; consent granted/revoked. Writes are **fail-closed** (no audit row, no change). Also mirrored in the customer's own `dash_audit` and the owner audit trail (`dash_owner_audit`, section `support`). Secret-looking argument names are never stored. |

## Database (migration 109, `SCHEMA_VERSION` 163 -> 164)

`support_requests`, `support_sessions`, `support_audit` (all `IF NOT EXISTS`, idempotent). `clone_id 0` = main bot. A partial unique index allows one live request per (server, bot).

## Configuration (all optional)

| Variable | Default | Meaning |
|---|---|---|
| `SUPPORT_SESSION_MINUTES` | 120 (5..240) | Length of one support session. Hard cap, never extends. |
| `SUPPORT_CONSENT_DEFAULT_HOURS` | 24 | Default access window offered to the administrator. |
| `SUPPORT_CONSENT_MAX_HOURS` | 72 (max 168) | Longest window an administrator may grant. |
| `SUPPORT_REQUEST_COOLDOWN_MINUTES` | 10 | Wait before the same server opens another request after one ends. |

The owner is identified by `DISCORD_CLONE_ADMIN_IDS` in `config.py` (already how this repo identifies the owner). No new secrets.

## Known limits

* Expiry is enforced on every request and swept whenever the owner or customer opens support data. There is no background timer, which is safe (an expired session cannot do anything) but a long-idle expired session is recorded as ended at the next look.
* Support mode covers settings pages. Anything not on the allowlist (see `SUPPORT_GET/POST`) stays customer-only by design.
* Cross-process cache refresh for the bot worker is whatever the existing customer save path already does; support adds none and removes none.

## Tests

* `tests/unit/test_dash_support.py` - route classification, owner identity, consent/session rules (no DB).
* `tests/integration/test_support_access_postgres.py` and `..._e2e_postgres.py` - need `CLONE_TEST_DSN` (a disposable Postgres): store rules, plus every scenario end to end for the main bot and a clone.
* `tests/frontend/support_mode_smoke.js` - banner, exit, revocation, fences (jsdom).

# path: config.py

import os
from dotenv import load_dotenv

load_dotenv()

# Database — force every legacy os.getenv("DATABASE_URL") reader to use this config value too.
# This is set BEFORE owner_env.bootstrap() so the bootstrap cannot connect to Railway's old URL.
DATABASE_URL = "postgresql://postgres.rinmreaigwbnqrxwxjdg:h41CyAr6uT4B8xaI@aws-2-us-east-1.pooler.supabase.com:6543/postgres"
os.environ["DATABASE_URL"] = DATABASE_URL

# Shared settings saved through the owner's DM form (/admin envsetup) live in the database. Copy them into the
# environment HERE, before anything below reads it, so every process (main bot, clone manager, API, clones) gets them.
# Never raises; on any problem the Railway values are used. See modules/owner_env.py.
try:
    from modules import owner_env as _owner_env
    _owner_env.bootstrap()
except Exception:  # pragma: no cover - must never stop a bot from starting
    pass

# Shared API service URL. modules.owner_env.bootstrap() above loads env:PUBLIC_BASE_URL
# from bot_global_settings before this value is read. The fallback is only for a fresh DB
# or a temporary database outage; all running services use the same saved URL after restart.
_API_URL = "https://web-production-2eff8528.up.railway.app"
# Addresses that no longer serve anything. A copy left in bot_global_settings or a Railway variable is ignored,
# because it breaks Discord sign-in and the owner can't sign in to the dashboard to change it.
_RETIRED_API_URLS = ("dashboard-api-production-03bd3204.up.railway.app", "dashboard-api-production-480b6183.up.railway.app")
# The API service publishes its own address (modules/api_url.py); the line above is only the fallback.
from modules import api_url as _api_url_finder
_API_URL = _api_url_finder.resolve(DATABASE_URL, _API_URL)   # follows the API service if its address changes
PUBLIC_BASE_URL = _API_URL
os.environ["PUBLIC_BASE_URL"] = PUBLIC_BASE_URL
# Same guard for the data gateway: a retired address answers 404 and every read falls back to the database.
# Unset stays unset (gateway off).
if any(h in os.getenv("GATEWAY_URL", "").lower() for h in _RETIRED_API_URLS):
    os.environ["GATEWAY_URL"] = _API_URL
_PUBLIC_BASE = PUBLIC_BASE_URL

# Stable, host-independent address = the GitHub Pages redirector (redirector/).
# Set STABLE_BASE_URL (e.g. https://<user>.github.io/PRIME-BOT) once you've registered
# the /oauth/... URLs with Discord/Google; blank keeps the old backend-host behaviour.
def _clean_base_url(raw: str, name: str = "STABLE_BASE_URL") -> str:
    """Trim whitespace/quotes/trailing slashes; return "" (and say so once) unless the result is a plain
    https://host[/path] URL. A pasted value with a missing scheme, a stray quote or a space is exactly what makes
    Discord answer "not a well formed URL", so it is dropped here instead of being sent to Discord."""
    value = (raw or "").strip().strip("\"'").strip().rstrip("/")
    if not value:
        return ""
    from urllib.parse import urlparse
    parts = urlparse(value)
    if parts.scheme != "https" or not parts.netloc or any(c in value for c in " \t\r\n\"'<>"):
        import logging
        logging.getLogger("config").warning("%s=%r is not a well-formed https URL; ignoring it", name, raw)
        return ""
    return value


STABLE_BASE_URL = _clean_base_url(os.getenv("STABLE_BASE_URL", ""))

# Bot Configuration
BOT_TOKEN = os.getenv("SINOBANED2_BOT_TOKEN", "your_token_here")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))  # 0 = unset (matches current Railway value)

# Public-facing name/URL of the server directory site (app/servers/...).
# Same env-var name and fallback the frontend already uses (see
# app/servers/[guildId]/page.tsx, app/sitemap.ts, etc.) so both sides stay
# in sync without needing two separate settings. Used by discord_bot/cogs/
# invites.py to mention the site by name when a join is attributed to a
# listing's tracked invite link (see check_ref_conversion in database.py
# for the matching web-side conversion tracking).
# Hardcoded (was SITE_NAME env var) — just a display name, not secret/per-env.
SITE_NAME = "PRIME-BOT"
SITE_URL = os.getenv("NEXT_PUBLIC_SITE_URL", "https://prime-bot.example.com")

# Shared secret that protects the cron-triggered endpoints (api/cron_autopost.py,
# api/cron_broadcast.py) from being called by anyone but your scheduler. Sent by
# the caller either as header "Authorization: Bearer <CRON_SECRET>" (Vercel Cron
# does this automatically when this env var is set) or as query param ?secret=.
CRON_SECRET = os.getenv("CRON_SECRET", "")

# Temporary data directory (only for ephemeral cache, NOT production data)
# All persistent data MUST go to DATABASE_URL (Postgres)
DATA_DIR = os.getenv("DATA_DIR", "/tmp/data")

# Database — must be a Postgres connection string (Supabase, Neon, or Railway Postgres).
# SQLite is NOT usable here: this bot runs in a serverless/ephemeral container with
# no writable, persistent disk.
# Temporary, for starting on an empty database: nothing automatic is sent or created (modules/quiet_rebuild.py).
# OFF by default; set QUIET_REBUILD=1 on the host to turn it on.
QUIET_REBUILD = os.getenv("QUIET_REBUILD", "0").strip().lower() in ("1", "true", "yes", "on")


# API Configuration
ANILIST_ENDPOINT = "https://graphql.anilist.co"
JIKAN_ENDPOINT = "https://api.jikan.moe/v4"

# Payment Configuration
# PAYSTACK_SECRET_KEY / PAYSTACK_PUBLIC_KEY are live: read at call time by __getattr__ at the bottom of this file.
CLONE_BOT_FEE_GHS = 50  # 50 GHS in pesewas = 5000

# --- Shared AI Chat / Download paywall ---------------------------------------
# Both "🤖 AI Chat" and "⬇️ Download" give every user UTILITY_FREE_USES free
# goes each (tracked separately per feature), then ONE 25 GHS / 2-month
# subscription unlocks BOTH features together (handlers/utility_paywall.py).
UTILITY_FREE_USES = 2
UTILITY_SUB_FEE_GHS = 25
UTILITY_SUB_DAYS = 60  # ~2 months

# --- yt-dlp media download (modules/external_apis.py) ------------------
# Optional path to a Netscape-format cookies.txt file. Several extractors
# (YouTube especially) increasingly require a signed-in session to avoid
# "Sign in to confirm you're not a bot" / age-restriction errors — without
# this, a large fraction of otherwise-valid links will fail. Leave unset to
# download cookie-free (works for many non-YouTube sources, and for some
# YouTube videos, but expect intermittent bot-check failures on YouTube).
#
# Two ways to provide it:
#   1. YTDLP_COOKIES_FILE — direct path to a cookies.txt already present on
#      disk. Only useful on a host with a persistent/mounted filesystem;
#      Railway's default filesystem is ephemeral and wiped on every
#      redeploy, so this alone won't survive there.
#   2. YTDLP_COOKIES_B64 — the cookies.txt file, base64-encoded, stored
#      directly as an env var (Railway env vars persist across deploys even
#      though the filesystem doesn't). If set, it's decoded to disk once at
#      startup below and YTDLP_COOKIES_FILE is set automatically to that
#      path — you don't need to set both.
#
# Export cookies.txt from a real, logged-in browser session (e.g. via a
# "Get cookies.txt LOCALLY" browser extension). Treat this file/value like a
# password — it's a live login session for whatever account exported it —
# and never commit it to source control.
YTDLP_COOKIES_FILE = os.getenv("YTDLP_COOKIES_FILE", "")

_ytdlp_cookies_b64 = os.getenv("YTDLP_COOKIES_B64", "")
if _ytdlp_cookies_b64 and not YTDLP_COOKIES_FILE:
    import base64

    _cookies_decode_path = os.path.join(DATA_DIR, "ytdlp_cookies.txt")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        _decoded = base64.b64decode(_ytdlp_cookies_b64, validate=True)
        with open(_cookies_decode_path, "wb") as _f:
            _f.write(_decoded)
        YTDLP_COOKIES_FILE = _cookies_decode_path
        # Confirms on every boot whether the cookies file actually made it
        # to disk — there was previously NO success-path log here, so a
        # silently-broken decode (bad paste, wrong var, stripped padding)
        # looked identical to "everything's fine" in the deploy logs.
        # Printed (not logger.info) since this module runs at import time,
        # before discord_bot's logging.basicConfig has configured handlers.
        print(f"[config] YTDLP_COOKIES_B64 decoded OK -> {_cookies_decode_path} ({len(_decoded)} bytes)")
    except Exception as _e:
        # Don't crash bot startup over this — download just falls back to
        # cookie-free.
        print(f"[config] Failed to decode YTDLP_COOKIES_B64: {_e}")
elif _ytdlp_cookies_b64 and YTDLP_COOKIES_FILE:
    print("[config] Both YTDLP_COOKIES_FILE and YTDLP_COOKIES_B64 are set — using YTDLP_COOKIES_FILE as-is, B64 ignored.")
elif not _ytdlp_cookies_b64 and not YTDLP_COOKIES_FILE:
    print("[config] No YTDLP_COOKIES_FILE / YTDLP_COOKIES_B64 set — yt-dlp will run cookie-free (expect YouTube bot-check failures).")


# Discord premium groups are configured per-guild via /premium admin
# commands and stored in the database (discord_premium_groups table) —
# nothing here needs a fixed fee/invite-link/chat-id env var anymore.

# --- AI Store (discord_bot/cogs/ai_store.py) ---------------------------------
# Buyers spend credits (bought with GHS via Paystack) to chat with Claude,
# GPT, or Gemini — powered by the PLATFORM'S OWN API keys (ANTHROPIC_API_KEY /
# OPENAI_API_KEY / GEMINI_API_KEY env vars), never a buyer's or seller's
# personal subscription. Sellers list "personas" (name + system prompt) for
# visibility/placement; the underlying AI calls always run on the platform's
# key. No revenue share — sellers get exposure/traffic, not a cut of spend.
AI_STORE_CREDIT_RATE_PER_GHS = 20  # buyers get 20 credits per 1 GHS spent
AI_STORE_FEATURED_FEE_GHS = 30  # 30-day featured placement boost
AI_STORE_TOP_FEE_GHS = 80  # 30-day top-of-store placement boost
AI_STORE_MIN_TOPUP_GHS = 5

# --- Discord port (discord_bot/) ----------------------------------------------
# Reuses database.py/payments.py as-is. Unlike the Telegram bot's single
# global Premium Group, the Discord port supports any number of
# independently-priced premium groups per guild — see database.py's
# discord_premium_groups table and discord_bot/cogs/premium.py's
# /createpremium — that's why has_paid()/log_payment() calls from
# discord_bot/ always pass guild_id + group_id explicitly, unlike the
# Telegram call sites above.
#
# It also supports clone owners running their own separate Discord bot
# (their own token, their own gateway process, their own premium groups) —
# see discord_clone_service.py, discord_bot/clone_manager.py, and
# discord_bot/cogs/clone_admin.py's /registerclone.
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")

# Optional: restrict slash-command sync to one guild for instant propagation
# during development. Leave blank for global sync (can take up to 1hr to
# propagate on Discord's side, but works across every guild the bot is in,
# and is required for DM-invokable commands like /admin broadcast send to work at all).
# Was an env var; hardcoded OFF (empty) for production — dev-guild-only sync
# was silently limiting all new slash commands to guild 1534576875983339621
# and breaking DM commands. Set to 1534576875983339621 locally if you need
# fast iteration while developing, but never leave it set in production.
DISCORD_DEV_GUILD_ID = 0
# Private channel (in the support server, the same for every bot) where Developer-mode exports are stored ENCRYPTED.
DEV_STORAGE_CHANNEL_ID = int(os.getenv("DEV_STORAGE_CHANNEL_ID", "1541141079913660446") or 0)

# Base URL of the Next.js site (app/ dir) this repo also deploys — used to
# build the /automod dashboard link. Defaults to the marketing site's own
# domain convention; override if the dashboard is deployed separately.
# Public marketing website (website/ dir, Cloudflare Pages) and the YouTube setup walkthrough.
# Shown as masked links in the join DM and on the /manual page. Change WEBSITE_URL once a custom domain is live.
WEBSITE_URL = os.getenv("WEBSITE_URL", "https://prime-bot-site.pages.dev").rstrip("/")
# Canonical public global XP leaderboard page (website/leaderboard/). Level-up announcements link here; no network call is made to build it.
GLOBAL_LEADERBOARD_URL = f"{WEBSITE_URL}/leaderboard/"
TRANSFER_FAQ_URL = f"{WEBSITE_URL}/transfer-faq/"
# Version of the Terms a visitor must accept before the website leaderboard shows data. MUST equal the effective date on website/terms/ (YYYY-MM-DD);
# bump it when the Terms change and everyone is asked to accept again (tests/unit/test_leaderboard_gate.py checks it matches the page).
LEADERBOARD_TERMS_VERSION = "2026-12-10"
SETUP_VIDEO_URL = os.getenv("SETUP_VIDEO_URL", "https://youtu.be/aleJjsJdJxI")

DASHBOARD_BASE_URL = os.getenv("DASHBOARD_BASE_URL", "https://prime-bot-sigma.vercel.app").rstrip("/")

# Separate, explicitly-whitelisted base for the /unlock page ONLY, used
# when that page is hosted standalone on GitHub Pages instead of living
# inside the main Next.js dashboard. discord_login_oauth.py checks
# return_to against this (in addition to its normal relative-path check)
# so the OAuth callback can redirect back to GitHub Pages for /unlock
# without turning return_to into a general open redirect to anywhere the
# caller names. Leave blank to disable (return_to is then only ever
# treated as relative to DASHBOARD_BASE_URL, same as before this existed).
UNLOCK_PAGES_BASE_URL = os.getenv("UNLOCK_PAGES_BASE_URL", "")

# --- Discover Players: category cap upgrade tiers -----------------------
# (member_cap_from, member_cap_to, price_usd) — checked in order, so the
# first tier whose member_cap_from matches the category's current cap is
# the one offered. USD is the base price; utils/currency.py converts to
# the payer's currency (from /currency set, or a Discord-locale guess)
# live at checkout time via convert_from_usd — no more hardcoded GHS here.
DISCOVER_CAP_TIERS = [
    (15, 65, 5),
    (65, 200, 5),
]

# --- Discover Players: Discord OAuth2 (click-to-join invite links) ------
# Separate application registration from the bot's own token — this is a
# standard OAuth2 "Authorization Code" web flow (identify scope only, no
# bot scope), used solely to learn who clicked an invite link so
# the Discord login flow can identify them. Get these from the
# same Discord Developer Portal application as the bot, under OAuth2.
# Read from this file ONLY (like PUBLIC_BASE_URL): the DISCORD_OAUTH_CLIENT_ID / *_REDIRECT_URI variables on Railway are
# deliberately ignored, so a mistyped value there can no longer break "Sign in with Discord" ("not a well formed URL").
# The client ID is the public application ID. The SECRET is the one exception: it must never be committed, so it is
# still read from the environment (trimmed, because pasted secrets often carry a trailing space or newline).
DISCORD_OAUTH_CLIENT_ID = "1534579332528472246"
DISCORD_OAUTH_CLIENT_SECRET = os.getenv("DISCORD_OAUTH_CLIENT_SECRET", "").strip()
# Redirect URI for /bump bot's ownership-verification flow (see
# api/bump_oauth.py). Discord requires each redirect URI used by an OAuth
# app to be registered individually in the Developer Portal — same
# application, same client id/secret.
BUMP_OAUTH_REDIRECT_URI = f"{_PUBLIC_BASE}/api/bump_oauth"

# Redirect URI for "Sign in with Discord" on the landing page (see
# api/discord_login_oauth.py). Same Developer Portal application/client id/
# secret as the three above, plus this scope needs "identify guilds" (not
# just "identify") — add both to the redirect URI's scope list in the
# Developer Portal if Discord complains about an invalid scope.
DISCORD_LOGIN_OAUTH_REDIRECT_URI = (
    f"{STABLE_BASE_URL}/oauth/discord-login/" if STABLE_BASE_URL
    else f"{_PUBLIC_BASE}/api/discord_login_oauth"
)


# --- Discord clone registration fee ------------------------------------------
# /registerclone (discord_bot/cogs/clone_admin.py) charges this fee before a
# submitted token is turned into a running clone — mirrors CLONE_BOT_FEE_GHS
# above for the Telegram flow, kept separate since the two aren't required to
# move together. Every DISCORD_CLONE_FREE_EVERY_NTH clone an owner registers
# is free (e.g. 3 -> their 3rd, 6th, 9th... clone skips payment); set to 0 to
# disable the free-clone perk entirely.
DISCORD_CLONE_FEE_GHS = 101  # unused — kept only so nothing else importing it breaks; see below
# Real price for "CLONE ACTIVATION FEE" on Selar (selar.com/274bo7m038,
# unlisted/live) — $10 flat, not DISCORD_CLONE_FEE_GHS above. Registering a
# clone always goes through the manual/Selar path (clone_admin.py's
# register_clone_token has no automatic-Paystack branch for this one, unlike
# monetization), so this is the only price that's actually ever charged.
DISCORD_CLONE_ACTIVATION_FEE_USD = 10

# Media Connect subscription (Jellyfin/Plex/Google Drive movie-search
# feature) — priced at $2/month. GHS conversion is approximate and drifts
# with FX rates; check current USD->GHS rate periodically and adjust.
MEDIA_CONNECT_FEE_GHS = 30
DISCORD_CLONE_FREE_EVERY_NTH = 3

# Premium welcome-card pack (discord_bot/views_card_pack.py, welcome.py's
# /welcome buypack): one-time, whole-guild unlock for the extra template
# themes in modules/welcome_card.py's PREMIUM_THEMES (any admin can pay,
# unlocks it for every future join, not per-user).
# USD is the base price — utils/currency.py converts to the payer's
# currency (from /currency set, or a Discord-locale guess) live at
# checkout time via convert_from_usd/usd_to_minor_units, same pattern as
# config.DISCOVER_CAP_TIERS. No more hardcoded GHS here.
WELCOME_CARD_PACK_FEE_USD = 3.99

# Anime feed personal upgrade: a monthly SUBSCRIPTION (product "anime_plus" in modules/user_subs.py). Price in USD per month; Paystack
# (Ghana) converts it to GHS at checkout, Gumroad (everyone else) is a membership. Price confirmed by the owner at $3/month (override with
# ANIME_PLUS_FEE_USD); the Paystack plan and the Gumroad membership are created from it (see paystack_autocreate / gumroad_autocreate).
ANIME_PLUS_FEE_USD = float(os.getenv("ANIME_PLUS_FEE_USD", "3"))
ANIME_PLUS_PRODUCT_NAME = "Anime Feed Upgrade - Monthly"
ANIME_PLUS_PRODUCT_DESCRIPTION = "Follow up to 50 anime, DM alerts and quiet hours, in any server. Renews monthly, cancel any time."

# Ultra pack: on top of the premium card pack's fixed artist themes above,
# this unlocks /welcome custombg — a guild can point the welcome card's
# background at their OWN png/jpeg (hosted anywhere with a direct image
# URL). Same one-time, whole-guild unlock pattern as the card pack, just a
# separate flag/price so a guild can own one without the other. Priced
# as a low-cost add-on for arbitrary custom branding, not a fixed
# preset look.
ULTRA_PACK_FEE_USD = 2.99      # gumroad_autocreate.sync_ultra_price() pushes this to the Gumroad product
# Keep the previous minimum temporarily so checkouts started before the Gumroad repricing can still complete.
# Remove this compatibility price after any pending old-price checkouts have expired.
ULTRA_PACK_LEGACY_FEE_USD = 1.99

# Fallback image-hosting channel ID for the ultra pack's upload option
# (/welcome custombg's `image` attachment param) — an admin can upload a
# png/jpeg directly instead of pasting a URL, and the bot re-posts it to
# this channel (in the owner's own support server) so the message's
# attachment doubles as free image hosting for the welcome card. Normally
# set at runtime via the owner-only /admin hostingchannel command (persisted in
# the bot_global_settings DB table), which takes priority over this env
# var — this is just a bootstrap default so the feature works before that
# command has ever been run. Set to 0 to require /admin hostingchannel.
# Default = the shared hosting channel in the support server; the main bot and EVERY clone use the same one.
# A bot that can't reach the owner's /admin hostingchannel setting falls back to this (modules/image_host.py).
IMAGE_HOST_CHANNEL_ID = int(os.getenv("IMAGE_HOST_CHANNEL_ID", "1541141079913660446") or "0")

# Comma-separated Discord user IDs that bypass the /registerclone payment gate
# entirely, same as ADMIN_ID does for the Telegram flow's owner bypass. The
# main bot's ADMIN_ID is NOT automatically included here — Telegram and
# Discord user IDs are different ID spaces, so add yours explicitly if you
# want the bypass on Discord too.
# Hardcoded (was DISCORD_CLONE_ADMIN_IDS env var) — not a secret, just your Discord user ID.
DISCORD_CLONE_ADMIN_IDS = {1534574875274903562}

# ─────────────────────────────────────────────────────────────────────
# Payment routing
# ─────────────────────────────────────────────────────────────────────
# How paid features are routed (changeable live with /admin payments mode).
# "split" (default) = buyer picks Ghana (Paystack) or International
# (Gumroad). "auto" = Paystack/Stripe only. "gumroad" = Gumroad only.
# A legacy "manual" value is treated as "split".
PAYMENT_MODE = os.getenv("PAYMENT_MODE", "split").strip().lower()

# Gumroad (payment mode "gumroad": automatic confirmation via Ping webhook —
# see gumroad_payments.py). Product links/ids created by
# scripts/gumroad_create_products.py.
# GUMROAD_WEBHOOK_SECRET / GUMROAD_ACCESS_TOKEN are live too (see __getattr__ at the bottom).
GUMROAD_PRODUCT_LINKS = {
    "welcome_card_pack": "https://boardmaster87.gumroad.com/l/xpoyf",
    "ultra_welcome_pack": "https://boardmaster87.gumroad.com/l/gegyeh",
    "custom_role": "https://boardmaster87.gumroad.com/l/bohzp",
    "music_pro": "https://boardmaster87.gumroad.com/l/rwfgr",
    "discord_clone": "https://boardmaster87.gumroad.com/l/xflgg",
    "discord_clone_monetization": "https://boardmaster87.gumroad.com/l/qvnjx",
    "xp_boost": "https://boardmaster87.gumroad.com/l/nmgkns",
    # XP boost bundles — create each as its own one-time Gumroad product at
    # the price in XP_BOOST_BUNDLES below, then paste the link/id here or set
    # the env vars. A bundle is only offered in the Boost XP picker once its
    # link is set, so nothing changes for buyers until then.
    "xp_boost_3": os.getenv("GUMROAD_XP_BOOST_3_LINK", "https://boardmaster87.gumroad.com/l/gdnxf"),
    "xp_boost_5": os.getenv("GUMROAD_XP_BOOST_5_LINK", "https://boardmaster87.gumroad.com/l/bubsuj"),
    "xp_server_boost": "https://boardmaster87.gumroad.com/l/slwtmv",
    "xp_server_boost_month": "https://boardmaster87.gumroad.com/l/abnbyt",
    # Premium is a Gumroad MEMBERSHIP ($5.99/month) created by hand in the
    # Gumroad dashboard (the API can't create memberships) — paste its link
    # / product id via these env vars (or edit here) once it exists.
    "premium": os.getenv("GUMROAD_PREMIUM_LINK", "https://boardmaster87.gumroad.com/l/naceb"),
    # Yearly / Lifetime Premium are one-time products. Leave these empty: the bot
    # auto-creates (or adopts by name) them via gumroad_autocreate.py. Set the env
    # vars only to force a specific product.
    "premium_yearly": os.getenv("GUMROAD_PREMIUM_YEARLY_LINK", ""),
    "premium_ten_year": os.getenv("GUMROAD_PREMIUM_TEN_YEAR_LINK", ""),
    "premium_lifetime": os.getenv("GUMROAD_PREMIUM_LIFETIME_LINK", ""),
    # Premium Plus: leave empty. The bot adopts them by name, creates the yearly one-time product itself, and DMs
    # the owner once with the exact name/price when Gumroad won't let it create the monthly membership.
    "premium_plus": os.getenv("GUMROAD_PREMIUM_PLUS_LINK", ""),
    "premium_plus_yearly": os.getenv("GUMROAD_PREMIUM_PLUS_YEARLY_LINK", ""),
    # Hardcore roast — per-battle activation ($1). Create this product in
    # the Gumroad dashboard (one-time, $1) and paste its link/id here or
    # set GUMROAD_HARDCORE_ROAST_LINK / GUMROAD_HARDCORE_ROAST_ID env vars.
    "hardcore_roast": os.getenv("GUMROAD_HARDCORE_ROAST_LINK", ""),
    # Ad placement — sponsored ad slot, PWYW with a minimum (AD_PLACEMENT_FEE_USD
    # below). Create this product in the Gumroad dashboard (pay-what-you-want,
    # min $2 — keep it in step with AD_PLACEMENT_FEE_USD) and paste its link/id here or set GUMROAD_AD_PLACEMENT_LINK /
    # GUMROAD_AD_PLACEMENT_ID env vars.
    "ad_placement": os.getenv("GUMROAD_AD_PLACEMENT_LINK", "https://boardmaster87.gumroad.com/l/tfrgcw"),
    # Per-user plans (member dashboard). Each is a Gumroad MEMBERSHIP created by hand in the Gumroad
    # dashboard. Empty until set, so checkout refuses to start rather than selling something that
    # can't be matched (see modules/user_subs.py for prices and periods).
    "card_plan": os.getenv("GUMROAD_CARD_PLAN_LINK", ""),
    # Level Pass ($1.99 one-time): leave empty, the bot auto-creates (or adopts by name) it via gumroad_autocreate.py.
    "level_pass": os.getenv("GUMROAD_LEVEL_PASS_LINK", ""),
    # Build Your Own Bot ($20 one-time, see modules/bot_builder.py): leave empty, the bot auto-creates (or adopts by name) it.
    "bot_builder": os.getenv("GUMROAD_BOT_BUILDER_LINK", ""),
    "dev_monthly": os.getenv("GUMROAD_DEV_MONTHLY_LINK", ""),
    "dev_yearly": os.getenv("GUMROAD_DEV_YEARLY_LINK", ""),
    "anime_plus": os.getenv("GUMROAD_ANIME_PLUS_LINK", ""),
}
GUMROAD_PRODUCT_IDS = {
    "welcome_card_pack": "dE2cyP0dOzPPAqn2wZerqw==",
    "ultra_welcome_pack": "0wS7tdMhBIxxswcgweeYHA==",
    "custom_role": "o-dkVnx9ma7zWk3e4WxdmQ==",
    "music_pro": "xf3P6Qcg5SO-lPMCUkfjqw==",
    "discord_clone": "QkcS5nOux44_S7E6dAJzMA==",
    "discord_clone_monetization": "KMgdTObX25DHkJ2lXgxyHQ==",
    "xp_boost": "da0vEe8BMQWcxPSAJG5Jzg==",
    "xp_boost_3": os.getenv("GUMROAD_XP_BOOST_3_ID", ""),
    "xp_boost_5": os.getenv("GUMROAD_XP_BOOST_5_ID", ""),
    "xp_server_boost": "Wnvy9M0rXGlqZwVjUltlRQ==",
    "xp_server_boost_month": "Otjay_g0whBiQhfwXCnJIQ==",
    "premium": os.getenv("GUMROAD_PREMIUM_PRODUCT_ID", ""),
    "premium_yearly": os.getenv("GUMROAD_PREMIUM_YEARLY_ID", ""),
    "premium_ten_year": os.getenv("GUMROAD_PREMIUM_TEN_YEAR_ID", ""),
    "premium_lifetime": os.getenv("GUMROAD_PREMIUM_LIFETIME_ID", ""),
    "premium_plus": os.getenv("GUMROAD_PREMIUM_PLUS_ID", ""),
    "premium_plus_yearly": os.getenv("GUMROAD_PREMIUM_PLUS_YEARLY_ID", ""),
    "hardcore_roast": os.getenv("GUMROAD_HARDCORE_ROAST_ID", ""),
    "ad_placement": os.getenv("GUMROAD_AD_PLACEMENT_ID", ""),
    "card_plan": os.getenv("GUMROAD_CARD_PLAN_ID", ""),
    "level_pass": os.getenv("GUMROAD_LEVEL_PASS_ID", ""),
    "bot_builder": os.getenv("GUMROAD_BOT_BUILDER_ID", ""),
    "dev_monthly": os.getenv("GUMROAD_DEV_MONTHLY_ID", ""),
    "dev_yearly": os.getenv("GUMROAD_DEV_YEARLY_ID", ""),
    "anime_plus": os.getenv("GUMROAD_ANIME_PLUS_ID", ""),
}
# Paystack recurring plan codes (PLN_...) for the per-user plans, created in the Paystack dashboard.
# Empty = the Ghana checkout for that plan is unavailable (fails closed, never a one-off charge).
USER_PLAN_PAYSTACK_CODES = {
    "card_plan": os.getenv("PAYSTACK_PLAN_CARD_PLAN", "").strip(),
    "dev_monthly": os.getenv("PAYSTACK_PLAN_DEV_MONTHLY", "").strip(),
    "dev_yearly": os.getenv("PAYSTACK_PLAN_DEV_YEARLY", "").strip(),
    "anime_plus": os.getenv("PAYSTACK_PLAN_ANIME_PLUS", "").strip(),
}

# Minimum price for a sponsored ad placement (1 week). Advertisers can name
# a higher budget for more visibility; anything below this is rejected both
# at submission (/ad submit) and at the Gumroad ping (underpaid check).
AD_PLACEMENT_FEE_USD = float(os.getenv("AD_PLACEMENT_FEE_USD", "2"))

# ─────────────────────────────────────────────────────────────────────
# Premium: $5.99/month PER SERVER (or yearly / lifetime, below), unlocks every current and future package
# (welcome card pack, ultra welcome pack, custom roles, Music Pro, ...).
# Deliberately NOT included: Discord Clone activation / clone monetization
# (they cost real hosting) and the temporary XP boosts (consumables).
# Gumroad = auto-renewing membership; Paystack (Ghana) = 30 days per
# payment, renewed by paying again. PREMIUM_SUB_DAYS is the access window
# granted per Gumroad renewal charge — a bit over a month so months with
# 31 days never cause a gap. PREMIUM_GRACE_DAYS (now 0, no grace) used to keep features on briefly
# after expiry so a slow renewal doesn't cut anyone off mid-payment.
# ─────────────────────────────────────────────────────────────────────
PREMIUM_FEE_USD = 5.99
# Old monthly price. Gumroad memberships and checkouts at this amount are still accepted (existing members keep renewing, and
# nobody is locked out while the Gumroad product still shows the old price). Delete once the Gumroad product is $5.99.
PREMIUM_LEGACY_FEE_USD = 2.99

# Minimum XP level a member needs before they can hold a clan-chief seat
# (top-5 on the XP leaderboard is necessary but no longer sufficient).
CHIEF_MIN_LEVEL = 3

# Buying a Chief Seat with coins (modules/card_chief.py). A purchase is a time-limited LEASE: while it runs, the XP
# leaderboard recompute leaves the seat alone; afterwards the seat returns to the normal top-5 rules. A buyer can renew
# but never hold more than CHIEF_SEAT_MAX_LEASE_DAYS from today, so a seat can't be bought out for good.
# Prices are per seat rank (seat 1 first). Per-server tuning will move into XP Options.
CHIEF_SEAT_PURCHASE_ENABLED = os.getenv("CHIEF_SEAT_PURCHASE_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")
CHIEF_SEAT_PRICES = (50_000, 40_000, 30_000, 22_000, 15_000)
CHIEF_SEAT_LEASE_DAYS = 7
CHIEF_SEAT_MAX_LEASE_DAYS = 28

# Shown on every payment screen.
PAYMENT_SUPPORT_LINE = "❤️ Your payment helps keep this bot alive."
PREMIUM_DAYS = 30
PREMIUM_SUB_DAYS = 33
PREMIUM_GRACE_DAYS = 0   # no grace: Premium ends exactly at expires_at
PREMIUM_REMINDER_DAYS = 3
PREMIUM_WINBACK_ENABLED = os.getenv("PREMIUM_WINBACK_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")   # one-time "Premium ended" DM

# Longer Premium plans (one-time payments, per server, same perks as monthly).
# Yearly = $49 (about 32% off 12 x the $5.99 monthly price). Lifetime is stored as a
# far-future expiry (100 years), so no schema change and reminders never fire.
PREMIUM_YEARLY_FEE_USD = 49
PREMIUM_YEARLY_LEGACY_FEE_USD = 15   # checkouts opened, or Gumroad still charging, the old price still unlock
PREMIUM_YEARLY_DAYS = 365
PREMIUM_TEN_YEAR_FEE_USD = 45
PREMIUM_TEN_YEAR_DAYS = 3650
# PREMIUM_LIFETIME_FEE_USD is computed (Christmas offer): see __getattr__ and modules/christmas_offer.py
PREMIUM_LIFETIME_DAYS = 36500
PREMIUM_LIFETIME_THRESHOLD_DAYS = 365 * 50  # expiry further out than this == lifetime

# Premium Plus: the upper per-server tier. Everything in Premium, plus the features that cost real money to run
# (AI chat, AI image scam checks). Monthly (Gumroad membership / Paystack 30 days per payment) and Yearly
# (one-time). No lifetime on purpose: it carries ongoing AI costs. Buying Plus also keeps Premium active for the
# same period (database.activate_guild_plus), so nothing that checks Premium needs to know about Plus.
PREMIUM_PLUS_FEE_USD = 9.99
PREMIUM_PLUS_LEGACY_FEE_USD = 6.99   # existing members keep renewing at what they signed up for
# Free Premium trial: SWITCHED OFF (owner decision, Dec 2026). The PREMIUM_TRIAL_ENABLED environment variable is deliberately
# ignored so a leftover value on Railway cannot turn it back on; to bring the trial back, change this line. When it was on: one per server, ever, started from the Premium screen by someone with Manage Server. It is a
# normal Premium row flagged is_trial (database.start_guild_premium_trial), so nothing else needs to know about it.
PREMIUM_TRIAL_ENABLED = False
PREMIUM_TRIAL_DAYS = int(os.getenv("PREMIUM_TRIAL_DAYS", "7"))
PREMIUM_PLUS_YEARLY_FEE_USD = 89
PREMIUM_PLUS_YEARLY_LEGACY_FEE_USD = 59   # exact old amount still unlocks
PREMIUM_PLUS_YEARLY_DAYS = 365
# Plus limits (Premium / free values live next to the features: ai_features.REPLY_CAP_*, scam_vision.*_DAILY).
PREMIUM_PLUS_REPLY_CAP = 100                 # AI chats per person per day in the server (Premium 30, free 6)
PREMIUM_PLUS_SCAM_VISION_DAILY = 100         # Scam Shield AI image checks per server per day (Premium 20, free 5)
PREMIUM_PLUS_SCAM_OPENAI_DAILY = 10          # backup-scan checks per server per day (Premium 3, free 1)


# Custom Role perk (discord_bot/cogs/custom_role.py's /customrole wizard):
# one-time, per-user unlock — buyer pays once, then can (re)style a
# personal role (name/font/color/icon) forever via the wizard, same
# "pay once, self-serve forever" shape as welcome_card_pack/ultra_welcome_pack
# but scoped to one buyer instead of the whole guild. See the design
# rationale in that cog's module docstring for why this price sits between
# ULTRA_PACK_FEE_USD and WELCOME_CARD_PACK_FEE_USD.
CUSTOM_ROLE_FEE_USD = 2.99
# One-time price for a server to keep using a clone that has moved to a new bot.
KEEP_CLONE_FEE_USD = 10.00
# Why servers are asked to move. Shown on the transfer notice, the website FAQ and by the bot's AI: keep them saying the same.
TRANSFER_REASON = "We're bringing everything onto one bot, so fixes and new features only ship once and help is quicker."

# Per-user paid XP boost (discord_bot/cogs/leveling.py's "⚡ Boost XP"
# button — see leveling-boost-build-prompt.md §2): 2x XP for 7 days, flat
# impulse-buy price. Per-user AND per-guild (buying it in one server never
# boosts XP in another) — see database/migrations/013_xp_boost.sql's
# discord_xp_boosts table.
XP_BOOST_FEE_USD = 1

# Hardcore roast battle — per-activation charge. Challenger pays once to
# unlock a single battle in hardcore mode. Target must still consent via DM
# before the battle starts; if they decline the challenger is not refunded
# (they paid for the activation, not a guaranteed roast).
HARDCORE_ROAST_FEE_USD = 1.00
HARDCORE_ROAST_FEE_GHS = 15  # ~$1 in GHS
XP_BOOST_MULTIPLIER = 2.0
XP_BOOST_DURATION_DAYS = 14

# Level Pass: ONE one-time payment that replaces paying $1 for a boost and $2/month for the card designer.
# It grants the custom level-up card (colours, background, logo) for LEVEL_PASS_CARD_DAYS days AND one XP boost
# (XP_BOOST_MULTIPLIER x for XP_BOOST_DURATION_DAYS days, in the server it was bought from).
LEVEL_PASS_FEE_USD = 1.99
# Disguild (the listing site) products, auto-created/adopted by gumroad_autocreate.py. Prices in USD; override with env vars before the bot first runs.
DISGUILD_BOOST_7D_FEE_USD = float(os.getenv("DISGUILD_BOOST_7D_FEE_USD", "2.99"))
DISGUILD_BOOST_30D_FEE_USD = float(os.getenv("DISGUILD_BOOST_30D_FEE_USD", "7"))
DISGUILD_DONATE_FEE_USD = float(os.getenv("DISGUILD_DONATE_FEE_USD", "3"))
LEVEL_PASS_CARD_DAYS = 45
LEVEL_CARD_TRIAL_ENABLED = False  # SWITCHED OFF (owner decision, Dec 2026): no new level-card trials; set True to bring it back
LEVEL_CARD_TRIAL_DAYS = 5          # free trial of the custom level-up card, once per member (like the welcome Customize Card trial)

# Top.gg vote boost. Every clone shares ONE Top.gg listing (the main bot's), so
# a vote boosts the voter in every server. Deliberately weaker/shorter than the
# paid XP_BOOST_* above; leveling.py applies max(paid, vote), never the product.
# TOPGG_WEBHOOK_SECRET is the v1 "whs_..." secret, or the v0 Authorization
# string — api/topgg_webhook.py accepts either. The vote link on the
# leaderboard stays hidden until TOPGG_BOT_ID (or TOPGG_VOTE_URL) is set.
# Optional: a free key from thecatapi.com raises the /cat rate limit. /cat works without it.
# CAT_API_KEY is live (see __getattr__ at the bottom).
TOPGG_WEBHOOK_SECRET = os.getenv("TOPGG_WEBHOOK_SECRET", "")
TOPGG_BOT_ID = os.getenv("TOPGG_BOT_ID", "1539561247299604610")  # public application ID
# Clone 1 (free Welcome Bot) application id used for the lock-notice invite; the Clone 1 database row wins when present.
FREE_BOT_APPLICATION_ID = os.getenv("FREE_BOT_APPLICATION_ID", "").strip() or None
TOPGG_VOTE_URL = os.getenv("TOPGG_VOTE_URL") or (
    f"https://top.gg/bot/{TOPGG_BOT_ID}/vote" if TOPGG_BOT_ID else ""
)
TOPGG_VOTE_MULTIPLIER = float(os.getenv("TOPGG_VOTE_MULTIPLIER", "1.5"))
TOPGG_VOTE_HOURS = float(os.getenv("TOPGG_VOTE_HOURS", "12"))

# Top.gg listing sync (discord_bot/cogs/topgg_stats.py) — MAIN bot only.
# TOPGG_TOKEN is the project token from the Top.gg dashboard (NOT the webhook
# secret); with it unset the cog does nothing. Never commit it.
# TOPGG_TOKEN is live (see __getattr__ at the bottom).
TOPGG_POST_INTERVAL_MINUTES = max(5.0, float(os.getenv("TOPGG_POST_INTERVAL_MINUTES", "30")))
# Top-level slash commands kept OFF the public Top.gg Commands tab.
TOPGG_HIDE_COMMANDS = {
    n.strip().lower() for n in os.getenv("TOPGG_HIDE_COMMANDS", "admin").split(",") if n.strip()
}

# Void Bots (voidbots.net) listing sync (discord_bot/cogs/voidbots_stats.py).
# VOIDBOTS_TOKEN is saved on the owner dashboard (or Railway), never commit it. Unset = cog does nothing.
# VOIDBOTS_TOKEN is live (see __getattr__ at the bottom).
VOIDBOTS_BOT_ID = os.getenv("VOIDBOTS_BOT_ID", "1539561247299604610")  # public application ID
VOIDBOTS_POST_INTERVAL_MINUTES = max(5.0, float(os.getenv("VOIDBOTS_POST_INTERVAL_MINUTES", "30")))

# DiscordThings (dsc.sh) listing sync (discord_bot/cogs/dthings_stats.py).
# DTHINGS_API_KEY is the API token from the dsc.sh dashboard — set it as an
# environment variable (Railway), never commit it. Unset = cog does nothing.
# DTHINGS_API_KEY is live (see __getattr__ at the bottom).
DTHINGS_BOT_ID = os.getenv("DTHINGS_BOT_ID", "1539561247299604610")  # public application ID
# Edit bot profile is unlocked per server once one of its admins has voted on DiscordThings.
# Verified with GET /bots/{id}/check-vote (needs the same API token as the stats sync).
# Set DTHINGS_VOTE_URL to the exact vote page; BOT_PROFILE_VOTE_GATE=0 turns the gate off.
BOT_PROFILE_VOTE_GATE = os.getenv("BOT_PROFILE_VOTE_GATE", "1").strip().lower() not in ("0", "false", "no", "off")
DTHINGS_VOTE_URL = os.getenv("DTHINGS_VOTE_URL") or f"https://discordthings.com/bot/{os.getenv('DTHINGS_BOT_ID', '1539561247299604610')}"
DTHINGS_POST_INTERVAL_MINUTES = max(30.0, float(os.getenv("DTHINGS_POST_INTERVAL_MINUTES", "30")))
DTHINGS_HIDE_COMMANDS = {
    n.strip().lower() for n in os.getenv("DTHINGS_HIDE_COMMANDS", "admin").split(",") if n.strip()
}

# XP boost bundles: N single boosts for a discounted price. Same multiplier as
# a single boost (XP_BOOST_MULTIPLIER) — a bundle only adds TIME (boosts x
# XP_BOOST_DURATION_DAYS), and stacks onto any boost time the member already
# has, so the multiplier never exceeds a single boost's and MAX_XP_MULTIPLIER
# is unaffected. Each bundle is its own Gumroad product / payment_type (a
# Gumroad product has one fixed price); the fixed 50c Gumroad fee is charged
# once per sale, which is why bundles keep a bigger share than $1 singles.
XP_BOOST_BUNDLES = {
    "xp_boost_3": {"fee_usd": 2.99, "boosts": 3, "label": "3-Pack"},
    "xp_boost_5": {"fee_usd": 3.99, "boosts": 5, "label": "5-Pack"},
}

# ─────────────────────────────────────────────────────────────────────────
# Boost Wallet — REMOVED. This used to be a flat, giftable XP credit
# (discord_xp_wallet, spent only by gifting it to another member as real
# XP). A purchasable, person-to-person-transferable balance is exactly the
# "credits that can be monetized, re-sold or converted to... digital goods
# or services or otherwise exit the virtual world" pattern several payment
# processors explicitly prohibit (Gumroad's Prohibited Products list,
# among others) — so the product itself is gone, not just its wiring.
# database.get_xp_wallet()/gift_wallet_xp() still exist as unreachable dead
# code (not deleted from that 10k+-line file to avoid a risky edit there),
# and the discord_xp_wallet table still exists with whatever balances were
# in it at removal time, but nothing sells into it or spends from it
# anymore. See discord_bot/cogs/_views_leveling_wallet.py's module
# docstring for the removal rationale in full.

# Server-wide boost — a temporary XP-RATE MULTIPLIER for every member in the
# guild (not a wallet credit — a flat XP amount doesn't mean much split
# across an unknown number of members, so this reuses the multiplier+
# duration shape instead, same tables/pattern as the per-user XP_BOOST_*
# constants above, just guild-scoped instead of user-scoped).
#
# Two tiers now, same "each tier is its own Selar product/payment_type"
# shape as XP_WALLET_TIERS above (see PAYMENT_URLS / payments_manual.py's
# _make_unlock_xp_server_boost_tier). The month tier is a genuine bulk
# discount, not a straight-line scale-up of the 24h tier's $/hour rate —
# a sustained 2.0x for 30 days would flood the leaderboard and make the
# 24h tier a bad deal by comparison, so it's priced lower (1.5x) instead
# of proportionally cheaper at the same multiplier:
#   24h:    $3  / 2.0x / 24h
#   1 month: $10 / 1.5x / 720h  (30 days)
XP_SERVER_BOOST_TIERS = {
    "xp_server_boost": {
        "fee_usd": 3, "multiplier": 2.0, "duration_hours": 24,
        "label": "24 Hours — 2.0x server XP",
    },
    "xp_server_boost_month": {
        "fee_usd": 10, "multiplier": 1.5, "duration_hours": 24 * 30,
        "label": "1 Month — 1.5x server XP",
    },
}

# 20 Unicode "font style" transformations for the custom-role wizard's name
# step (character substitution, not real fonts — renders in any Discord
# text field). key -> (Display Label, example). The wizard applies each
# style's mapping table (built from these examples) to whatever name the
# buyer types; "plain" (no entry needed here) is offered separately by the
# wizard itself.
CUSTOM_ROLE_FONT_STYLES = {
    "bold": ("Bold", "𝗦𝗮𝗺𝗽𝗹𝗲"),
    "italic": ("Italic", "𝑆𝑎𝑚𝑝𝑙𝑒"),
    "bold_italic": ("Bold Italic", "𝑺𝒂𝒎𝒑𝒍𝒆"),
    "serif": ("Serif", "𝑆𝑎𝑚𝑝𝑙𝑒"),
    "serif_bold": ("Serif Bold", "𝐒𝐚𝐦𝐩𝐥𝐞"),
    "serif_italic": ("Serif Italic", "𝑆𝑎𝑚𝑝𝑙𝑒"),
    "serif_bold_italic": ("Serif Bold Italic", "𝑺𝒂𝒎𝒑𝒍𝒆"),
    "sans": ("Sans Serif", "𝖲𝖺𝗆𝗉𝗅𝖾"),
    "sans_bold": ("Sans Bold", "𝗦𝗮𝗺𝗽𝗹𝗲"),
    "sans_italic": ("Sans Italic", "𝘚𝘢𝘮𝘱𝘭𝘦"),
    "sans_bold_italic": ("Sans Bold Italic", "𝙎𝙖𝙢𝙥𝙡𝙚"),
    "fraktur": ("Fraktur", "𝔖𝔞𝔪𝔭𝔩𝔢"),
    "bold_fraktur": ("Bold Fraktur", "𝕾𝖆𝖒𝖕𝖑𝖊"),
    "script": ("Script", "𝒮𝒶𝓂𝓅𝓁ℯ"),
    "bold_script": ("Bold Script", "𝓢𝓪𝓶𝓹𝓵𝓮"),
    "double_struck": ("Double-Struck", "𝕊𝕒𝕞𝕡𝕝𝕖"),
    "monospace": ("Monospace", "𝙼𝚊𝚖𝚙𝚕𝚎"),
    "circled": ("Circled", "Ⓢⓐⓜⓟⓛⓔ"),
    "small_caps": ("Small Caps", "ꜱᴀᴍᴘʟᴇ"),
    "fullwidth": ("Fullwidth", "Ｓａｍｐｌｅ"),
}


def _build_custom_role_palette() -> dict:
    """5 hue families x 20 shades = 100 curated hex swatches for the
    custom-role wizard's color step (Discord's own select-menu cap is 25
    options, so the wizard asks for a hue family first, then shows a
    20-option shade select for that family — see custom_role.py). Shades
    run light -> dark within each family, generated from HSL so they stay
    visually even rather than hand-picked/arbitrary."""
    import colorsys

    families = {
        "Reds": 0, "Oranges/Yellows": 40, "Greens": 120,
        "Blues/Cyans": 195, "Purples/Pinks": 290,
    }
    palette = {}
    for name, hue in families.items():
        shades = []
        for i in range(20):
            # Sweep lightness 85% -> 20%, fixed high-ish saturation so
            # every shade reads as a clean, on-brand Discord role color
            # rather than washed out or muddy.
            lightness = 0.85 - (i * (0.65 / 19))
            r, g, b = colorsys.hls_to_rgb(hue / 360, lightness, 0.65)
            hexcode = "#{:02X}{:02X}{:02X}".format(round(r * 255), round(g * 255), round(b * 255))
            shades.append(hexcode)
        palette[name] = shades
    return palette


CUSTOM_ROLE_COLOR_PALETTE = _build_custom_role_palette()

# Who's allowed to run /admin broadcast send (DM every user across the main bot
# and every Discord clone). Deliberately separate from DISCORD_CLONE_ADMIN_IDS
# even though it'll usually be the same person(s) — that set is about who
# skips the clone registration fee, this one is about who can mass-DM every
# user of every clone, and a deployment may want those to differ.
# Hardcoded (was DISCORD_OWNER_BROADCAST_IDS env var) — same ID as DISCORD_CLONE_ADMIN_IDS above.
DISCORD_OWNER_BROADCAST_IDS = {1534574875274903562} or DISCORD_CLONE_ADMIN_IDS

# How the owner broadcast signs itself, e.g. "Announcement from PrimeBot HQ".
# Shown as a header line above the message body in every DM sent by
# /admin broadcast send (see discord_bot/cogs/clone_admin.py and
# api/cron_discord_owner_broadcast.py).
# Hardcoded (was DISCORD_OWNER_BRAND_NAME env var) — static branding text.
DISCORD_OWNER_BRAND_NAME = "the bot owner"

# Temporary switch: True stops every background check of the Disguild (GuildAtlas) site -- the health poll, the
# knowledge refresh, presence/stats/member reports, invite and web-log polling. Set to False to turn them back on.
# (Gumroad payment forwarding for Disguild orders is not a check and is left alone.)
GUILDATLAS_POLLING_PAUSED = True

# Invite link to your own support server, shown as a link button on the
# owner join DM wizard (discord_bot/cogs/_views_join_dm.py). Empty string
# means the button is simply omitted rather than sent broken.
# Hardcoded (was DISCORD_SUPPORT_SERVER_INVITE env var) — public invite link, same every deploy.
DISCORD_SUPPORT_SERVER_INVITE = "https://discord.gg/DYfajXrP9B"

# The support server's own guild ID (NOT the invite code above — a vanity/temp
# invite string can't tell us which guild a message came from at runtime, only
# the numeric ID can). Set this once it's known; until it is, the "don't tell
# people to join the support server while already in it" check in
# modules/ai_features.py's ai_chat() simply never matches, which is a safe
# no-op fallback (same behavior as before this existed), not a crash.
DISCORD_SUPPORT_SERVER_ID = int(os.getenv("DISCORD_SUPPORT_SERVER_ID", "1534576875983339621") or 0)
# Creature catching game: while True (the default) only the support server above can use it;
# every other server (and DMs) is refused by modules/catch_gate.py and the join-DM / setup
# buttons that would turn it on are dimmed. Set CATCH_SUPPORT_SERVER_ONLY=0 on Railway to open it
# to every server, no code change needed.
CATCH_SUPPORT_SERVER_ONLY = os.getenv("CATCH_SUPPORT_SERVER_ONLY", "1").strip().lower() not in ("0", "false", "no", "off")
# Frontend (dash-production) equivalent of the line above — Next.js only
# inlines env vars prefixed NEXT_PUBLIC_ at build time, so this can't just
# reuse DISCORD_SUPPORT_SERVER_INVITE from this (backend) process; set it
# separately on the frontend Railway service. Read by
# app/unlock/unlock-status.tsx as the default support-server link shown
# before a clone-specific one (if any) is known.
NEXT_PUBLIC_SUPPORT_SERVER_INVITE = os.getenv("NEXT_PUBLIC_SUPPORT_SERVER_INVITE", DISCORD_SUPPORT_SERVER_INVITE)

# Music Pro upgrade — $4.99 one-time, per-SERVER (not per-member).
# Hardcoded (were env vars) — static pricing/display text and tuning constants.
MUSIC_PRO_PRICE_LABEL = "$4.99"
MUSIC_PRO_FEE_USD = 4.99
MUSIC_FREE_DAILY_LISTENS = 10
MUSIC_FREE_DAILY_UPLOADS = 3
MUSIC_FREE_DAILY_DOWNLOADS = 3



# --- Owner-server autopost (feature broadcast) auto-enable -------------------
# Optional: your OWN server's guild + channel IDs. If both are set, the main
# bot auto-enables /autopost in this exact server/channel on every startup —
# no need to manually run /autopost setup there. Every OTHER server the bot
# is in still requires an admin to opt in via /autopost setup, same as
# before. Does nothing on clone processes (clone_id is not None) — a clone
# has its own separate guild(s) and owner, so this only applies to the main
# bot. Leave both unset (0) to skip auto-enable entirely.
# Hardcoded (was OWNER_GUILD_ID / OWNER_BROADCAST_CHANNEL_ID env vars) — not
# secrets, just your own server's guild + channel ID.
OWNER_GUILD_ID = 1534576875983339621
OWNER_BROADCAST_CHANNEL_ID = 1535782838732066836
# Bot test harness (docs/BOT_TEST_HARNESS_PLAN.md). The ONE server where the owner-only AI test tools may exist.
# 0 = the whole feature is OFF everywhere (the tools are not even offered to the AI). Set it to the dedicated
# bot-testing server's ID. It is never read from user text or from the invoking server.
TEST_GUILD_ID = 1536047270321979514
# Additional test servers (same rules as TEST_GUILD_ID: owner-only, harness bots only). The harness is enabled in every id listed here.
TEST_EXTRA_GUILD_IDS = {1572000939601170432}
# Which bots may run the test harness. EMPTY = only the main bot. Clone ids (e.g. {11, 12}) = ONLY those clones; the main bot
# then refuses, and every other clone always refuses. Each run records the bot that started it and only that bot restores it,
# and the database allows one active run per server, so two harness bots can never test at once. See modules/test_harness.py.
TEST_CLONE_IDS = {11, 12}
# True = EVERY clone may run the harness (the main bot then refuses, as with TEST_CLONE_IDS). TEST_CLONE_IDS is ignored while this is on.
# It still only works in the test servers, for the owner, one run per server at a time.
TEST_ALL_CLONES = True
# True = the main bot may ALSO run the harness (in addition to the clones above). The database still allows one active run per server.
TEST_MAIN_BOT = True
# How often the owner server's auto-enabled autopost fires, in hours.
# Hardcoded (was OWNER_BROADCAST_INTERVAL_HOURS env var) — tuning constant.
OWNER_BROADCAST_INTERVAL_HOURS = 6

# --- Clone monetization gate --------------------------------------------------
# A clone owner can (a) connect their own Paystack/Stripe key instead of
# routing through the main bot's account, and (b) set their own price for
# every paywalled feature their clone runs — but both are gated behind this
# recurring activation fee (handlers/clone_bot.py's "💰 Monetization" menu).
# While inactive, a clone runs on registry-default pricing and the main
# bot's gateway account only. Auto-reverts on lapse (see
# database.py's expire_monetization_subscriptions(), run by
# api/cron_expire_monetization.py).
CLONE_MONETIZATION_FEE_GHS = 20
# Correction: the manual/Selar path actually charges a flat $4 USD, not
# CLONE_MONETIZATION_FEE_GHS/month — that GHS constant is only still used
# by the automatic Paystack branch in clone_admin.py's monetize command
# (a separate gateway/currency, left as-is here). CLONE_MONETIZATION_FEE_USD
# is what discord_bot/cogs/clone_admin.py's manual branch and
# api/selar_submit.py's approver-DM amount display should read from.
CLONE_MONETIZATION_FEE_USD = 4
CLONE_MONETIZATION_DAYS = 30

# --- Yandex direct-search subscription --------------------------------------
# Reverse-search previews (thumbnails, source-link unlock) stay pay-per-use
# via IMAGE_SEARCH_FEE_GHS (handlers/image_search_handler.py). Jumping
# straight to Yandex's own reverse-image-search results page with the
# image pre-loaded is a separate, recurring perk gated behind its own
# monthly fee.
IMAGE_SEARCH_YANDEX_FEE_GHS = 20
IMAGE_SEARCH_YANDEX_DAYS = 30

# Registry of every price a clone owner can override once their
# monetization subscription is active. key -> {label, default GHS}.
# database.py's get_clone_price()/get_clone_prices() resolve against this,
# and handlers/clone_bot.py's price-editing menu is generated from it — add
# a new paywalled feature here and it's automatically editable, no other
# wiring needed beyond having that feature's handler call get_clone_price().
#
# NOTE: superbot tier pricing (Pro/Elite) and botstore listing pricing
# (Featured/Premium) are intentionally NOT in this registry yet. Their
# current grants (modules/superbot_adapter.set_user_tier,
# db.set_premium_tier) aren't clone-scoped at all — a user's Pro tier on the
# main bot currently also shows as Pro on every clone. Giving clone owners
# their own price for those without first fixing that scoping bug would let
# a clone owner sell a tier whose access the main bot (or another clone)
# secretly shares. That's a separate fix — flag before extending this
# registry to cover them.
PRICE_REGISTRY = {
    "ai_subscription":     {"label": "AI Chat/Image subscription (per month)",     "default": 10},
    "image_search_unlock": {"label": "Image search source-link unlock",           "default": 10},
    "premium_group_fee":   {"label": "Premium group join fee",                    "default": 20},
    "utility_sub_fee":     {"label": "AI Chat + Download subscription (2 months)", "default": 25},
}

# --- Real clone-bot system (Part 3 of the master brief) ---------------------
# Rollback flag (3.5): keep the OLD fake-token behavior available behind this
# flag during rollout. Default is OFF (real system) once this ships — flip to
# "false" instantly if the multi-tenant router ever misroutes a message.
# Hardcoded (was CLONE_BOT_REAL_ENABLED env var) — rollout finished, real
# system is permanently on now. Flip this literal back to False in code if
# the multi-tenant router ever needs an emergency rollback.
CLONE_BOT_REAL_ENABLED = True

# PUBLIC_BASE_URL (the public HTTPS base URL of this app, no trailing slash) is
# defined once near the top of this file. It is used to register per-clone
# webhooks (<PUBLIC_BASE_URL>/api/bot?clone_id=N).

# Max number of per-clone Application instances kept warm in memory at once
# (Part 3.1 "Per-clone Application instances" — bounded LRU, not unbounded).
# Hardcoded (was CLONE_APP_CACHE_SIZE env var) — tuning constant.
CLONE_APP_CACHE_SIZE = 20

# Username (no @) of the MAIN bot, e.g. "AnimeCrunchBot". Used so every clone
# carries a visible trace back to the main bot — a "Powered by" line plus a
# deep-link button that lets clone users jump to the main bot and start their
# own clone (growth loop). Leave unset to hide this entirely.
# Hardcoded (was MAIN_BOT_USERNAME env var) — just the bot's public username.
MAIN_BOT_USERNAME = "animeverse"

# Features
MAX_BUTTONS_PER_ROW = 2
PAGINATION_SIZE = 5
RATE_LIMIT_SEARCHES = 10
RATE_LIMIT_SUBMISSIONS = 5

# Emoji Color Codes for UI
EMOJI_COLORS = {
    "trending": "🔥",      # Red/Hot
    "latest": "✨",        # Sparkle/New
    "ongoing": "🔄",       # Cycle/Ongoing
    "season": "📅",        # Calendar
    "movies": "🎬",        # Movie
    "search": "🔍",        # Search
    "submit": "📤",        # Upload
    "admin": "⚙️",         # Settings
    "clone": "🤖",         # Robot
    "categories": "📚",    # Books/Library
    "success": "✅",       # Check
    "error": "❌",         # Cross
    "loading": "⏳",       # Hourglass
    "back": "⬅️",          # Back
    "next": "➡️",          # Next
}

# Animation frames
LOADING_ANIMATION = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

# Messages
MESSAGES = {
    "welcome": "Welcome to the Anime & Movies Bot! Choose what you want to explore.",
    "trending_title": "Trending Anime Right Now",
    "latest_title": "Latest Anime Releases",
    "ongoing_title": "Ongoing Series",
    "season_title": "This Season's Anime",
    "movies_title": "Anime Movies",
    "no_results": "No results found. Try another search.",
    "submission_received": "Thank you! Your submission has been received and is under review.",
    "clone_prompt": "Clone this bot for 50 GHS and customize it for yourself!",
    "payment_success": "Payment successful! Setting up your new bot...",
}

# Shared bump network: when True, a bump from the main bot or ANY clone reaches
# opted-in servers of ALL clones (each target is delivered by the bot that is
# actually in that server). Set to False to go back to one separate network
# per bot.
BUMP_SHARED_NETWORK = True


# ── Cloudflare Turnstile join verification (see captcha-pages/README.md) ──
# TURNSTILE_SECRET_KEY: secret key of the Turnstile widget (backend only).
# TURNSTILE_PAGES_URL: where captcha-pages/ is deployed on Cloudflare Pages,
#   e.g. https://prime-bot-verify.pages.dev (no trailing slash).
# VERIFY_SIGNING_SECRET: long random string used to sign challenge links.
# Leave any of them unset and /setupverification captcha mode falls back to the
# old in-Discord math question.
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
TURNSTILE_PAGES_URL = os.getenv("TURNSTILE_PAGES_URL", "").strip().rstrip("/")
VERIFY_SIGNING_SECRET = os.getenv("VERIFY_SIGNING_SECRET", "").strip()
TURNSTILE_ENABLED = bool(TURNSTILE_SECRET_KEY and TURNSTILE_PAGES_URL and VERIFY_SIGNING_SECRET)


# ── Web dashboard (dashboard/ on Cloudflare Pages; backend in api/dash.py) ──
# DASH_PAGES_URL: where dashboard/ is deployed, e.g. https://prime-bot-dash.pages.dev
# DASH_OAUTH_REDIRECT_URI: https://<this backend>/api/dash. It must also be added under
#   Redirects in the Discord Developer Portal (OAuth2) for the PRIME BOT application.
# Read from this file ONLY: the DASH_PAGES_URL / DASH_OAUTH_REDIRECT_URI variables on Railway are ignored, so nothing
# has to be (or can be mistyped) there. If Cloudflare gives the project a different pages.dev name, change it here.
DASH_PAGES_URL = "https://prime-bot-dash.pages.dev"
# My Server Site (server-pages/ on Cloudflare Pages): public pages live at <this>/s/<slug>.
SERVER_PAGES_URL = "https://my-server-site.pages.dev"
DASH_OAUTH_REDIRECT_URI = f"{PUBLIC_BASE_URL}/api/dash"
DASH_SESSION_MINUTES = int(os.getenv("DASH_SESSION_MINUTES", "720"))
# Owner area: keep the owner dashboard signed in and step-up verified for 72 hours.
# Sensitive actions still retain their typed confirmations, permission checks and audit trail.
DASH_OWNER_SESSION_MINUTES = int(os.getenv("DASH_OWNER_SESSION_MINUTES", "4320"))
DASH_STEPUP_MINUTES = int(os.getenv("DASH_STEPUP_MINUTES", "4320"))
# Developer mode C4 (GitHub connect, read-only). Create a GitHub OAuth App whose callback URL is exactly
# DASH_OAUTH_REDIRECT_URI, then set the two values on the web service. The feature stays off until both are set.
# GITHUB_OAUTH_SCOPE defaults to NO scope = read-only access to public data. Never add a write scope: nothing in the
# code writes to GitHub.
GITHUB_OAUTH_CLIENT_ID = os.getenv("GITHUB_OAUTH_CLIENT_ID", "").strip()
GITHUB_OAUTH_CLIENT_SECRET = os.getenv("GITHUB_OAUTH_CLIENT_SECRET", "").strip()
GITHUB_OAUTH_SCOPE = os.getenv("GITHUB_OAUTH_SCOPE", "").strip()


def _id_set_from_env(name: str) -> set:
    """Comma/space separated Discord user IDs from an env var; junk entries are ignored."""
    out = set()
    for tok in os.getenv(name, "").replace(",", " ").split():
        if tok.isdigit():
            out.add(int(tok))
    return out


# Extra owners (added to the hardcoded IDs above, never replacing them, so a bad env
# value cannot lock the real owner out). Applies to the web owner area.
DASH_OWNER_IDS = set(DISCORD_CLONE_ADMIN_IDS) | _id_set_from_env("DASH_OWNER_IDS")

# Owner Support Access (api/dash_support.py): a server admin asks for setup help, consents for a limited time, and the
# owner configures that one server from the owner dashboard. Only DISCORD_CLONE_ADMIN_IDS (the real owner) may enter a
# server, NOT the extra DASH_OWNER_IDS above: entering someone's server is more powerful than reading the owner area.
# SUPPORT_SESSION_MINUTES: how long one support session lasts (a hard cap; it never extends, the owner starts a new one).
# SUPPORT_CONSENT_DEFAULT_HOURS / SUPPORT_CONSENT_MAX_HOURS: what the admin is offered and the most they can grant.
# SUPPORT_REQUEST_COOLDOWN_MINUTES: how soon the same person may open another request after one ends.
SUPPORT_SESSION_MINUTES = max(5, min(int(os.getenv("SUPPORT_SESSION_MINUTES", "120")), 240))
SUPPORT_CONSENT_DEFAULT_HOURS = max(1, min(int(os.getenv("SUPPORT_CONSENT_DEFAULT_HOURS", "24")), 72))
SUPPORT_CONSENT_MAX_HOURS = max(1, min(int(os.getenv("SUPPORT_CONSENT_MAX_HOURS", "72")), 168))
SUPPORT_REQUEST_COOLDOWN_MINUTES = max(0, int(os.getenv("SUPPORT_REQUEST_COOLDOWN_MINUTES", "10")))


# Keys the owner can change from /admin envsetup without a restart (modules/owner_env.py LIVE). They are not module
# constants: every `config.NAME` read goes through here, so it sees the newest value. Use `config.NAME`, never
# `from config import NAME` (that copies the value once, at import).
_LIVE_DEFAULTS = {
    "PAYSTACK_SECRET_KEY": "",
    "PAYSTACK_PUBLIC_KEY": "pk_live_43a4e2c5203be6ae79d012694379691a2c129f89",  # public key, safe in code
    "GUMROAD_WEBHOOK_SECRET": "",
    "GUMROAD_ACCESS_TOKEN": "",
    "CAT_API_KEY": "",
    "TOPGG_TOKEN": "",
    "DTHINGS_API_KEY": "",
    "VOIDBOTS_TOKEN": "",
    "TMDB_API_KEY": "",
}


def __getattr__(name):
    if name == "PREMIUM_LIFETIME_FEE_USD":
        from modules import christmas_offer
        return christmas_offer.price()
    if name in _LIVE_DEFAULTS:
        try:
            from modules import owner_env as _oe
            return _oe.env(name, _LIVE_DEFAULTS[name])
        except Exception:
            return os.getenv(name, _LIVE_DEFAULTS[name])
    raise AttributeError(f"module 'config' has no attribute {name!r}")


# Paid level-ups were removed in the economy rework: leveling is progression-based. When False (default) the Level Pass
# and XP-boost bundles are reported as "not on sale" by discord_bot/cogs/_views_leveling_boost.py (pass_offered /
# _available_bundles), so every existing button falls back to its "not on sale" message. Boosts people already own keep
# working. Set LEVELUP_PAYMENTS_ENABLED=1 to turn the old shop back on. Welcome Bot / Ultra Card sales are separate.
LEVELUP_PAYMENTS_ENABLED = os.getenv("LEVELUP_PAYMENTS_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


# Coins earned by leveling up (economy rework). Paid once per person per level, bot-wide (modules/card_rewards.py), so
# leveling in many servers can't farm them. reward = min(BASE + PER_LEVEL * level, MAX). Set ENABLED=0 to switch off.
CARD_LEVELUP_COINS_ENABLED = os.getenv("CARD_LEVELUP_COINS_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")
CARD_LEVELUP_COIN_BASE = 25
CARD_LEVELUP_COIN_PER_LEVEL = 5
CARD_LEVELUP_COIN_MAX = 500
CARD_LEVELUP_ITEMS_ENABLED = os.getenv("CARD_LEVELUP_ITEMS_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")   # boost item drops at milestone levels (card_rewards.item_for)


# ── Premium owner gifts ───────────────────────────────────────────────────
# Premium servers' OWNERS can grant free level-ups and per-member XP boosts.
# These are grants from the server's Premium entitlement: never sold, never
# transferable, no balance to hold (the XP Wallet was removed for exactly that
# reason), and every grant is written to discord_premium_gifts.
GIFT_MAX_LEVELS_PER_GIFT = 100            # levels in one owner gift
GIFT_MAX_BOOST_MULTIPLIER = 5.0         # highest boost an owner can gift
GIFT_MAX_BOOST_DAYS = 30                 # longest gifted boost
GIFT_GUILD_LEVELS_PER_30D = 5000          # total levels gifted per server per rolling 30 days
GIFT_GUILD_BOOSTS_PER_30D = 1000          # total boost gifts per server per rolling 30 days
GIFT_RECIPIENT_LEVELS_PER_30D = 500      # levels one member can receive per rolling 30 days
GIFT_RECIPIENT_COOLDOWN_DAYS = 0        # one owner gift of each kind per member per N days
GIFT_GIVEAWAY_MAX_WINNERS = 50          # giveaways with a gift prize: winner cap
# GIFT_RECIPIENT_COOLDOWN_DAYS = 0 turns the per-member cooldown off.
# Giveaway prize presets: key -> (kind, levels | multiplier, days)
GIFT_GIVEAWAY_PRESETS = {
    "lvl1": ("levels", 1, 0),
    "lvl3": ("levels", 3, 0),
    "b15_1": ("boost", 1.5, 1),
    "b2_1": ("boost", 2.0, 1),
    "b2_3": ("boost", 2.0, 3),
    "lvl10": ("levels", 10, 0),
    "lvl25": ("levels", 25, 0),
    "lvl50": ("levels", 50, 0),
    "lvl100": ("levels", 100, 0),
    "b3_7": ("boost", 3.0, 7),
    "b5_7": ("boost", 5.0, 7),
    "b5_30": ("boost", 5.0, 30),
}


# Backend URL DM (modules/backend_url_notice.py): the API DMs the owner its public URL when it changes.
# To get the DM again without a URL change, edit this text to anything new and redeploy; it is sent once per new value.
BACKEND_URL_RESEND_TOKEN = "2026-12-02-a"

# API watchdog (discord_bot/cogs/api_watch.py): DM the owner once each time the main bot starts, with the API's status.
API_WATCH_BOOT_DM = False


# Set only by the generated entry point of a bot made with "Build your own bot" (modules/bot_builder_repo.py). Never set on PRIME BOT itself.
BUILT_BOT = os.getenv("BUILT_BOT", "") == "1"

# Where bot-builder-pages/ (the secure "Build your own bot" page) is deployed on Cloudflare Pages. Links are signed with VERIFY_SIGNING_SECRET.
BOT_BUILDER_PAGES_URL = os.getenv("BOT_BUILDER_PAGES_URL", "").strip().rstrip("/")
# Test payment for Build your own bot: when on, an ACCOUNT LISTED IN DASH_OWNER_IDS skips Gumroad and the order is marked paid at $0
# (provider "test"). Off by default; everyone else always pays through Gumroad.
# Enabled in code for owner-only Build Bot testing; test_payment_allowed() still restricts it to DASH_OWNER_IDS.
BOT_BUILDER_TEST_PAYMENTS = True

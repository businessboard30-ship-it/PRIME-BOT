"""
Static Terms of Service / Privacy Policy pages, served by api_server.py.

These exist purely to satisfy Discord's app-verification requirement
("Your app must have a link to Terms of Service" / "...Privacy Policy") —
each just needs to be a real, permanently reachable URL. Content here is a
generic, honest starting point covering what this bot actually does
(Discord commands, optional AI features, optional paid premium roles/
credits, optional linked media accounts) — NOT a substitute for real legal
review if you're operating at scale or in a jurisdiction with specific
requirements (e.g. GDPR). Edit BOT_NAME/CONTACT_EMAIL below and the body
text as needed before relying on this for verification.
"""

import asyncio
from http.server import BaseHTTPRequestHandler

BOT_NAME = "Prime Bot"
CONTACT_EMAIL = "maxwelldumenya5@outlook.com"
# Paddle's domain-review checklist requires the company name or sole
# proprietor's legal name to appear IN the Terms & Conditions specifically
# (a product/brand name like BOT_NAME above doesn't satisfy this on its
# own) — https://www.paddle.com help center, "Domain Review". Inferred
# from the contact email pending confirmation; correct this if the exact
# legal name/spelling is wrong.
OPERATOR_NAME = "Maxwell Dumenya"
OPERATOR_LOCATION = "Ghana"

# Pricing table below is generated from these — edit config.py's own
# constants (WELCOME_CARD_PACK_FEE_USD, XP_SERVER_BOOST_TIERS, etc.), not the
# numbers here directly, so this page can't silently drift from what
# payments_manual.py actually charges.
from config import (
    WELCOME_CARD_PACK_FEE_USD, ULTRA_PACK_FEE_USD, DISCORD_CLONE_ACTIVATION_FEE_USD,
    CLONE_MONETIZATION_FEE_USD, CUSTOM_ROLE_FEE_USD, MUSIC_PRO_PRICE_LABEL,
    LEVEL_PASS_FEE_USD, LEVEL_PASS_CARD_DAYS, XP_BOOST_MULTIPLIER, XP_BOOST_DURATION_DAYS, XP_BOOST_BUNDLES, GUMROAD_PRODUCT_LINKS,
    XP_SERVER_BOOST_TIERS, PREMIUM_FEE_USD, PREMIUM_YEARLY_FEE_USD, PREMIUM_YEARLY_DAYS, PREMIUM_TEN_YEAR_FEE_USD, PREMIUM_TEN_YEAR_DAYS, PREMIUM_LIFETIME_FEE_USD,
    PREMIUM_PLUS_FEE_USD, PREMIUM_PLUS_YEARLY_FEE_USD, PREMIUM_PLUS_YEARLY_DAYS,
    PREMIUM_PLUS_REPLY_CAP, PREMIUM_PLUS_SCAM_VISION_DAILY, XP_BOOST_FEE_USD,
)

_PAGE_CSS = """
body{font-family:sans-serif;max-width:720px;margin:2rem auto;padding:0 1.5rem;
     line-height:1.6;color:#1a1a1a}
h1{margin-bottom:0.25rem}
.updated{color:#666;font-size:0.9rem;margin-bottom:2rem}
h2{margin-top:2rem}
"""


def _boost_bundle_items() -> str:
    """<li> rows for XP boost bundles — only bundles whose Gumroad product is
    configured, so the public pricing page never advertises something that
    can't be bought yet."""
    rows = []
    for key, b in XP_BOOST_BUNDLES.items():
        if not GUMROAD_PRODUCT_LINKS.get(key):
            continue
        days = b["boosts"] * XP_BOOST_DURATION_DAYS
        rows.append(
            f"\n<li>${b['fee_usd']:g} — {b['label']}: {b['boosts']} boosts, "
            f"{XP_BOOST_MULTIPLIER:g}x XP for {days} days, just for you, plus the custom level-up card for "
            f"{LEVEL_PASS_CARD_DAYS} days</li>"
        )
    return "".join(rows)


def _page(title: str, body_html: str) -> bytes:
    nav = (
        '<nav style="margin-top:2.5rem;padding-top:1rem;border-top:1px solid #ddd">'
        '<a href="/">Home</a> &middot; '
        '<a href="/pricing">Pricing</a> &middot; '
        '<a href="/terms">Terms of Service</a> &middot; '
        '<a href="/privacy">Privacy Policy</a> &middot; '
        '<a href="/refund">Refund Policy</a>'
        '</nav>'
    )
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title} — {BOT_NAME}</title><style>{_PAGE_CSS}</style></head>"
        f"<body>{body_html}{nav}</body></html>"
    ).encode()


TERMS_HTML = f"""
<h1>Terms of Service</h1>
<p class="updated">Effective 5 December 2026 · {BOT_NAME}</p>
<p>{BOT_NAME} is operated by {OPERATOR_NAME}, an independent developer. Contact: {CONTACT_EMAIL}.</p>
<p>By inviting, installing, accessing or using the bot, website, dashboard or any bot instance operated through this service (including Welcome Bot and branded/clone instances), you agree to these Terms. If you do not agree, do not use the Service. The Privacy, Refund, Pricing and Data Deletion pages explain related matters.</p>
<h2>Service</h2>
<p>PRIME BOT provides Discord community/server tools including welcome and goodbye cards/messages, onboarding, verification, tickets, moderation and automod, anti-raid and quarantine tools, leveling and XP, economy and games, AI chat/images, music and utilities, directories/archives, clone services and optional paid upgrades. Features, limits and availability can vary by server, plan, provider or rollout; not every feature is continuously available.</p>
<h2>Eligibility and platform rules</h2>
<p>You must meet Discord's minimum age and eligibility requirements and any applicable local age requirement. You must comply with Discord's Terms of Service, Community Guidelines, applicable law and these Terms. You are responsible for activity performed through your account.</p>
<h2>Acceptable use</h2>
<ul><li>Do not use the Service for raids, spam, harassment, threats, scams, phishing, malware, moderation evasion or unlawful activity.</li><li>Do not exploit bugs, manipulate balances or purchases, bypass premium limits, abuse payment/reward systems, or attempt unauthorized access to the bot, dashboard, APIs, databases or other users' accounts.</li><li>Do not use verification, moderation, clone, AI, download or automation features to violate Discord rules, other services' terms, privacy rights, copyright or access restrictions.</li><li>Do not overload, disrupt, reverse engineer for abuse, or interfere with the Service or its infrastructure.</li></ul>
<p>We may investigate suspected abuse and restrict, suspend or remove access when reasonably necessary to protect users, servers, providers or the Service. Where practical, we will provide a reason or support route.</p>
<h2>Server owners and administrators</h2>
<p>Server owners and people configuring features are responsible for their settings, permissions, notices and moderation decisions. Review requested Discord permissions before inviting the bot. Automated moderation, verification, anti-raid and join-gate decisions can be imperfect; maintain human oversight and an appeal route. You are responsible for the consequences of settings you enable.</p>
<h2>AI, external services and content</h2>
<p>AI output may be inaccurate, incomplete or unsuitable; verify it before relying on it. It is not professional advice or a substitute for human judgment. Prompts may be processed by providers described in the Privacy Policy. You must have rights and permission to submit content, images, links or files. Third-party services may have separate terms and availability.</p>
<h2>Paid plans and billing</h2>
<p>Free use is available; optional plans and digital unlocks are listed on Pricing. Prices are in USD, though checkout may show local currency, taxes or provider fees. Gumroad and Paystack process payments; we do not store full payment-card details.</p>
<ul><li>Monthly Premium is USD $5.99 per server. Gumroad monthly checkout auto-renews until cancelled; Paystack is a 30-day payment and does not auto-renew.</li><li>Yearly Premium is USD $15 for 365 days, paid once and not automatically renewed; promotional terms appear at checkout.</li><li>10-Year Premium is USD $45 for 3650 days, paid once and not automatically renewed.</li><li>Lifetime Premium is USD $99.99, a one-time entitlement for as long as the bot service operates—not a promise of perpetual service.</li><li>Premium Plus is USD $6.99/month or $59/year per server; it includes Premium plus 100 AI chat replies per person per day and 100 AI Scam Shield image checks per server per day. Checkout displays applicable renewal terms.</li><li>Dashboard plans and one-time add-ons have the price, duration and scope shown on Pricing. Entitlements apply to the account/server specified at checkout and are not transferable unless stated.</li></ul>
<p>Digital entitlements are applied after payment confirmation. If delivery fails, contact support with transaction details. Refunds and statutory consumer rights are described in the Refund Policy; nothing here removes rights that cannot legally be waived. Do not submit fraudulent payment claims or seek duplicate entitlements.</p>
<h2>Availability, changes and termination</h2>
<p>The Service is provided as available. We do not promise uninterrupted operation, error-free features, a response time, permanent data retention or compatibility with every server/device. Maintenance, bugs, abuse, infrastructure failures, Discord changes and third-party outages may interrupt it. We may modify, retire or add features, limits, integrations and prices. Lifetime means no scheduled expiry while the Service operates, not a guarantee the service will exist forever.</p>
<p>You may stop using the bot, remove it, disconnect linked services or cancel recurring plans through the relevant provider. We may suspend or terminate access for serious/repeated violations, security risks, legal requirements, payment fraud or operational necessity. Records may be retained where needed for security, accounting, disputes or legal obligations; see Privacy.</p>
<h2>Disclaimer and liability</h2>
<p>To the extent permitted by law, the Service is provided “as is” and “as available,” without warranties of merchantability, fitness for a particular purpose, non-infringement or uninterrupted availability. We are not responsible for server configuration choices, user content, third-party services, moderation decisions, or loss of virtual balances, XP, items or settings caused by bugs, resets, abuse, outages or changes. Nothing excludes liability that applicable law does not permit us to exclude, including mandatory consumer rights.</p>
<h2>Privacy and data requests</h2>
<p>Processing and retention are explained in the Privacy Policy. Use <code>/mydata</code> where available or follow the Data Deletion page to access or request deletion of data.</p>
<h2>Changes and general terms</h2>
<p>We may revise these Terms and update the effective date. Material changes will be communicated through the website or Service where reasonably practical. Continued use after revised Terms take effect means acceptance to the extent permitted by law. If a provision is unenforceable, the rest remains in effect. Mandatory law and consumer protections continue to apply.</p>
<h2>Contact</h2>
<p>Questions, complaints or account/payment issues: {CONTACT_EMAIL} or the bot's <code>/feedback</code> command. For refund requests, see the Refund Policy.</p>
"""

PRIVACY_HTML = f"""
<h1>Privacy Policy</h1>
<p class="updated">Last updated 5 December 2026 · {BOT_NAME}</p>
<p>{BOT_NAME} is operated by {OPERATOR_NAME}, an independent developer. This notice covers PRIME BOT, Welcome Bot and other bot instances operated through this service.</p>
<h2>Data we process</h2>
<ul>
<li>Discord user, server and channel IDs; username/display information and account creation date when needed for membership, welcome, verification, invite tracking, moderation, leaderboard and feature records.</li>
<li>Feature data associated with IDs: XP/levels, economy balances, settings, warnings, premium status, join/leave events, invite attribution, forms, games and other records needed to run features you or an administrator enable.</li>
<li>Message text is processed as messages arrive for commands, triggers, XP, automod and spam/invite filters. Ordinary message text is not persisted in the bot database. Spam detection may keep a short-lived one-way fingerprint to detect repeats.</li>
<li>Scam Shield evidence: when the feature removes a known scam, a text/attachment copy with server and user identifiers may be sent to the operator’s private Discord review channel for rule improvement. Database records retain metadata (who/where/when/rule) rather than the text and are purged after 180 days.</li>
<li>Payment references and entitlement/plan status, not full payment-card details. Gumroad and Paystack process payments.</li>
<li>Optional connected services (such as a media server, cloud folder or read-only GitHub connection) and encrypted credentials/tokens needed to operate them until disconnected or deleted.</li>
</ul>
<h2>Discord permissions and use</h2>
<p>Server Members access enables join/leave events and member lookup. Message Content access is used for XP, configured automod filters, commands and triggers. Message content is processed as needed and not stored in the bot database except the Scam Shield evidence workflow described above. We do not use message content to train AI or machine-learning models.</p>
<h2>Dashboard and website</h2>
<p>Discord sign-in stores display name/avatar and dashboard activity metadata. Leaderboard display can be hidden in dashboard settings; other viewers see “Hidden player” and no user ID. Dashboard usage days are kept 90 days and are owner-visible. Stored dashboard records may include level-up card designs/uploads, encrypted AI provider keys, scheduled jobs, renewal reminders, encrypted export receipts, GitHub token (encrypted/read-only), friends list and text-only member messages. Member messages are automatically deleted after 30 days or when you delete your data; reported conversations may copy up to 20 recent messages to an owner review queue, deleted 90 days after report resolution. AI chats on the website are not stored; only a weekly usage count is retained. You can manage/delete dashboard data under Privacy &amp; data.</p>
<h2>Why and third parties</h2>
<p>We process data to provide requested features, security/abuse prevention, payment fulfillment, troubleshooting and legal/accounting compliance. Depending on features used, data may be shared with Discord, the AI provider for prompts/responses, Gumroad or Paystack for payments, and external media/cloud/GitHub services only when you connect or invoke them. Those providers operate under their own terms and privacy notices. We do not sell personal data.</p>
<h2>Retention and deletion</h2>
<p>Use <code>/mydata</code> in a server or DM and type <strong>DELETE MY DATA</strong> to confirm account-data deletion. Dashboard data can be deleted under Privacy &amp; data. Removing the bot from a server triggers a 14-day grace period before server-scoped data is purged; re-add within that window to restore it. Leaving a server removes your records for that server only. Payment records, plans/entitlements, weekly usage counters and moderation/security records may be retained for accounting, limit enforcement, disputes or safety. Scam Shield metadata is retained 180 days; AI command logs and dashboard usage days 90 days; dashboard member messages and server-listing network/browser hashes 30 days. See <a href="/data-deletion">Data Deletion</a>. Email {CONTACT_EMAIL} with requests; we will action them or explain lawful retention.</p>
<h2>Children</h2>
<p>The Service is not directed at children under 13, consistent with Discord’s minimum age requirements. Users must meet Discord’s age requirements and applicable local law.</p>
<h2>Website</h2>
<p>The static marketing site is not configured to use analytics or advertising cookies. External links, Discord sign-in and payment pages are operated by their respective providers and may collect data under their own policies.</p>
<h2>Changes and contact</h2>
<p>We may update this notice and its effective date. Questions or data requests: {CONTACT_EMAIL} or the bot’s <code>/feedback</code> command.</p>
"""


from modules.user_subs import PLANS as _USER_PLANS

PRICING_HTML = f"""
<h1>Pricing</h1><p class="updated">Last checked 5 December 2026 · {BOT_NAME}</p>
<p>{BOT_NAME} is free to add and use. Paid features are optional. Server Premium, personal dashboard plans and one-time purchases are separate entitlements. Prices below are USD; checkout can display local currency, tax or provider fees.</p>
<h2>Server Premium</h2><ul>
<li>Monthly: ${PREMIUM_FEE_USD:g} per server. Gumroad subscription renews monthly until cancelled; Paystack is a one-time 30-day payment and does not auto-renew.</li>
<li>Yearly: ${PREMIUM_YEARLY_FEE_USD:g} for {PREMIUM_YEARLY_DAYS} days, paid once and not auto-renewed.</li>
<li>10-Year: ${PREMIUM_TEN_YEAR_FEE_USD:g} for {PREMIUM_TEN_YEAR_DAYS} days, paid once and not auto-renewed.</li>
<li>Lifetime: ${PREMIUM_LIFETIME_FEE_USD:g} once, valid for as long as the bot service operates—not a guarantee of perpetual service.</li><li>Premium Plus: ${PREMIUM_PLUS_FEE_USD:g}/month or ${PREMIUM_PLUS_YEARLY_FEE_USD:g}/year (${PREMIUM_PLUS_YEARLY_DAYS} days), includes Premium plus ${PREMIUM_PLUS_REPLY_CAP} AI chat replies/person/day and ${PREMIUM_PLUS_SCAM_VISION_DAILY} AI Scam Shield image checks/server/day.</li>
<li>Premium currently includes upgrades to giveaways, tickets, music, welcome-card options, AI daily usage, forms, bot branding and Anti-raid Pro. Availability can evolve; see the public Features page.</li></ul>
<p>Start checkout with <code>/premium</code> in your Discord server and select Gumroad (global) or Paystack (local). The marketing site does not directly take payment.</p>
<h2>Personal dashboard plans</h2><ul>
<li>Card plan: ${_USER_PLANS['card_plan']['price_usd']:g}/month; see dashboard checkout for exact inclusions.</li>
<li>Developer mode: ${_USER_PLANS['dev_monthly']['price_usd']:g}/month or ${_USER_PLANS['dev_yearly']['price_usd']:g}/year.</li>
<li>Anime Feed Upgrade: ${_USER_PLANS['anime_plus']['price_usd']:g}/month, a personal subscription; its upgrade flow describes current included features.</li>
<li>Recurring personal plans are managed through the payment provider’s subscription controls.</li></ul>
<h2>One-time purchases</h2><ul>
<li>Welcome Card Pack: ${WELCOME_CARD_PACK_FEE_USD:g} server-wide extra card themes.</li>
<li>Ultra Welcome Pack: ${ULTRA_PACK_FEE_USD:g} server-wide custom welcome-card background unlock.</li>
<li>Custom Role: ${CUSTOM_ROLE_FEE_USD:g} personal role customization unlock.</li>
<li>Music Pro: {MUSIC_PRO_PRICE_LABEL}, server-wide expanded music entitlement.</li>
<li>Level Pass: ${LEVEL_PASS_FEE_USD:g}; see the current in-bot purchase flow for bundled card/boost details.</li>
<li>Personal XP Boost: ${XP_BOOST_FEE_USD:g}, ${XP_BOOST_MULTIPLIER:g}x XP for {XP_BOOST_DURATION_DAYS} days.</li>{_boost_bundle_items()}</ul>
<h2>Server XP multipliers</h2><ul>
<li>2.0x server XP for 24 hours — $3.</li><li>1.5x server XP for 30 days — $10.</li></ul>
<p>Digital purchases are applied after payment confirmation. See <a href="/refund">Refund Policy</a> or contact {CONTACT_EMAIL} / <code>/feedback</code>.</p>
"""

REFUND_HTML = f"""
<h1>Refund Policy</h1><p class="updated">Last updated 5 December 2026 · {BOT_NAME}</p>
<p>Purchases are digital. This policy applies to server Premium, personal subscriptions and one-time unlocks. See <a href="/pricing">Pricing</a> for current price, scope and duration. Mandatory consumer rights under applicable law are not waived.</p>
<h2>Recurring subscriptions</h2><ul>
<li>Cancel through the payment provider’s subscription controls before the next renewal to stop future charges; access generally remains through the paid period.</li>
<li>If an entitlement was not delivered or is materially faulty due to an issue on our side, contact us. We will investigate and repair delivery or refund as appropriate.</li>
<li>Unused time after cancellation of a correctly delivered and working subscription is generally not refunded, subject to mandatory law and provider rules.</li></ul>
<h2>Yearly, lifetime and one-time digital purchases</h2><ul>
<li>If payment succeeded but the entitlement was not delivered, contact us promptly so we can verify and activate it or refund as appropriate.</li>
<li>If a purchase is duplicate, unauthorized, misdescribed or faulty, contact us for investigation and a remedy consistent with applicable law.</li>
<li>Digital access/items delivered and functioning as described are generally not refundable once consumed or used. This does not restrict statutory consumer rights.</li></ul>
<h2>How to request a refund</h2><p>Email {CONTACT_EMAIL} with your Discord user ID, server ID if relevant, payment provider and transaction/reference ID, date and product purchased. Do not send card numbers, passwords or security codes. We aim to respond within a few business days. The provider may separately require a request through its own support system.</p>
<h2>Changes</h2><p>This policy may be updated; the effective date above indicates the latest revision. Changes do not remove rights that apply under mandatory law.</p>
"""


async def _handle_terms():
    return 200, _page("Terms of Service", TERMS_HTML)


async def _handle_privacy():
    return 200, _page("Privacy Policy", PRIVACY_HTML)


async def _handle_pricing():
    return 200, _page("Pricing", PRICING_HTML)


async def _handle_refund():
    return 200, _page("Refund Policy", REFUND_HTML)


class TermsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = asyncio.run(_handle_terms())
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)


class PrivacyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = asyncio.run(_handle_privacy())
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)


class PricingHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = asyncio.run(_handle_pricing())
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)


class RefundHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = asyncio.run(_handle_refund())
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

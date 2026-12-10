# Global XP Leaderboard — Website & Level-Up Card Plan

**Status:** Planning only — do not implement from this document without reviewing the current branch first.  
**Repository:** `businessboard30-ship-it/PRIME-BOT`  
**Goal:** Add a polished, public global XP leaderboard to the PRIME BOT website and make every Discord level-up card announcement link to it.

## 1. What already exists (reuse it)

Repository inspection found that the core global leaderboard is already implemented:

- `api/dash_member.py`
  - `member_leaderboard(uid, q, db)` returns global XP leaderboard pages.
  - Uses `db.get_global_xp_leaderboard_page(limit, offset)`, `db.board_profiles(...)`, and `db.get_global_xp_rank(...)`.
  - Page size is 10, maximum is 50 pages, and the current cache TTL is 30 seconds.
  - Computes levels from the shared XP logic in `modules.leveling`.
  - Keeps database user IDs server-side; the response removes `_uid` and does not return IDs.
  - Names/avatars are shown only when a profile is eligible to appear on the web leaderboard. Otherwise the player is shown as **Hidden player**.
  - The viewer's own row is identified with `you`; their own rank is returned separately.
- `api/dash.py`
  - Documents and registers `member_leaderboard` and `member_board_pref`.
  - The existing member endpoint requires Discord dashboard sign-in.
- `dashboard/assets/dash.js`
  - Already has `meBoard(main)`, the signed-in member dashboard leaderboard UI.
  - It currently displays a simple list with rank, avatar, name, level, XP, pagination and the member's visibility checkbox.
  - The member navigation already contains a Leaderboard item.
- `tests/unit/test_dash_leaderboard.py`
  - Covers global ordering/parity, hidden profiles, no ID leakage, pinned own rank, pagination limits, caching, authentication, rate limits and opt-out.
- `discord_bot/cogs/leveling.py`
  - `LevelingCog._send_level_up_card(...)` is the shared send path for normal message-XP level-ups and is also called by voice XP.
  - It currently sends the rendered card as an attachment with the level-up caption. It may also attach the existing XP-ping view.
  - The `card_style == "text"` path intentionally skips image rendering; preserve that setting's semantics.
- `discord_bot/cogs/voice_xp.py`
  - Routes voice-earned level-ups through the same `_send_level_up_card` method, so a change in the shared sender should cover both message and voice XP.
- `config.py`
  - `WEBSITE_URL` defaults to `https://prime-bot-site.pages.dev`. Use the configured URL rather than hardcoding a production host.

**Important distinction:** the existing website dashboard leaderboard is a signed-in member page (`#/me/leaderboard`). The requested public website leaderboard must be reachable by anyone without requiring Discord login. Do not simply expose the signed-in route or remove its authentication requirement.

## 2. Product experience

Create a public **Global XP Leaderboard** page/section on the main PRIME BOT website.

The page should feel like a premium gaming/community ranking experience, not a plain admin table.

### Page structure

1. **Hero**
   - Strong heading: “Global XP Leaderboard”.
   - Short supporting line explaining that it ranks players across PRIME BOT communities.
   - Display the total number of ranked players when available.
   - Feature the top three players in a podium layout.
   - Use their eligible Discord avatars; use attractive initials/fallback artwork when an avatar is unavailable or the player is hidden.
   - Distinguish 1st, 2nd and 3rd place with tasteful gold/silver/bronze accents. Avoid excessive neon or clutter.

2. **Rankings list**
   - Show rank, avatar, display name (or “Hidden player”), level and total XP.
   - Make the top three visually special but keep the remaining rows compact and easy to scan.
   - Highlight the signed-in viewer's own row when the public page has a valid dashboard session and the API can safely identify it.
   - If the viewer is not signed in, the page must still work fully as a read-only public page.
   - Add previous/next pagination and a clear page indicator.
   - Show loading, empty, API-error and retry states.
   - Responsive layout: excellent on desktop and mobile.

3. **Visuals**
   - Use real eligible Discord avatar URLs supplied by the API; never fabricate avatar URLs or profile details.
   - Add tasteful decorative rank/XP artwork, background treatment and subtle motion only where it improves clarity.
   - Respect the existing PRIME BOT website design system, typography, colors, spacing and mobile behavior. Inspect the current live site and its actual source files before choosing exact styling.
   - Do not create a separate unrelated design system.

4. **Navigation and discovery**
   - Add a clear “Leaderboard” entry in the public website navigation.
   - The section must have a stable canonical URL that can be opened directly and shared.
   - Support a direct link/anchor to the leaderboard section, not just a link that works after navigating from the home page.
   - Add a CTA from relevant leveling/XP feature areas if there is a natural existing location.

## 3. Public API and privacy requirements

The current `member_leaderboard` handler is authenticated. Add a dedicated public read-only API action/handler (or a carefully designed public mode) rather than weakening authentication for unrelated member routes.

Reuse the same database methods and business rules as the current leaderboard. Do not build a second XP aggregation query unless repository inspection proves the existing one cannot support the public response.

### Public response

Return only the fields the public page needs, such as:

- `entries`: rank, XP, computed level, eligible display name, eligible avatar, hidden flag.
- `page`, `page_size`, `total`, `pages`.
- Optionally a minimal public summary such as total ranked players.

Never return Discord user IDs, database IDs, internal clone IDs, tokens, session data or other private identifiers.

### Privacy must remain intact

- Preserve the existing web leaderboard visibility preference and its semantics.
- Only show a person's name/avatar when their profile is eligible under the existing opt-in rules.
- Everyone else must appear as **Hidden player**, with no avatar and no identifying metadata.
- Do not infer a hidden person's identity from other endpoints, Discord lookups, guild membership or cached data.
- Do not add a public endpoint that accepts an arbitrary user ID.
- Keep the signed-in user's ability to control their own visibility in the existing member dashboard.
- If a public page can optionally show “your rank”, derive it only from the authenticated session; never trust a user ID supplied by the browser.
- Keep the endpoint read-only.

### Performance and abuse controls

- Reuse the existing page size and pagination bounds unless load testing justifies a change.
- Reuse or extend the existing short-lived leaderboard cache (currently 30 seconds), with correct cache invalidation when visibility changes.
- Add an appropriate public rate limit and safe error responses.
- Avoid fetching Discord profile data one player at a time. Use the existing batch profile lookup.
- Avoid an unbounded full-table response; the public API must be paginated.
- Ensure the cache key and viewer-specific fields cannot leak one user's session/rank marker to another visitor. Cache shared ranking data separately from session-specific personalization.

## 4. Level-up card → leaderboard link

Every normal rendered level-up card announcement must provide a clear clickable route to the public global leaderboard.

### Required behavior

- Add a Discord **link button** labelled something clear such as **Global Leaderboard** or **View Global Rankings**.
- Also include a clickable leaderboard link in the level-up embed/caption area so users can discover it even if they overlook the button.
- Use the configured website base URL from `config.WEBSITE_URL` and the canonical public leaderboard route. Do not hardcode a Pages hostname in multiple places.
- Keep the level-up card image, caption, XP progress, mentions and existing XP-ping behavior intact.
- Do not replace or remove the user's custom level-up card design, tier art, evolved card renderer or fallback behavior.
- Ensure the new link button can coexist with the existing XP-ping view. If the current sender composes a view, add the link button to that same view rather than overwriting it.
- The shared sender should cover both message XP and voice XP level-ups.
- Respect `card_style == "text"`: text-only announcements should also receive the leaderboard link if practical, without forcing an image render.
- Respect `card_style == "off"`: do not send anything; the caller's existing behavior remains authoritative.
- If the public website/API is temporarily unavailable, the Discord level-up announcement must still send normally. A link button must not require a network call during level-up delivery.

### Embed implementation note

Inspect the current discord.py message construction and existing views before changing it. The current card is sent as an image attachment and caption, not as a dedicated rich embed object. Add a small, clean link-bearing embed or clickable link/button while preserving the current attachment presentation. Do not turn the entire level-up card into a new visual format without a separate reason.

## 5. URL and hosting integration

- Inspect the actual public site entry point, routing and Cloudflare Pages build/output configuration before implementing the route.
- Keep the public website leaderboard distinct from the signed-in member dashboard's `#/me/leaderboard` page.
- Establish one canonical public route, for example `/leaderboard` or the site's existing SPA route convention, then use it consistently in navigation, page metadata and Discord level-up links.
- Ensure direct navigation and refresh work on Cloudflare Pages (configure a fallback/redirect only if the current routing architecture requires it).
- Use `config.WEBSITE_URL` for the bot's outbound URL.
- Set a useful page title, description, social preview metadata and canonical URL if the public site supports page-specific metadata.

## 6. Suggested implementation phases

### Phase A — audit before coding
- Inspect the current public website source, router, navigation, styling and Cloudflare Pages configuration.
- Confirm the current production URL and the exact public leaderboard route.
- Inspect API route dispatch, authentication, rate limiting, cache behavior and database methods.
- Inspect current Discord level-up views and message/embed construction.
- Write down any mismatch between this plan and the current branch before proceeding.

### Phase B — public leaderboard API
- Add the public read-only action with bounded pagination.
- Reuse existing XP aggregation, level calculation, profile visibility and avatar lookup logic.
- Add rate limiting, shared caching and safe response serialization.
- Keep all private identifiers out of the response.
- Add focused tests before building the UI.

### Phase C — public website UI
- Build the public page and navigation entry using the site's existing components and styles.
- Add podium, ranking rows, XP/level details, pagination and responsive states.
- Add signed-in viewer highlighting only if session handling can do so safely.
- Verify the page works when logged out and by opening its URL directly.

### Phase D — Discord level-up links
- Add the link button and clickable embed/caption link to the shared level-up sender.
- Preserve any existing view controls and all current card renderers.
- Cover image and text announcement modes.
- Confirm voice XP uses the same path and receives the link too.

### Phase E — verification and rollout
- Run focused API and frontend tests, then the relevant full test suite.
- Check privacy/ID leakage, hidden profiles, pagination boundaries, cache isolation, rate limits and opt-out changes.
- Test on desktop and mobile, logged in and logged out.
- Test message-XP and voice-XP level-ups, custom cards, tier cards, evolved cards, text-only announcements and existing XP-ping controls.
- Confirm the Discord link opens the public leaderboard directly.
- Deploy the API and website in the correct order; verify the live endpoint and page after deployment.

## 7. Tests and acceptance criteria

The work is complete only when all of the following are true:

- [ ] Anyone can open the public global leaderboard without signing in.
- [ ] The page shows real global XP rankings sourced from the same data as the existing bot/member leaderboard.
- [ ] The top three have a polished podium treatment and eligible profile pictures.
- [ ] Every row shows rank, visible name or “Hidden player”, level and XP.
- [ ] Pagination works and cannot request pages outside the configured bounds.
- [ ] Hidden/opted-out users have no name, avatar or identifying ID in the public response.
- [ ] No Discord user ID or database ID appears in public API responses.
- [ ] Existing signed-in member leaderboard and visibility controls continue working.
- [ ] Public API is read-only, paginated, cached and rate-limited.
- [ ] A viewer-specific “you” marker cannot leak through shared caching.
- [ ] Every image level-up card includes a clickable public leaderboard link.
- [ ] Text-only level-up announcements also include the link where supported.
- [ ] Existing custom cards, tier cards, evolved cards, captions, mentions and XP-ping controls still work.
- [ ] Voice XP level-ups receive the same link.
- [ ] Failure of the public site does not block XP awards or Discord announcements.
- [ ] The canonical leaderboard URL works on direct open and refresh on the production host.
- [ ] Mobile and desktop layouts are both verified.

## 8. Non-goals / do not change

- Do not create a new XP system, XP table or ranking algorithm.
- Do not change XP earning, level thresholds, boost calculations, rewards, clans or chief seats.
- Do not expose private player identities or bypass the existing visibility preference.
- Do not require Discord login just to view public rankings.
- Do not remove or replace the existing signed-in member leaderboard.
- Do not redesign the whole website or the existing level-up card artwork as part of this task.
- Do not add purchases, paid boosts or monetization prompts to the leaderboard.
- Do not make a network request to the public website during XP awarding or card rendering.

## 9. Claude execution instructions

Work from the current repository state, not assumptions from this plan. First inspect the relevant files and report the exact files/routes you intend to change. Implement in small phases, add regression tests, run them, and review the diff for privacy leaks and unintended UI changes. Do not claim deployment or live verification unless it has actually been performed.

Keep the implementation focused: reuse the existing global XP leaderboard backend and shared level-up sender; build the missing public-facing experience around them.

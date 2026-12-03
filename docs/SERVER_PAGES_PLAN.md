# Server Pages: a public web page for every server

Status: P1, P2 and P3 built (site name: **My Server Site**, with animations). P4 partly built: custom URLs, premium limits and themes (below). Dashboard module, OG tags, page views, reports/kill-switch screen and custom domains are not built.

## Goal
Every server that has PRIME-BOT gets its own web page at a valid, shareable URL (`/s/<slug>`), with a theme, an About
section, announcements posted by admins, and Join buttons. Admins run it from Discord buttons first, the dashboard later.

## Decisions (and why)
1. **Auto-created, but unpublished.** A page row is created for every server (join event + startup backfill), as a draft.
   It becomes public only when an admin switches it on. Publishing a server's name, icon and size is the server's choice,
   not ours (Discord data policy, and the data-purge work already shipped).
2. **Static site + API**, like dashboard/ and captcha-pages/: new `server-pages/` on Cloudflare Pages, reading public JSON from
   the Railway API (`GET /api/server_page?slug=`). `_redirects` maps `/s/*` to `index.html` (200), so URLs are clean.
3. **Whitelisted public payload.** The API returns only: name, icon URL, approximate member count, theme, page text, announcements,
   links, join URL. No user IDs, no member lists, no channel IDs.
4. **No raw HTML ever.** Admin text is plain text plus a tiny markdown subset (bold, italic, links), rendered with textContent /
   a safe renderer on the page. Links must be `https://`. Images: only the Discord CDN icon/banner.
5. **Join button = a real invite.** The bot creates a non-expiring invite to a channel the admin picks (needs Create Invite),
   stores its code, and the page links `discord.gg/<code>`. Admins can revoke it from the same screen.
6. **Owner kill switch.** Owner panel can unpublish or take down any page and see reports. Removing the bot deletes the page
   (hooks into the existing guild-removal purge).

## Data model (additive migration only)
- `server_pages`: guild_id, clone_id, slug (unique), published (default false), theme, accent (hex), title, tagline, about,
  invite_code, links (jsonb, max 6), banner_on (bool), created_at, updated_at, taken_down (bool), takedown_reason.
- `server_page_posts`: id, guild_id, clone_id, title, body, pinned, created_at, author_id, expires_at (nullable).
- `server_page_reports`: id, guild_id, reason, created_at (for the owner kill switch).

## Slugs
Lower-case ascii from the server name, 3-32 chars, `a-z 0-9 -`, reserved words blocked (admin, api, s, www, ...), unique with a
numeric suffix on collision. Admins can rename once per 30 days (vanity slug). Old slugs 301 for 90 days (Phase 3).

## Themes
Presets: Midnight, Aurora, Sunset, Forest, Rose, Mono, Cyber, Royal. Each = background, surface, text, accent, font stack, all in
CSS variables with light/dark support. Admin picks a preset and optionally an accent colour (validated hex, contrast-checked
against the surface so text stays readable). Premium (to confirm): extra presets, more links/posts, no PRIME-BOT footer.

## Admin experience (Discord first)
Server panel gets a **Web page** button (Manage Server): publish on/off, theme + accent, edit title/tagline/about (modal),
post an announcement (modal, optional "also post in a channel"), create/revoke join link, edit links, copy URL, preview.
Same Components V2 wizard style as the rest of the bot; all actions check Manage Server on every click.

## Phases
- **P1 Foundation**: migration + tables, slug + theme + sanitising logic (pure, unit-tested), auto-create on join and backfill,
  public API endpoint, tests. 
- **P2 Site**: `server-pages/` static site (3 themes first), `/s/<slug>` rewrite, 404 and "not published" states, CI deploy.
- **P3 Admin wizard**: Web page button in the server panel (publish, theme, text, announcements, join link, links).
- **P4 More**: all 8 themes + accent, dashboard module, premium limits, OG/Twitter preview tags (Pages function), page views, reports
  and the owner kill switch screen, vanity slugs and redirects.
- **P5 Later**: custom subdomain/domain, embeddable widget, event calendar, sitemap for published pages.

## Risks and open questions
- Public pages can be abused (spam, NSFW, impersonation): drafts by default, reports, kill switch, link allowlist, rate limits on posts.
- Domain: start on the Pages domain (`prime-server-pages.pages.dev`). Need the real project name once created.
- Premium split is a proposal; the owner decides.
- Clones: a clone's servers get pages under the same site, scoped by clone_id so slugs never collide across bots.


## Custom URL and premium (built)
- **Custom URL**: panel button "Custom URL" sets `/s/<slug>`. Typed text is normalised (`My Cool Server!` -> `my-cool-server`), reserved words
  blocked, unique across all servers. Free: 5-32 characters, one change per 30 days. Premium: 3-32 characters, one change per day.
- **Old addresses keep working**: the previous slug is stored in `server_page_redirects` for 90 days (migration 102). The API answers
  `{"status":"moved","slug":...}` only when the new page is public (otherwise the same 404 as always), and the site fixes the address bar.
  Another server cannot take an address that is still held for someone else.
- **Premium** (same server premium as the rest of the bot, checked when the page is served, so a lapse takes effect at once and fails closed):
  12 links (free 6), 30 announcements a day (free 10), 25 announcements shown (free 10), 4 extra themes (Ocean, Gold, Crimson, Paper),
  3-4 character addresses, no "powered by PRIME-BOT" footer. A page on a premium theme shows Midnight again if premium lapses.
- Site: "Copy link" button in the hero.
- Still to decide: a real custom domain (`P5`) needs Cloudflare custom-hostname setup, so it is not part of this change.

/* One place to edit site-wide constants. */
window.SITE_CONFIG = {
  // Invite links (OAuth2, default permission set from discord_clone_service.DEFAULT_INVITE_PERMISSIONS).
  WELCOME_INVITE_URL: "https://discord.com/api/oauth2/authorize?client_id=1539561247299604610&permissions=1100317453398&scope=bot%20applications.commands",
  PRIME_INVITE_URL: "https://discord.com/api/oauth2/authorize?client_id=1534579332528472246&permissions=1100317453398&scope=bot%20applications.commands",
  SUPPORT_SERVER_URL: "https://discord.gg/DYfajXrP9B",
  // Web dashboard (Cloudflare Pages project prime-bot-dash). Links marked data-dash use this.
  DASHBOARD_URL: "https://prime-bot-dash.pages.dev",
  CONTACT_EMAIL: "maxwelldumenya5@outlook.com",
  // Top.gg listing page (voting now happens on DiscordThings). Leave empty to hide the Top.gg link.
  TOPGG_URL: "https://top.gg/bot/1539561247299604610",
  // DiscordThings listing + vote page. Leave empty to hide its links.
  DTHINGS_URL: "https://discordthings.com/bot/1539561247299604610",
  DTHINGS_VOTE_URL: "https://discordthings.com/bot/1539561247299604610",
  // Public JSON endpoint (api/public_stats.py): {"servers":123}. Feeds the stats strip and the status page.
  STATS_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/public_stats",
  // Visit counter (api/site_visits.py): one POST per browser tab session, then shown in the footer. Same origin as STATS_API_URL.
  VISITS_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/site_visits",
  // Per-page view counter (api/page_views.py): one POST per page per browser tab session, shown in the small views box. Same origin as STATS_API_URL.
  PAGE_VIEWS_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/page_views",
  // Public clone directory (api/public_clones.py): active clone names, avatars, online state and server counts.
  CLONES_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/public_clones",
  // Public global XP leaderboard (api/public_leaderboard.py). Read-only; needs a Discord sign-in and accepted Terms (enforced by the API). Same origin as STATS_API_URL, so the CSP already allows it.
  LEADERBOARD_API_URL: "https://dashboard-api-production-03bd3204.up.railway.app/api/public_leaderboard"
};

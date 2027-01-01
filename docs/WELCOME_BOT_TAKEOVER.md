# Retiring the main bot in favour of Welcome Bot (clone #1)

Do not switch off the main bot until every item is done.

## On merge
Welcome Bot (clone #1) takes over main-only jobs, and main bot server settings are copied to it (never over its own).
To give the jobs back, set `PRIMARY_CLONE_ID=0`. Copied rows are listed in `takeover_copy_log`.

## Still tied to the main bot
- [ ] Main bot server data and premium (not moved by this change)
- [ ] Web/API service actions that use DISCORD_BOT_TOKEN
- [ ] Website, invite links, OAuth and payment webhooks that point at the main application
- [ ] Main bot servers need to invite Welcome Bot

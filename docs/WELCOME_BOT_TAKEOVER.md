# Retiring the main bot in favour of Welcome Bot (clone #1)

Do not switch off the main bot until every item is done.

## The switch
`PRIMARY_CLONE_ID=1` moves main-only background jobs, owner-only powers and support-server logging to Welcome Bot.
Before enabling: copy the main bot's variables to the clone's service, make sure Welcome Bot is in the support server
with permission to manage channels and webhooks, and set the variable on both services. Undo: remove it and restart both.

## Still tied to the main bot
- [ ] Main bot server data and premium (not moved by this change)
- [ ] Web/API service actions that use DISCORD_BOT_TOKEN
- [ ] Website, invite links, OAuth and payment webhooks that point at the main application
- [ ] Main bot servers need to invite Welcome Bot

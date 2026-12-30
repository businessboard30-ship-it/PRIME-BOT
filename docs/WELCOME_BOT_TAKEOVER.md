# Retiring the main bot in favour of Welcome Bot (clone #1)

Do not switch off the main bot until every item is done.

## Phase 1 (this change)
`PRIMARY_CLONE_ID` moves Gumroad and Paystack auto-provisioning and the owner dashboard snapshot to a clone.
To enable: copy the variables those jobs need to the clone's service, set `PRIMARY_CLONE_ID=1` on both services,
then restart both. To undo: remove the variable and restart both.

## Still on the main bot
- [ ] Other main-only jobs: API watch, clone health, rate-limit alerts, card sweep, cat storage, server sleep log
- [ ] Support-server work: log channels and per-clone join alert channels (Welcome Bot must join that server)
- [ ] Owner-only commands and panels (admin, env editor, clone management)
- [ ] Move main bot server data to clone #1 (clone transfer currently refuses the main bot, by design)
- [ ] Premium and billing entitlements for main bot servers (clone transfer never moves these)
- [ ] Tell main bot servers to invite Welcome Bot (bots cannot be added for them)
- [ ] Website, invite links, webhooks and OAuth settings that point at the main application

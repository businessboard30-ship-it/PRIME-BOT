# Replacing a clone (moving a server's data from clone A to clone B)

Per-server data is keyed by (server, clone), so a replacement clone starts empty. `/admin clonedata transfer` moves it.

## Steps
1. Invite clone B to the servers. (Until you approve, nothing is moved: B sees empty settings.)
2. **Shut clone A down** (set it inactive / stop it). **Blocker:** while A is online (heartbeat within 20 min) the command refuses, and so does
   the automatic step. Two live bots in one server would be a conflict, not a replacement.
3. Run `/admin clonedata transfer source_clone_id:A target_clone_id:B`. It shows how many servers/rows/tables will move and what is never moved,
   then asks you to **Confirm**. The blocker is re-checked at the moment you press Confirm.
4. Confirming (a) moves every server where B is present, and (b) approves the pair A -> B **once**: servers B joins later are carried over
   automatically. `/admin clonedata status` lists approvals, servers waiting for approval (data found under another clone, nothing moved) and
   recent runs, and can revoke an approval.
5. In each server, an admin runs `/reactionrole repost` on B: Discord buttons belong to the bot that posted them, so old panels are dead and another
   bot cannot edit them. The command posts a copy from B (same embed and roles) and points the saved roles at it. Other panels (tickets,
   verification, giveaways...) must be posted again from B; the confirmation message lists which ones apply.

## What moves / what never moves
Moves: every table with `guild_id` + `clone_id` (discovered from the live database, so new features are included automatically) except:
billing/entitlements (premium groups, subscriptions, pro guilds, boost payments, verification purchases), the per-bot server registry, login tokens, invite cache, public listings/bump
network, terms acceptance, retired features (heist) and card trades. See `DENY_EXACT` / `DENY_PREFIX` in `modules/clone_transfer.py`.
A row B already has wins: the old row is skipped, never overwritten. One server = one transaction with a savepoint per table, so one broken table
is reported and cannot undo or block the rest. Every run is written to `clone_transfer_log`.

## Behaviour change
Previously, when an inactive clone's data existed for a server and a new clone joined, 9 tables were moved silently. That unconditional step is
replaced by this gated one (confirmation + live blocker + all tables). Data of a clone left in a server is still purged 14 days after it left,
so confirm before that.

## Not covered
- Per-person data keyed by (user, clone) that is not tied to a server (e.g. some wallets) stays with the old clone.
- Moving to/from the main bot (clone_id NULL) is not supported.
- Tested against a real Postgres with representative tables and constraints, not against the full production schema.

## Takeover control center, phase 5 (controlled server takeover)
Built: per-server preflight (replacement active, installed in the server, online, DB reachable; permissions and setup completeness are shown as
"unavailable" because the bot does not record them), a data plan with row counts, a gated transfer (needs the `server_transfer` dashboard approval for
the CURRENT proposed clone, a fresh sign-in and the typed word TRANSFER), verification, and a departure gate that records "ready to depart" only after a
verified transfer with the replacement online (`modules/clone_server_takeover.py`, `owner_clone_server_*` endpoints).
Not built yet / next: dashboard UI for these three endpoints (phase 6 transfer monitor), actually making the old clone leave, backups before
migration (phase 7), gating the older `auto_migrate_on_join` path behind the `auto_transfer_new` approval, main-bot separate path (phase 9).

## Takeover control center, phase 6 (transfer monitor)
Read-only monitor on the Clones page (`owner_clone_transfer_monitor`, `modules/clone_transfer_monitor.py`): per server source/destination, status, tables, records
identified/moved/skipped/failed, real progress (handled / planned), verification, failed and skipped tables, retry availability, plus the event timeline.
Not built: live stage/percent during a run (a server moves in one transaction), per-server pause/cancel (the global pause stops new transfers), start/finish
timestamps beyond last update, per-row log viewer, retry button. Built next: phase 7 backups.

## Takeover control center, phase 7 (data safety)
Before each takeover transfer the rows about to move are copied into `clone_transfer_backup` (JSON per row, keyed by run). If the backup fails or is
incomplete nothing moves. The clone registry/bot-token table (`discord_cloned_bots`) joins the never-moved list. Re-running is safe: moved rows no longer
match the old clone, and destination rows still win collisions (skipped, reported, never overwritten). The result carries a post-migration checklist.
Not built: an automatic rollback from the backup (backup rows are kept for a manual restore), backup of the legacy `/admin clonedata` path, backup expiry.
Next: phase 8 audit timeline additions, phase 9 main-bot separate path, departure executor, gating `auto_migrate_on_join`.

## Takeover control center, phase 8 (audit timeline)
Activity timeline on the Clones page (`owner_clone_timeline`, `modules/clone_audit.py`): approvals granted/withdrawn and by whom, replacement proposed or cleared,
approvals reset/revoked, pause/resume, transfer started/finished/refused/error, departure ready/refused; filter by event, clone or server. Access is the owner
dashboard section only (same gate as the rest of Clone Management). Not recorded, so not shown: a bot actually leaving a server, cancelled operations,
retries as such (a re-run appears as a new "Transfer started"). Next: phase 9 main-bot protection, departure executor, gate legacy auto_migrate_on_join.

## Takeover control center, phase 9 (main-bot protection)
`modules/main_bot_guard.py` is the single rule: the main bot (clone_id None / not a positive number) is refused as replacement, transfer source,
departing bot and redirect target (`set_selection`, the replacement endpoint, `source_refusal`, `departure_gate`; redirect was already off for it).
A separate main-bot authorization exists (`owner_main_bot_authorize`: fresh sign-in + typed MAIN BOT + second acknowledgement THE MAIN BOT IS LIVE;
expires after 15 minutes; revocable; logged in the timeline). It is only a record: no clone-retirement code reads it, so it does not unlock the ordinary
controls. Not built: any actual main-bot operation, and a dashboard button for the authorization (endpoints only). Next: phase 10 test sweep, departure
executor, gate legacy auto_migrate_on_join.

## Takeover control center, phase 10 (sweep)
The older automatic step (`auto_migrate_on_join`) now also requires the dashboard approval "automatic transfer for newly joining replacement servers" for the
clone currently proposed (and not paused); the earlier Discord `/admin clonedata` confirmation is still needed too. "Cancel pending operations" clears
unactioned ready-for-departure marks. Acceptance status: 1 to 6 built (monitor shows no live percent); 7 holds because nothing makes a clone leave yet;
8 and 9 built; 10 depends on CI.
Still NOT built: the executor that makes an old clone leave a server, rollback from backup, per-server pause/cancel of a running transfer, a dashboard
button for the main-bot authorization, the dedicated replacement selector wording ("final retirement" has no executor).

## Automatic old-clone departure after full verification
`modules/clone_departure.py` runs in each clone's own process (never the main bot), every 60 seconds. The old clone leaves only the individual server whose
migration is recorded as `completed` and `verified`, with `planned = moved`, zero skipped records and zero failed tables. A 98% transfer is not enough.
The replacement must still be selected, online, installed in that server, and its database reachable; operations must not be paused. No per-server approval
or separate auto-departure switch is required. Partial, failed, skipped, unverified, rolled-back, or incomplete transfers leave the old clone in that server.
The old clone remains active in its other servers. Time-based 48-hour departure is disabled. Every departure is audited and `departed_at` is recorded.
This does not retire or stop the clone itself. Discord messages and panels posted by the old bot are not transferred and may need reposting by the replacement.

## Takeover final retirement
`modules/clone_retirement.py` + `owner_clone_retire` (fresh sign-in, typed RETIRE, button "Retire this clone" on each card). Refused unless final retirement is
approved for the current proposed replacement and not paused, the replacement is online, the clone is in no server and none of its takeover transfers is
unverified; never the main bot or the replacement. It reuses `admin_clones.stop()` (marks inactive; supervisor shuts the process down) and records
`clone_retired`. Nothing is deleted. Card roles now include Retiring and Retired. Not built: un-retiring (relink an owned clone to bring it back).

## Takeover: the rest (rollback, cancel, retry, main-bot button)
- **Rollback** (`owner_clone_server_rollback`, fresh sign-in + typed ROLLBACK): puts rows back from `clone_transfer_backup` for the recorded run. Only rows still
  exactly as they were moved are restored; changed or colliding rows stay and are reported. Refused if the old clone already left, if there is no backup, or for
  the main bot. Marks the server "Rolled back" (not verified, so it cannot depart).
- **Cancel (hold)** per server (`owner_clone_server_hold`): a held server is refused by the plan and transfer until resumed. A transfer already running is a single
  transaction and cannot be interrupted midway; the hold applies before it starts.
- **Retry / Transfer / Mark ready to leave / Roll back / Cancel** buttons on each row of the transfer monitor; **Main bot authorization** card (two typed confirmations).
- Still not built: live percent while a transfer runs, restoring rows that changed after the move, backup expiry, a result screen listing every table's rows.

## Backups, table results, unretire and rejoin
All four are owner-dashboard only, need a fresh sign-in and a typed word (except viewing), and are written to the activity timeline.
- **Retention:** default 30 days (7 to 365). Nothing is deleted on a timer. "Purge expired backups" deletes only expired backups of verified or
  rolled-back transfers. A purged transfer can no longer be rolled back, and rollback refuses rather than reporting success.
- **Table results:** per table backed-up, moved, skipped and failed for the latest takeover transfer of a server.
- **Unretire:** reactivates a retired clone. All takeover approvals and its pending departure marks are switched off first.
- **Rejoin:** invite the departed clone back in Discord, then confirm. It only clears the departed mark; no data moves (use Roll back).

## Live progress
While a transfer started from the dashboard runs, the page polls per-table progress. It is informational only.

## Recovering changed rows
After a rollback, rows edited on the replacement are left there. "Recover changed rows" previews, then (typed `RECOVER`, fresh sign-in) moves
them back with their current values, matched on the primary key or a plain unique index. It never overwrites an old-clone row or re-creates a
deleted one, and skips tables with no usable key. Backups with rows still left over are not purged.

## Known gaps
- Main-bot migration is not supported.

## Full-schema test
`tests/integration/test_clone_full_schema_postgres.py` builds the real schema on an empty Postgres and runs backup, transfer and the rollback row
match over every movable table it can seed with generic values (at least 90%). Tables needing special values or parent rows are printed as not seeded.

## Fleet view (Servers tab)
`owner_clone_transfer_monitor` lists one entry per server, paginated (`page`, `per_page`, `search`, `clone`, `status`). Each server has two
separate statuses: presence (who is installed) and migration (what happened to the data). Only a recorded, verified run shows as transferred.
Whether movable data exists is one existence query cached for 120 s; row counts, backup counts and history are read only for the visible page.

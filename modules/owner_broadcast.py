"""Who an owner broadcast goes to, and queueing it. Shared by /admin broadcast and the web owner panel so both
reach exactly the same people. Delivery is done by api/cron_discord_owner_broadcast.py."""
from typing import Optional

from config import DISCORD_CLONE_ADMIN_IDS

TARGETS = {
    "users": "Users",
    "admins": "Admins (clone owners and operators)",
    "servers": "Server owners",
    "modlogs": "Mod-log channels",
}


async def collect(db, sender_id: int, target: str, clone_row: Optional[dict] = None):
    """-> (kind, [(clone_id, ids)], clone_count). kind is 'user' or 'channel'. Each person appears once; the main
    bot wins over a clone. `clone_row` limits to that clone (ignored for 'admins', who are reached by the main bot)."""
    if target not in TARGETS:
        raise ValueError(f"unknown broadcast target {target!r}")
    if target == "admins":
        ids = set(await db.get_discord_clone_owner_ids())
        ids.update(DISCORD_CLONE_ADMIN_IDS)
        ids.discard(sender_id)
        return "user", [(None, list(ids))], 0

    clones = [clone_row] if clone_row else await db.list_active_discord_clones()
    bots = ([] if clone_row else [None]) + [c["clone_id"] for c in clones]
    groups, seen = [], set()
    for cid in bots:
        if target == "modlogs":
            groups.append((cid, [c["log_channel_id"] for c in await db.get_discord_modlog_channels(cid)]))
            continue
        if target == "servers":
            ids = [u for u in await db.get_discord_guild_owner_ids(cid) if u != sender_id]
        else:
            ids = await db.get_discord_bot_user_ids(cid)
        new = [u for u in ids if u not in seen]
        seen.update(new)
        groups.append((cid, new))
    return ("channel" if target == "modlogs" else "user"), groups, len(clones)


async def queue(db, broadcast_id: int, kind: str, groups: list) -> int:
    add = db.add_owner_broadcast_channel_recipients if kind == "channel" else db.add_owner_broadcast_recipients
    total = 0
    for clone_id, ids in groups:
        if ids:
            await add(broadcast_id, clone_id, ids)
            total += len(ids)
    return total

# path: modules/confession_knowledge.py

"""
What the AI knows about confessions: how they work and every rule. Built from the real constants in
modules/confession.py and modules/confession_images.py, so the numbers can't go stale when a rule changes.

Added to the AI's context only when a message looks like it is about confessions (like the command list).
The AI only DESCRIBES confessions: it can't run /confess, read a confession, or find out who wrote one.
"""

from __future__ import annotations

from modules import confession as cf
from modules import confession_images as ci

_HINTS = ("confess", "anonymous", "anon post", "pull one", "pull from network", "confession network")


def is_confession_question(message: str) -> bool:
    lowered = (message or "").lower()
    return any(h in lowered for h in _HINTS)


def guide() -> str:
    spawn = f"{cf.SPAWN_INTERVALS[0]} minutes to {cf.SPAWN_INTERVALS[-1] // 60} hours"
    return (
        "CONFESSIONS (anonymous posts in a server channel). Facts you may share and rules you must follow:\n"
        "- The only command is /confess. It opens a small menu: Confess, Send to network, and Set up (people with Manage "
        "Server). Everything else is buttons on the panel in the confession channel and under each confession.\n"
        "- A confession posts IMMEDIATELY. There is no approval and no review queue.\n"
        "- It is anonymous: members can't see who wrote it, and neither can staff or you. The bot keeps a private record "
        "only so staff can block abuse (by confession number). NEVER guess, hint at or try to find out who wrote one, "
        "and say you can't.\n"
        f"- Rules: {cf.MIN_LEN} to {cf.MAX_LEN} characters. One confession or reply per person every "
        f"{cf.COOLDOWN_SECONDS} seconds. Discord invites and @mentions are always removed. No threats, doxxing or hate.\n"
        "- Under each confession: Reply (anonymous, in a thread, up to "
        f"{cf.REPLY_MAX} characters), Report (when {cf.REPORTS_TO_HIDE} different people report one it is hidden "
        "everywhere until staff look) and Delete (its author, or staff).\n"
        f"- Pictures: {ci.FREE_IMAGES} per confession, 💎 Premium servers up to {ci.PREMIUM_IMAGES}. Not allowed on "
        "network confessions. Camera data is removed from them.\n"
        "- Pull buttons on the panel: 🎲 Pull one posts a random confession from this server's archive; 🌐 Pull from "
        "network posts a random one other servers sent to the network (needs Receive on). Pulled confessions are posted "
        f"publicly in the confession channel. Cooldown {cf.PULL_COOLDOWN_SECONDS}s per person.\n"
        "- Network: with Send on, members get a separate Send to network button. Only confessions sent that way reach "
        "other servers, and only servers with Receive on get them. Links are removed from network confessions. Each person "
        f"gets {cf.FREE_NETWORK_DAILY} network confessions a day; Premium servers have no limit. Normal confessions never "
        "leave their server.\n"
        f"- Spawns: an admin can turn on throwbacks (from every {spawn}) and the bot re-posts an old confession that is at "
        "least an hour old.\n"
        "- Staff means Manage Messages or the Confession Mods role. They moderate by confession NUMBER: remove it, ban its "
        "author or unban them, without ever seeing who it is. Admins (Manage Server) set up the channel, roles, "
        "network, pictures, spawns and the panel from /confess → Set up; Create channel makes everything in one tap.\n"
        "- 💎 Premium servers also get a custom title and colour, a role ping on every confession, a discussion thread "
        "under each one, and no network limit.\n"
        "- You can only explain this and point to the buttons. You can't post, read or remove a confession for anyone.\n"
        "- If something isn't covered here, say you're not sure and point to /confess or /help."
    )

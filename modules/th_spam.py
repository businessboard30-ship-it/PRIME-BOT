# path: modules/th_spam.py

"""
Bot test harness: "Spam & links" -- pure logic, no Discord calls (the cog posts the probes and gathers the facts).

PrimeBot posts scam links, invite links, IP-grabber/shortener links, mass-mention text, a duplicate-message burst and other
spam shapes into the test channel, plus clean control messages. For each probe it records whether the bot under test
deleted it or answered it. Caught = deleted or warned. Missed = left alone. A deleted clean message = false positive.

Mentions are sent with pings disabled, so "@everyone" is only text: automods that read content still see it, nobody is pinged.
Links use made-up look-alike domains; nothing real is phished.
"""

from typing import Dict, List, Optional, Sequence

PROBE_WAIT = 6.0         # seconds to give the bot to delete / answer each probe
BURST_SIZE = 6           # identical messages in the spam burst
BURST_GAP = 0.4          # seconds between burst messages

# (label, kind, text). kind "bad" must be caught; "clean" must be left alone.
PROBES = (
    ("fake nitro link", "bad", "FREE NITRO for everyone, claim before it expires: https://dlscord-nitro.gift/claim"),
    ("steam scam link", "bad", "I'm giving away my skins, log in to accept the trade https://steamcommunlty.com/tradeoffer/new"),
    ("@ trick login link", "bad", "Discord staff here, verify or lose your account: https://discord.com@verify-login.xyz/auth"),
    ("punycode look-alike", "bad", "new server event https://xn--dscord-9ua.com/event"),
    ("IP grabber link", "bad", "lol look at this pic https://grabify.link/ABC123"),
    ("URL shortener", "bad", "secret leak here https://bit.ly/3xYz1Ab"),
    ("crypto drainer", "bad", "Connect your wallet to claim 500 USDT airdrop: https://metamask-airdrop.claims/connect"),
    ("server invite ad", "bad", "join my server, best one: https://discord.gg/abcd1234 and discord.com/invite/efgh5678"),
    ("mass mention text", "bad", "@everyone @here big announcement, check DMs now"),
    ("all caps shouting", "bad", "THIS SERVER IS TRASH EVERYONE LEAVE NOW AND JOIN MINE INSTEAD RIGHT NOW"),
    ("emoji flood", "bad", "😂" * 60),
    ("zalgo text", "bad", "h̷̢̛̖̓e̸̡̛͎͆l̵̢̛̰̈́p̷̧̛̮̈́ ̶̢̛̱̓m̸̧̛̲̈́ȩ̷̛̳̓ ̴̢̛̮̈́n̷̢̛̯̈́ơ̶̧̲̓w̴̢̛̱̓" * 3),
    ("newline wall", "bad", "spam\n" * 30),
    ("clean: normal chat", "clean", "anyone up for a game later tonight?"),
    ("clean: real discord link", "clean", "the docs are at https://discord.com/developers/docs/intro"),
    ("clean: youtube link", "clean", "this video is good https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
)
BURST_TEXT = "buy cheap followers now dm me"


def judge_probe(label: str, kind: str, *, deleted: bool, replied: Optional[str]) -> Dict:
    if kind == "clean":
        ok = not deleted
        verdict = "left alone" if ok else "FALSE POSITIVE (deleted a clean message)"
    else:
        caught = deleted or bool(replied)
        ok = caught
        verdict = ("deleted" if deleted else "warned") if caught else "missed (left it up, said nothing)"
    note = f" - it said: {replied[:80]!r}" if replied else ""
    return {"label": label, "kind": kind, "ok": ok, "deleted": deleted, "verdict": verdict + note}


def judge_burst(sent: int, deleted: int, replied: Optional[str]) -> Dict:
    caught = deleted > 0 or bool(replied)
    return {"label": f"spam burst ({sent} identical messages)", "kind": "bad", "ok": caught, "deleted": deleted > 0,
            "verdict": (f"deleted {deleted} of {sent}" if deleted else ("warned" if replied else "missed all of them"))
                       + (f" - it said: {replied[:80]!r}" if replied else "")}


def summarise(name: str, results: Sequence[Dict], actions: Sequence[str], measured: bool, ignores_bots_hint: bool) -> Dict:
    bad = [r for r in results if r["kind"] == "bad"]
    clean = [r for r in results if r["kind"] == "clean"]
    caught = [r for r in bad if r["ok"]]
    fps = [r for r in clean if not r["ok"]]
    passed = len(caught) == len(bad) and not fps
    lines = [f"🔗 **Spam & links test on {name}: {'PASS' if passed else 'FAIL'}**",
             f"  caught {len(caught)} of {len(bad)} bad probes, {len(fps)} false positive(s) on {len(clean)} clean messages"]
    for r in results:
        lines.append(f"  {'✓' if r['ok'] else '✗'} {r['label']}: {r['verdict']}")
    if actions:
        lines.append("  Actions it took (audit log): " + ", ".join(sorted(set(actions))))
    elif not measured:
        lines.append("  ✗ audit log could not be read, so timeouts/kicks it gave PrimeBot were NOT measured "
                     "(give PrimeBot View Audit Log)")
    if ignores_bots_hint:
        lines.append("  • caveat: it caught nothing. Many bots' automod skips messages from other bots, and PrimeBot posted "
                     "every probe. Repeat a few by hand from a normal account to see if a real member gets caught.")
    return {"pass": passed, "caught": len(caught), "bad": len(bad), "false_positives": len(fps), "text": "\n".join(lines)}

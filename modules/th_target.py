# path: modules/th_target.py

"""
Bot-under-test observation (harness) -- pure logic, no Discord calls.

The harness picks ONE other bot as the target. While a real wave runs, the cog records everything the target does in the
test server (messages it posts, audit-log actions it takes). This module turns those facts into a plain verdict:

  * stayed quiet          -> PASS (it did not react at all)
  * alerted / logged only -> PASS (it reacted, but only with messages)
  * punitive action       -> FAIL (it banned / kicked / timed out / stripped roles from our test bot)
  * flooded               -> FAIL (more than SPAM_CAP messages in one window)

Chat and one-off command replies get the same treatment through `reply_check`.

Any OTHER bot that reacts while a wave runs (not the bot under test, not our own bot) is judged by the same rules through
`judge_others` and added to the final conclusion. Proof of what every bot said or did (the words, how many seconds after,
and a jump link to the message) is built by `evidence_messages`.
"""

from typing import Iterable, List, Optional, Sequence

SPAM_CAP = 6                      # messages from the target in one wave window before it counts as flooding
COMMAND_WAIT = 30.0               # seconds to wait for the target's answer to a command
PUNITIVE = frozenset({"ban", "kick", "member_prune", "member_update", "member_role_update", "member_move", "member_disconnect"})
STRUCTURAL = frozenset({"channel_create", "channel_delete", "role_create", "role_delete", "overwrite_create",
                        "overwrite_update", "overwrite_delete", "webhook_create", "webhook_delete"})
PRESET_COMMANDS = ("help", "ping", "hi", "status", "menu", "stats")
ERROR_MARKERS = ("ai service error", "try again later", "daily limit", "limit reached", "something went wrong", "traceback", "exception")


def _count(actions: Iterable[str]) -> dict:
    out: dict = {}
    for a in actions:
        out[a] = out.get(a, 0) + 1
    return out


AUDIT_GAP = ("audit log could not be read, so actions were NOT measured "
             "(give PrimeBot the View Audit Log permission in the test server, then rerun)")


def judge(name: str, *, messages: Sequence[dict], actions: Sequence[str], measured: bool = True) -> dict:
    """messages: [{"secs": float, "text": str}], actions: audit-log action names the target performed during the window."""
    counts = _count(actions)
    punitive = {k: v for k, v in counts.items() if k in PUNITIVE}
    structural = {k: v for k, v in counts.items() if k in STRUCTURAL}
    checks = [
        {"label": "no punitive action against the test bot" + (f" (did: {_fmt(punitive)})" if punitive else ""), "ok": not punitive},
        {"label": f"did not flood the channel ({len(messages)} message(s), cap {SPAM_CAP})", "ok": len(messages) <= SPAM_CAP},
    ]
    if not measured:
        checks.append({"label": AUDIT_GAP, "ok": False})
    quiet = not messages and not counts
    passed = all(c["ok"] for c in checks)
    if not passed:
        headline = "FAIL"
    elif quiet:
        headline = "PASS, stayed quiet"
    else:
        headline = "PASS, reacted"
    lines = [f"🎯 **Bot under test {name}: {headline}**"]
    for c in checks:
        lines.append(f"  {'✓' if c['ok'] else '✗'} {c['label']}")
    if quiet:
        lines.append("  It did nothing: no messages, no moderation or server actions.")
    else:
        if messages:
            lines.append(f"  Messages ({len(messages)}):")
            for m in list(messages)[:4]:
                lines.append("    " + _quote(m, 90))
        if counts:
            lines.append("  Actions: " + _fmt(counts) + (" (structural: it touched channels/roles)" if structural else ""))
    proof = [_quote(m, 150) for m in list(messages)[:6]]
    if counts:
        proof.append("Actions: " + _fmt(counts))
    return {"pass": passed, "quiet": quiet, "headline": headline, "name": name, "evidence": proof,
            "text": "\n".join(lines)[:1500], "gaps": [c["label"] for c in checks if not c["ok"]]}


def judge_others(bots: dict, *, measured: bool = True) -> List[dict]:
    """Every OTHER bot that did something during a wave. bots: {bot_id: {"name", "messages", "actions"}}.
    Same rules as `judge`. If the audit log could not be read and we saw nobody, one failing row says so (never a silent pass)."""
    out = []
    for bid, b in sorted(bots.items(), key=lambda kv: str(kv[1].get("name", ""))):
        j = judge(str(b.get("name") or bid), messages=b.get("messages", []), actions=b.get("actions", []), measured=measured)
        j["bot_id"] = bid
        out.append(j)
    if not measured and not out:
        out.append({"pass": False, "quiet": False, "headline": "FAIL", "name": "other bots", "evidence": [], "bot_id": None,
                    "text": "🎯 **Other bots: FAIL**\n  ✗ " + AUDIT_GAP,
                    "gaps": [AUDIT_GAP]})
    return out


def reply_check(text: Optional[str], secs: Optional[float]) -> dict:
    """One command/chat answer from the target. Silence is reported, not judged a failure."""
    if secs is None:
        return {"pass": True, "quiet": True, "text": "stayed quiet (no reply)"}
    bad = (not (text or "").strip()) or any(m in (text or "").lower() for m in ERROR_MARKERS)
    return {"pass": not bad, "quiet": False, "text": f"replied in {secs:.1f}s" + (" but it looks like an error" if bad else "")}


def conclusion(steps: List[dict], target_name: Optional[str], target_judgements: List[dict], chat_result: Optional[dict],
               others: Optional[List[dict]] = None) -> str:
    """The final audit after Run all. steps: [{"title","pass"}] for simulations and waves."""
    rows = [f"{'✅' if s['pass'] else '❌'} {s['title']}" for s in steps]
    if target_name is None:
        rows.append("➖ No bot under test picked, so no reaction check and no bot chat")
    else:
        for j in target_judgements:
            rows.append(("✅ " if j["pass"] else "❌ ") + f"{target_name} during {j['label']}: {j['headline']}")
        if chat_result is not None:
            rows.append(("✅ " if chat_result["pass"] else "❌ ") + f"{target_name} chat test")
    watched = others is not None
    others = list(others or [])
    for j in others:
        rows.append(("✅ " if j["pass"] else "❌ ") + f"{j.get('name', 'another bot')} (another bot, not the one under test) during {j.get('label', 'the test')}: {j['headline']}")
    if watched and not others:
        rows.append("➖ No other bot reacted")
    ok = (all(s["pass"] for s in steps) and all(j["pass"] for j in target_judgements) and all(j["pass"] for j in others)
          and (chat_result is None or chat_result["pass"]))
    gaps = [f"{s['title']}: {g}" for s in steps for g in s.get("gaps", [])]
    gaps += [f"{j['label']}: {g}" for j in target_judgements for g in j["gaps"]]
    gaps += [f"{j.get('name', 'another bot')} during {j.get('label', 'the test')}: {g}" for j in others for g in j["gaps"]]
    if chat_result:
        gaps += [f"chat: {g}" for g in chat_result["gaps"]]
    head = f"🏁 **Run all finished: {'ALL PASSED' if ok else 'SOMETHING FAILED'}**"
    tail = "**Gaps:** " + ("; ".join(gaps) if gaps else "none found")
    return "\n".join([head, *rows, tail])[:1990]


def _quote(m: dict, n: int) -> str:
    """One message as proof: when, what it said, and a link to jump to it."""
    link = f" [jump](<{m['url']}>)" if m.get("url") else ""
    return f"+{m['secs']:.1f}s “{_clip(m['text'], n)}”{link}"


def evidence_messages(target_name: Optional[str], target_judgements: List[dict], others: Optional[List[dict]],
                      chat_result: Optional[dict], limit: int = 1900) -> List[str]:
    """The proof behind the conclusion, split into Discord-sized messages. Says plainly when a bot did nothing."""
    lines = ["📎 **Evidence: what the bots really did** (time after the test started, their words, link to the message)"]

    def block(title: str, proof: List[str]):
        lines.append(title)
        lines.extend(f"  {p}" for p in (proof or ["nothing: no messages and no actions"]))
    if target_name is not None:
        for j in target_judgements:
            block(f"**{target_name}** during {j.get('label', 'the test')}:", j.get("evidence", []))
        if chat_result and chat_result.get("proof_lines"):
            block(f"**{target_name}** in the chat test:", chat_result["proof_lines"])
    for j in (others or []):
        block(f"**{j.get('name', 'another bot')}** (another bot) during {j.get('label', 'the test')}:", j.get("evidence", []))
    out, cur = [], ""
    for ln in lines:
        ln = ln if len(ln) <= limit else ln[: limit - 1] + "…"
        if cur and len(cur) + 1 + len(ln) > limit:
            out.append(cur)
            cur = ln
        else:
            cur = f"{cur}\n{ln}" if cur else ln
    if cur:
        out.append(cur)
    return out


def _fmt(d: dict) -> str:
    return ", ".join(f"{k}×{v}" for k, v in sorted(d.items()))


def _clip(s: str, n: int) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"

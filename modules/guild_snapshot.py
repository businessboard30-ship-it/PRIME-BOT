# path: modules/guild_snapshot.py

"""
Server snapshot / restore for the bot test harness (phase 2 of docs/BOT_TEST_HARNESS_PLAN.md).

Duck-typed on purpose: `capture` only reads plain attributes of the guild, roles and channels, so the whole module is
tested against a fake guild. Nothing here decides WHETHER a restore may run (that is modules/test_harness.check_gates,
checked by the cog before every call); this module only knows HOW.

Saved: roles (name, colour, permissions, position, hoist, mentionable), categories, text/news/voice/stage/forum channels
(name, topic, nsfw, slowmode, bitrate, user limit, parent, position), permission overwrites, and a small settings subset
(verification level, system channel, rules channel).
NOT saved / not restorable (said up front in every report): message history, deleted messages, bans of real users,
webhook tokens, integrations, threads, member role assignments (no test members exist yet), managed (bot/integration)
roles and channel types other than the five above.

Restore is diff-based: capture the live server, plan the smallest set of operations that turns it back into the snapshot,
apply them slowly, then capture again and plan again. An empty second plan IS the verification.
Reuse first, create last. Items are matched by saved id; a snapshot item whose id is gone is matched to a live one with the
same type and (safely normalised) name, preferring the same parent. That is what happens when anti-nuke already recreated a
deleted channel, or when the channel was simply never deleted: we restore its settings, permissions, category and position
instead of creating a duplicate. A match is only accepted when it is one-to-one: if several live items could be the one,
nothing is picked, nothing is created and the item is reported as AMBIGUOUS for a person to choose.
A channel is only created when no live match exists and the bot may create channels. A refused creation (403) is reported
once, is not retried, and only the items that depend on it are skipped.
Nothing is deleted unless the caller passes delete_extras=True (only the test harness does, in its own test guild).
"""

import asyncio
import hashlib
import json
import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import discord

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = 1
CATEGORY = "category"
RESTORABLE_CHANNEL_TYPES = ("text", "news", "voice", "stage_voice", "forum")


# ── capture ───────────────────────────────────────────────────────────────

def _val(x):
    return getattr(x, "value", x)


def _type_name(ch) -> str:
    t = getattr(ch, "type", None)
    return str(getattr(t, "name", t))


def _target_kind(target) -> str:
    return "role" if hasattr(target, "permissions") and not hasattr(target, "guild_permissions") else "member"


def _overwrites(ch) -> List[Dict[str, Any]]:
    out = []
    for target, ow in (getattr(ch, "overwrites", None) or {}).items():
        allow, deny = ow.pair()
        out.append({"id": int(target.id), "kind": _target_kind(target), "allow": int(_val(allow)), "deny": int(_val(deny))})
    out.sort(key=lambda o: (o["kind"], o["id"]))
    return out


def _channel_dict(ch) -> Dict[str, Any]:
    return {
        "id": int(ch.id), "name": ch.name, "type": _type_name(ch),
        "category_id": (int(ch.category_id) if getattr(ch, "category_id", None) else None),
        "position": int(getattr(ch, "position", 0) or 0),
        "topic": getattr(ch, "topic", None), "nsfw": bool(getattr(ch, "nsfw", False)),
        "slowmode": int(getattr(ch, "slowmode_delay", 0) or 0),
        "bitrate": getattr(ch, "bitrate", None), "user_limit": getattr(ch, "user_limit", None),
        "overwrites": _overwrites(ch),
    }


def capture(guild) -> Dict[str, Any]:
    """Deterministic, JSON-safe picture of the server's structure (no timestamps, so two captures compare equal)."""
    roles = [{
        "id": int(r.id), "name": r.name, "color": int(_val(r.color)), "permissions": int(_val(r.permissions)),
        "position": int(r.position), "hoist": bool(r.hoist), "mentionable": bool(r.mentionable),
        "managed": bool(r.managed), "default": bool(r.is_default()),
    } for r in guild.roles]
    categories, channels = [], []
    for ch in guild.channels:
        d = _channel_dict(ch)
        (categories if d["type"] == CATEGORY else channels).append(d)
    sysch, rules = getattr(guild, "system_channel", None), getattr(guild, "rules_channel", None)
    return {
        "version": SNAPSHOT_VERSION, "guild_id": int(guild.id),
        "settings": {"verification_level": int(_val(getattr(guild, "verification_level", 0)) or 0),
                     "system_channel_id": int(sysch.id) if sysch else None,
                     "rules_channel_id": int(rules.id) if rules else None},
        "roles": sorted(roles, key=lambda r: r["id"]),
        "categories": sorted(categories, key=lambda c: c["id"]),
        "channels": sorted(channels, key=lambda c: c["id"]),
    }


def _hash(snap: Dict[str, Any]) -> str:
    body = {k: v for k, v in snap.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def seal(snap: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(snap)
    out["hash"] = _hash(out)
    return out


def verify(snap: Any) -> bool:
    """True only for an intact snapshot of the supported version (a corrupt one must never start a run)."""
    try:
        return bool(snap.get("hash")) and snap["hash"] == _hash(snap) and snap.get("version") == SNAPSHOT_VERSION
    except Exception:
        return False


def summary(snap: Dict[str, Any]) -> str:
    return (f"{len(snap['roles'])} roles, {len(snap['categories'])} categories, {len(snap['channels'])} channels")


# ── matching ──────────────────────────────────────────────────────────────

def norm_name(name, *, channel: bool = True) -> str:
    """Safe comparison key: Unicode-normalised (NFKC), case-folded, trimmed. Channel names also treat spaces, underscores and
    hyphens as one separator (Discord turns spaces into hyphens). Emoji and decoration are NOT stripped: a looser match could
    pair up two different channels."""
    s = unicodedata.normalize("NFKC", str(name or "")).casefold().strip()
    return re.sub(r"[\s_\-]+", "-", s) if channel else re.sub(r"\s+", " ", s)


def _match(snap_items, cur_items, tiers, skip=lambda s: False):
    """Returns (mapping, how, ambiguous): snapshot id -> live id, how each was matched ("id" or "name"), and the snapshot
    items that more than one live item could be (snapshot id -> live candidate ids).
    Tier 0 is the saved id. Each later tier (a key function) only accepts a ONE-to-ONE pairing among what is still unmatched:
    two live items with the same key, or two snapshot items sharing one, are never paired arbitrarily."""
    cur_by_id = {c["id"]: c for c in cur_items}
    mapping: Dict[int, int] = {}
    how: Dict[int, str] = {}
    used = set()
    for s in snap_items:
        if s["id"] in cur_by_id:
            mapping[s["id"]] = s["id"]
            how[s["id"]] = "id"
            used.add(s["id"])
    ambiguous: Dict[int, List[int]] = {}
    for key in tiers:
        want: Dict[Any, List[dict]] = {}
        for s in snap_items:
            if s["id"] in mapping or skip(s):
                continue
            k = key(s, mapping)
            if k is not None:
                want.setdefault(k, []).append(s)
        have: Dict[Any, List[dict]] = {}
        for c in cur_items:
            if c["id"] in used or skip(c):
                continue
            k = key(c, None)
            if k is not None and k in want:
                have.setdefault(k, []).append(c)
        for k, ss in want.items():
            cs = have.get(k, [])
            if not cs:
                continue
            if len(ss) == 1 and len(cs) == 1:
                mapping[ss[0]["id"]] = cs[0]["id"]
                how[ss[0]["id"]] = "name"
                used.add(cs[0]["id"])
            else:
                for s in ss:
                    ambiguous[s["id"]] = sorted(c["id"] for c in cs)
    return mapping, how, {sid: c for sid, c in ambiguous.items() if sid not in mapping}


def build_matches(snap: Dict[str, Any], cur: Dict[str, Any]) -> Dict[str, Any]:
    roles, rhow, ramb = _match(snap["roles"], cur["roles"], [lambda r, m: norm_name(r["name"], channel=False)],
                               skip=lambda r: r["managed"] or r["default"])
    cats, chow, camb = _match(snap["categories"], cur["categories"], [lambda c, m: norm_name(c["name"])])

    def same_parent(c, m):
        if m is None:                       # live side: its parent is already a live id
            return (c["type"], norm_name(c["name"]), c["category_id"])
        if c["category_id"] is None:
            return (c["type"], norm_name(c["name"]), None)
        parent = cats.get(c["category_id"])
        return None if parent is None else (c["type"], norm_name(c["name"]), parent)

    def any_parent(c, m):                   # a channel somebody moved to another category is still that channel
        return (c["type"], norm_name(c["name"]))
    chans, nhow, namb = _match(snap["channels"], cur["channels"], [same_parent, any_parent],
                               skip=lambda c: c["type"] not in RESTORABLE_CHANNEL_TYPES)
    amb: Dict[int, Dict[str, Any]] = {}
    for kind, group, names in (("role", ramb, snap["roles"]), ("category", camb, snap["categories"]), ("channel", namb, snap["channels"])):
        by_id = {i["id"]: i for i in names}
        for sid, cands in group.items():
            amb[sid] = {"kind": kind, "name": by_id[sid]["name"], "candidates": cands}
    return {"idmap": {**roles, **cats, **chans}, "how": {**rhow, **chow, **nhow}, "ambiguous": amb}


def build_idmap(snap: Dict[str, Any], cur: Dict[str, Any]) -> Dict[int, int]:
    return build_matches(snap, cur)["idmap"]


# ── planning ──────────────────────────────────────────────────────────────

def _expected_overwrites(sov, idmap) -> Tuple[Dict[Tuple[str, int], Tuple[int, int]], bool]:
    """Snapshot overwrites expressed in LIVE ids. Second value is True when some role target has no live role yet."""
    exp, unresolved = {}, False
    for o in sov:
        if o["kind"] == "role":
            live = idmap.get(o["id"])
            if live is None:
                unresolved = True
                continue
            exp[("role", live)] = (o["allow"], o["deny"])
        else:
            exp[("member", o["id"])] = (o["allow"], o["deny"])
    return exp, unresolved


def _order(items, idmap, position_of) -> List[int]:
    return [idmap[i["id"]] for i in sorted(items, key=lambda i: (position_of(i), i["id"])) if i["id"] in idmap]


_FIELDS = ("name", "topic", "nsfw", "slowmode", "bitrate", "user_limit")


def plan_restore(snap: Dict[str, Any], cur: Dict[str, Any], *, delete_extras: bool = False) -> Dict[str, Any]:
    """Return {"ops": [...], "idmap": {...}, "notes": [...], "items": [...], "ambiguous": {...}}. Ops are plain dicts (see apply_plan).
    `items` is one row per snapshot role/category/channel that decides how the restore report words it."""
    m = build_matches(snap, cur)
    idmap, how, amb = m["idmap"], m["how"], m["ambiguous"]
    notes: List[str] = []
    cur_roles = {r["id"]: r for r in cur["roles"]}
    cur_cats = {c["id"]: c for c in cur["categories"]}
    cur_chans = {c["id"]: c for c in cur["channels"]}
    ops: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []

    def add(op, **kw):
        ops.append({"op": op, **kw})

    def item(s, kind, state, **kw):
        items.append({"sid": s["id"], "name": s["name"], "kind": kind, "state": state, "how": how.get(s["id"]), **kw})

    def ambiguous_note(kind, s):
        notes.append(f"{kind} {s['name']!r} could be any of {len(amb[s['id']]['candidates'])} existing ones: nothing created or changed, pick one by hand")
        item(s, kind, "ambiguous", candidates=len(amb[s["id"]]["candidates"]))

    # roles
    role_struct = False
    for s in snap["roles"]:
        if s["managed"]:
            if s["id"] not in idmap:
                notes.append(f"managed role {s['name']!r} is gone and cannot be recreated by the bot")
            continue
        if s["id"] in amb:
            ambiguous_note("role", s)
            continue
        live = cur_roles.get(idmap.get(s["id"]))
        if live is None:
            role_struct = True
            add("create_role", sid=s["id"], name=s["name"], data={k: s[k] for k in ("name", "color", "permissions", "hoist", "mentionable")})
            item(s, "role", "create")
            continue
        item(s, "role", "matched")
        ch = {k: s[k] for k in ("name", "color", "permissions", "hoist", "mentionable") if live[k] != s[k]}
        if how.get(s["id"]) == "name":
            ch.pop("name", None)                 # matched by name: already the same role, do not restyle its name
        if s["default"]:
            ch = {k: v for k, v in ch.items() if k == "permissions"}   # @everyone: only its permissions
        if ch:
            role_struct = True
            add("edit_role", sid=s["id"], name=s["name"], changes=ch)

    # categories
    cat_struct = False
    for s in snap["categories"]:
        if s["id"] in amb:
            ambiguous_note("category", s)
            continue
        live = cur_cats.get(idmap.get(s["id"]))
        if live is None:
            cat_struct = True
            add("create_category", sid=s["id"], name=s["name"])
            item(s, "category", "create")
            continue
        item(s, "category", "matched")
        if live["name"] != s["name"] and how.get(s["id"]) == "id":
            cat_struct = True
            add("edit_category", sid=s["id"], name=s["name"], changes={"name": s["name"]})

    # channels
    chan_struct = False
    for s in snap["channels"]:
        if s["type"] not in RESTORABLE_CHANNEL_TYPES:
            notes.append(f"channel {s['name']!r} has unsupported type {s['type']!r}: not restorable")
            item(s, "channel", "unsupported", type=s["type"])
            continue
        if s["id"] in amb:
            ambiguous_note("channel", s)
            continue
        live = cur_chans.get(idmap.get(s["id"]))
        if live is None:
            chan_struct = True
            add("create_channel", sid=s["id"], name=s["name"], ctype=s["type"], category_sid=s["category_id"],
                data={k: s.get(k) for k in _FIELDS})
            item(s, "channel", "create")
            continue
        item(s, "channel", "matched")
        ch = {k: s[k] for k in _FIELDS if k in s and live.get(k) != s[k]}
        if how.get(s["id"]) == "name":
            ch.pop("name", None)                 # matched by name: it already carries the name we would set
        want_parent = idmap.get(s["category_id"]) if s["category_id"] is not None else None
        # a parent that does not exist yet (it is about to be recreated) can never equal the channel's current one
        parent_changes = (s["category_id"] is not None and (s["category_id"] not in idmap or want_parent != live["category_id"])) or \
                         (s["category_id"] is None and live["category_id"] is not None)
        if s["category_id"] is not None and s["category_id"] in amb:
            parent_changes = False               # its category is ambiguous: leave the channel where it is
        if parent_changes:
            ch["category_sid"] = s["category_id"]
        if ch:
            chan_struct = True
            add("edit_channel", sid=s["id"], name=s["name"], changes=ch)

    # overwrites (categories + channels share one id namespace). Runs against the MATCHED live channel, not only new ones.
    for s in snap["categories"] + [c for c in snap["channels"] if c["type"] in RESTORABLE_CHANNEL_TYPES]:
        if s["id"] in amb:
            continue
        live = cur_cats.get(idmap.get(s["id"])) or cur_chans.get(idmap.get(s["id"]))
        exp, unresolved = _expected_overwrites(s["overwrites"], idmap)
        if live is None:
            if s["overwrites"]:
                add("set_overwrites", sid=s["id"], name=s["name"], overwrites=s["overwrites"])
            continue
        have = {(o["kind"], o["id"]): (o["allow"], o["deny"]) for o in live["overwrites"]}
        if have != exp or unresolved:
            add("set_overwrites", sid=s["id"], name=s["name"], overwrites=s["overwrites"])

    # extras: live items the snapshot does not know. NEVER deleted unless the caller opted in, and never a possible match.
    mapped_live = set(idmap.values())
    maybe_live = {c for a in amb.values() for c in a["candidates"]}
    protected = mapped_live | maybe_live
    extra_ch = [c for c in cur["channels"] if c["id"] not in protected]
    extra_cat = [c for c in cur["categories"] if c["id"] not in protected]
    extra_roles = [r for r in cur["roles"] if r["id"] not in protected and not r["managed"] and not r["default"]]
    if delete_extras:
        for c in extra_ch:
            add("delete_channel", live_id=c["id"], name=c["name"])
        for c in extra_cat:
            add("delete_category", live_id=c["id"], name=c["name"])
        for r in extra_roles:
            add("delete_role", live_id=r["id"], name=r["name"])
    elif extra_ch or extra_cat or extra_roles:
        notes.append(f"left untouched (not in the snapshot): {len(extra_ch)} channel(s), {len(extra_cat)} categor(ies), {len(extra_roles)} role(s)")

    # order (relative order only: absolute numbers shift whenever anything is created or deleted)
    deleted = {o["live_id"] for o in ops if o["op"].startswith("delete_")}
    live_roles = [r for r in cur["roles"] if r["id"] not in deleted and not r["managed"] and not r["default"]]
    snap_roles = [r for r in snap["roles"] if not r["managed"] and not r["default"] and r["id"] not in amb]
    want_roles = _order(snap_roles, idmap, lambda r: r["position"])
    have_roles = [r["id"] for r in sorted(live_roles, key=lambda r: (r["position"], r["id"])) if r["id"] in set(want_roles)]
    if role_struct or have_roles != want_roles:
        if want_roles:
            add("reorder_roles", order=[r["id"] for r in sorted(snap_roles, key=lambda r: (r["position"], r["id"]))])

    snap_cats = [c for c in snap["categories"] if c["id"] not in amb]
    live_cats = [c for c in cur["categories"] if c["id"] not in deleted]
    want_cats = _order(snap_cats, idmap, lambda c: c["position"])
    have_cats = [c["id"] for c in sorted(live_cats, key=lambda c: (c["position"], c["id"])) if c["id"] in set(want_cats)]
    groups: Dict[Optional[int], List[int]] = {}
    for s in sorted([c for c in snap["channels"] if c["type"] in RESTORABLE_CHANNEL_TYPES and c["id"] not in amb],
                    key=lambda c: (c["position"], c["id"])):
        groups.setdefault(s["category_id"], []).append(s["id"])
    order_wrong = have_cats != want_cats
    for parent, sids in groups.items():
        want = [idmap[i] for i in sids if i in idmap]
        live_parent = idmap.get(parent) if parent is not None else None
        have = [c["id"] for c in sorted(cur["channels"], key=lambda c: (c["position"], c["id"]))
                if c["id"] not in deleted and c["category_id"] == live_parent and c["id"] in set(want)]
        if have != want:
            order_wrong = True
    if cat_struct or chan_struct or order_wrong:
        add("reorder_channels", categories=[c["id"] for c in sorted(snap_cats, key=lambda c: (c["position"], c["id"]))],
            groups=[{"parent": p, "order": sids} for p, sids in groups.items()])

    # settings
    want = snap.get("settings") or {}
    have = cur.get("settings") or {}
    changes = {}
    if "verification_level" in want and want["verification_level"] != have.get("verification_level"):
        changes["verification_level"] = want["verification_level"]
    for k in ("system_channel_id", "rules_channel_id"):
        sid = want.get(k)
        if sid is not None and sid not in amb and idmap.get(sid) != have.get(k):
            changes[k] = sid
    if changes:
        add("edit_settings", changes=changes)

    return {"ops": ops, "idmap": idmap, "notes": notes, "items": items, "ambiguous": amb}


def describe(op: Dict[str, Any]) -> str:
    kind = op["op"]
    name = op.get("name")
    if kind in ("create_role", "create_category", "create_channel"):
        return f"create missing {kind.split('_')[1]} {name!r}"
    if kind in ("edit_role", "edit_category", "edit_channel"):
        return f"fix {kind.split('_')[1]} {name!r} ({', '.join(sorted(op['changes']))})"
    if kind.startswith("delete_"):
        return f"remove added {kind.split('_')[1]} {name!r}"
    if kind == "set_overwrites":
        return f"fix permission overwrites on {name!r}"
    if kind == "edit_settings":
        return f"fix server settings ({', '.join(sorted(op['changes']))})"
    return kind.replace("_", " ")


# ── apply ─────────────────────────────────────────────────────────────────

class _Skip(Exception):
    """An op that cannot run because something it depends on was not restored. Reported, but it is not a second failure."""


class _PermDenied(Exception):
    """The bot knows (from its own permissions) that Discord would refuse this call."""


def _is_forbidden(exc: BaseException) -> bool:
    return isinstance(exc, (_PermDenied, discord.Forbidden)) or getattr(exc, "status", None) == 403


def _need(guild, perm: str, label: str) -> None:
    me = getattr(guild, "me", None)
    if me is not None and not getattr(me.guild_permissions, perm, True):
        raise _PermDenied(f"the bot lacks the {label} permission")


def _family(kind: str) -> Optional[str]:
    return {"create_role": "role", "create_category": "channel", "create_channel": "channel"}.get(kind)


async def _live_overwrites(guild, ch, sov, idmap) -> Tuple[Dict[Any, discord.PermissionOverwrite], List[str]]:
    """Snapshot overwrites as live targets. A role or member that cannot be found is reported; if the channel already has an
    overwrite for that target it is carried over unchanged instead of being wiped."""
    out: Dict[Any, discord.PermissionOverwrite] = {}
    missing: List[str] = []
    current = {(("role" if _target_kind(t) == "role" else "member"), int(t.id)): (t, ow) for t, ow in (getattr(ch, "overwrites", None) or {}).items()}
    for o in sov:
        target = None
        if o["kind"] == "role":
            live_id = idmap.get(o["id"])
            target = guild.get_role(live_id) if live_id else None
        else:
            target = guild.get_member(o["id"])
            if target is None and hasattr(guild, "fetch_member"):
                try:
                    target = await guild.fetch_member(o["id"])
                except Exception:  # noqa: BLE001 -- left the server or not reachable: reported below
                    target = None
        if target is not None:
            out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"]), discord.Permissions(o["deny"]))
            continue
        missing.append(f"{o['kind']} {o['id']}")
        keep = current.get((o["kind"], o["id"]) if o["kind"] == "member" else ("role", idmap.get(o["id"], -1)))
        if keep is not None:
            out[keep[0]] = keep[1]
    return out, missing


async def _do(guild, op, idmap, reason) -> Optional[str]:
    """Run one op. Returns an optional warning (something that could not be applied but did not fail the op)."""
    kind = op["op"]
    cat = lambda sid: (guild.get_channel(idmap[sid]) if sid is not None and sid in idmap else None)  # noqa: E731
    if kind == "create_role":
        _need(guild, "manage_roles", "Manage Roles")
        d = op["data"]
        r = await guild.create_role(name=d["name"], colour=discord.Colour(d["color"]), permissions=discord.Permissions(d["permissions"]),
                                    hoist=d["hoist"], mentionable=d["mentionable"], reason=reason)
        idmap[op["sid"]] = r.id
    elif kind == "edit_role":
        if op["sid"] not in idmap:
            raise _Skip("its role was not restored")
        c = dict(op["changes"])
        if "color" in c:
            c["colour"] = discord.Colour(c.pop("color"))
        if "permissions" in c:
            c["permissions"] = discord.Permissions(c["permissions"])
        await guild.get_role(idmap[op["sid"]]).edit(reason=reason, **c)
    elif kind == "create_category":
        _need(guild, "manage_channels", "Manage Channels")
        idmap[op["sid"]] = (await guild.create_category(op["name"], reason=reason)).id
    elif kind == "edit_category":
        if op["sid"] not in idmap:
            raise _Skip("its category was not restored")
        await guild.get_channel(idmap[op["sid"]]).edit(name=op["changes"]["name"], reason=reason)
    elif kind == "create_channel":
        d, parent = op["data"], cat(op["category_sid"])
        if op["category_sid"] is not None and parent is None:
            raise _Skip("its category was not restored")
        _need(guild, "manage_channels", "Manage Channels")
        common = dict(category=parent, reason=reason)
        t = op["ctype"]
        if t in ("text", "news"):
            ch = await guild.create_text_channel(d["name"], topic=d["topic"], nsfw=bool(d["nsfw"]), slowmode_delay=d["slowmode"] or 0,
                                                 news=(t == "news"), **common)
        elif t == "voice":
            kw = {k: v for k, v in (("bitrate", d["bitrate"]), ("user_limit", d["user_limit"])) if v is not None}
            ch = await guild.create_voice_channel(d["name"], **kw, **common)
        elif t == "stage_voice":
            ch = await guild.create_stage_channel(d["name"], **common)
        else:
            ch = await guild.create_forum(d["name"], topic=d["topic"], nsfw=bool(d["nsfw"]), slowmode_delay=d["slowmode"] or 0, **common)
        idmap[op["sid"]] = ch.id
    elif kind == "edit_channel":
        if op["sid"] not in idmap:
            raise _Skip("its channel was not restored")
        c = dict(op["changes"])
        if "category_sid" in c:
            sid = c.pop("category_sid")
            parent = cat(sid)
            if sid is not None and parent is None:
                raise _Skip("its category was not restored")
            c["category"] = parent
        if "slowmode" in c:
            c["slowmode_delay"] = c.pop("slowmode")
        await guild.get_channel(idmap[op["sid"]]).edit(reason=reason, **c)
    elif kind == "set_overwrites":
        if op["sid"] not in idmap:
            raise _Skip("its channel was not restored")
        ch = guild.get_channel(idmap[op["sid"]])
        ows, missing = await _live_overwrites(guild, ch, op["overwrites"], idmap)
        if op["overwrites"] and not ows and missing:
            raise _Skip("none of its permission targets could be found: " + ", ".join(missing[:4]))
        await ch.edit(overwrites=ows, reason=reason)
        if missing:
            return f"{len(missing)} permission target(s) not found and left as they were: " + ", ".join(missing[:4])
    elif kind in ("delete_channel", "delete_category"):
        ch = guild.get_channel(op["live_id"])
        if ch is not None:
            await ch.delete(reason=reason)
    elif kind == "delete_role":
        r = guild.get_role(op["live_id"])
        if r is not None:
            await r.delete(reason=reason)
    elif kind == "reorder_roles":
        positions = {}
        for pos, sid in enumerate(op["order"], start=1):
            r = guild.get_role(idmap.get(sid)) if sid in idmap else None
            if r is not None:
                positions[r] = pos
        if positions:
            await guild.edit_role_positions(positions=positions, reason=reason)
    elif kind == "reorder_channels":
        for i, sid in enumerate(op["categories"]):
            c = cat(sid)
            if c is not None and c.position != i:
                await c.edit(position=i, reason=reason)
        for g in op["groups"]:
            for i, sid in enumerate(g["order"]):
                c = cat(sid)
                if c is not None and c.position != i:
                    await c.edit(position=i, reason=reason)
    elif kind == "edit_settings":
        c, kw = op["changes"], {}
        if "verification_level" in c:
            kw["verification_level"] = discord.VerificationLevel(c["verification_level"])
        if "system_channel_id" in c:
            kw["system_channel"] = cat(c["system_channel_id"])
        if "rules_channel_id" in c:
            kw["rules_channel"] = cat(c["rules_channel_id"])
        await guild.edit(reason=reason, **kw)
    else:
        raise ValueError(f"unknown op {kind}")
    return None


async def apply_plan(guild, plan: Dict[str, Any], *, reason: str, pause: float = 0.5, sleep=asyncio.sleep,
                     max_consecutive_failures: int = 5, still_allowed=lambda: True) -> Dict[str, Any]:
    """Run the ops one at a time with a pause between Discord calls. A failed op is recorded and skipped (a restore
    that gives up on the first hiccup is worse than one that reports what it could not do); five failures in a row
    abort. A refused creation (403 / missing permission) is reported once per kind of thing and never retried: the rest of
    that kind is skipped, not failed, and it does not count towards the abort. `still_allowed()` is the handler gate,
    re-checked before EVERY op."""
    idmap = dict(plan["idmap"])
    done, failed, skipped, aborted, streak = 0, [], [], False, 0
    outcomes: List[Dict[str, Any]] = []
    refused: Dict[str, str] = {}
    for op in plan["ops"]:
        if not still_allowed():
            aborted = True
            failed.append(("gate closed mid-restore", "the test-guild gate no longer passes"))
            break
        out = {"op": op, "status": "done", "why": "", "warning": None}
        fam = _family(op["op"])
        try:
            if fam and fam in refused:
                # reported per item, but it is neither retried nor counted as another failure
                why = f"creating was already refused ({refused[fam]}); not retried"
                out.update(status="failed_permissions", why=why)
                skipped.append((describe(op), why))
                outcomes.append(out)
                continue
            out["warning"] = await _do(guild, op, idmap, reason)
            done += 1
            streak = 0
        except asyncio.CancelledError:
            raise
        except _Skip as exc:
            out.update(status="skipped", why=str(exc))
            skipped.append((describe(op), str(exc)))
        except Exception as exc:  # noqa: BLE001 -- reported, never swallowed silently
            if _is_forbidden(exc):
                why = f"missing permissions: {exc}"[:200]
                out.update(status="failed_permissions", why=why)
                failed.append((describe(op), f"{type(exc).__name__}: {exc}"[:200]))
                if fam:
                    refused[fam] = "missing permissions"
            else:
                out.update(status="failed", why=f"{type(exc).__name__}: {exc}"[:200])
                failed.append((describe(op), f"{type(exc).__name__}: {exc}"[:200]))
                streak += 1
                if streak >= max_consecutive_failures:
                    aborted = True
                    outcomes.append(out)
                    break
        outcomes.append(out)
        await sleep(pause)
    return {"done": done, "failed": failed, "skipped": skipped, "aborted": aborted, "idmap": idmap, "outcomes": outcomes}


# ── report ────────────────────────────────────────────────────────────────

_LABEL = {"name": "name", "topic": "settings", "nsfw": "settings", "slowmode": "settings", "bitrate": "settings",
          "user_limit": "settings", "category_sid": "category placement", "color": "settings", "hoist": "settings",
          "mentionable": "settings", "permissions": "permissions"}


def _what(done_ops) -> List[str]:
    out: List[str] = []
    for o in done_ops:
        if o["op"] == "set_overwrites":
            labels = ["permissions"]
        else:
            labels = [_LABEL.get(k, "settings") for k in sorted(o.get("changes") or {})]
        for lab in labels:
            if lab not in out:
                out.append(lab)
    return out


def build_report(plan: Dict[str, Any], outcomes: List[Dict[str, Any]], *, aborted: bool = False) -> List[Dict[str, str]]:
    """One line per category/channel (and per role that needed attention): reused, updated, created, already correct,
    failed for missing permissions, ambiguous, unsupported. Never claims more than the outcomes show."""
    by_sid: Dict[int, List[Dict[str, Any]]] = {}
    for o in outcomes:
        sid = o["op"].get("sid")
        if sid is not None and o["op"]["op"] not in ("reorder_roles", "reorder_channels"):
            by_sid.setdefault(sid, []).append(o)
    rows: List[Dict[str, str]] = []
    for it in plan.get("items", []):
        outs = by_sid.get(it["sid"], [])
        base = {"name": it["name"], "kind": it["kind"]}
        state = it["state"]
        if state == "unsupported":
            rows.append({**base, "status": "unsupported", "text": f"Unsupported restoration item ({it.get('type')}); left untouched."})
        elif state == "ambiguous":
            rows.append({**base, "status": "ambiguous", "text": f"Ambiguous match requiring manual selection ({it.get('candidates')} existing {it['kind']}s fit); nothing created or changed."})
        elif state == "create":
            co = next((o for o in outs if o["op"]["op"].startswith("create_")), None)
            if co is None:
                rows.append({**base, "status": "skipped", "text": "Not attempted (the restore stopped early)."})
            elif co["status"] == "done":
                extra = [o for o in outs if o["op"]["op"] == "set_overwrites" and o["status"] == "done"]
                rows.append({**base, "status": "created", "text": "Created because no matching " + it["kind"] + " existed" + ("; permissions restored." if extra else ".")})
            elif co["status"] == "failed_permissions":
                rows.append({**base, "status": "failed_permissions", "text": "Failed: missing permissions to create it (not retried). Give the bot Manage Channels/Roles and run again."})
            elif co["status"] == "skipped":
                rows.append({**base, "status": "skipped", "text": f"Skipped: {co['why']}."})
            else:
                rows.append({**base, "status": "failed", "text": f"Failed: {co['why']}"})
        else:   # matched an existing item
            how_txt = "Reused existing " + it["kind"] + (" (id had changed; matched by name and type)" if it["how"] == "name" else "")
            if not outs:
                if it["kind"] != "role":
                    rows.append({**base, "status": "already_correct",
                                 "text": "Skipped: already correct." if it["how"] != "name" else how_txt + "; already correct, nothing to change."})
                continue
            bad = [o for o in outs if o["status"] in ("failed", "failed_permissions")]
            ok_ops = [o["op"] for o in outs if o["status"] == "done"]
            warn = [o["warning"] for o in outs if o.get("warning")]
            if bad:
                perm = any(o["status"] == "failed_permissions" for o in bad)
                rows.append({**base, "status": "failed_permissions" if perm else "failed",
                             "text": how_txt + "; but " + ("missing permissions stopped some changes" if perm else "some changes failed") + f": {bad[0]['why']}"})
                continue
            what = _what(ok_ops)
            txt = (how_txt if it["how"] == "name" else "Updated existing " + it["kind"]) + ("; " + ", ".join(what) + " restored." if what else ".")
            if warn:
                txt += " Note: " + "; ".join(warn)
            skip_note = [o["why"] for o in outs if o["status"] == "skipped"]
            if skip_note:
                txt += " Not applied: " + "; ".join(skip_note)
            rows.append({**base, "status": "reused" if it["how"] == "name" else "updated", "text": txt})
    order = [o for o in outcomes if o["op"]["op"] in ("reorder_roles", "reorder_channels")]
    for o in order:
        label = "Role order" if o["op"]["op"] == "reorder_roles" else "Category and channel order"
        if o["status"] == "done":
            rows.append({"name": label, "kind": "order", "status": "updated", "text": "Restored."})
        elif o["status"] == "failed_permissions":
            rows.append({"name": label, "kind": "order", "status": "failed_permissions", "text": "Failed: missing permissions."})
        else:
            rows.append({"name": label, "kind": "order", "status": o["status"], "text": o["why"] or o["status"]})
    return rows


def report_lines(report: List[Dict[str, str]]) -> List[str]:
    return [f"{r['name']} — {r['text']}" for r in report]


async def restore(guild, snap: Dict[str, Any], *, reason: str, pause: float = 0.5, sleep=asyncio.sleep,
                  still_allowed=lambda: True, delete_extras: bool = False) -> Dict[str, Any]:
    """Plan, apply, then re-capture and re-plan. result[\"remaining\"] is the list of differences still left (empty =
    verified restored); result[\"notes\"] and result[\"failed\"] are the honest could-not-restore lists; result[\"report\"] has one
    row per category/channel saying what happened to it (see build_report)."""
    if not verify(snap):
        return {"ok": False, "error": "snapshot failed its integrity check", "done": 0, "failed": [], "skipped": [], "remaining": [],
                "notes": [], "idmap": {}, "report": [], "ambiguous": []}
    plan = plan_restore(snap, capture(guild), delete_extras=delete_extras)
    res = await apply_plan(guild, plan, reason=reason, pause=pause, sleep=sleep, still_allowed=still_allowed)
    after = plan_restore(snap, capture(guild), delete_extras=delete_extras)
    remaining = [describe(o) for o in after["ops"]]
    ambiguous = sorted(f"{a['kind']} {a['name']}" for a in plan["ambiguous"].values())
    ok = not res["failed"] and not res["aborted"] and not remaining and not ambiguous
    return {"ok": ok, "error": None, "planned": len(plan["ops"]), "done": res["done"], "failed": res["failed"],
            "aborted": res["aborted"], "skipped": res["skipped"], "remaining": remaining,
            "notes": sorted(set(plan["notes"] + after["notes"])), "ambiguous": ambiguous,
            "report": build_report(plan, res["outcomes"], aborted=res["aborted"]),
            "idmap": res["idmap"] if res["idmap"] else {}}

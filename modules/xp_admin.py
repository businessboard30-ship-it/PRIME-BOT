# path: modules/xp_admin.py

"""
Pure logic for the /xp admin panel (discord_bot/cogs/_views_xp_admin.py): what a member's XP, level and level-reward roles
become after an admin sets a level, sets total XP, or reduces XP. No Discord and no database calls in here.
"""

from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from modules.leveling import compute_level, xp_for_level

MAX_LEVEL = 500
MAX_XP = 50_000_000

MODES = ("level", "xp", "reduce", "add", "reset")
MODE_LABELS = {"level": "Set level", "xp": "Set total XP", "reduce": "Reduce XP", "add": "Add XP", "reset": "Reset XP to 0"}
MODE_AMOUNT_LABELS = {"level": "Level to set", "xp": "Total XP to set", "reduce": "XP to remove", "add": "XP to add",
                      "reset": "No number needed"}
NO_AMOUNT_MODES = frozenset({"reset"})


def validate_amount(mode: str, amount: Optional[int]) -> Optional[str]:
    """None when fine, otherwise a short reason to show the admin."""
    if mode not in MODES:
        return "Pick what to do first."
    if mode in NO_AMOUNT_MODES:
        return None
    if amount is None:
        return "Enter a number first."
    if mode == "level":
        if not 0 <= amount <= MAX_LEVEL:
            return f"Level must be between 0 and {MAX_LEVEL}."
    elif mode == "xp":
        if not 0 <= amount <= MAX_XP:
            return f"Total XP must be between 0 and {MAX_XP:,}."
    elif mode == "add":
        if not 1 <= amount <= MAX_XP:
            return f"XP to add must be between 1 and {MAX_XP:,}."
    else:
        if not 1 <= amount <= MAX_XP:
            return f"XP to remove must be between 1 and {MAX_XP:,}."
    return None


def parse_amount(raw: str) -> Optional[int]:
    """'1,250' / ' 12 ' -> int. Anything else (letters, decimals, negatives, empty) -> None."""
    cleaned = (raw or "").strip().replace(",", "").replace("_", "").replace(" ", "")
    return int(cleaned) if cleaned.isdigit() else None


def plan_change(current_xp: int, mode: str, amount: int) -> Tuple[int, int]:
    """(new_total_xp, new_level). Set level lands exactly on that level's first XP, so the member is at the start of it."""
    current_xp = max(0, int(current_xp))
    if mode == "level":
        new_xp = xp_for_level(amount)
    elif mode == "xp":
        new_xp = amount
    elif mode == "reduce":
        new_xp = max(0, current_xp - amount)
    elif mode == "add":
        new_xp = min(MAX_XP, current_xp + amount)
    elif mode == "reset":
        new_xp = 0
    else:
        raise ValueError(f"unknown mode {mode!r}")
    return new_xp, compute_level(new_xp)


def roles_to_change(level_rows: Sequence[Dict], member_role_ids: Iterable[int], new_level: int,
                    existing_role_ids: Optional[Set[int]] = None) -> Tuple[List[int], List[int]]:
    """(add, remove) role ids so the member holds exactly the level rewards for new_level.

    A role is only removed if no reward at or below new_level uses it, so two rewards sharing one role never strip it.
    existing_role_ids, when given, skips rewards whose role no longer exists in the server."""
    have = set(member_role_ids)
    keep: Set[int] = {r["role_id"] for r in level_rows if r["level"] <= new_level}
    every: Set[int] = {r["role_id"] for r in level_rows}
    if existing_role_ids is not None:
        keep &= existing_role_ids
        every &= existing_role_ids
    add = sorted(keep - have)
    remove = sorted((every - keep) & have)
    return add, remove


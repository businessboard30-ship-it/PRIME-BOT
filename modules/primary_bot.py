# path: modules/primary_bot.py
"""Which bot process runs the single-instance background jobs.

PRIMARY_CLONE_ID unset (or not a positive number): the main bot, as before.
PRIMARY_CLONE_ID=N: clone N instead, and the main bot stops running them.
Set the same value on BOTH the main bot service and the service hosting clone N.
"""
import os
from typing import Optional


def primary_clone_id() -> Optional[int]:
    try:
        value = int(os.getenv("PRIMARY_CLONE_ID", "").strip())
    except ValueError:
        return None
    return value if value > 0 else None


def is_primary(clone_id: Optional[int]) -> bool:
    return clone_id == primary_clone_id()

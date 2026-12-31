# path: modules/primary_bot.py
"""Which bot process runs the single-instance background jobs.

Default: clone #1 (Welcome Bot). No setting is needed.
PRIMARY_CLONE_ID=N picks another clone; PRIMARY_CLONE_ID=0 gives the jobs back to the main bot.
"""
import os
from typing import Optional


def primary_clone_id() -> Optional[int]:
    try:
        value = int(os.getenv("PRIMARY_CLONE_ID", "").strip() or 1)
    except ValueError:
        return 1
    return value if value > 0 else None


def is_primary(clone_id: Optional[int]) -> bool:
    return clone_id == primary_clone_id()

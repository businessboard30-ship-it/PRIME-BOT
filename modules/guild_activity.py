# path: modules/guild_activity.py

"""
Per-server activity tracker, used to put optional, purely social features to sleep in servers nobody uses.

A server is DORMANT when this bot has seen no message, command or voice activity there for DORMANT_DAYS (default 14).
A server the tracker has never seen is NOT dormant: the clock starts the first time the bot sees it (seed), so a
restart or a fresh deploy never puts anything to sleep by mistake. Any activity wakes the server at once.

Only features that are pointless without people may ask is_dormant() (cat spawns, Ship). Anything with a promise to
keep (giveaways, scheduled messages, anti-raid, verification, bump, reminders) must never ask.

Memory: one float per server. Stored as ONE JSON value per bot in bot_global_settings (no schema change), written
at most every 10 minutes and only when something changed. Fails open: any problem means 'not dormant'.
Switch off with GUILD_DORMANCY=0; threshold with GUILD_DORMANT_DAYS (1-365).

SIZE MATTERS: a 10-member server that goes quiet has little to lose, a big server almost always has someone talking.
When the caller passes the server's member count, the quiet time that counts as dormant scales with it (SIZE_TIERS:
3 days up to 20 members, 7 days up to 200, 14 days above). Activity, not size, is still what decides: a small server
that keeps chatting never sleeps. GUILD_DORMANT_DAYS, when set, is one flat value for every size (the old behaviour).
Calls that don't pass a member count keep the flat default, so nothing changes for them.

DROWSY: before a server is dormant it goes DROWSY -- quiet for a third of its dormant time (1 day for a small server,
about 2 for a mid one, 4-5 for a big one). A drowsy server is not switched off; its NETWORK-heavy polling is only
slowed (one poll in DROWSY_EVERY, see quiet_poll_due), so nothing is ever lost, just fetched less often. Used by the
YouTube / Roblox feed polls, which fetch from outside once per feed. Any activity makes the server fully awake again
and the very next poll runs at the normal pace.

SLEEP (per-server inactivity sleep, layered on top of the above, nothing above changes): a server with no activity for
SLEEP_DAYS (3, GUILD_SLEEP_DAYS) is ASLEEP. Asleep means only that NONESSENTIAL background work for THAT server is
skipped or checked rarely (see is_sleeping / gate_due); no task is cancelled or restarted, so waking can never create a
duplicate task -- the first activity simply removes the server from the asleep set and clears its recheck timers, and the
very next loop tick treats it normally. Sleep state is derived from the persisted last-activity stamps, so it survives
restarts with nothing extra stored. A dormant server is always also asleep. Essential features (automod, anti-raid,
verification, welcome/goodbye, scheduled messages, giveaways, gateway events and interactions) never ask.
"""

import json
import logging
import os
import time
from typing import Callable, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

TOUCH_RESOLUTION = 300          # activity is only re-stamped every 5 minutes per server
MAX_SERVERS = 50_000            # sanity cap for the stored blob


def enabled() -> bool:
    return os.getenv("GUILD_DORMANCY", "1") != "0"


def dormant_days() -> int:
    try:
        return min(365, max(1, int(os.getenv("GUILD_DORMANT_DAYS", "14"))))
    except ValueError:
        return 14


SLEEP_DAYS_DEFAULT = 3
SLEEP_RECHECK_HOURS_DEFAULT = 6


def sleep_days() -> int:
    """Days with no activity after which a server's nonessential background work sleeps (GUILD_SLEEP_DAYS, 1-365)."""
    try:
        return min(365, max(1, int(os.getenv("GUILD_SLEEP_DAYS", str(SLEEP_DAYS_DEFAULT)))))
    except ValueError:
        return SLEEP_DAYS_DEFAULT


def sleep_recheck_seconds() -> float:
    """How often a sleeping server's rarely-needed checks still run (GUILD_SLEEP_RECHECK_HOURS, 1-48)."""
    try:
        h = min(48, max(1, int(os.getenv("GUILD_SLEEP_RECHECK_HOURS", str(SLEEP_RECHECK_HOURS_DEFAULT)))))
    except ValueError:
        h = SLEEP_RECHECK_HOURS_DEFAULT
    return h * 3600.0


# Deeper sleep: the longer a server stays silent, the less often its rarely-needed checks run. Stage 1 = SLEEP_DAYS (days),
# stage 2 = weeks, stage 3 = months. Recheck interval = sleep_recheck_seconds() x STAGE_FACTORS[stage] (6h -> 6h / 24h / 72h).
WEEK_DAYS_DEFAULT = 7
MONTH_DAYS_DEFAULT = 30
STAGE_FACTORS = {1: 1, 2: 4, 3: 12}
MAX_RECHECK_SECONDS = 14 * 86400


def _env_days(name: str, default: int) -> int:
    try:
        return min(3650, max(1, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def sleep_week_days() -> int:
    """Quiet days after which sleep deepens to the 'weeks' stage (GUILD_SLEEP_WEEK_DAYS, default 7)."""
    return _env_days("GUILD_SLEEP_WEEK_DAYS", WEEK_DAYS_DEFAULT)


def sleep_month_days() -> int:
    """Quiet days after which sleep deepens to the 'months' stage (GUILD_SLEEP_MONTH_DAYS, default 30)."""
    return _env_days("GUILD_SLEEP_MONTH_DAYS", MONTH_DAYS_DEFAULT)


DROWSY_FRACTION = 1 / 3         # of the dormant time
DROWSY_EVERY = 4                # a drowsy server's polls run one cycle in this many
SIZE_TIERS = ((20, 3), (200, 7))      # (up to this many members, days of quiet) -- anything bigger uses the default
DEFAULT_DAYS = 14


def dormant_days_for(member_count: Optional[int] = None) -> int:
    """Days of quiet after which a server of this size is dormant. GUILD_DORMANT_DAYS (flat) wins when it is set."""
    if os.getenv("GUILD_DORMANT_DAYS"):
        return dormant_days()
    try:
        n = int(member_count) if member_count is not None else None
    except (TypeError, ValueError):
        n = None
    if not n or n < 0:
        return DEFAULT_DAYS
    for limit, days in SIZE_TIERS:
        if n <= limit:
            return days
    return DEFAULT_DAYS


def setting_key(clone_id: Optional[int]) -> str:
    return f"guild_activity:{'main' if clone_id is None else clone_id}"


# INACTIVITY REST: every per-server background job of a quiet server rests, verification included. After each rest the job
# gets REST_OPEN_SECONDS to catch up, then rests again. Any activity (see the cog) makes the server awake at once.
# (quiet for at least, rest for) -- longest first. Switch off with GUILD_REST=0.
REST_TIERS = ((96 * 3600, 34 * 3600), (48 * 3600, 17 * 3600), (6 * 3600, 2 * 3600))
REST_OPEN_SECONDS = 600
MAX_REST_SECONDS = max(rest for _, rest in REST_TIERS)


def rest_enabled() -> bool:
    return os.getenv("GUILD_REST", "1") != "0"


class ActivityTracker:
    def __init__(self, clock=time.time):
        self._clock = clock
        self._last: dict[int, float] = {}
        self.dirty = False
        # Sleep bookkeeping (memory only, derived from _last so a restart loses nothing):
        self._asleep: set[int] = set()                       # servers last seen asleep by is_sleeping()
        self._gate_next: dict = {}                           # recheck key -> monotonic-ish time of its next allowed run
        self._gate_guilds: dict[int, set] = {}               # guild id -> recheck keys that involve it
        self._wake_hooks: list[Callable] = []
        self._rest_open: dict = {}                           # (job, guild id) -> (rest cycle, when it opened)

    def on_wake(self, hook: Callable) -> None:
        """hook(guild_id, reason, quiet_seconds) runs (synchronously, must be cheap) when a sleeping server wakes."""
        if hook not in self._wake_hooks:
            self._wake_hooks.append(hook)

    def remove_wake_hook(self, hook: Callable) -> None:
        if hook in self._wake_hooks:
            self._wake_hooks.remove(hook)

    def touch(self, guild_id: Optional[int], reason: str = "activity") -> None:
        if not guild_id:
            return
        now = self._clock()
        prev = self._last.get(guild_id)
        if prev is None or now - prev >= TOUCH_RESOLUTION:
            self._last[guild_id] = now
            self.dirty = True
        if guild_id in self._asleep:
            self._wake(guild_id, reason, None if prev is None else max(0.0, now - prev))

    def _wake(self, guild_id: int, reason: str, quiet: Optional[float]) -> None:
        """Wake ONE server: forget that it slept and clear its recheck timers so its jobs run on their next tick."""
        self._asleep.discard(guild_id)
        for key in self._gate_guilds.pop(guild_id, ()):
            self._gate_next.pop(key, None)
        logger.info("[guild-sleep] guild=%s WOKE (%s) after %.1fh quiet; its paused jobs resume on their next tick",
                    guild_id, reason, (quiet or 0.0) / 3600)
        for hook in list(self._wake_hooks):
            try:
                hook(guild_id, reason, quiet)
            except Exception:
                logger.debug("swallowed exception in wake hook", exc_info=True)

    def forget(self, guild_id: int) -> None:
        """The bot left this server: drop everything held for it."""
        self._last.pop(guild_id, None)
        self._asleep.discard(guild_id)
        for key in self._gate_guilds.pop(guild_id, ()):
            self._gate_next.pop(key, None)
        self.dirty = True

    def is_sleeping(self, guild_id: int, member_count: Optional[int] = None) -> bool:
        """True when this server has had no activity for sleep_days() (or is dormant, which is always at least as quiet).
        Per server, so one sleeping server never affects another. Fails open (False) when unseen, switched off or on any error."""
        try:
            if not enabled():
                self._asleep.discard(guild_id)
                return False
            last = self._last.get(guild_id)
            if last is None:
                return False
            limit = sleep_days()
            if member_count:
                limit = min(limit, dormant_days_for(member_count))
            elif os.getenv("GUILD_DORMANT_DAYS"):
                limit = min(limit, dormant_days())
            if self._clock() - last > limit * 86400:
                self._asleep.add(guild_id)
                return True
            self._asleep.discard(guild_id)
            return False
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.is_sleeping", exc_info=True)
            return False

    def sleep_stage(self, guild_id: int, member_count: Optional[int] = None) -> int:
        """0 awake, 1 asleep (days), 2 deep (weeks), 3 deepest (months). Stages never start before stage 1 and are kept in
        order even if the env values are set out of order. Fails open (0)."""
        try:
            if not self.is_sleeping(guild_id, member_count):
                return 0
            quiet_days = (self._clock() - self._last[guild_id]) / 86400
            week = max(sleep_week_days(), sleep_days())
            month = max(sleep_month_days(), week)
            return 3 if quiet_days > month else 2 if quiet_days > week else 1
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.sleep_stage", exc_info=True)
            return 0

    def recheck_seconds(self, stage: int) -> float:
        return min(MAX_RECHECK_SECONDS, sleep_recheck_seconds() * STAGE_FACTORS.get(stage, 1))

    def sleeping_ids(self) -> set:
        return set(self._asleep)

    def gate_due(self, key, members: Mapping[int, Optional[int]], every: Optional[float] = None) -> bool:
        """For rarely-needed checks on one or more servers (`members` maps guild id -> member count or None).
        Runs at the normal pace unless EVERY listed server is asleep; then it runs once, and again only after `every`
        seconds (default sleep_recheck_seconds()). Waking any of the servers clears the timer, so the next tick runs.
        Fails open (True)."""
        try:
            if not members:
                return True
            stages = [self.sleep_stage(g, mc) for g, mc in members.items()]
            if not all(stages):
                self._gate_next.pop(key, None)
                return True
            if every is None:
                every = self.recheck_seconds(min(stages))     # shared work follows the lightest sleeper
            now = self._clock()
            nxt = self._gate_next.get(key)
            if nxt is not None and now < nxt:
                return False
            self._gate_next[key] = now + every
            for g in members:
                self._gate_guilds.setdefault(g, set()).add(key)
            return True
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.gate_due", exc_info=True)
            return True

    def allow(self, job: str, guild_id: Optional[int]) -> bool:
        """May `job` run for this server now? False while the server rests. Fails open (True)."""
        try:
            last = self._last.get(guild_id) if guild_id else None
            if last is None or not rest_enabled():
                return True
            now = self._clock()
            for start, rest in REST_TIERS:
                if now - last >= start:
                    break
            else:
                return True
            cycle = int((now - last - start) // rest)
            if cycle == 0:
                return False                                 # still in the first rest of this tier
            mark = (last, rest, cycle)
            opened = self._rest_open.get((job, guild_id))
            if opened is None or opened[0] != mark:
                opened = self._rest_open[(job, guild_id)] = (mark, now)
            return now - opened[1] < REST_OPEN_SECONDS
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.allow", exc_info=True)
            return True

    def rest_hours(self, guild_id: int) -> int:
        """The rest level a server is on now: 0 (awake), 2, 17 or 34 hours."""
        quiet = self.quiet_seconds(guild_id)
        if quiet is None or not rest_enabled():
            return 0
        return next((rest // 3600 for start, rest in REST_TIERS if quiet >= start), 0)

    def seed(self, guild_ids: Iterable[int]) -> None:
        """Servers seen for the first time start their quiet-clock now."""
        now = self._clock()
        for gid in guild_ids:
            if gid not in self._last:
                self._last[gid] = now
                self.dirty = True

    def forget_missing(self, guild_ids: Iterable[int]) -> None:
        keep = set(guild_ids)
        gone = [g for g in self._last if g not in keep]
        for g in gone:
            self.forget(g)
        for g in [g for g in self._asleep if g not in keep]:
            self.forget(g)
        for g in [g for g in self._gate_guilds if g not in keep]:
            self.forget(g)
        if gone:
            self.dirty = True

    def is_dormant(self, guild_id: int, days: Optional[int] = None, member_count: Optional[int] = None) -> bool:
        try:
            if not enabled():
                return False
            last = self._last.get(guild_id)
            if last is None:
                return False
            limit = days or (dormant_days_for(member_count) if member_count else dormant_days())
            return self._clock() - last > limit * 86400
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.is_dormant", exc_info=True)
            return False

    def is_quiet(self, guild_id: int, member_count: Optional[int] = None) -> bool:
        """Drowsy OR dormant: quiet for at least a third of the dormant time. Fails open (False) on any problem."""
        try:
            if not enabled():
                return False
            last = self._last.get(guild_id)
            if last is None:
                return False
            limit = dormant_days_for(member_count) if member_count else dormant_days()
            return self._clock() - last > limit * 86400 * DROWSY_FRACTION
        except Exception:
            logger.debug("swallowed exception in ActivityTracker.is_quiet", exc_info=True)
            return False

    def quiet_seconds(self, guild_id: int) -> Optional[float]:
        last = self._last.get(guild_id)
        return None if last is None else max(0.0, self._clock() - last)

    def dump(self) -> str:
        return json.dumps({str(g): int(t) for g, t in list(self._last.items())[:MAX_SERVERS]}, separators=(",", ":"))

    def load(self, raw: Optional[str]) -> None:
        try:
            data = json.loads(raw) if raw else {}
            for g, t in data.items():
                self._last.setdefault(int(g), float(t))
        except Exception:
            logger.warning("[guild-activity] stored activity unreadable, starting fresh")


tracker = ActivityTracker()


def allow(job: str, guild_id: Optional[int]) -> bool:
    return tracker.allow(job, guild_id)


def _guild_id(row):
    if isinstance(row, int):
        return row
    if hasattr(row, "keys"):
        return dict(row).get("guild_id")
    return getattr(row, "guild_id", None) or getattr(row, "id", None)


def awake(job: str, rows) -> list:
    """`rows` (guild ids, guilds, or anything with a guild_id) minus those whose server is resting."""
    return [r for r in rows if tracker.allow(job, _guild_id(r))]


def skip(job: str, guilds) -> dict:
    """For claim / LIMIT queries: {'exclude_guilds': [...]} of resting servers, or {} when none rest. Filtering in the
    query means resting servers neither lose claimed rows nor use up the LIMIT."""
    ids = [g for g in map(_guild_id, guilds) if g is not None and not tracker.allow(job, g)]
    return {"exclude_guilds": ids} if ids else {}


def is_dormant(guild_id: int, member_count: Optional[int] = None) -> bool:
    return tracker.is_dormant(guild_id, member_count=member_count)


def is_sleeping(guild_id: int, member_count: Optional[int] = None) -> bool:
    """Skip-while-asleep check for nonessential per-server jobs (promos, nudges, reminders). See ActivityTracker.is_sleeping."""
    return tracker.is_sleeping(guild_id, member_count)


def sleep_stage(guild_id: int, member_count: Optional[int] = None) -> int:
    """0 awake, 1 days, 2 weeks, 3 months of silence. See ActivityTracker.sleep_stage."""
    return tracker.sleep_stage(guild_id, member_count)


def gate_due(key, members: Mapping[int, Optional[int]], every: Optional[float] = None) -> bool:
    """Throttle for a rarely-needed check that only sleeps when every involved server is asleep. See ActivityTracker.gate_due."""
    return tracker.gate_due(key, members, every)


class CycleThrottle:
    """Lets a quiet job through one cycle in `every` (the first one at once). Per key, in memory only."""

    def __init__(self, every: int = DROWSY_EVERY):
        self.every = max(1, every)
        self._n: dict = {}

    def should_run(self, key) -> bool:
        n = self._n.get(key, 0)
        self._n[key] = n + 1
        return n % self.every == 0

    def reset(self, key) -> None:
        self._n.pop(key, None)


_throttle = CycleThrottle()


def quiet_poll_due(key, quiet: bool) -> bool:
    """True when this poll should run. A job that isn't quiet always runs (and its counter restarts, so the first
    poll after the server wakes up is immediate); a quiet one runs one cycle in DROWSY_EVERY."""
    if not quiet:
        _throttle.reset(key)
        return True
    return _throttle.should_run(key)

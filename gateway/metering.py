"""In-process traffic accounting. Records counts and byte sizes only, never request contents or credentials.

Gateway traffic (clone<->gateway) is tracked separately from database queries; only db_queries/db_ms reflect
work that can produce billable database egress."""
import time
from collections import defaultdict


class Meter:
    def __init__(self, now=time.time):
        self.now = now
        self.rows = defaultdict(lambda: defaultdict(int))

    def _day(self):
        return time.strftime("%Y-%m-%d", time.gmtime(self.now()))

    def record(self, clone, op, guild=None, *, req_bytes=0, resp_bytes=0, hit=None, db_queries=0, db_ms=0, error=False):
        r = self.rows[(self._day(), str(clone), op)]
        r["requests"] += 1
        r["req_bytes"] += req_bytes
        r["resp_bytes"] += resp_bytes
        r["db_queries"] += db_queries
        r["db_ms"] += int(db_ms)
        if hit is True:
            r["hits"] += 1
        elif hit is False:
            r["misses"] += 1
        if error:
            r["errors"] += 1

    def summary(self, day=None):
        day = day or self._day()
        out, tot = [], defaultdict(int)
        for (d, clone, op), r in sorted(self.rows.items()):
            if d != day:
                continue
            out.append({"clone": clone, "op": op, **r})
            for k, v in r.items():
                tot[k] += v
        looked = tot["hits"] + tot["misses"]
        return {"day": day, "totals": dict(tot), "cache_hit_rate": (tot["hits"] / looked) if looked else None, "rows": out}

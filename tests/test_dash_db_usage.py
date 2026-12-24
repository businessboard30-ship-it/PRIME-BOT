"""Owner dashboard: DB transfer view ranks running processes only."""
import asyncio
import time

from api import dash_owner_ops as ops
from modules import db_meter


def test_db_usage_projects_per_day_and_skips_stopped(monkeypatch):
    now = int(time.time())

    def snap(label, at):
        return {"label": label, "since": at - 43200, "at": at,
                "queries": [{"sql": "SELECT 1", "calls": 10, "rows": 10, "est_bytes": 1_000_000, "ms": 1}]}

    async def fake():
        return [snap("live", now), snap("old", now - 90000)]

    monkeypatch.setattr(db_meter, "load_all", fake)
    out = asyncio.run(ops.db_usage(lambda k: ""))
    assert len(out["processes"]) == 2
    assert out["by_data"] == [{"sql": "SELECT 1", "mb_day": 2.0, "calls_day": 20.0, "procs": 1}]

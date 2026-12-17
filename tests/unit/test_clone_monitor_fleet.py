"""Fleet view of the clone transfer monitor: presence vs migration status, filters, pagination."""
import pytest

from modules import clone_transfer_monitor as m


def mig(row=None, **kw):
    base = dict(running=False, held=False, has_data=False, new_here=True, approved=True, legacy=None)
    return m.migration_for(row, **{**base, **kw})[0]


@pytest.mark.parametrize("args,expected", [
    ((True, True, False), "both"), ((True, False, False), "new_detected"), ((True, False, True), "departed"),
    ((False, True, False), "old_only"), ((False, False, True), "departed"), ((False, False, False), "none"),
])
def test_presence(args, expected):
    assert m.presence_for(*args) == expected


@pytest.mark.parametrize("kw,expected", [
    ({}, "no_data"), ({"has_data": True}, "ready"), ({"has_data": True, "approved": False}, "waiting"),
    ({"has_data": True, "new_here": False}, "no_replacement"), ({"running": True}, "in_progress"),
    ({"held": True, "has_data": True}, "failed"), ({"legacy": "partial"}, "partial"), ({"legacy": "moved"}, "failed"),
])
def test_status_without_a_recorded_run(kw, expected):
    assert mig(**kw) == expected


@pytest.mark.parametrize("row,expected", [
    ({"status": "completed", "verified": True}, "verified"), ({"status": "completed", "verified": False}, "failed"),
    ({"status": "partial"}, "partial"), ({"status": "failed"}, "failed"), ({"status": "rolled_back"}, "failed"),
    ({"status": "weird"}, "failed"),
])
def test_status_with_a_recorded_run(row, expected):
    assert mig(row) == expected


def test_join_alone_is_never_transferred():
    for data in (True, False):
        for approved in (True, False):
            for legacy in (None, "moved", "partial"):
                assert mig(has_data=data, approved=approved, legacy=legacy) != "verified"


def test_most_urgent_pair_wins():
    assert m.overall_migration(["verified", "failed", "no_data"]) == "failed"
    assert m.overall_migration([]) == "no_data"


@pytest.mark.parametrize("total,page,expected", [(0, 1, (0, 1, 1)), (451, 19, (1, 19, 19)), (451, 99, (1, 19, 19)), (451, -3, (25, 1, 19))])
def test_paginate(total, page, expected):
    rows, p, pages = m.paginate(list(range(total)), page, 25)
    assert (len(rows), p, pages) == expected


def test_filters():
    s = {"guild_id": "12345", "guild_name": "Anime Hub", "clone_ids": {5, 11}, "presence": "both",
         "migration": "partial", "pairs": [{"migration": "partial"}]}
    assert m.matches(s, "anime", 5, "attention") and m.matches(s, "234", None, "both")
    assert not m.matches(s, "music", None, "") and not m.matches(s, "", 9, "") and not m.matches(s, "", None, "verified")

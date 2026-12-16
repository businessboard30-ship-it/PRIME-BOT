from modules import clone_transfer_monitor as m


def test_progress_is_real_work_or_none():
    assert m.progress(None, 0, 0, 0) is None
    assert m.progress(0, 0, 0, 0) is None
    assert m.progress(10, 5, 0, 0) == 50.0
    assert m.progress(10, 6, 2, 2) == 100.0


def test_status_never_invented():
    assert m.status_for(None, False) == "waiting"
    assert m.status_for(None, True) == "approved"
    assert m.status_for({"status": "completed"}, False) == "completed"
    assert m.status_for({"status": "weird"}, True) == "failed"


def view(row, approved=True, found=10):
    return m.server_view(1, "S", 5, 11, row, approved, found, 2, None)


def test_waiting_server_has_no_fake_transfer_numbers():
    v = view(None, approved=False)
    assert v["status_label"] == "Waiting for approval" and v["records_transferred"] is None and v["progress"] == 0.0


def test_failed_run_offers_retry_only_when_approved():
    row = {"status": "failed", "planned": 4, "moved": 0, "skipped": 0, "failed": 1, "verified": False}
    assert view(row)["retry_available"] and not view(row, approved=False)["retry_available"]


def test_completed_run_is_verified_and_full():
    row = {"status": "completed", "planned": 4, "moved": 4, "skipped": 0, "failed": 0, "verified": True}
    v = view(row)
    assert v["progress"] == 100.0 and v["verified"] and not v["retry_available"]


def test_monitor_route_registered_and_read_only():
    from api import dash_owner_ops as ops
    assert "owner_clone_transfer_monitor" in ops.ROUTES
    src = open("modules/clone_transfer_monitor.py").read()
    assert "UPDATE " not in src and "DELETE " not in src

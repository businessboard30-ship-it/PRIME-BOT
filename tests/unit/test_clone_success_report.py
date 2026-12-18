from modules import clone_log_report as lr


def test_success_report_has_counts():
    t = lr.format_report("Transfer SUCCEEDED (verified)", 1, 12, 11,
                         {"status": "completed", "planned": 32, "moved": 32, "skipped": 0, "failed": 0}, {"problems": []})
    assert "SUCCEEDED" in t and "moved: 32" in t and "Clone #12 -> #11" in t

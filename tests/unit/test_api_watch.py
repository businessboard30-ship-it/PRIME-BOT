from modules.api_watch import Watch, DOWN_AFTER, REMIND_AFTER


def test_down_dm_once_then_reminder_then_recovery():
    w = Watch()
    t = 1000.0
    for _ in range(DOWN_AFTER - 1):
        assert w.step(False, t, "x") is None
        t += 60
    assert "DOWN" in w.step(False, t, "x")
    t += 60
    assert w.step(False, t, "x") is None
    t += REMIND_AFTER
    assert "DOWN" in w.step(False, t, "x")
    assert "back up" in w.step(True, t + 120, "")
    assert w.step(True, t + 180, "") is None


def test_blip_does_not_dm():
    w = Watch()
    assert w.step(False, 1.0) is None and w.step(True, 2.0) is None and w.step(False, 3.0) is None

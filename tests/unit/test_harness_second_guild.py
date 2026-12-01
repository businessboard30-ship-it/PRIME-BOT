from modules import test_harness as th

OWNER = 42


def test_second_test_guild_is_allowed(monkeypatch):
    monkeypatch.setattr(th.config, "TEST_GUILD_ID", 111, raising=False)
    monkeypatch.setattr(th.config, "TEST_EXTRA_GUILD_IDS", {222}, raising=False)
    monkeypatch.setattr(th.config, "TEST_CLONE_IDS", {11}, raising=False)
    for gid in (111, 222):
        assert th.check_gates(gid, OWNER, 11, admin_ids={OWNER}) is None
        assert th.check_guild(gid, 11) is None
    assert th.check_gates(333, OWNER, 11, admin_ids={OWNER}) == "not the test guild"


def test_clone_11_allowed_other_clone_and_non_owner_refused(monkeypatch):
    monkeypatch.setattr(th.config, "TEST_GUILD_ID", 111, raising=False)
    monkeypatch.setattr(th.config, "TEST_EXTRA_GUILD_IDS", {222}, raising=False)
    monkeypatch.setattr(th.config, "TEST_CLONE_IDS", {11}, raising=False)
    assert th.check_gates(222, OWNER, 12, admin_ids={OWNER}) == "this bot is not the harness bot"
    assert th.check_gates(222, OWNER, None, admin_ids={OWNER}) == "this bot is not the harness bot"
    assert th.check_gates(222, 7, 11, admin_ids={OWNER}) == "asker is not the owner"


def test_disabled_when_main_guild_unset(monkeypatch):
    monkeypatch.setattr(th.config, "TEST_GUILD_ID", 0, raising=False)
    monkeypatch.setattr(th.config, "TEST_EXTRA_GUILD_IDS", set(), raising=False)
    assert not th.is_enabled()


def test_all_clones_flag(monkeypatch):
    monkeypatch.setattr(th.config, "TEST_GUILD_ID", 111, raising=False)
    monkeypatch.setattr(th.config, "TEST_EXTRA_GUILD_IDS", set(), raising=False)
    monkeypatch.setattr(th.config, "TEST_CLONE_IDS", {11}, raising=False)
    monkeypatch.setattr(th.config, "TEST_ALL_CLONES", True, raising=False)
    assert th.check_gates(111, OWNER, 57, admin_ids={OWNER}) is None      # any clone
    assert th.check_gates(111, OWNER, None, admin_ids={OWNER}) == "this bot is not the harness bot"
    assert th.check_gates(999, OWNER, 57, admin_ids={OWNER}) == "not the test guild"
    monkeypatch.setattr(th.config, "TEST_ALL_CLONES", False, raising=False)
    assert th.check_gates(111, OWNER, 57, admin_ids={OWNER}) == "this bot is not the harness bot"


def test_main_bot_flag(monkeypatch):
    monkeypatch.setattr(th.config, "TEST_GUILD_ID", 111, raising=False)
    monkeypatch.setattr(th.config, "TEST_EXTRA_GUILD_IDS", set(), raising=False)
    monkeypatch.setattr(th.config, "TEST_ALL_CLONES", True, raising=False)
    monkeypatch.setattr(th.config, "TEST_MAIN_BOT", True, raising=False)
    assert th.check_gates(111, OWNER, None, admin_ids={OWNER}) is None
    monkeypatch.setattr(th.config, "TEST_MAIN_BOT", False, raising=False)
    assert th.check_gates(111, OWNER, None, admin_ids={OWNER}) == "this bot is not the harness bot"

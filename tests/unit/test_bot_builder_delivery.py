from datetime import datetime, timezone

from modules import bot_builder_delivery as d

ORDER = {"id": 42, "license_key": "PB1.x.y", "bot_name": "Zed", "repo_url": "https://github.com/o/prime-bot-42", "expires_at": datetime(2028, 12, 6, tzinfo=timezone.utc)}


def test_github_username_rules():
    for ok in ("octocat", "a-b", "A1"):
        assert d.valid_github_username(ok)
    for bad in ("", None, "-x", "x-", "a--b", "a b", "a/b", "x" * 40):
        assert not d.valid_github_username(bad)


def test_token_only_travels_in_the_environment():
    env = d.git_env("ghp_secret")
    assert env["GIT_CONFIG_KEY_0"] == "http.extraheader" and "ghp_secret" not in env["GIT_CONFIG_VALUE_0"]
    assert d.repo_name(ORDER) == "prime-bot-42"


def test_activation_dm_shows_database_url_only_when_given():
    managed = d.owner_message({**ORDER, "database_url": "postgresql://u:p@h/db"}, "activate")
    assert "postgresql://u:p@h/db" in managed and "2028" in managed
    own = d.owner_message(ORDER, "activate")
    assert "postgresql" not in own and "your own Postgres" in own


def test_every_job_message_exists():
    for kind in ("late_alert", "give_up_alert", "remind_30", "remind_7", "expire"):
        assert d.owner_message(ORDER, kind)


def test_builder_settings_are_saved_in_the_database_like_the_other_keys(monkeypatch):
    from modules import owner_env as oe
    names = {"BOT_BUILDER_GITHUB_TOKEN", "BOT_BUILDER_GITHUB_ORG", "BUILT_BOTS_ADMIN_DATABASE_URL", "BUILT_BOTS_PUBLIC_HOST",
             "BUILT_BOTS_PUBLIC_PORT", "BOT_BUILDER_PAGES_URL"}
    assert names <= set(oe.BY_NAME) and "Build your own bot" in oe.GROUPS
    assert oe.BY_NAME["BOT_BUILDER_GITHUB_TOKEN"].secret and oe.BY_NAME["BUILT_BOTS_ADMIN_DATABASE_URL"].secret
    assert (names - {"BOT_BUILDER_PAGES_URL"}) <= oe.LIVE          # re-read while running, no redeploy
    # the delivery code reads them through owner_env, so a value saved in the database is what it uses
    monkeypatch.setattr(oe, "env", lambda name, default="": {"BOT_BUILDER_GITHUB_TOKEN": "tok", "BOT_BUILDER_GITHUB_ORG": "acme"}.get(name, default))
    assert d._settings() == {"token": "tok", "org": "acme"}


def test_builder_settings_are_encrypted_when_saved():
    from modules import owner_env as oe
    spec = oe.BY_NAME["BOT_BUILDER_GITHUB_TOKEN"]
    assert oe.shown(spec, "ghp_x") == "set (hidden)"

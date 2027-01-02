from modules import api_url


def _env(monkeypatch, role, domain, saved=None):
    monkeypatch.setenv("SERVICE_ROLE", role)
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", domain)

    async def fake(database_url, mine):
        if saved is None:
            raise OSError("down")
        return mine or saved

    monkeypatch.setattr(api_url, "_sync", fake)


def test_api_service_uses_its_own_address(monkeypatch):
    _env(monkeypatch, "all", "new.example.app")
    assert api_url.resolve("db", "https://old") == "https://new.example.app"


def test_other_services_use_the_saved_address(monkeypatch):
    _env(monkeypatch, "bot", "bot.example.app", saved="https://saved")
    assert api_url.resolve("db", "https://old") == "https://saved"


def test_falls_back_when_the_database_is_down(monkeypatch):
    _env(monkeypatch, "bot", "")
    assert api_url.resolve("db", "https://old") == "https://old"

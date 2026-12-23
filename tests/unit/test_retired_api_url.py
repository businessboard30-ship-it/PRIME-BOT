import os
import subprocess
import sys

NEW = "https://dashboard-api-production-480b6183.up.railway.app"


def _redirect(saved):
    env = dict(os.environ, PUBLIC_BASE_URL=saved, OWNER_ENV_DISABLE="1")
    out = subprocess.run([sys.executable, "-c", "import config; print(config.DASH_OAUTH_REDIRECT_URI)"],
                         env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip().splitlines()[-1]


def test_a_saved_retired_address_is_ignored():
    assert _redirect("https://dashboard-api-production-03bd3204.up.railway.app/") == NEW + "/api/dash"


def test_another_custom_address_still_wins():
    assert _redirect("https://api.example.com") == "https://api.example.com/api/dash"

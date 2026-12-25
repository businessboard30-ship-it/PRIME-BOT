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


def test_the_address_is_pinned_in_config():
    assert _redirect("https://api.example.com") == NEW + "/api/dash"      # saved and Railway values are ignored


def _gateway(saved):
    env = dict(os.environ, GATEWAY_URL=saved, OWNER_ENV_DISABLE="1")
    out = subprocess.run([sys.executable, "-c", "import os, config; print('GW=' + os.environ.get('GATEWAY_URL', ''))"],
                         env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip().splitlines()[-1][3:]


def test_a_saved_retired_gateway_address_is_replaced():
    assert _gateway("https://dashboard-api-production-03bd3204.up.railway.app") == NEW


def test_gateway_off_or_custom_is_left_alone():
    assert _gateway("") == ""
    assert _gateway("https://gw.example.com") == "https://gw.example.com"

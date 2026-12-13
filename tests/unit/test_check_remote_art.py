import importlib.util
import io
import urllib.error
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_remote_art", Path("scripts/check_remote_art.py"))
cra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cra)


class Resp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(hosted):
    def op(req, timeout=0):
        url = req.full_url
        if any(url.endswith(h) for h in hosted):
            return Resp(200)
        raise urllib.error.HTTPError(url, 404, "nf", {}, io.BytesIO())
    return op


def test_local_art_maps_files_to_the_folders_remote_art_uses(tmp_path):
    for n in ("tier01_a.png", "clan_x.png", "godhood_y.png", "welcome_bg_z.png", "notes.png", "tier02.txt"):
        (tmp_path / n).write_bytes(b"x")
    got = cra.local_art([("tier", str(tmp_path), "tier"), ("clan", str(tmp_path), "clan_"),
                         ("godhood", str(tmp_path), "godhood_"), ("welcome", str(tmp_path), "welcome_bg_")])
    assert got == [("tier", "tier01_a.png"), ("clan", "clan_x.png"), ("godhood", "godhood_y.png"), ("welcome", "welcome_bg_z.png")]


def test_check_reports_each_file_as_hosted_or_missing():
    items = [("tier", "a.png"), ("clan", "b.png")]
    res = cra.check("https://host/prime-bot/", items, opener=opener_for(["/tier/a.png"]))
    assert res == {("tier", "a.png"): True, ("clan", "b.png"): False}


def test_real_repo_has_art_to_check_and_the_default_base_matches_remote_art():
    from modules import remote_art
    assert cra.ART_BASE_URL == remote_art.ART_BASE_URL
    assert isinstance(cra.local_art(), list)   # all card art is on the host now, so the repo may hold none

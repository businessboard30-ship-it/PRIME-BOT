import asyncio

from modules import clone_departure as cd
from modules import clone_transfer as ct


def A(c):
    return {"enabled": True, "replacement_clone_id": c}


ROW = {"guild_id": 99, "from_clone": 5, "to_clone": 11, "status": "completed", "planned": 10, "moved": 10, "skipped": 0, "failed": 0, "verified": True, "departure_ready": True, "departed_at": None}
APP = {"replacement_mode": A(11)}


def ctx(**kw):
    base = dict(replacement_state=ct.LIVE, installed=True, db_ok=True, approvals=APP, selected=11, paused=False)
    base.update(kw)
    return base


def decide(row=ROW, me=5, **kw):
    return cd.decide(row, me, **ctx(**kw))[0]


def test_leaves_when_everything_holds():
    assert decide()


def test_never_the_main_bot_or_someone_elses_takeover():
    assert not decide(me=None) and not decide(me=0) and not decide(me=6)


def test_never_without_full_100_percent_verification_or_after_departing():
    assert not decide(row={**ROW, "verified": False})
    assert not decide(row={**ROW, "status": "partial"})
    assert not decide(row={**ROW, "planned": 10, "moved": 9})
    assert not decide(row={**ROW, "skipped": 1})
    assert not decide(row={**ROW, "failed": 1})
    assert not decide(row={**ROW, "planned": None})
    assert not decide(row={**ROW, "departed_at": "x"})


def test_never_when_replacement_missing_offline_or_db_down():
    assert not decide(installed=False) and not decide(replacement_state=ct.DOWN) and not decide(db_ok=False)


def test_never_when_selection_changed_paused_or_mode_off():
    assert not decide(selected=12) and not decide(paused=True) and not decide(approvals={})


def test_without_owner_mark_only_the_separate_auto_switch_allows_it():
    auto = {**ROW, "departure_ready": False}
    assert not decide(row=auto)
    assert decide(row=auto, approvals={**APP, "auto_departure": A(11)})
    assert not decide(row=auto, approvals={**APP, "auto_departure": A(12)})


class G:
    def __init__(self): self.left = 0
    async def leave(self): self.left += 1


class Bot:
    def __init__(self, cid, g): self.clone_id, self.g = cid, g
    def get_guild(self, i): return self.g


def run_act(bot, row, c, monkeypatch):
    calls = []
    async def rec(kind, gid, r, detail=None, departed=False): calls.append((kind, departed))
    monkeypatch.setattr(cd, "_record", rec)
    return asyncio.run(cd.act(bot, row, c)), calls


def test_act_leaves_and_records(monkeypatch):
    g = G()
    r, calls = run_act(Bot(5, g), ROW, ctx(), monkeypatch)
    assert r == "left" and g.left == 1 and calls == [("left_server", True)]


def test_act_does_not_leave_when_gate_fails(monkeypatch):
    g = G()
    for c in (ctx(replacement_state=ct.DOWN), ctx(installed=False), ctx(paused=True)):
        r, calls = run_act(Bot(5, g), ROW, c, monkeypatch)
        assert r == "skipped" and not calls
    r, _ = run_act(Bot(5, g), {**ROW, "verified": False}, ctx(), monkeypatch)
    assert g.left == 0


def test_act_records_error_and_keeps_row_open(monkeypatch):
    class Bad(G):
        async def leave(self): raise RuntimeError("x")
    r, calls = run_act(Bot(5, Bad()), ROW, ctx(), monkeypatch)
    assert r == "error" and calls == [("departure_error", False)]


def test_main_bot_never_installs_the_loop():
    class B: clone_id = None
    cd.install(B())
    assert not getattr(B, "_clone_departure_installed", False)


def test_only_this_module_leaves():
    import glob
    hits = [f for f in glob.glob("modules/clone_*.py") if ".leave(" in open(f).read()]
    assert hits == ["modules/clone_departure.py"]


def test_there_is_no_time_based_exit_without_a_verified_migration():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    departure = (root / "modules/clone_departure.py").read_text()
    assert departure.count("guild.leave()") == 1            # only act(), which requires a verified transfer
    assert "leave_overdue" not in departure
    assert "will leave the server" not in (root / "modules/clone_redirect.py").read_text()

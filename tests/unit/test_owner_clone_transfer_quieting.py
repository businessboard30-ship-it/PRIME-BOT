from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_owner_transfer_uses_the_same_per_server_quieting_path_as_automatic_migration():
    source = (ROOT / "api/dash_owner_ops.py").read_text()
    handler = source.split("async def prep_clone_server_transfer", 1)[1].split(
        "async def prep_clone_server_hold", 1
    )[0]
    assert "cq.migrate_pair(gid, old, _actor(sess))" in handler
    assert "st.execute_server(" not in handler


def test_live_source_plan_exposes_per_server_pause_requirement():
    source = (ROOT / "modules/clone_server_takeover.py").read_text()
    assert "source_pause_required = state == ct.LIVE and not already_quiet" in source
    assert '"source_pause_required": source_pause_required' in source

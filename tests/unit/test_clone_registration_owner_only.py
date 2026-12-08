"""Bot tokens are accepted from the bot owner(s) only. No user, and no reviewer build, has any way to hand one over."""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from config import DISCORD_CLONE_ADMIN_IDS
from discord_bot.cogs import _views_join_dm as join_dm
from discord_bot.cogs import clone_admin

ROOT = Path(__file__).resolve().parents[2]
OWNER = next(iter(DISCORD_CLONE_ADMIN_IDS)) if DISCORD_CLONE_ADMIN_IDS else 999999
USER = 424242


def run(c):
    return asyncio.run(c)


def _interaction():
    return SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))


# ── no public entry point ────────────────────────────────────────────────
def test_no_registerclone_or_relinkclone_slash_command():
    names = {c.name for c in clone_admin.CloneAdminCog.__cog_app_commands__}
    assert "registerclone" not in names and "relinkclone" not in names
    src = (ROOT / "discord_bot/cogs/clone_admin.py").read_text(encoding="utf-8")
    assert 'name="registerclone"' not in src and 'name="relinkclone"' not in src


def test_join_dm_build_bot_button_only_shows_the_pitch_and_has_no_token_form():
    # The join DM may carry a Build Bot button (it opens the pitch + dashboard link), but never a token form.
    assert join_dm.FEATURE_TOGGLES["build_bot"][2].__name__ == "_open_build_bot"
    src = (ROOT / "discord_bot/cogs/_views_join_dm.py").read_text(encoding="utf-8")
    assert "_BuildBotTokenModal" not in src and "_start_build_bot_wizard" not in src
    assert "send_modal" not in src[src.index("class _BuildBotPasteButton"):src.index("class _BuildBotPasteButton") + 2500]


def test_no_text_input_anywhere_asks_for_a_bot_token():
    for path in list((ROOT / "discord_bot").rglob("*.py")) + list((ROOT / "modules").glob("*.py")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"TextInput\((.*?)\)", text, re.S):
            assert "token" not in m.group(1).lower(), f"{path} asks for a token"


def test_no_owner_switch_can_reopen_it():
    from modules import admin_controls as ac
    assert "build_bot_public" not in ac.OPT_IN and "clone_registration" not in ac.FEATURES
    assert not hasattr(ac, "build_bot_open") and not hasattr(ac, "build_bot_open_cached")


def test_help_manual_and_website_no_longer_advertise_it():
    for rel in ("discord_bot/cogs/help.py", "modules/command_reference.py", "app/manual/data.ts",
                "website/commands/index.html", "website/features/index.html", "website/pricing/index.html"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "registerclone" not in text and "Discord Clone activation" not in text, rel


# ── even if something called the functions, only the owner gets through ──
@pytest.mark.parametrize("fn,args", [("register_clone_token", ()), ("relink_clone_token", ())])
def test_functions_refuse_everyone_but_the_owner_before_touching_the_token(monkeypatch, fn, args):
    validate = AsyncMock()
    monkeypatch.setattr(clone_admin, "validate_bot_token", validate)
    i = _interaction()
    if fn == "register_clone_token":
        run(clone_admin.register_clone_token(i, "SECRET.TOKEN.VALUE", owner_id=USER))
    else:
        run(clone_admin.relink_clone_token(i, 1, "SECRET.TOKEN.VALUE", owner_id=USER))
    validate.assert_not_awaited()                                   # never validated, so never sent anywhere
    sent = i.followup.send.await_args
    assert sent.args[0] == clone_admin.NOT_AVAILABLE and sent.kwargs["ephemeral"] is True
    assert "SECRET" not in repr(i.followup.send.await_args_list)    # and never echoed back


def test_the_owner_is_still_let_through(monkeypatch):
    if not DISCORD_CLONE_ADMIN_IDS:
        pytest.skip("no DISCORD_CLONE_ADMIN_IDS configured in this environment")
    validate = AsyncMock(return_value={"ok": False, "error": "bad token"})
    monkeypatch.setattr(clone_admin, "validate_bot_token", validate)
    monkeypatch.setattr(clone_admin.db, "get_discord_clones_by_owner", AsyncMock(return_value=[]))
    i = _interaction()
    run(clone_admin.register_clone_token(i, "x", owner_id=OWNER))
    validate.assert_awaited_once()


# ── buttons left in OLD DMs answer politely and never open a form ────────
def test_a_stale_paste_button_does_not_open_a_modal():
    item = join_dm._BuildBotPasteButton(1, None)
    inter = SimpleNamespace(user=SimpleNamespace(id=USER),
                            response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock()))
    run(item.callback(inter))
    inter.response.send_modal.assert_not_awaited()
    assert "isn't available" in inter.response.send_message.await_args.args[0]


def test_a_stale_removed_toggle_is_disabled_and_answers_politely():
    btn = join_dm._FeatureToggleButton("build_bot_old_clone_wizard", 1, None)
    assert btn.item.disabled is True
    inter = SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
    run(btn.callback(inter))
    assert "isn't available" in inter.followup.send.await_args.args[0]


# ── nothing public mentions clones or taking bot tokens ──────────────────
def test_bot_manager_is_not_loaded_and_no_command_takes_a_token():
    bot_src = (ROOT / "discord_bot/bot.py").read_text(encoding="utf-8")
    assert 'load_extension("discord_bot.cogs.bot_manager")' not in bot_src
    for path in (ROOT / "discord_bot/cogs").glob("*.py"):
        if path.name == "bot_manager.py":                           # kept in the repo, never loaded
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"describe\([^)]*\btoken\s*=", text), f"{path.name}: a command asks for a token"


def test_public_pages_do_not_mention_clones_or_bot_tokens():
    pages = ["website/premium/index.html", "website/pricing/index.html", "website/docs/index.html",
             "website/dashboard/index.html", "website/commands/index.html", "website/features/index.html",
             "website/terms/index.html", "website/privacy/index.html", "redirector/terms/index.html",
             "redirector/privacy/index.html", "api/legal_pages.py"]
    for rel in pages:
        low = (ROOT / rel).read_text(encoding="utf-8").lower()
        legal_page = rel.endswith(("terms/index.html", "privacy/index.html")) or rel == "api/legal_pages.py"  # terms name "branded/clone instances"
        assert "clone" not in low.replace("clone_", "").replace("_clone", "") or legal_page, rel
        assert "botmanager" not in low and "bot token" not in low, rel
    legal = (ROOT / "api/legal_pages.py").read_text(encoding="utf-8")
    body = legal[legal.index('"""', legal.index("TERMS_HTML")):] if "TERMS_HTML" in legal else legal
    assert "Discord Clone" not in body and "bot-clone" not in body
    manual = (ROOT / "app/manual/data.ts").read_text(encoding="utf-8")
    assert "/botmanager" not in manual and "/registerclone" not in manual and "Owning Your Own Bot" not in manual

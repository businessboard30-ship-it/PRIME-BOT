"""Owner dashboard controls for the shared environment settings (/admin envsetup)."""
from __future__ import annotations

import os

def _env():
    from modules import owner_env as oe
    return oe

async def env_list(q):
    oe = _env()
    saved = await oe.load_all()
    groups = []
    for group in oe.GROUPS:
        items = []
        for spec in oe.group_specs(group):
            state, restart = oe.status(spec.name, saved)
            current = saved.get(spec.name) if spec.name in saved else os.environ.get(spec.name)
            item = {"name": spec.name, "label": spec.label, "kind": spec.kind,
                    "secret": spec.secret, "state": state,
                    "set": bool(current), "restart": bool(restart)}
            if spec.kind == "bool":
                on = str(current if current not in (None, "") else oe.BOOL_DEFAULTS.get(spec.name, "0")).strip().lower()
                item["on"] = on in ("1", "true", "yes", "on")
                item["default_on"] = oe.BOOL_DEFAULTS.get(spec.name, "0") == "1"
            items.append(item)
        groups.append({"name": group, "items": items})
    return {"groups": groups, "history": await oe.history(10)}

async def prep_env_save(sess, body):
    oe = _env()
    name = str(body.get("name") or "").strip()
    spec = oe.BY_NAME.get(name)
    raw = str(body.get("value") or "")
    if not spec:
        return {"_error": (422, "Choose a valid environment variable.")}
    ok, value = oe.clean(spec, raw)
    if not ok:
        return {"_error": (422, f"{spec.label}: {value}.")}
    async def fn():
        await oe.save(name, value)
        await oe.refresh_live(force=True)
        return {"message": f"{name} saved.", "name": name}
    return {"target": name, "detail": {"operation": "save"}, "fn": fn}

async def prep_env_reset(sess, body):
    oe = _env()
    name = str(body.get("name") or "").strip()
    if name not in oe.BY_NAME:
        return {"_error": (422, "Choose a valid environment variable.")}
    async def fn():
        await oe.reset(name)
        await oe.refresh_live(force=True)
        return {"message": f"{name} reset to its Railway value.", "name": name}
    return {"target": name, "detail": {"operation": "reset"}, "fn": fn}

async def env_test(q):
    """Test a saved credential without returning or exposing its value."""
    oe = _env()
    name = str(q("name") or "").strip()
    if name not in oe.BY_NAME:
        return {"_error": (422, "Choose a valid environment variable.")}
    saved = await oe.load_all()
    value = saved.get(name) if name in saved else os.environ.get(name)
    if not value:
        return {"result": "unknown", "message": "This variable is not set."}
    result, message = await oe.test_key(name, str(value))
    return {"result": result, "message": message}

ROUTES = {"owner_env": ("config", env_list), "owner_env_test": ("config", env_test)}
WRITES = {"owner_env_save": ("config", 20, prep_env_save),
          "owner_env_reset": ("config", 20, prep_env_reset)}

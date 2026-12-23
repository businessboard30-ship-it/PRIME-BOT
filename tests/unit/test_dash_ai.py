from api import dash_ai, dash_server

U = {"111111111111111111": "Ann"}


def test_registered():
    assert dash_server.HANDLERS["server_ai_chat"][0] == "POST"
    assert dash_server.HANDLERS["server_ai_status"][0] == "GET"


def test_every_action_is_a_real_route():
    assert set(dash_ai.ACTIONS) <= set(dash_server.HANDLERS)


def test_proposals_drop_unknown_ids_and_actions_and_cap():
    good = {"action": "member_kick", "params": {"user_id": "111111111111111111", "extra": "x"}}
    raw = [{"action": "server_delete"}, {"action": "member_ban", "params": {"user_id": "222222222222222222"}}, good, good]
    out = dash_ai.build_proposals(raw, U, {}, {}, 1)
    assert [a["action"] for a in out] == ["member_kick"]
    assert out[0]["params"] == {"user_id": "111111111111111111"}


def test_chat_end_to_end(monkeypatch):
    import asyncio
    import json
    from modules import admin_controls, ai_features

    async def switches():
        return set()

    async def groq(payload, timeout_seconds=30):
        content = json.dumps({"reply": "Ready.", "actions": [{"action": "warn_add", "params": {"user_id": "111111111111111111"}}]})
        return 200, {"choices": [{"message": {"content": content}}]}, None

    async def no_premium(gid, clone_id=None):
        return False

    async def consume(*a):
        return 1

    monkeypatch.setattr(admin_controls, "current_switches", switches)
    monkeypatch.setattr(ai_features, "_groq_post", groq)
    monkeypatch.setattr(dash_ai.db, "is_guild_premium_active", no_premium)
    monkeypatch.setattr(dash_ai.db, "ai_usage_consume", consume)

    class D:
        DiscordError = RuntimeError

        @staticmethod
        def _cid():
            return None

        @staticmethod
        async def _bot_get(path):
            if "/members/" in path:
                return {"user": {"username": "ann"}}
            return []

    out = asyncio.run(dash_ai.ai_chat(D, {"user": {"id": "5"}}, 1, {
        "messages": [{"role": "user", "content": "warn them"}], "mentions": ["111111111111111111"]}))
    assert out["limit"] == 5 and out["actions"][0]["action"] == "warn_add"

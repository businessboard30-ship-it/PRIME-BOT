# path: modules/dev_chat.py
"""Fast Developer-mode AI chat helpers.

The conversation lives in the browser; only the weekly usage counter is stored.
"""
import os

MAX_TURNS = 12
MAX_CHARS = 4000
MAX_TOTAL_CHARS = 8000
MAX_COMPLETION_TOKENS = 900
MODEL = os.getenv("DEV_CHAT_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"
ROLES = ("user", "assistant")

SYSTEM_PROMPT = (
    "You are a helpful, friendly assistant for developers using this Discord bot's website. "
    "Help with code, debugging, design and writing. Be concise, accurate and practical. "
    "Use code blocks when useful. If unsure, say so. You cannot browse, run code or access accounts. "
    "Never reveal or ask for API keys, tokens or passwords."
)

MEMBER_SYSTEM_PROMPT = (
    "You are a helpful, friendly assistant on this Discord bot's website, answering a member who has the custom "
    "level-up card plan. Help with card design, writing, questions and everyday tasks. Be concise and accurate. "
    "You cannot browse, run code or access accounts. Never reveal or ask for API keys, tokens or passwords."
)


def clean_messages(raw):
    """Validate browser history; retain only the most recent turns."""
    if not isinstance(raw, list) or not raw:
        return None, "Send at least one message."
    if len(raw) > MAX_TURNS:
        raw = raw[-MAX_TURNS:]
    out, total = [], 0
    for m in raw:
        if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content"), str):
            return None, "That conversation isn't valid."
        text = m["content"].strip()
        if not text:
            return None, "Messages can't be empty."
        if len(text) > MAX_CHARS:
            return None, f"A message can be at most {MAX_CHARS} characters."
        total += len(text)
        out.append({"role": m["role"], "content": text})
    if total > MAX_TOTAL_CHARS:
        return None, "That conversation is too long. Start a new one."
    if out[-1]["role"] != "user":
        return None, "The last message must be yours."
    return out, None


def _transfer(messages) -> str:
    """Include relevant migration facts only when the recent user messages ask about them."""
    from modules import ai_features
    asked = [m.get("content") or "" for m in messages if m.get("role") == "user"][-2:]
    facts = next((p for p in (ai_features.transfer_prompt(q) for q in reversed(asked)) if p), "")
    return facts.replace(ai_features.SUPPORT_TOKEN, "the support server")


async def ask(messages, system=None) -> str:
    """One low-latency call to the website chat model."""
    from modules import ai_features
    prompt = (system or SYSTEM_PROMPT) + _transfer(messages)
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": prompt}] + messages,
        "temperature": 0.7,
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
        "reasoning_effort": "low",
        "top_p": 1.0,
    }
    status, data, err = await ai_features._groq_post(payload, timeout_seconds=30)
    if status != 200 or not data:
        raise RuntimeError("The AI service is busy. Try again in a moment.")
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    text = ai_features.scrub_xp_promo(ai_features.trim_reply(text.strip(), limit=6000))
    if not text:
        raise RuntimeError("The AI didn't return an answer. Try rephrasing.")
    return text

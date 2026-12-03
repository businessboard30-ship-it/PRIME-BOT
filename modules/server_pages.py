"""Server Pages: pure logic (no Discord, no database). See docs/SERVER_PAGES_PLAN.md.

Slugs, themes, accent colours, text and link sanitising, and the whitelisted public payload. Everything an admin types goes through
here before it is stored, and the public API only ever returns what public_payload() lets through."""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

SLUG_MIN, SLUG_MAX = 3, 32
RESERVED_SLUGS = frozenset({
    "admin", "api", "s", "www", "app", "dashboard", "dash", "login", "logout", "static", "assets", "about", "help", "docs",
    "terms", "privacy", "support", "status", "blog", "pricing", "premium", "prime", "primebot", "prime-bot", "discord",
    "new", "edit", "settings", "report", "robots", "sitemap", "favicon", "null", "undefined", "server", "servers", "test",
})
MAX_TITLE, MAX_TAGLINE, MAX_ABOUT = 60, 140, 2000
MAX_POST_TITLE, MAX_POST_BODY = 80, 1500
MAX_LINKS, MAX_LINK_LABEL, MAX_LINK_URL = 6, 40, 200

# ── custom URL (vanity address) and premium limits ──
FREE_SLUG_MIN = 5                      # 3-4 character addresses are a premium perk
SLUG_COOLDOWN_DAYS, PREMIUM_SLUG_COOLDOWN_DAYS = 30, 1
REDIRECT_DAYS = 90                     # an old address keeps redirecting this long
PREMIUM_MAX_LINKS, PREMIUM_MAX_POSTS_PER_DAY = 12, 30
FREE_POSTS_SHOWN, PREMIUM_POSTS_SHOWN = 10, 25

# id -> (display name, background, surface, text, muted, accent, font stack). All hex; the site turns these into CSS variables.
THEMES: Dict[str, Dict[str, str]] = {
    "midnight": {"name": "Midnight", "bg": "#0b1020", "surface": "#141b33", "text": "#eef1ff", "muted": "#9aa4c7", "accent": "#5b8cff", "font": "system-ui, sans-serif"},
    "aurora":   {"name": "Aurora",   "bg": "#06161a", "surface": "#0e2a30", "text": "#e9fffb", "muted": "#8fc7bd", "accent": "#2de2b0", "font": "system-ui, sans-serif"},
    "sunset":   {"name": "Sunset",   "bg": "#1c0f1a", "surface": "#2d1727", "text": "#fff1ea", "muted": "#d1a79c", "accent": "#ff7a45", "font": "Georgia, serif"},
    "forest":   {"name": "Forest",   "bg": "#0e1a12", "surface": "#18291d", "text": "#eefbe9", "muted": "#9bbf9a", "accent": "#6fd36b", "font": "system-ui, sans-serif"},
    "rose":     {"name": "Rose",     "bg": "#1d0d16", "surface": "#2e1624", "text": "#ffeaf3", "muted": "#cf9db7", "accent": "#ff5c9d", "font": "system-ui, sans-serif"},
    "mono":     {"name": "Mono",     "bg": "#101010", "surface": "#1b1b1b", "text": "#f2f2f2", "muted": "#9a9a9a", "accent": "#e6e6e6", "font": "ui-monospace, monospace"},
    "cyber":    {"name": "Cyber",    "bg": "#07070f", "surface": "#10102a", "text": "#e8f3ff", "muted": "#8b93c9", "accent": "#00f0ff", "font": "ui-monospace, monospace"},
    "royal":    {"name": "Royal",    "bg": "#120d24", "surface": "#1d1538", "text": "#f3edff", "muted": "#b3a5d9", "accent": "#b388ff", "font": "Georgia, serif"},
}
# Premium-only presets (the 8 above stay free). A page on one of these shows Midnight again if premium lapses.
PREMIUM_THEMES: Dict[str, Dict[str, str]] = {
    "ocean":   {"name": "Ocean",   "bg": "#04141f", "surface": "#0a2536", "text": "#e6f6ff", "muted": "#8db8d1", "accent": "#38bdf8", "font": "system-ui, sans-serif"},
    "gold":    {"name": "Gold",    "bg": "#14110a", "surface": "#231d10", "text": "#fff7e0", "muted": "#cdb98a", "accent": "#f5c542", "font": "Georgia, serif"},
    "crimson": {"name": "Crimson", "bg": "#150808", "surface": "#260e0e", "text": "#ffeceb", "muted": "#d1a09c", "accent": "#ff4d4d", "font": "system-ui, sans-serif"},
    "paper":   {"name": "Paper",   "bg": "#f1f1f3", "surface": "#ffffff", "text": "#17181a", "muted": "#5c5c66", "accent": "#4f46e5", "font": "system-ui, sans-serif"},
}
ALL_THEMES: Dict[str, Dict[str, str]] = {**THEMES, **PREMIUM_THEMES}
DEFAULT_THEME = "midnight"
# The light look from the design mockup. Free; new pages start on it (existing pages keep what they picked).
THEMES["showcase"] = {"name": "Showcase", "bg": "#f4f4f6", "surface": "#ffffff", "text": "#111113", "muted": "#66666e",
                      "accent": "#111113", "font": "Inter, system-ui, sans-serif"}
ALL_THEMES = {"showcase": THEMES["showcase"], **{k: v for k, v in ALL_THEMES.items() if k != "showcase"}}      # Showcase listed first
NEW_PAGE_THEME = "showcase"

# ── animations (picked from fixed lists: admins never supply CSS or JavaScript) ──
EFFECTS = {"none": "None", "stars": "Twinkling stars", "snow": "Snow", "rain": "Rain", "bubbles": "Bubbles",
           "confetti": "Confetti", "aurora": "Aurora glow", "custom": "Custom (your own emoji)"}
MOTIONS = {"fall": "Fall", "rise": "Rise", "drift": "Drift sideways", "twinkle": "Twinkle", "spin": "Spin and fall"}
ENTRANCES = {"none": "None", "fade": "Fade in", "slide": "Slide up", "zoom": "Zoom in"}
MAX_SYMBOL, MAX_POSTS_PER_DAY = 4, 10
DEFAULT_ANIMATION = {"effect": "none", "entrance": "fade", "speed": 3, "amount": 3, "symbol": "\u2728", "motion": "fall"}

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_INVITE = re.compile(r"^[A-Za-z0-9-]{2,32}$")
# Control characters and the invisible bidi / zero-width characters used to disguise text or links.
_BAD_CHARS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


# ── slugs ────────────────────────────────────────────────────────────────

def slugify(name: str, fallback: str = "server") -> str:
    """'Café du Monde!!' -> 'cafe-du-monde'. Never empty, never reserved, 3-32 chars of a-z 0-9 -."""
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)[:SLUG_MAX].strip("-")
    if len(text) < SLUG_MIN:
        text = (text + "-" + fallback).strip("-") if text else fallback
        text = text[:SLUG_MAX].strip("-")
    if text in RESERVED_SLUGS:
        text = f"{text}-server"[:SLUG_MAX]
    return text


def slug_candidates(base: str, guild_id: int) -> Iterable[str]:
    """base, base-2 ... base-9, then base-<last 6 of the guild id>: always finds a free one eventually."""
    yield base
    for n in range(2, 10):
        yield f"{base[:SLUG_MAX - 2]}-{n}"
    yield f"{base[:SLUG_MAX - 7]}-{str(guild_id)[-6:]}"


def valid_slug(slug: str) -> bool:
    return bool(slug) and SLUG_MIN <= len(slug) <= SLUG_MAX and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) is not None \
        and slug not in RESERVED_SLUGS


def normalize_custom_slug(raw: Optional[str]) -> str:
    """What an admin typed -> a candidate address: 'My Cool Server!' -> 'my-cool-server'. May still be invalid (see slug_problem)."""
    text = unicodedata.normalize("NFKD", _BAD_CHARS.sub("", raw or "")).encode("ascii", "ignore").decode("ascii").lower().strip()
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"[^a-z0-9-]", "", text)
    return re.sub(r"-{2,}", "-", text).strip("-")[:SLUG_MAX].strip("-")


def slug_problem(slug: str, premium: bool) -> Optional[str]:
    """None when `slug` may be used as a custom address, else 'length', 'reserved', 'format' or 'premium_short'."""
    if not slug or len(slug) < SLUG_MIN or len(slug) > SLUG_MAX:
        return "length"
    if slug in RESERVED_SLUGS:
        return "reserved"
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) is None:
        return "format"
    if len(slug) < FREE_SLUG_MIN and not premium:
        return "premium_short"
    return None


def slug_cooldown_left(changed_at: Optional[datetime], premium: bool, now: Optional[datetime] = None) -> timedelta:
    """How long until the address may be changed again (zero = now). The first change is always allowed."""
    if changed_at is None:
        return timedelta(0)
    if changed_at.tzinfo is None:
        changed_at = changed_at.replace(tzinfo=timezone.utc)
    wait = timedelta(days=PREMIUM_SLUG_COOLDOWN_DAYS if premium else SLUG_COOLDOWN_DAYS)
    return max(timedelta(0), changed_at + wait - (now or datetime.now(timezone.utc)))


# ── themes and colours ───────────────────────────────────────────────────

def valid_theme(theme: Optional[str]) -> str:
    return theme if theme in ALL_THEMES else DEFAULT_THEME


def usable_theme(theme: Optional[str], premium: bool) -> str:
    """valid_theme, but a premium preset falls back to the default when the server doesn't have premium."""
    t = valid_theme(theme)
    return t if premium or t not in PREMIUM_THEMES else DEFAULT_THEME


def normalize_accent(raw: Optional[str]) -> Optional[str]:
    """'#AABBCC' / 'aabbcc' -> '#aabbcc'. Anything else -> None (use the theme's own accent)."""
    raw = (raw or "").strip()
    if raw and not raw.startswith("#"):
        raw = "#" + raw
    return raw.lower() if _HEX.match(raw) else None


def _luminance(hex_colour: str) -> float:
    def chan(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def accent_ok(accent: str, theme: str) -> bool:
    """The accent must stand out from the theme's surface (WCAG 3:1, the bar for large text and buttons)."""
    return contrast(accent, ALL_THEMES[valid_theme(theme)]["surface"]) >= 3.0


def on_accent(accent: str) -> str:
    """Readable text colour for a button filled with `accent`."""
    return "#000000" if contrast(accent, "#000000") >= contrast(accent, "#ffffff") else "#ffffff"


def effective_accent(theme: str, accent: Optional[str]) -> str:
    theme = valid_theme(theme)
    a = normalize_accent(accent)
    return a if a and accent_ok(a, theme) else ALL_THEMES[theme]["accent"]


def clean_animation(raw) -> Dict:
    """Any stored or submitted value -> a complete, safe animation setting."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULT_ANIMATION)
    for key, allowed in (("effect", EFFECTS), ("entrance", ENTRANCES), ("motion", MOTIONS)):
        if isinstance(raw.get(key), str) and raw[key] in allowed:
            out[key] = raw[key]
    for key in ("speed", "amount"):
        try:
            out[key] = min(5, max(1, int(raw.get(key, out[key]))))
        except (TypeError, ValueError):
            pass
    symbol = raw.get("symbol")
    if isinstance(symbol, str):
        # Zero-width joiner stays: compound emoji are built with it.
        symbol = "".join(ch for ch in symbol if ch == "\u200d" or (ch.isprintable() and not ch.isspace()))[:MAX_SYMBOL * 2]
        if symbol.strip("\u200d"):
            out["symbol"] = symbol
    return out


# ── social buttons ───────────────────────────────────────────────────────
# id -> (label, allowed hosts, address built from a bare @handle or None when a full link is required)
SOCIALS = {
    "youtube": ("YouTube", ("youtube.com", "youtu.be"), "https://youtube.com/@{}"),
    "tiktok": ("TikTok", ("tiktok.com",), "https://tiktok.com/@{}"),
    "telegram": ("Telegram", ("t.me", "telegram.me"), "https://t.me/{}"),
    "instagram": ("Instagram", ("instagram.com",), "https://instagram.com/{}"),
    "x": ("X", ("x.com", "twitter.com"), "https://x.com/{}"),
    "facebook": ("Facebook", ("facebook.com", "fb.com", "fb.gg"), "https://facebook.com/{}"),
    "twitch": ("Twitch", ("twitch.tv",), "https://twitch.tv/{}"),
    "kick": ("Kick", ("kick.com",), "https://kick.com/{}"),
    "reddit": ("Reddit", ("reddit.com",), "https://reddit.com/r/{}"),
    "github": ("GitHub", ("github.com",), "https://github.com/{}"),
    "snapchat": ("Snapchat", ("snapchat.com",), "https://snapchat.com/add/{}"),
    "whatsapp": ("WhatsApp", ("wa.me", "whatsapp.com"), None),
    "spotify": ("Spotify", ("spotify.com",), None),
    "website": ("Website", (), None),
}
MAX_TERMS, MAX_EXTRA_TITLE, MAX_EXTRA_BODY = 3000, 60, 2000


def clean_social(platform: str, value: Optional[str]) -> Optional[str]:
    """A full https link on that platform's own domain, or a bare handle turned into one. Anything else -> None."""
    if platform not in SOCIALS or not isinstance(value, str):
        return None
    _, hosts, template = SOCIALS[platform]
    value = value.strip()
    handle = value.lstrip("@")
    # A dot alone is ambiguous (handles may contain one), so "name.com/..." style input is treated as a link.
    looks_like_link = "/" in value or any(value.lower().startswith(h) or value.lower().startswith("www." + h) for h in hosts)
    if template and not looks_like_link and re.fullmatch(r"[A-Za-z0-9_.-]{2,64}", handle) and handle.strip("."):
        return template.format(handle)
    if "://" not in value:
        value = "https://" + value
    url = clean_link(value)
    if url is None:
        return None
    host = (urlsplit(url).hostname or "").lower()
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        return None
    return url


def clean_socials(raw) -> Dict[str, str]:
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for platform in SOCIALS:
        url = clean_social(platform, raw.get(platform))
        if url:
            out[platform] = url
    return out


# ── text and links ───────────────────────────────────────────────────────

def clean_text(value: Optional[str], maxlen: int, multiline: bool = False) -> str:
    """Strip control/invisible characters, normalise whitespace, cut to maxlen. No HTML is ever rendered from this: the page
    shows it with textContent, so '<script>' is just visible text."""
    text = _BAD_CHARS.sub("", value or "").replace("\r\n", "\n").replace("\r", "\n")
    if multiline:
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = re.sub(r"\s+", " ", text)
    return text.strip()[:maxlen]


def clean_link(url: Optional[str]) -> Optional[str]:
    """https only, a real host, no credentials, no odd ports. Returns the cleaned URL or None."""
    url = _BAD_CHARS.sub("", (url or "")).strip()
    if not url or len(url) > MAX_LINK_URL or re.search(r"\s", url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or "." not in host or parts.username or parts.password or port not in (None, 443):
        return None
    if re.fullmatch(r"[\d.]+", host) or host.startswith("[") or host in ("localhost",) or host.endswith((".local", ".internal")):
        return None                                   # no raw IPs / internal names
    return url


def clean_links(items: Optional[Iterable], limit: int = MAX_LINKS) -> List[Dict[str, str]]:
    """[{label, url}] max `limit` (6 free, 12 premium), labels trimmed, bad links dropped, duplicates dropped."""
    out, seen = [], set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        label = clean_text(item.get("label"), MAX_LINK_LABEL)
        url = clean_link(item.get("url"))
        if label and url and url not in seen:
            seen.add(url)
            out.append({"label": label, "url": url})
        if len(out) >= limit:
            break
    return out


def valid_invite_code(code: Optional[str]) -> bool:
    return bool(code) and _INVITE.fullmatch(code) is not None


def clean_invite_input(raw: Optional[str]) -> Optional[str]:
    """Accepts 'abc123', 'discord.gg/abc123' or 'https://discord.com/invite/abc123' and returns just the code."""
    raw = _BAD_CHARS.sub("", (raw or "")).strip()
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/([A-Za-z0-9-]{2,32})/?", raw, re.I)
    code = m.group(1) if m else raw
    return code if valid_invite_code(code) else None


# ── the public payload ───────────────────────────────────────────────────

def is_public(page: Dict) -> bool:
    return bool(page) and bool(page.get("published")) and bool(page.get("bot_present")) and not page.get("taken_down")


def public_payload(page: Dict, posts: Iterable[Dict], premium: bool = False) -> Dict:
    """The ONLY thing the public API returns. Whitelisted fields; no user, channel or role IDs; no member lists."""
    theme = usable_theme(page.get("theme"), premium)
    t = ALL_THEMES[theme]
    accent = effective_accent(theme, page.get("accent"))
    icon = page.get("icon_url") or ""
    if not icon.startswith("https://cdn.discordapp.com/"):
        icon = ""
    code = page.get("invite_code")
    return {
        "slug": page["slug"],
        "premium": bool(premium),
        "branding": not premium,                     # premium pages drop the "powered by PRIME-BOT" line
        "name": clean_text(page.get("title") or page.get("guild_name") or "Server", MAX_TITLE),
        "tagline": clean_text(page.get("tagline"), MAX_TAGLINE),
        "about": clean_text(page.get("about"), MAX_ABOUT, multiline=True),
        "icon": icon,
        "members": max(0, int(page.get("member_count") or 0)),
        "theme": {"id": theme, "name": t["name"], "bg": t["bg"], "surface": t["surface"], "text": t["text"],
                  "muted": t["muted"], "accent": accent, "on_accent": on_accent(accent), "font": t["font"]},
        "animation": clean_animation(page.get("animation")),
        "join_url": f"https://discord.gg/{code}" if valid_invite_code(code) else "",
        "links": clean_links(page.get("links") if isinstance(page.get("links"), list) else [], PREMIUM_MAX_LINKS if premium else MAX_LINKS),
        "socials": [{"id": k, "label": SOCIALS[k][0], "url": v} for k, v in clean_socials(page.get("socials")).items()],
        "terms": clean_text(page.get("terms"), MAX_TERMS, multiline=True),
        "extra_title": clean_text(page.get("extra_title"), MAX_EXTRA_TITLE),
        "extra_body": clean_text(page.get("extra_body"), MAX_EXTRA_BODY, multiline=True),
        "posts": [{"title": clean_text(p.get("title"), MAX_POST_TITLE), "body": clean_text(p.get("body"), MAX_POST_BODY, multiline=True),
                   "pinned": bool(p.get("pinned")), "at": p["created_at"].isoformat() if p.get("created_at") else None}
                  for p in posts],
    }

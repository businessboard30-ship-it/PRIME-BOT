# path: discord_bot/cogs/music.py

"""
Voice-channel music — full queue playback controlled entirely by buttons on
a persistent "Now Playing" panel (Components V2, see _views_music_panel.py).

Entry point: there is NO separate /setup music command. Per the owner's
explicit correction, this rides on the EXISTING downloadhub submission flow
instead — when someone submits a link via the 🎵 Music or 🎬 Video button
on the "Submit a Download" panel (_views_download_wizard.py), that same
link is also queued into the voice player, right after the file itself
is posted.
downloadhub is the one entry point for both "get the file" and "play it
here." See queue_track_for_submission() below, called from
DownloadLinkModal.on_submit in _views_download_wizard.py. This also means
no new top-level command AND no new /setup subcommand — the bot's 100-
command cap is untouched.

Audio: reuses modules/external_apis.py's yt-dlp conventions (player-client
workaround for YouTube's 403 issue, cookies file, etc.) but does NOT reuse
download_media() itself — that downloads to disk, which is wrong for a live
player. Instead this streams the resolved direct media URL straight into
discord.FFmpegPCMAudio, with reconnect flags for network blips. ffmpeg is
already installed via nixpacks.toml (confirmed — see nixpacks.toml at repo
root, added earlier for /download's video-merge step). PyNaCl (voice
support) is added in requirements.txt alongside this feature — voice
literally cannot function without it (deploy logs showed "PyNaCl is not
installed, voice will NOT be supported" before this).

Queue is in-memory only, per guild (GuildMusicState, keyed by guild_id) —
same convention as leveling.py's self._last_award cooldown tracker. This
does NOT survive a restart: known v1 limitation, flagged again in the
handoff summary, not silently built around. What DOES survive a restart is
the panel MESSAGE itself (discord_music_panel table + DynamicItem buttons)
— it just shows "nothing queued" until someone queues a new track.

Voice-channel following: a member's track carries their voice channel at
queue time. If they move channels while THEIR track is the one currently
playing, on_voice_state_update below follows them. Movement by anyone else
is ignored — only the current track's owner pulls the bot along. If the
bot ends up alone (everyone else left), a background poller
(voice_solo_watcher, same tasks.loop shape as bump.py's bump_worker)
disconnects after 60s of solo instead of sitting there indefinitely.
"""

import asyncio
import logging
import pathlib
import random
import subprocess
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks
import config
from database import db
from modules import site_music
from config import DISCORD_CLONE_ADMIN_IDS
from discord_bot.cogs._dm_support import GuildOnlyCog
from discord_bot.cogs._views_music_panel import (
    build_panel_view,
    remember_panel_message,
    refresh_posted_panel,
)

logger = logging.getLogger(__name__)

SOLO_GRACE_SECONDS = 60
SOLO_CHECK_INTERVAL_SECONDS = 60
LOOP_ORDER = ["off", "track", "queue"]

YDL_BASE_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "socket_timeout": 30,
    "noplaylist": True,
    # Same player-client pooling workaround as modules/external_apis.py's
    # _run_download — YouTube's default "web" client frequently 403s on the
    # actual media URL even though metadata/preflight succeeds.
    "extractor_args": {
        "youtube": {
            "player_client": ["android", "ios", "web"],
        }
    },
}

# Ordered fallback chain, same reasoning as external_apis.py's
# format_candidates: a single narrow format string ("bestaudio/best") can
# raise yt-dlp's "Requested format is not available" for videos that don't
# expose a matching format under the restricted player_client set above.
# Each candidate is progressively looser.
FORMAT_CANDIDATES = ["bestaudio[ext=m4a]/bestaudio/best", "bestaudio*/best*", "best"]

# -reconnect*: survive brief network blips on the input side without
# killing the whole stream.
#
# -nostdin: ffmpeg otherwise tries to read stdin for interactive prompts,
# which can hang the subprocess in some deploy environments — harmless to
# always set.
FFMPEG_BEFORE_OPTIONS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin"
# -vn: drop any video stream (some "audio" links are actually video
# containers with an audio track — we only want the audio).
#
# -af aresample=async=1:min_hard_comp=0.100000:first_pts=0: this is the
# actual fix for "playback sounds sped up/slowed down/edited" — a live or
# re-muxed stream's audio timestamps can drift slightly out of sync with
# real time (adaptive bitrate switches, minor network jitter, etc.).
# Without correction ffmpeg just plays samples back-to-back regardless of
# drift, which is exactly what produces that warbly pitch-bent "chipmunk"
# effect as it silently speeds up to catch up or slows down to wait.
# aresample's async mode actively stretches/compresses silence to keep
# the output locked to real wall-clock time instead of drifting, which is
# the standard fix documented for discord.py music bots hitting this
# exact symptom.
FFMPEG_OPTIONS = "-vn -af aresample=async=1:min_hard_comp=0.100000:first_pts=0"


def _clone_id_of(bot: commands.Bot):
    return getattr(bot, "clone_id", None)


async def _connect_voice_clean(guild: discord.Guild, voice_channel) -> "discord.VoiceClient":
    """Connects to voice — the fast/normal path first, exactly like a
    plain voice_channel.connect() always worked. Only falls back to
    force-clearing the voice state if that first attempt times out,
    which is the actual "stale session left over from a restart"
    scenario this exists for.

    IMPORTANT: this must NOT unconditionally clear voice state before
    every connect — an earlier version did that, and sending a
    "disconnect" state update immediately before every fresh join added
    an extra round-trip through Discord's voice gateway that could
    itself race with the reconnect and cause the very timeout this was
    meant to prevent, on totally normal first-time joins. Clean-up is a
    fallback, not the default path."""
    try:
        return await voice_channel.connect(timeout=10.0, self_deaf=True, reconnect=True)
    except asyncio.TimeoutError:
        logger.warning(f"[v0] Voice connect timed out in guild {guild.id}, clearing stale session and retrying once")
        try:
            await guild.change_voice_state(channel=None)
        except discord.HTTPException:
            pass
        await asyncio.sleep(1)  # give Discord's gateway a beat to register the clear
        return await voice_channel.connect(timeout=10.0, self_deaf=True, reconnect=True)


def _voice_connect_failure_reason(e: Exception) -> str:
    if isinstance(e, asyncio.TimeoutError):
        return "voice connection timed out (likely a leftover session from a recent restart) — try again in a few seconds"
    return f"couldn't join your voice channel ({e})"


def _extract_stream_info(url: str) -> dict:
    """Blocking — must be run via asyncio.to_thread, same reasoning as
    external_apis.py's _run_download docstring (blocking network call, and
    yt-dlp's own extract_info would otherwise stall the bot's single event
    loop for every guild at once, not just this one)."""
    import yt_dlp
    import os

    ydl_opts = dict(YDL_BASE_OPTS)
    try:
        from config import YTDLP_COOKIES_FILE
        if YTDLP_COOKIES_FILE and os.path.isfile(YTDLP_COOKIES_FILE):
            ydl_opts["cookiefile"] = YTDLP_COOKIES_FILE
    except ImportError:
        pass

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = None
        last_error = None
        for candidate in FORMAT_CANDIDATES:
            ydl.params['format'] = candidate
            try:
                info = ydl.extract_info(url, download=False)
                break
            except yt_dlp.utils.DownloadError as e:
                last_error = e
                if "requested format is not available" in str(e).lower():
                    logger.warning(f"[v0] Format '{candidate}' unavailable for {url}, trying next candidate")
                    continue
                raise  # sign-in/geo-block/etc — not fixable by a looser format, surface immediately
        if info is None:
            raise last_error or RuntimeError("No matching audio format found")

        if "entries" in info:  # search result / playlist landed here despite noplaylist — take the first
            info = info["entries"][0]
        stream_url = info.get("url")
        if not stream_url:
            # Some extractors need a format picked explicitly rather than
            # a top-level "url" — fall back to the first audio-capable format.
            for f in info.get("formats", []):
                if f.get("acodec") != "none" and f.get("url"):
                    stream_url = f["url"]
                    break
        return {
            "stream_url": stream_url,
            "title": info.get("title", "Unknown track"),
            "uploader": info.get("uploader", "Unknown artist"),
            "duration_seconds": info.get("duration", 0) or 0,
            "thumbnail": info.get("thumbnail"),
        }


async def resolve_track(url: str, queued_by_id: int, voice_channel_id: int) -> dict:
    raw = await asyncio.to_thread(_extract_stream_info, url)
    raw["queued_by"] = queued_by_id
    raw["voice_channel_id"] = voice_channel_id
    raw["source_url"] = url
    return raw


def _probe_duration_seconds(url: str) -> float:
    """Blocking — must be run via asyncio.to_thread. Used for direct-upload 
    URLs (Discord CDN attachment links) to read duration without downloading 
    the whole file. Returns 0.0 on any failure — never block playback over a 
    cosmetic detail. Enhanced logging to diagnose 404/stale URL issues."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                url,
            ],
            capture_output=True, text=True, timeout=15,
        )
        
        # Check subprocess error code
        if result.returncode != 0:
            stderr = result.stderr.strip()
            if "404" in stderr or "Not Found" in stderr:
                logger.error(
                    f"[v0] ffprobe got 404 on URL (attachment may have expired): {url[:100]}... "
                    f"| stderr: {stderr[:300]}"
                )
            else:
                logger.warning(
                    f"[v0] ffprobe failed with code {result.returncode} | URL: {url[:100]}... "
                    f"| stderr: {stderr[:200]}"
                )
            return 0.0
        
        # Check for empty output
        duration_str = result.stdout.strip()
        if not duration_str:
            logger.warning(f"[v0] ffprobe returned empty duration for: {url[:100]}...")
            return 0.0
        
        # Try to parse as float
        try:
            return max(0.0, float(duration_str))
        except ValueError:
            logger.warning(f"[v0] ffprobe returned non-numeric duration '{duration_str}' for: {url[:100]}...")
            return 0.0
            
    except subprocess.TimeoutExpired:
        logger.warning(f"[v0] ffprobe timed out (15s) on URL: {url[:100]}...")
        return 0.0
    except OSError as e:
        logger.warning(f"[v0] ffprobe not found or permission denied: {e}")
        return 0.0
    except Exception as e:
        logger.warning(f"[v0] Unexpected error during ffprobe: {e!r} | URL: {url[:100]}...")
        return 0.0


class GuildMusicState:
    """All mutable playback state for one guild. Lives only in memory —
    see module docstring's "known limitation" note on restarts."""

    def __init__(self, guild_id: int):
        self.guild_id = guild_id
        self.queue: list[dict] = []
        self.current: dict | None = None
        self.current_started_at: float | None = None  # time.monotonic() at play() call
        self.paused_at: float | None = None
        self.paused_elapsed: float = 0.0
        self.loop_mode: str = "off"  # off | track | queue
        self.solo_since: float | None = None
        self.volume: int = 100  # percent, 0-200 — applied via PCMVolumeTransformer
        # Mirror of the Now Playing panel posted directly into the queuer's
        # voice-channel text chat (in addition to the downloads channel),
        # so the panel is visible without leaving the call — same idea as
        # the reference bot's in-call panel. In-memory only, same
        # restart-limitation note as the rest of this state.
        self.voice_panel_message: "discord.Message | None" = None

    def position_seconds(self) -> float:
        if self.current_started_at is None:
            return 0.0
        if self.paused_at is not None:
            return self.paused_elapsed
        return self.paused_elapsed + (time.monotonic() - self.current_started_at)

    def panel_snapshot(self) -> dict:
        current = None
        if self.current:
            current = {
                **self.current,
                "position_seconds": self.position_seconds(),
            }
        return {
            "current": current,
            "queue": list(self.queue),
            "paused": self.paused_at is not None,
            "loop_mode": self.loop_mode,
            "volume": self.volume,
        }


class MusicCog(GuildOnlyCog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.states: dict[int, GuildMusicState] = {}

    async def cog_load(self):
        self.voice_solo_watcher.start()

    def cog_unload(self):
        self.voice_solo_watcher.cancel()

    def _state(self, guild_id: int) -> GuildMusicState:
        if guild_id not in self.states:
            self.states[guild_id] = GuildMusicState(guild_id)
        return self.states[guild_id]

    async def _refresh_discord_cdn_url_if_needed(
        self, guild: discord.Guild, url: str, entry_data: dict | None = None
    ) -> str:
        """If the URL is a Discord CDN attachment, try to re-fetch a fresh URL
        from the original message. Discord CDN URLs expire (~24h) with a signature,
        so we must refresh them before playback or they'll 404. Otherwise return
        the URL unchanged (e.g., for YouTube links)."""
        
        # Only applies to Discord CDN URLs
        if "cdn.discordapp.com" not in url:
            return url
        
        # Try to get fresh URL from original message if we have the location data
        if entry_data and entry_data.get("channel_id") and entry_data.get("message_id"):
            try:
                channel = guild.get_channel(int(entry_data["channel_id"]))
                if channel is not None:
                    message = await channel.fetch_message(int(entry_data["message_id"]))
                    if message.attachments:
                        fresh_url = message.attachments[0].url
                        logger.info(f"[v0] Refreshed stale Discord CDN URL for playback in guild {guild.id}")
                        return fresh_url
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
                logger.warning(f"[v0] Couldn't refresh Discord CDN URL (channel/message gone): {e} — using stored URL anyway")
        
        # If we have entry_data but couldn't refresh, warn that URL might be stale
        if entry_data and ("channel_id" in entry_data or "message_id" in entry_data):
            logger.warning(f"[v0] Using potentially stale Discord CDN URL — couldn't fetch fresh one")
        
        return url  # Fall back to original if refresh fails or no entry data

    # ── /sitemusic: play tracks from the website's music library ─────────────────────────────────────────────────
    async def _site_track_autocomplete(self, interaction: discord.Interaction, current: str):
        tracks = await site_music.get_tracks()
        cur = (current or "").lower()
        return [app_commands.Choice(name=f"{t['title']} \u2014 {t['artist']}"[:100] if t["artist"] else t["title"][:100], value=t["id"])
                for t in tracks if not cur or cur in t["title"].lower() or cur in t["artist"].lower()][:25]

    @app_commands.command(name="sitemusic", description="Play a track from our music library (see the Music page on the website)")
    @app_commands.describe(track="Which track to play (leave empty to see the list)")
    @app_commands.guild_only()
    async def sitemusic(self, interaction: discord.Interaction, track: str = ""):
        await interaction.response.defer(ephemeral=True)
        tracks = await site_music.get_tracks()
        page = f"{config.WEBSITE_URL}/music/"
        if not tracks:
            await interaction.followup.send(f"\U0001f3b6 The library is empty right now. New tracks appear at {page}", ephemeral=True)
            return
        picked = site_music.find(tracks, track)
        if picked is None:
            lines = "\n".join(f"\u2022 **{t['title']}**" + (f" \u2014 {t['artist']}" if t["artist"] else "") for t in tracks[:20])
            msg = ("\U0001f50e I couldn't find that track.\n" if track else "\U0001f3b6 **Music library**\n") + lines + f"\n\nStream or download: {page}"
            await interaction.followup.send(msg[:1900], ephemeral=True)
            return
        member = interaction.user
        if not isinstance(member, discord.Member):
            await interaction.followup.send("\u274c Use this inside a server.", ephemeral=True)
            return
        reason = await self.queue_direct_url_for_playback(
            interaction.guild, member, picked["url"], picked["title"],
            getattr(self.bot, "clone_id", None), interaction.channel,
        )
        if reason:
            await interaction.followup.send(f"\u274c Couldn't play it: {reason}.", ephemeral=True)
        else:
            await interaction.followup.send(f"\U0001f3a7 Queued **{picked['title']}** from the library.", ephemeral=True)

    @sitemusic.autocomplete("track")
    async def _sitemusic_track_ac(self, interaction: discord.Interaction, current: str):
        return await self._site_track_autocomplete(interaction, current)

    @app_commands.command(name="activate-pro", description="[Owner] Activate the Music Pro upgrade for this server after confirming payment")
    async def activate_pro(self, interaction: discord.Interaction):
        """No Selar webhook is wired up — the Upgrade to Pro button's URL
        has the guild ID baked into it (fullname=Server-<id>, see
        music_pro_payment_url_for_guild in config.py) specifically so
        whoever checks the Selar dashboard can match an incoming payment
        back to a server, then come run this command to flip it. Same
        owner-or-clone-admin gate as /set-storage-channel."""
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.", ephemeral=True)
            return
        if interaction.user.id not in DISCORD_CLONE_ADMIN_IDS and interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("Only the server owner can activate Pro.", ephemeral=True)
            return
        clone_id = _clone_id_of(self.bot)
        await db.set_guild_pro(interaction.guild.id, True, interaction.user.id, clone_id=clone_id)
        await interaction.response.send_message(
            "✅ **Pro activated** for this server — every member now gets unlimited listens, uploads, and downloads.",
            ephemeral=True,
        )

    def panel_snapshot(self, guild_id: int) -> dict:
        """Read-only accessor used by _views_music_panel.py — the panel
        file never touches self.states directly, only through this."""
        return self._state(guild_id).panel_snapshot()

    # --- entry point: called by the downloadhub submission flow ----------

    async def queue_track_for_submission(
        self, guild: discord.Guild, member: discord.Member, url: str, clone_id, post_channel,
        play_immediately: bool = False,
    ) -> str | None:
        """Called from _views_download_wizard.py right after a 🎵 Music
        submission successfully posts its file — queues the SAME link into
        the voice player too, so downloadhub is the one entry point for
        both "get the file" and "play it here" (no separate /setup music
        command). Returns None on success, or a short human-readable
        reason string to surface to the submitter if queueing didn't
        happen (never raises — a voice failure must never affect whether
        the file itself got posted, that already succeeded by this point).
        
        If play_immediately=True, the track is inserted at the front of the
        queue and will play next (skipping any currently playing track).
        """
        if member.voice is None or member.voice.channel is None:
            return "you're not in a voice channel"
        voice_channel = member.voice.channel

        allowed, count = await db.check_and_use_music_quota(
            guild.id, member.id, "listens", config.MUSIC_FREE_DAILY_LISTENS, clone_id=clone_id,
        )
        if not allowed:
            return (
                f"you've hit today's free listen limit ({config.MUSIC_FREE_DAILY_LISTENS}/day) — "
                f"ask an admin to run /activate-pro ({config.MUSIC_PRO_PRICE_LABEL}) for unlimited listens"
            )

        try:
            track = await resolve_track(url, member.id, voice_channel.id)
        except Exception as e:
            logger.error(f"[v0] Failed to resolve music track for {url}: {e}")
            return "couldn't resolve an audio stream for that link"
        if not track.get("stream_url"):
            return "no playable audio stream found for that link"

        state = self._state(guild.id)
        
        # Insert at beginning for immediate play, or at end for queueing
        if play_immediately:
            state.queue.insert(0, track)
        else:
            state.queue.append(track)

        voice_client = guild.voice_client
        if voice_client is None:
            try:
                voice_client = await _connect_voice_clean(guild, voice_channel)
            except (discord.ClientException, asyncio.TimeoutError) as e:
                logger.error(f"[v0] Voice connect failed in guild {guild.id} (queue_track_for_submission, channel={voice_channel.id}): {e!r}", exc_info=True)
                print(f"[v0][VOICE_CONNECT_ERROR] guild={guild.id} channel={voice_channel.id}: {e!r}", flush=True)
                state.queue.remove(track)
                return _voice_connect_failure_reason(e)
        elif voice_client.channel.id != voice_channel.id and not voice_client.is_playing():
            await voice_client.move_to(voice_channel)

        if not voice_client.is_playing() and not voice_client.is_paused():
            await self._play_next(guild.id)
        elif play_immediately and voice_client.is_playing():
            # Skip to the newly inserted track at the front
            await self.skip(guild.id)

        await self._post_or_refresh_panel(guild.id, clone_id, post_channel)
        await self._post_or_refresh_voice_panel(guild.id, clone_id, voice_channel)
        return None

    async def queue_direct_url_for_playback(
        self, guild: discord.Guild, member: discord.Member, stream_url: str, title: str, 
        clone_id, post_channel, entry_data: dict | None = None,
    ) -> str | None:
        """Like queue_track_for_submission, but for a URL that's already a
        playable media file — a raw Discord CDN attachment link (phone/PC
        upload) or a library replay — so it skips resolve_track/yt-dlp
        entirely and queues the URL as-is. Same never-raises contract:
        returns None on success, or a short reason string on failure.
        
        entry_data: dict with optional "channel_id" and "message_id" to refresh
        stale Discord CDN URLs before playback."""
        
        if member.voice is None or member.voice.channel is None:
            return "you're not in a voice channel"
        voice_channel = member.voice.channel

        allowed, count = await db.check_and_use_music_quota(
            guild.id, member.id, "listens", config.MUSIC_FREE_DAILY_LISTENS, clone_id=clone_id,
        )
        if not allowed:
            return (
                f"you've hit today's free listen limit ({config.MUSIC_FREE_DAILY_LISTENS}/day) — "
                f"ask an admin to run /activate-pro ({config.MUSIC_PRO_PRICE_LABEL}) for unlimited listens"
            )

        # CRITICAL: Refresh Discord CDN URLs if they're stale — they expire in ~24h
        stream_url = await self._refresh_discord_cdn_url_if_needed(guild, stream_url, entry_data)

        # Probe duration — better error logging now
        duration_seconds = await asyncio.to_thread(_probe_duration_seconds, stream_url)
        
        track = {
            "stream_url": stream_url,
            "title": title,
            "uploader": member.display_name,
            "duration_seconds": duration_seconds,
            "thumbnail": None,
            "queued_by": member.id,
            "voice_channel_id": voice_channel.id,
            "source_url": stream_url,
        }
        state = self._state(guild.id)
        state.queue.append(track)

        voice_client = guild.voice_client
        if voice_client is None:
            try:
                voice_client = await _connect_voice_clean(guild, voice_channel)
            except (discord.ClientException, asyncio.TimeoutError) as e:
                logger.error(f"[v0] Voice connect failed in guild {guild.id} (queue_direct_url_for_playback, channel={voice_channel.id}): {e!r}", exc_info=True)
                print(f"[v0][VOICE_CONNECT_ERROR] guild={guild.id} channel={voice_channel.id}: {e!r}", flush=True)
                state.queue.remove(track)
                return _voice_connect_failure_reason(e)
        elif voice_client.channel.id != voice_channel.id and not voice_client.is_playing():
            await voice_client.move_to(voice_channel)

        if not voice_client.is_playing() and not voice_client.is_paused():
            await self._play_next(guild.id)

        await self._post_or_refresh_panel(guild.id, clone_id, post_channel)
        await self._post_or_refresh_voice_panel(guild.id, clone_id, voice_channel)
        return None

    async def _post_or_refresh_panel(self, guild_id: int, clone_id, fallback_channel):
        """The panel is ONE persistent message per guild — if it already
        exists (tracked in discord_music_panel) this edits it in place,
        same as a track naturally advancing; only posts a fresh message
        the first time a guild ever queues something."""
        from database import db
        state = self._state(guild_id)
        view = build_panel_view(guild_id, clone_id, state.panel_snapshot())
        panel = await db.get_music_panel(guild_id, clone_id=clone_id)
        channel_id = panel.get("panel_channel_id")
        message_id = panel.get("panel_message_id")
        if channel_id and message_id:
            channel = self.bot.get_channel(int(channel_id))
            if channel is not None:
                try:
                    message = await channel.fetch_message(int(message_id))
                    await message.edit(view=view)
                    return
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass  # panel message gone — fall through and post a fresh one
        if fallback_channel is None:
            # Nowhere to post — configured channel is gone and no caller
            # supplied a live fallback. Log and no-op rather than crashing;
            # queueing/playback itself already succeeded by this point, so
            # this must never bubble up and look like the queue failed.
            logger.warning(f"[v0] _post_or_refresh_panel: no valid channel to post panel in guild {guild_id}")
            return
        try:
            sent = await fallback_channel.send(view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.warning(f"[v0] _post_or_refresh_panel: failed to post panel in guild {guild_id}: {e!r}")
            return
        await remember_panel_message(guild_id, clone_id, sent.channel.id, sent.id)

    async def _post_or_refresh_voice_panel(self, guild_id: int, clone_id, voice_channel):
        """Mirrors the Now Playing panel directly into the voice channel's
        own text chat, so it's visible in-call the same way the reference
        panel is — separate from the downloads-channel copy handled by
        _post_or_refresh_panel above. Best-effort only: this is NOT
        persisted to the DB (voice_panel_message lives on GuildMusicState,
        in-memory), so it won't survive a restart, same known limitation
        as the rest of this module."""
        if voice_channel is None:
            return
        state = self._state(guild_id)
        view = build_panel_view(guild_id, clone_id, state.panel_snapshot())
        if state.voice_panel_message is not None:
            try:
                await state.voice_panel_message.edit(view=view)
                return
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                state.voice_panel_message = None  # gone — fall through and repost
        try:
            state.voice_panel_message = await voice_channel.send(view=view)
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            # AttributeError guards voice channel types without a linked
            # text chat / send() in older discord.py — never fatal, the
            # downloads-channel panel already succeeded by this point.
            state.voice_panel_message = None

    async def _refresh_voice_panel_if_any(self, guild_id: int, clone_id):
        """Called alongside refresh_posted_panel() wherever the panel needs
        to re-render outside a fresh queue (track advance, button press,
        solo-disconnect) — no-ops if this guild never got a voice-mirrored
        panel."""
        state = self._state(guild_id)
        if state.voice_panel_message is None:
            return
        view = build_panel_view(guild_id, clone_id, state.panel_snapshot())
        try:
            await state.voice_panel_message.edit(view=view)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            state.voice_panel_message = None

    # --- queue engine ------------------------------------------------------

    async def _play_next(self, guild_id: int):
        state = self._state(guild_id)
        guild = self.bot.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return

        if state.loop_mode == "track" and state.current is not None:
            next_track = state.current
        elif state.queue:
            next_track = state.queue.pop(0)
            if state.loop_mode == "queue" and state.current is not None:
                state.queue.append(state.current)
        else:
            state.current = None
            state.current_started_at = None
            return

        # Set only AFTER play() actually succeeds below — previously this was
        # set here, before play() was attempted, so a play() failure (Opus
        # not loaded, ffmpeg failing to spawn, etc.) left state.current
        # pointing at a track that never started, and the panel would keep
        # rendering that phantom "Now Playing" track — with a progress bar
        # silently drifting — until something else (track-finished, a button
        # press) happened to reset it. That's the "panel comes and vanishes
        # on its own" symptom: it wasn't vanishing, it was stuck showing a
        # track that was never actually playing.
        pending_track = next_track

        source = discord.FFmpegPCMAudio(
            next_track["stream_url"],
            before_options=FFMPEG_BEFORE_OPTIONS,
            options=FFMPEG_OPTIONS,
        )
        # Wrapped so the Vol -10/+10 buttons can adjust playback live via
        # source.volume, instead of needing to restart the stream.
        source = discord.PCMVolumeTransformer(source, volume=state.volume / 100)

        def _after_play(error: Exception | None):
            if error:
                logger.error(f"[v0] Playback error in guild {guild_id}: {error}")
            # after= runs in a background thread, not the event loop — per
            # discord.py's docs, async work here must be scheduled back onto
            # the loop rather than awaited directly.
            fut = asyncio.run_coroutine_threadsafe(self._on_track_finished(guild_id), self.bot.loop)
            try:
                fut.result()
            except Exception as e:
                logger.error(f"[v0] Error scheduling next track in guild {guild_id}: {e}")

        try:
            guild.voice_client.play(source, after=_after_play)
        except (discord.ClientException, discord.opus.OpusNotLoaded) as e:
            # Most common cause: the system's libopus library isn't
            # installed (see nixpacks.toml), so discord.py can't encode
            # audio at all — play() raises immediately instead of producing
            # sound. Don't leave state.current/current_started_at pointing
            # at a track that never actually started; clear them and skip
            # ahead so the panel reflects reality instead of getting stuck.
            logger.error(f"[v0] play() failed in guild {guild_id} for {pending_track.get('title')!r}: {e!r}", exc_info=True)
            state.current = None
            state.current_started_at = None
            clone_id = _clone_id_of(self.bot)
            await refresh_posted_panel(self.bot, guild_id, clone_id=clone_id)
            await self._refresh_voice_panel_if_any(guild_id, clone_id)
            return

        state.current = pending_track
        state.current_started_at = time.monotonic()
        state.paused_at = None
        state.paused_elapsed = 0.0

    async def _on_track_finished(self, guild_id: int):
        await self._play_next(guild_id)
        clone_id = _clone_id_of(self.bot)
        await refresh_posted_panel(self.bot, guild_id, clone_id=clone_id)
        await self._refresh_voice_panel_if_any(guild_id, clone_id)

    # --- button-driven actions (called from _views_music_panel.py) ---------

    async def toggle_pause(self, guild_id: int):
        state = self._state(guild_id)
        guild = self.bot.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return
        vc = guild.voice_client
        if vc.is_playing():
            vc.pause()
            state.paused_at = time.monotonic()
            state.paused_elapsed = state.position_seconds()
        elif vc.is_paused():
            vc.resume()
            state.current_started_at = time.monotonic()
            state.paused_at = None

    async def skip(self, guild_id: int):
        guild = self.bot.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return
        state = self._state(guild_id)
        # Force-skip past loop-track mode too — an explicit skip press
        # always means "move on", not "replay this one again".
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if guild.voice_client.is_playing() or guild.voice_client.is_paused():
            guild.voice_client.stop()  # triggers _after_play -> _on_track_finished

    async def stop(self, guild_id: int):
        state = self._state(guild_id)
        state.queue.clear()
        state.current = None
        state.current_started_at = None
        state.loop_mode = "off"
        guild = self.bot.get_guild(guild_id)
        if guild is not None and guild.voice_client is not None:
            guild.voice_client.stop()
            await guild.voice_client.disconnect(force=False)

    async def cycle_loop_mode(self, guild_id: int):
        state = self._state(guild_id)
        idx = LOOP_ORDER.index(state.loop_mode) if state.loop_mode in LOOP_ORDER else 0
        state.loop_mode = LOOP_ORDER[(idx + 1) % len(LOOP_ORDER)]

    async def replay(self, guild_id: int):
        """Restarts the CURRENT track from the top — distinct from Skip
        (moves on) and from loop-track (auto-repeats forever). Re-inserts
        the current track at the front of the queue (unless loop-track is
        already doing that job) then stops playback so the existing
        after-hook naturally picks it back up as the "next" track."""
        state = self._state(guild_id)
        if state.current is None:
            return
        guild = self.bot.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return
        if state.loop_mode != "track":
            state.queue.insert(0, state.current)
        voice_client = guild.voice_client
        if voice_client.is_playing() or voice_client.is_paused():
            voice_client.stop()  # triggers _after_play -> _on_track_finished -> _play_next
        else:
            await self._play_next(guild_id)

    async def shuffle(self, guild_id: int):
        state = self._state(guild_id)
        random.shuffle(state.queue)

    async def adjust_volume(self, guild_id: int, delta: int):
        """delta is +10/-10 from the panel buttons. Clamped 0-200%.
        Applies live via PCMVolumeTransformer if something's currently
        playing/paused, and always persists on state so the NEXT track
        picks it up too."""
        state = self._state(guild_id)
        state.volume = max(0, min(200, state.volume + delta))
        guild = self.bot.get_guild(guild_id)
        if guild is not None and guild.voice_client is not None:
            source = guild.voice_client.source
            if isinstance(source, discord.PCMVolumeTransformer):
                source.volume = state.volume / 100

    # --- voice-channel following ------------------------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        guild = member.guild
        voice_client = guild.voice_client
        if voice_client is None:
            return
        state = self._state(guild.id)

        # Mention + panel refresh whenever someone joins the SAME channel
        # the bot is already sitting in — this is deliberately scoped to
        # "joined the bot's active channel", not every VC join in the
        # guild, so it only fires where there's actually a music session
        # to greet them into (and never spams unrelated voice channels).
        # before.channel != after.channel also covers muting/deafening
        # toggles, which fire this event too without changing channel —
        # excluded here since nobody "joined" in that case.
        if (
            after.channel is not None
            and after.channel.id == voice_client.channel.id
            and (before.channel is None or before.channel.id != after.channel.id)
        ):
            clone_id = _clone_id_of(self.bot)
            try:
                await after.channel.send(f"👋 {member.mention} joined the vc!")
            except (discord.Forbidden, discord.HTTPException) as e:
                logger.info(f"[v0] Couldn't post VC-join mention in guild {guild.id}: {e}")
            await self._post_or_refresh_voice_panel(guild.id, clone_id, after.channel)

        # Follow only the current track's owner, and only when they moved
        # to a real channel (not disconnecting entirely).
        if (
            state.current is not None
            and member.id == state.current.get("queued_by")
            and after.channel is not None
            and after.channel.id != voice_client.channel.id
        ):
            try:
                await voice_client.move_to(after.channel)
            except discord.HTTPException as e:
                logger.warning(f"[v0] Couldn't follow track owner to new channel in guild {guild.id}: {e}")

    @tasks.loop(seconds=SOLO_CHECK_INTERVAL_SECONDS)
    async def voice_solo_watcher(self):
        # Only look at guilds the bot is actually connected to a voice
        # channel in right now — self.bot.voice_clients is exactly that
        # list. Previously this looped over EVERY guild on the clone every
        # tick just to check "is anyone in voice here?", which is wasted
        # work on a clone with hundreds of guilds and no active playback.
        # No music playing anywhere on this clone means this loop now does
        # nothing at all instead of a no-op pass over every guild.
        for voice_client in list(self.bot.voice_clients):
            guild = voice_client.guild
            if guild is None or voice_client.channel is None:
                continue
            state = self._state(guild.id)
            non_bot_members = [m for m in voice_client.channel.members if not m.bot]
            if non_bot_members:
                state.solo_since = None
                continue
            if state.solo_since is None:
                state.solo_since = time.monotonic()
                continue
            if time.monotonic() - state.solo_since >= SOLO_GRACE_SECONDS:
                state.queue.clear()
                state.current = None
                state.current_started_at = None
                state.solo_since = None
                try:
                    voice_client.stop()
                    await voice_client.disconnect(force=False)
                except discord.HTTPException:
                    pass
                clone_id = _clone_id_of(self.bot)
                await refresh_posted_panel(self.bot, guild.id, clone_id=clone_id)
                await self._refresh_voice_panel_if_any(guild.id, clone_id)

    @voice_solo_watcher.before_loop
    async def _before_solo_watcher(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(MusicCog(bot))

"""
audio_service.py — Tier 2 processing
Downloads YouTube audio using yt-dlp's Python API (no PATH/subprocess needed).

Strategy:
  1. First extract video info (no download) to inspect available formats
  2. Detect live streams / HLS-only videos and report clearly
  3. Pick a concrete format_id that actually exists (audio-first, then combined)
  4. Download that specific format
  5. Clean up temp files after caller is done — guaranteed via cleanup_audio_file()
"""

import os
import tempfile
import shutil
import logging

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# Availability checks
# ─────────────────────────────────────────────

def is_ytdlp_available() -> bool:
    """Check via Python import — no PATH needed."""
    try:
        import yt_dlp  # noqa
        return True
    except ImportError:
        return False


def is_ffmpeg_available() -> bool:
    """Check if ffmpeg is on PATH (optional — nice to have, not required)."""
    import subprocess
    try:
        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=5)
        return r.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


# ─────────────────────────────────────────────
# Core downloader
# ─────────────────────────────────────────────

def download_audio(video_id: str) -> dict:
    """
    Download audio from a YouTube video using yt-dlp's Python API.

    Pipeline:
      1. Extract info (no download) to see what formats exist
      2. Reject live / HLS-only streams gracefully
      3. Pick the best concrete format_id with audio
      4. Download that format

    Returns:
        {"success": True,  "file_path": "...", "tmp_dir": "...",
         "mime_type": "audio/mpeg", "file_size_mb": 12.4}
        {"success": False, "reason": "..."}
    """
    try:
        import yt_dlp
    except ImportError:
        return {"success": False, "reason": "yt-dlp not installed. Run: pip install yt-dlp"}

    url = f"https://www.youtube.com/watch?v={video_id}"
    ffmpeg_ok = is_ffmpeg_available()

    # ── Step 1: inspect available formats ──────────────────────
    quiet_opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
    try:
        with yt_dlp.YoutubeDL(quiet_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        return {"success": False, "reason": _friendly_error(str(e))}

    if not info:
        return {"success": False, "reason": "Could not retrieve video information."}

    # ── Step 2: detect ACTIVE live / upcoming (not past recordings) ──
    live_status = info.get("live_status", "")
    if info.get("is_live") or live_status in ("is_live", "is_upcoming"):
        return {"success": False,
                "reason": "This is currently a LIVE stream or has not started yet. "
                          "Wait for it to end, then retry — recordings are available within minutes."}
    # was_live = finished live stream, now a regular VOD — fully downloadable, continue

    # ── Step 3: choose a format ────────────────────────────────
    fmt = _pick_format(info.get("formats", []), ffmpeg_ok)
    if not fmt:
        return {"success": False,
                "reason": "No downloadable audio format found for this video."}

    # ── Step 4: download the chosen format ─────────────────────
    tmp_dir = tempfile.mkdtemp(prefix="yt_audio_")
    output_template = os.path.join(tmp_dir, "audio.%(ext)s")

    dl_opts = {
        **quiet_opts,
        "format": fmt["format_id"],
        "outtmpl": output_template,
        "socket_timeout": 60,
    }

    # Add ffmpeg post-processor if available
    if ffmpeg_ok:
        dl_opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "5",
        }]

    try:
        logger.info(f"Downloading video {video_id}, format {fmt['format_id']} "
                    f"({fmt.get('ext','?')}, {fmt.get('tbr','?')}kbps, ffmpeg={ffmpeg_ok})")

        with yt_dlp.YoutubeDL(dl_opts) as ydl:
            ydl.download([url])

        # Locate the downloaded file
        audio_file = None
        for fname in os.listdir(tmp_dir):
            fpath = os.path.join(tmp_dir, fname)
            if os.path.isfile(fpath):
                audio_file = fpath
                break

        if not audio_file:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return {"success": False, "reason": "Download finished but no file was found."}

        ext = audio_file.rsplit(".", 1)[-1].lower()
        mime = _ext_to_mime(ext)
        size_mb = round(os.path.getsize(audio_file) / (1024 * 1024), 2)
        logger.info(f"Audio ready: {audio_file} ({size_mb} MB, {mime})")

        return {
            "success": True,
            "file_path": audio_file,
            "tmp_dir": tmp_dir,
            "mime_type": mime,
            "file_size_mb": size_mb,
        }

    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {"success": False, "reason": _friendly_error(str(e))}


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def _pick_format(formats: list, ffmpeg_ok: bool) -> dict | None:
    """
    Pick the best downloadable format from yt-dlp's format list.

    Priority (without ffmpeg):
      1. Audio-only with known extension (m4a > webm > opus > ogg)
      2. Combined video+audio, smallest resolution first (we only need audio)
    With ffmpeg any format works since we post-process to MP3.
    """
    if not formats:
        return None

    # Filter out HLS/DASH manifest formats (not directly downloadable without ffmpeg)
    HLS_PROTOCOLS = {"m3u8", "m3u8_native", "m3u8_streaming", "dash"}

    def is_downloadable(f):
        proto = f.get("protocol", "")
        return proto not in HLS_PROTOCOLS

    def has_audio(f):
        return f.get("acodec") not in (None, "none")

    def is_audio_only(f):
        return has_audio(f) and f.get("vcodec") in (None, "none")

    def is_combined(f):
        return has_audio(f) and f.get("vcodec") not in (None, "none")

    downloadable = [f for f in formats if is_downloadable(f)]

    if ffmpeg_ok:
        # With ffmpeg we just want the best audio quality
        audio_only = [f for f in downloadable if is_audio_only(f)]
        if audio_only:
            return max(audio_only, key=lambda f: f.get("abr") or f.get("tbr") or 0)
        combined = [f for f in downloadable if is_combined(f)]
        if combined:
            return max(combined, key=lambda f: f.get("abr") or f.get("tbr") or 0)

    else:
        # Without ffmpeg, prefer specific audio-only formats
        ext_priority = {"m4a": 0, "mp3": 1, "webm": 2, "opus": 3, "ogg": 4}
        audio_only = [f for f in downloadable if is_audio_only(f)]
        if audio_only:
            audio_only.sort(key=lambda f: (
                ext_priority.get(f.get("ext", ""), 99),
                -(f.get("abr") or f.get("tbr") or 0),
            ))
            return audio_only[0]

        # Fall back to smallest combined format (we only care about audio)
        combined = [f for f in downloadable if is_combined(f)]
        if combined:
            # Sort by height ASC so we get the smallest file
            combined.sort(key=lambda f: (f.get("height") or 9999, f.get("tbr") or 9999))
            return combined[0]

    # Last resort — any downloadable format
    return downloadable[0] if downloadable else None


def _ext_to_mime(ext: str) -> str:
    return {
        "mp3":  "audio/mpeg",
        "m4a":  "audio/mp4",
        "webm": "audio/webm",
        "opus": "audio/ogg",
        "ogg":  "audio/ogg",
        "wav":  "audio/wav",
        "mp4":  "video/mp4",
        "mkv":  "video/webm",
        "flv":  "video/x-flv",
    }.get(ext, "audio/mpeg")


def _friendly_error(error: str) -> str:
    e = error.lower()
    if "private video" in e:
        return "This video is private."
    if "video unavailable" in e or "not available" in e:
        return "This video is unavailable or has been removed."
    if "age" in e and "restrict" in e:
        return "This video is age-restricted."
    if "403" in error or "forbidden" in e:
        return "Access forbidden (geo-restricted or premium content)."
    if "sign in" in e or "login" in e:
        return "This video requires sign-in."
    if "live" in e:
        return "Live streams cannot be downloaded without ffmpeg. Wait for the stream to end."
    return error[:300]


# ─────────────────────────────────────────────
# Cleanup (MUST always be called after use)
# ─────────────────────────────────────────────

def cleanup_audio_file(download_result: dict) -> None:
    """
    Permanently delete the downloaded audio file and its temp directory.
    Guaranteed cleanup — errors are silently suppressed.
    """
    try:
        tmp_dir = download_result.get("tmp_dir")
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            logger.info(f"Cleaned up temp dir: {tmp_dir}")
        else:
            fpath = download_result.get("file_path")
            if fpath and os.path.exists(fpath):
                os.remove(fpath)
    except Exception as e:
        logger.warning(f"Cleanup warning (non-critical): {e}")

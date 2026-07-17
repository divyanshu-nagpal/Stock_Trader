"""
youtube_service.py — Transcript fetching
Fetches transcript from YouTube using youtube-transcript-api.
Supports English (en) and Hindi (hi) subtitles, including auto-generated ones.
No audio download needed — this is the primary and only processing path.
"""

import re
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound
import requests


def extract_video_id(url: str) -> str | None:
    """Extract YouTube video ID from various URL formats."""
    patterns = [
        r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/|live/)([A-Za-z0-9_-]{11})",
        r"^([A-Za-z0-9_-]{11})$",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def get_video_metadata(video_id: str) -> dict:
    """Fetch basic video metadata via oEmbed (no API key required)."""
    try:
        oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
        response = requests.get(oembed_url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            return {
                "title": data.get("title", "Unknown Title"),
                "channel": data.get("author_name", "Unknown Channel"),
                "thumbnail": f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
            }
    except Exception:
        pass
    return {
        "title": "Unknown Title",
        "channel": "Unknown Channel",
        "thumbnail": f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
    }


def fetch_transcript(video_id: str) -> dict:
    """
    Fetch transcript using youtube-transcript-api.
    Tries English first, then Hindi, then regional variants.
    Works with both manual and auto-generated (CC) subtitles.
    """
    try:
        ytt = YouTubeTranscriptApi()
        # Try English first, then Hindi (and regional variants)
        transcript = ytt.fetch(
            video_id,
            languages=["en", "hi", "en-US", "en-IN", "hi-IN"]
        )

        # Join all snippet texts into a single string
        text = " ".join(snippet.text for snippet in transcript)

        if not text.strip():
            return {"success": False, "reason": "Transcript was empty."}

        return {
            "success": True,
            "text": text,
            "language": "en/hi",
            "is_auto_generated": True,
        }

    except TranscriptsDisabled:
        return {
            "success": False,
            "reason": (
                "Subtitles/transcripts are disabled for this video. "
                "The channel owner has turned off captions."
            ),
        }
    except NoTranscriptFound:
        return {
            "success": False,
            "reason": (
                "No English or Hindi transcript found for this video. "
                "The video may not have captions, or they may be in a different language."
            ),
        }
    except Exception as e:
        return {"success": False, "reason": f"Transcript fetch error: {str(e)}"}

"""
groq_service.py — Groq AI provider (FREE alternative to Gemini)

Uses:
  - whisper-large-v3    : Audio → transcript (supports Hindi, Hinglish, English)
  - llama-3.3-70b-versatile : Transcript → stock recommendations

Free tier limits (as of 2026):
  - LLaMA: 14,400 req/day, 6,000 req/hour
  - Whisper: 28,800 audio-seconds/day (~8 hours of audio per day)

Get a free API key at: https://console.groq.com
"""

import os
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

WHISPER_MODEL = "whisper-large-v3"
LLM_MODEL     = "llama-3.3-70b-versatile"

_EXTRACTION_PROMPT = """
You are an expert Indian stock market analyst assistant. Analyze the following transcript from an Indian stock market YouTube video.

Your task is to extract ALL stock recommendations mentioned by the presenter.

For EACH stock recommendation found, extract:
- stock_name: Full company name (e.g., "Reliance Industries", "HDFC Bank")
- ticker: NSE/BSE ticker symbol if mentioned or inferable (e.g., "RELIANCE", "HDFCBANK"). null if unknown.
- action: One of BUY, SELL, HOLD, WATCH, AVOID
- target_price: Target price in INR if mentioned (just the number). null if not mentioned.
- stop_loss: Stop loss in INR if mentioned. null if not mentioned.
- current_price: Current/entry price mentioned. null if not mentioned.
- time_horizon: One of "Short Term", "Mid Term", "Long Term". Infer from context.
- cap_category: One of "Large Cap", "Mid Cap", "Small Cap".
- sector: One of: IT, Banking/NBFC, Pharma, Auto, FMCG, Metal/Mining, Energy/Oil, Realty, Defence, Telecom, Chemical, Infrastructure, Others
- rationale: Brief 1-2 sentence summary of WHY the presenter recommends this.
- confidence: "High", "Medium", or "Low"

Rules:
- If the transcript is in Hindi/Hinglish, translate all output to English.
- Only include stocks with a clear recommendation (explicit or strongly implied).
- Do NOT include stocks mentioned incidentally.
- Return ONLY valid JSON array, no explanation text.

Return format:
[{"stock_name":"...","ticker":"...","action":"...","target_price":"...","stop_loss":"...","current_price":"...","time_horizon":"...","cap_category":"...","sector":"...","rationale":"...","confidence":"..."}]

If NO recommendations found, return: []
"""


def _make_client(api_key: str):
    from groq import Groq
    return Groq(api_key=api_key)


def chunk_audio(file_path: str, max_size_mb: float = 24.0) -> list[str]:
    """
    Chunks an audio file into smaller pieces using ffmpeg if it exceeds max_size_mb.
    Returns a list of file paths (chunks). If no chunking is needed, returns [file_path].
    """
    import subprocess
    
    file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
    if file_size_mb <= max_size_mb:
        return [file_path]
        
    logger.info(f"Audio file is {file_size_mb:.2f}MB (>{max_size_mb}MB). Chunking with ffmpeg...")
    
    # We will chunk into 10 minute segments which should easily be under 24MB
    path = Path(file_path)
    base_name = path.stem
    ext = path.suffix
    output_pattern = str(path.parent / f"{base_name}_chunk_%03d{ext}")
    
    # Try to find ffmpeg in the winget installation directory since it might not be in PATH
    ffmpeg_exe = "ffmpeg"
    winget_ffmpeg = Path(os.path.expanduser(r"~\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1.2-full_build\bin\ffmpeg.exe"))
    if winget_ffmpeg.exists():
        ffmpeg_exe = str(winget_ffmpeg)
    
    cmd = [
        ffmpeg_exe, "-y", "-i", str(file_path),
        "-f", "segment", "-segment_time", "600", # 10 minutes
        "-c", "copy",
        output_pattern
    ]
    
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        logger.error(f"FFmpeg chunking failed with cmd {cmd}: {e}")
        raise RuntimeError("Audio file is too large for Groq (>25MB) and FFmpeg chunking failed. "
                           "Please ensure FFmpeg is installed and accessible.")
        
    # Find generated chunks
    chunks = sorted(list(path.parent.glob(f"{base_name}_chunk_*{ext}")))
    return [str(c) for c in chunks]


def validate_api_key(api_key: str) -> dict:
    """Validate Groq API key by listing models (zero quota cost)."""
    try:
        client = _make_client(api_key)
        models = client.models.list()
        return {"valid": True}
    except Exception as e:
        err = str(e)
        if "401" in err or "invalid" in err.lower() or "unauthorized" in err.lower():
            return {"valid": False, "reason": "Invalid API key. Check your Groq key at console.groq.com"}
        if "429" in err or "rate" in err.lower():
            return {"valid": True, "warning": "Key valid but rate-limited. Try again in a moment."}
        return {"valid": False, "reason": err}


def transcribe_audio(audio_file_path: str, api_key: str) -> dict:
    """
    Transcribe audio using Groq Whisper. Automatically chunks audio if it exceeds 25MB.

    Returns:
        {"success": True, "text": "...", "language": "hi/en"}
        {"success": False, "reason": "..."}
    """
    try:
        chunks = chunk_audio(audio_file_path)
        client = _make_client(api_key)
        
        full_text = []
        detected_lang = "unknown"
        
        import time
        for i, chunk_path in enumerate(chunks):
            logger.info(f"Transcribing chunk {i+1}/{len(chunks)}: {chunk_path}")
            
            def _do_transcribe():
                with open(chunk_path, "rb") as f:
                    return client.audio.transcriptions.create(
                        file=(Path(chunk_path).name, f),
                        model=WHISPER_MODEL,
                        response_format="verbose_json",
                        language=None,
                        temperature=0.0,
                    )
            
            # Retry logic for this chunk
            transcription = None
            last_err = None
            for attempt in range(3):
                try:
                    transcription = _do_transcribe()
                    break
                except Exception as e:
                    last_err = str(e)
                    if "429" in last_err and attempt < 2:
                        logger.warning(f"Groq Whisper rate limit hit. Retrying in 15s...")
                        time.sleep(15)
                    else:
                        raise e
            
            if not transcription:
                raise Exception(f"Failed after retries: {last_err}")
                
            text = transcription.text.strip()
            if hasattr(transcription, "language"):
                detected_lang = transcription.language
                
            full_text.append(text)
            
            # Cleanup chunk if it's not the original file
            if chunk_path != audio_file_path:
                try:
                    os.remove(chunk_path)
                except:
                    pass
            
            # Brief pause between chunks to respect rate limits
            if len(chunks) > 1 and i < len(chunks) - 1:
                time.sleep(2)
                
        final_text = " ".join(full_text)
        if not final_text:
            return {"success": False, "reason": "Whisper returned empty transcription."}
            
        logger.info(f"Full transcription done: {len(final_text)} chars, language={detected_lang}")
        return {"success": True, "text": final_text, "language": detected_lang}

    except Exception as e:
        err = str(e)
        logger.error(f"Groq Whisper error: {err}")
        return {"success": False, "reason": f"Whisper error: {err}"}


CHUNK_WORDS = 1500      # kept small to stay under Groq's 12,000 TPM free-tier limit
CHUNK_DELAY_SECS = 2    # Groq is fast, short delay is enough


def _chunk_text(text: str, chunk_words: int = CHUNK_WORDS) -> list[str]:
    """Split transcript into word-based chunks. Works for Hindi, English, Hinglish."""
    words = text.split()
    return [" ".join(words[i: i + chunk_words]) for i in range(0, len(words), chunk_words)]


def _merge_recommendations(all_recs: list[list[dict]]) -> list[dict]:
    """Merge chunks' results, deduplicating by stock name (case-insensitive)."""
    seen: set[str] = set()
    merged: list[dict] = []
    for chunk_recs in all_recs:
        for rec in chunk_recs:
            key = rec.get("stock_name", "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                merged.append(rec)
    return merged


def extract_from_transcript(transcript_text: str, api_key: str, log_callback=None) -> dict:
    """
    Extract stock recommendations from transcript text using Groq LLaMA.

    Splits large transcripts into ~3000-word chunks (same strategy as Gemini),
    processes each with LLaMA, and merges results. Emits live progress via
    log_callback so the UI log panel shows real-time chunk status.

    Returns:
        {"success": True, "recommendations": [...]}
        {"success": False, "reason": "..."}
    """
    import time

    def _emit(msg: str):
        logger.info(msg)
        if log_callback:
            log_callback(msg)

    try:
        client = _make_client(api_key)

        chunks = _chunk_text(transcript_text)
        total_chunks = len(chunks)
        _emit(f"Transcript split into {total_chunks} chunk(s) of ~{CHUNK_WORDS} words each.")

        all_recs: list[list[dict]] = []

        for idx, chunk in enumerate(chunks, start=1):
            _emit(f"⚙ Processing chunk {idx}/{total_chunks} (~{len(chunk.split())} words)...")

            try:
                response = client.chat.completions.create(
                    model=LLM_MODEL,
                    messages=[
                        {"role": "system", "content": _EXTRACTION_PROMPT},
                        {"role": "user",   "content": f"--- TRANSCRIPT (part {idx} of {total_chunks}) ---\n{chunk}"},
                    ],
                    temperature=0.1,
                    max_tokens=2048,   # capped: 1500-word chunk needs ~2250 tokens, output ~2048 → total ~4900 < 12000 TPM
                    response_format={"type": "json_object"},
                )
                raw = response.choices[0].message.content.strip()
                chunk_result = _parse_response(raw)

                if chunk_result.get("success"):
                    found = len(chunk_result["recommendations"])
                    _emit(f"✓ Chunk {idx}/{total_chunks} done — {found} recommendation(s) found.")
                    all_recs.append(chunk_result["recommendations"])
                else:
                    _emit(f"⚠ Chunk {idx} parse failed: {chunk_result.get('reason', 'unknown')}")

            except Exception as e:
                err = str(e)
                if "429" in err or "rate" in err.lower():
                    _emit(f"⚠ Groq rate limit on chunk {idx}. Waiting 15s before retry...")
                    time.sleep(15)
                    # Retry once
                    try:
                        response = client.chat.completions.create(
                            model=LLM_MODEL,
                            messages=[
                                {"role": "system", "content": _EXTRACTION_PROMPT},
                                {"role": "user",   "content": f"--- TRANSCRIPT (part {idx} of {total_chunks}) ---\n{chunk}"},
                            ],
                            temperature=0.1,
                            max_tokens=2048,   # same cap as primary call
                            response_format={"type": "json_object"},
                        )
                        raw = response.choices[0].message.content.strip()
                        chunk_result = _parse_response(raw)
                        if chunk_result.get("success"):
                            found = len(chunk_result["recommendations"])
                            _emit(f"✓ Chunk {idx}/{total_chunks} done (after retry) — {found} recommendation(s) found.")
                            all_recs.append(chunk_result["recommendations"])
                    except Exception as retry_e:
                        _emit(f"⛔ Chunk {idx} failed after retry: {retry_e}")
                else:
                    _emit(f"⛔ Chunk {idx} error: {err}")

            # Pause between chunks to respect Groq rate limits
            if idx < total_chunks:
                _emit(f"⏳ Waiting {CHUNK_DELAY_SECS}s before next chunk...")
                time.sleep(CHUNK_DELAY_SECS)

        merged = _merge_recommendations(all_recs)
        _emit(f"✅ Complete — {len(merged)} unique stock(s) extracted across all chunks.")
        return {"success": True, "recommendations": merged}

    except Exception as e:
        err = str(e)
        logger.error(f"Groq LLaMA error: {err}")
        if "429" in err or "rate" in err.lower():
            msg = "⛔ Groq rate limit hit. Wait a moment and retry."
            if log_callback: log_callback(msg)
            return {"success": False, "reason": "Groq rate limit hit. Wait a moment and retry."}
        if log_callback: log_callback(f"⛔ Groq LLaMA error: {err}")
        return {"success": False, "reason": f"Groq LLaMA error: {err}"}



def extract_from_audio(audio_file_path: str, api_key: str, mime_type: str = "audio/mpeg") -> dict:
    """
    Full pipeline: transcribe audio with Whisper, then extract stocks with LLaMA.
    This is the Groq equivalent of Gemini's native audio processing.

    Returns:
        {"success": True, "recommendations": [...]}
        {"success": False, "reason": "..."}
    """
    # Step 1: Transcribe with Whisper
    transcript_result = transcribe_audio(audio_file_path, api_key)
    if not transcript_result["success"]:
        return transcript_result

    logger.info(f"Whisper transcript ({transcript_result['language']}): "
                f"{len(transcript_result['text'])} chars")

    # Step 2: Extract stocks from transcript
    return extract_from_transcript(transcript_result["text"], api_key)


def _parse_response(raw: str) -> dict:
    """Parse and validate LLaMA's JSON response."""
    try:
        text = raw.strip()

        # Handle both array and object-wrapped responses
        if text.startswith("{"):
            # LLaMA sometimes wraps in {"recommendations": [...]}
            obj = json.loads(text)
            # Find a list value
            for v in obj.values():
                if isinstance(v, list):
                    data = v
                    break
            else:
                data = []
        else:
            if text.startswith("```"):
                lines = text.split("\n")
                text = "\n".join(lines[1:-1])
            data = json.loads(text)

        if not isinstance(data, list):
            return {"success": False, "reason": "Unexpected response format from LLaMA."}

        valid = []
        for rec in data:
            if not isinstance(rec, dict) or not rec.get("stock_name"):
                continue
            action = str(rec.get("action", "")).upper()
            if action not in ("BUY", "SELL", "HOLD", "WATCH", "AVOID"):
                action = "WATCH"
            valid.append({
                "stock_name":   str(rec.get("stock_name", ""))[:200],
                "ticker":       str(rec.get("ticker") or "")[:20]   or None,
                "action":       action,
                "target_price": str(rec.get("target_price") or "")[:50] or None,
                "stop_loss":    str(rec.get("stop_loss")    or "")[:50] or None,
                "current_price":str(rec.get("current_price") or "")[:50] or None,
                "time_horizon": str(rec.get("time_horizon")  or "")[:50] or None,
                "cap_category": str(rec.get("cap_category")  or "")[:50] or None,
                "sector":       str(rec.get("sector")        or "")[:100] or None,
                "rationale":    str(rec.get("rationale")     or "")[:1000] or None,
                "confidence":   str(rec.get("confidence", "Medium") or "Medium")[:20],
            })

        return {"success": True, "recommendations": valid}

    except json.JSONDecodeError as e:
        return {"success": False, "reason": f"Could not parse LLaMA response as JSON: {e}"}
    except Exception as e:
        return {"success": False, "reason": f"Response parsing error: {e}"}

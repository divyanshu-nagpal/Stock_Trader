import os
import json
import time
import logging
import pathlib
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

MODEL = "gemini-2.0-flash-lite"   # lightweight 2.0 model — higher free-tier quota than 2.0-flash
MAX_RETRIES = 3              # retry up to 3 times on 429
BASE_WAIT_SECS = 30          # wait 30s, 60s, 120s between retries
CHUNK_WORDS = 3000           # words per chunk to stay well under token limits
CHUNK_DELAY_SECS = 3         # short pause between chunk calls to respect RPM limits

_EXTRACTION_PROMPT = """
You are an expert Indian stock market analyst assistant. Analyze the following content (transcript or audio) from an Indian stock market YouTube video.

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


def _make_client(api_key: str) -> genai.Client:
    """Create a new google-genai client with the given API key."""
    return genai.Client(api_key=api_key)


def _is_rate_limit(e: Exception) -> bool:
    """Check if an exception is a 429 quota/rate-limit error."""
    err = str(e)
    return "429" in err or "RESOURCE_EXHAUSTED" in err or "quota" in err.lower()


def _call_with_retry(fn, status_callback=None):
    """
    Call fn() and retry up to MAX_RETRIES times if a 429 is received.
    Waits BASE_WAIT_SECS * (2 ** attempt) seconds between retries.
    status_callback(msg) is called with a human-readable wait message if provided.
    """
    last_exc = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            return fn()
        except Exception as e:
            last_exc = e
            if _is_rate_limit(e) and attempt < MAX_RETRIES:
                wait = BASE_WAIT_SECS * (2 ** attempt)  # 30s, 60s, 120s
                msg = (f"Rate limit hit (attempt {attempt+1}/{MAX_RETRIES}). "
                       f"Waiting {wait}s before retry...")
                logger.warning(msg)
                if status_callback:
                    status_callback(msg)
                time.sleep(wait)
            else:
                raise
    raise last_exc


def validate_api_key(api_key: str) -> dict:
    """
    Validate the Gemini API key.
    We do this by calling models.list(), which does NOT consume the daily quota
    for generateContent, so it works even if the user is out of free-tier credits.
    """
    try:
        client = _make_client(api_key)
        # Fetch just one model to verify authentication
        list(client.models.list(config=types.ListModelsConfig(page_size=1)))
        return {"valid": True}
    except Exception as e:
        err = str(e)
        if "403" in err or "API key not valid" in err:
            return {"valid": False, "reason": "Invalid API key."}
        if "429" in err or "quota" in err.lower():
            # If even listing models hits quota, it's still a valid key, just exhausted.
            return {"valid": True, "warning": "Key is valid but you may have exhausted your Gemini quota."}
        return {"valid": False, "reason": err}


def _chunk_text(text: str, chunk_words: int = CHUNK_WORDS) -> list[str]:
    """
    Split transcript into chunks of ~chunk_words words.
    Works for any language (Hindi, English, Hinglish) since we split on whitespace.
    """
    words = text.split()
    chunks = []
    for i in range(0, len(words), chunk_words):
        chunks.append(" ".join(words[i : i + chunk_words]))
    return chunks


def _merge_recommendations(all_recs: list[list[dict]]) -> list[dict]:
    """
    Merge recommendation lists from multiple chunks.
    Deduplicates by (stock_name lowercased) — keeps the first occurrence
    so we don't return the same stock twice if it appears in multiple chunks.
    """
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
    Extract stock recommendations from transcript text using Gemini.

    Large transcripts (Hindi, English, or Hinglish) are automatically split
    into ~3000-word chunks. Each chunk is sent to Gemini separately and the
    results are merged + deduplicated before returning.

    log_callback(msg): optional callable to stream progress to the UI.

    Returns:
        {"success": True, "recommendations": [...]}
        {"success": False, "reason": "..."}
    """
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

            chunk_prompt = (
                f"{_EXTRACTION_PROMPT}\n\n"
                f"--- TRANSCRIPT (part {idx} of {total_chunks}) ---\n{chunk}"
            )

            def _do_call(p=chunk_prompt):
                return client.models.generate_content(
                    model=MODEL,
                    contents=p,
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        max_output_tokens=4096,
                    ),
                )

            response = _call_with_retry(_do_call, status_callback=_emit)
            chunk_result = _parse_gemini_response(response.text)

            if chunk_result.get("success"):
                found = len(chunk_result["recommendations"])
                _emit(f"✓ Chunk {idx}/{total_chunks} done — {found} recommendation(s) found.")
                all_recs.append(chunk_result["recommendations"])
            else:
                reason = chunk_result.get('reason', 'unknown')
                _emit(f"⚠ Chunk {idx} parse failed: {reason}")
                logger.warning(f"Chunk {idx} parse failed: {reason}")

            # Pause between chunks to stay under RPM limits (skip after last chunk)
            if idx < total_chunks:
                _emit(f"⏳ Waiting {CHUNK_DELAY_SECS}s before next chunk (rate limit buffer)...")
                time.sleep(CHUNK_DELAY_SECS)

        merged = _merge_recommendations(all_recs)
        _emit(f"✅ Complete — {len(merged)} unique stock(s) extracted across all chunks.")
        return {"success": True, "recommendations": merged}

    except Exception as e:
        logger.error(f"Gemini text extraction error: {e}")
        if _is_rate_limit(e):
            msg = "⛔ Gemini API quota exhausted after retries. Wait a minute and try again, or enable billing at https://aistudio.google.com."
            if log_callback: log_callback(msg)
            return {"success": False, "reason": "Gemini API quota exhausted after retries. Wait a minute and try again, or enable billing at https://aistudio.google.com."}
        if log_callback: log_callback(f"⛔ Gemini API error: {e}")
        return {"success": False, "reason": f"Gemini API error: {str(e)}"}


def extract_from_audio(audio_file_path: str, api_key: str, mime_type: str = "audio/mpeg") -> dict:
    """
    Extract stock recommendations directly from an audio file using Gemini.
    Supports MP3, M4A, WebM, Opus — whatever yt-dlp downloaded.

    IMPORTANT: The audio file on disk is NOT deleted here.
    Call audio_service.cleanup_audio_file() after this function returns.

    Returns:
        {"success": True, "recommendations": [...]}
        {"success": False, "reason": "..."}
    """
    client = _make_client(api_key)
    uploaded_file = None

    try:
        audio_path = pathlib.Path(audio_file_path)
        logger.info(f"Uploading audio file to Gemini: {audio_file_path}")

        # Upload file to Gemini Files API
        uploaded_file = client.files.upload(
            file=audio_path,
            config=types.UploadFileConfig(mime_type=mime_type),
        )

        # Wait for Gemini to finish processing the uploaded file
        max_wait = 120
        waited = 0
        while uploaded_file.state.name == "PROCESSING" and waited < max_wait:
            time.sleep(5)
            waited += 5
            uploaded_file = client.files.get(name=uploaded_file.name)

        if uploaded_file.state.name == "FAILED":
            return {"success": False, "reason": "Gemini failed to process the audio file."}

        prompt = (
            "This is an audio recording from an Indian stock market YouTube channel. "
            "The speaker may be speaking in Hindi, English, or Hinglish (Hindi-English mix). "
            "Please listen carefully and:\n\n" + _EXTRACTION_PROMPT
        )

        def _do_audio_call():
            return client.models.generate_content(
                model=MODEL,
                contents=[
                    prompt,
                    types.Part.from_uri(
                        file_uri=uploaded_file.uri,
                        mime_type=mime_type,
                    ),
                ],
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    max_output_tokens=4096,
                ),
            )

        response = _call_with_retry(_do_audio_call)
        return _parse_gemini_response(response.text)

    except Exception as e:
        logger.error(f"Gemini audio extraction error: {e}")
        if _is_rate_limit(e):
            return {"success": False, "reason": "Gemini API quota exhausted after retries. Wait a minute and try again, or enable billing at https://aistudio.google.com."}
        return {"success": False, "reason": f"Gemini audio API error: {str(e)}"}

    finally:
        # Always delete the uploaded file from Gemini servers
        if uploaded_file:
            try:
                client.files.delete(name=uploaded_file.name)
                logger.info(f"Deleted uploaded audio from Gemini servers: {uploaded_file.name}")
            except Exception as e:
                logger.warning(f"Could not delete Gemini file (non-critical): {e}")


def _parse_gemini_response(response_text: str) -> dict:
    """Parse and validate Gemini's JSON response."""
    try:
        text = response_text.strip()

        # Strip markdown code fences if present
        if text.startswith("```"):
            lines = text.split("\n")
            if len(lines) >= 3:
                text = "\n".join(lines[1:-1]).strip()

        data = json.loads(text)

        if not isinstance(data, list):
            return {"success": False, "reason": "Unexpected response format from Gemini (expected JSON array)."}

        # Validate and clean up data types
        valid_recs = []
        for rec in data:
            if not isinstance(rec, dict):
                continue
            
            # Stock name is the only strictly required field
            if not rec.get("stock_name"):
                continue

            action = str(rec.get("action", "")).upper()
            if action not in ("BUY", "SELL", "HOLD", "WATCH", "AVOID"):
                action = "WATCH"  # default fallback

            valid_recs.append({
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

        return {"success": True, "recommendations": valid_recs}

    except json.JSONDecodeError as e:
        logger.error(f"JSON Parse Error: {e} | Raw text: {response_text[:500]}")
        return {"success": False, "reason": "Failed to parse JSON response from Gemini."}
    except Exception as e:
        logger.error(f"Unexpected parsing error: {e}")
        return {"success": False, "reason": f"Response parsing error: {str(e)}"}

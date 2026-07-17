"""
openai_service.py — OpenAI AI provider
Uses OpenAI's API with GPT-4o-mini (cheap + fast).

Install dependency:  pip install openai
Get an API key at:   https://platform.openai.com/api-keys
"""

import json
import time
import logging

logger = logging.getLogger(__name__)

MODEL            = "gpt-4o-mini"
CHUNK_WORDS      = 4000    # GPT-4o-mini supports 128k context; large chunks are fine
CHUNK_DELAY_SECS = 1       # OpenAI is fast

_EXTRACTION_PROMPT = """
You are an expert Indian stock market analyst assistant. Analyze the following content from an Indian stock market YouTube video.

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
- Return ONLY a valid JSON array, no explanation text.

Return format:
[{"stock_name":"...","ticker":"...","action":"...","target_price":"...","stop_loss":"...","current_price":"...","time_horizon":"...","cap_category":"...","sector":"...","rationale":"...","confidence":"..."}]

If NO recommendations found, return: []
"""


def _make_client(api_key: str):
    try:
        from openai import OpenAI
    except ImportError:
        raise RuntimeError(
            "openai package not installed. Run:  pip install openai"
        )
    return OpenAI(api_key=api_key)


def _chunk_text(text: str, chunk_words: int = CHUNK_WORDS) -> list[str]:
    """Split transcript into word-based chunks (language-agnostic)."""
    words = text.split()
    return [" ".join(words[i: i + chunk_words]) for i in range(0, len(words), chunk_words)]


def _merge_recommendations(all_recs: list[list[dict]]) -> list[dict]:
    """Merge and deduplicate results from all chunks by stock name."""
    seen: set[str] = set()
    merged: list[dict] = []
    for chunk_recs in all_recs:
        for rec in chunk_recs:
            key = rec.get("stock_name", "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                merged.append(rec)
    return merged


def validate_api_key(api_key: str) -> dict:
    """Validate the OpenAI API key by listing models."""
    try:
        client = _make_client(api_key)
        client.models.list()
        return {"valid": True}
    except Exception as e:
        err = str(e)
        if "401" in err or "invalid" in err.lower() or "Incorrect API key" in err:
            return {"valid": False, "reason": "Invalid API key. Check platform.openai.com/api-keys"}
        if "429" in err:
            return {"valid": True, "warning": "Key valid but rate-limited or quota exceeded."}
        if "not installed" in err:
            return {"valid": False, "reason": "openai package not installed. Run: pip install openai"}
        return {"valid": False, "reason": err}


def extract_from_transcript(transcript_text: str, api_key: str, log_callback=None) -> dict:
    """
    Extract stock recommendations from transcript using OpenAI GPT-4o-mini.

    Splits into ~4000-word chunks, processes each, merges + deduplicates results.
    Emits live progress via log_callback for the UI log panel.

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
            try:
                response = client.chat.completions.create(
                    model=MODEL,
                    messages=[
                        {"role": "system", "content": _EXTRACTION_PROMPT},
                        {"role": "user",   "content": f"--- TRANSCRIPT (part {idx} of {total_chunks}) ---\n{chunk}"},
                    ],
                    temperature=0.1,
                    max_tokens=2048,
                    response_format={"type": "json_object"},
                )
                raw = response.choices[0].message.content.strip()
                result = _parse_response(raw)
                if result.get("success"):
                    found = len(result["recommendations"])
                    _emit(f"✓ Chunk {idx}/{total_chunks} done — {found} recommendation(s) found.")
                    all_recs.append(result["recommendations"])
                else:
                    _emit(f"⚠ Chunk {idx} parse issue: {result.get('reason', 'unknown')}")
            except Exception as e:
                err = str(e)
                if "429" in err:
                    _emit(f"⚠ OpenAI rate limit on chunk {idx}. Waiting 30s...")
                    time.sleep(30)
                    try:
                        response = client.chat.completions.create(
                            model=MODEL,
                            messages=[
                                {"role": "system", "content": _EXTRACTION_PROMPT},
                                {"role": "user",   "content": f"--- TRANSCRIPT (part {idx} of {total_chunks}) ---\n{chunk}"},
                            ],
                            temperature=0.1,
                            max_tokens=2048,
                            response_format={"type": "json_object"},
                        )
                        raw = response.choices[0].message.content.strip()
                        result = _parse_response(raw)
                        if result.get("success"):
                            found = len(result["recommendations"])
                            _emit(f"✓ Chunk {idx}/{total_chunks} done (retry) — {found} recommendation(s) found.")
                            all_recs.append(result["recommendations"])
                    except Exception as retry_e:
                        _emit(f"⛔ Chunk {idx} failed after retry: {retry_e}")
                else:
                    _emit(f"⚠ Chunk {idx} failed: {err}")
                    logger.warning(f"OpenAI chunk {idx} error: {err}")

            if idx < total_chunks:
                _emit(f"⏳ Waiting {CHUNK_DELAY_SECS}s before next chunk...")
                time.sleep(CHUNK_DELAY_SECS)

        merged = _merge_recommendations(all_recs)
        _emit(f"✅ Complete — {len(merged)} unique stock(s) extracted across all chunks.")
        return {"success": True, "recommendations": merged}

    except Exception as e:
        err = str(e)
        logger.error(f"OpenAI error: {err}")
        if log_callback:
            log_callback(f"⛔ OpenAI error: {err}")
        if "not installed" in err:
            return {"success": False, "reason": "openai package missing. Run: pip install openai"}
        if "429" in err:
            return {"success": False, "reason": "OpenAI quota/rate limit exceeded. Check platform.openai.com/usage"}
        return {"success": False, "reason": f"OpenAI error: {err}"}


def _parse_response(raw: str) -> dict:
    """Parse GPT's JSON response."""
    try:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            text = "\n".join(lines[1:-1]).strip()
        if text.startswith("{"):
            obj = json.loads(text)
            for v in obj.values():
                if isinstance(v, list):
                    data = v
                    break
            else:
                data = []
        else:
            data = json.loads(text)

        if not isinstance(data, list):
            return {"success": False, "reason": "Unexpected format from OpenAI (expected JSON array)."}

        valid = []
        for rec in data:
            if not isinstance(rec, dict) or not rec.get("stock_name"):
                continue
            action = str(rec.get("action", "")).upper()
            if action not in ("BUY", "SELL", "HOLD", "WATCH", "AVOID"):
                action = "WATCH"
            valid.append({
                "stock_name":    str(rec.get("stock_name",  ""))[:200],
                "ticker":        str(rec.get("ticker")    or "")[:20]   or None,
                "action":        action,
                "target_price":  str(rec.get("target_price")  or "")[:50] or None,
                "stop_loss":     str(rec.get("stop_loss")     or "")[:50] or None,
                "current_price": str(rec.get("current_price") or "")[:50] or None,
                "time_horizon":  str(rec.get("time_horizon")  or "")[:50] or None,
                "cap_category":  str(rec.get("cap_category")  or "")[:50] or None,
                "sector":        str(rec.get("sector")        or "")[:100] or None,
                "rationale":     str(rec.get("rationale")     or "")[:1000] or None,
                "confidence":    str(rec.get("confidence", "Medium") or "Medium")[:20],
            })
        return {"success": True, "recommendations": valid}

    except json.JSONDecodeError as e:
        logger.error(f"OpenAI JSON parse error: {e} | raw: {raw[:300]}")
        return {"success": False, "reason": f"Could not parse OpenAI response as JSON: {e}"}
    except Exception as e:
        return {"success": False, "reason": f"Response parsing error: {e}"}

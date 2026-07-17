"""
app.py — Flask backend for Indian Stock Market YouTube Analyzer
"""

import os
import json
import logging
import threading
from datetime import datetime
from flask import Flask, request, jsonify, render_template, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv

from models import db, Video, StockRecommendation
from services.youtube_service import extract_video_id, get_video_metadata, fetch_transcript
import services.gemini_service as gemini_service
import services.groq_service   as groq_service
import services.openai_service  as openai_service
import services.nvidia_service  as nvidia_service

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{os.path.join(BASE_DIR, 'stockanalyzer.db')}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = "stock-analyzer-secret-2024"

db.init_app(app)

# Provider metadata — name, model label, help URL
PROVIDER_CONFIG = {
    "gemini": {"name": "Google Gemini",  "model": "gemini-2.0-flash-lite",          "url": "https://aistudio.google.com/app/apikey"},
    "groq":   {"name": "Groq LLaMA",     "model": "llama-3.3-70b-versatile",        "url": "https://console.groq.com/keys"},
    "openai": {"name": "OpenAI",          "model": "gpt-4o-mini",                   "url": "https://platform.openai.com/api-keys"},
    "nvidia": {"name": "NVIDIA NIM",      "model": "llama-3.3-70b-instruct",        "url": "https://build.nvidia.com"},
}

# Route provider id → service module
SERVICE_MAP = {
    "gemini": gemini_service,
    "groq":   groq_service,
    "openai": openai_service,
    "nvidia": nvidia_service,
}

# ─────────────────────────────────────────────────────────────
# Persistent Config  (config.json > .env fallback)
# ─────────────────────────────────────────────────────────────
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

_DEFAULTS = {
    "provider":   os.getenv("AI_PROVIDER",    "gemini"),
    "gemini_key": os.getenv("GEMINI_API_KEY", ""),
    "groq_key":   os.getenv("GROQ_API_KEY",   ""),
    "openai_key": os.getenv("OPENAI_API_KEY",  ""),
    "nvidia_key": os.getenv("NVIDIA_API_KEY",  ""),
}

def _load_config() -> dict:
    """Load config from config.json, falling back to .env values for missing keys."""
    data = dict(_DEFAULTS)  # start with .env defaults
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            # Saved file overrides .env for any key present
            for k in data:
                if saved.get(k):          # only override if non-empty
                    data[k] = saved[k]
            logger.info(f"Config loaded from {CONFIG_PATH}")
        except Exception as e:
            logger.warning(f"Could not read config.json: {e} — using .env defaults")
    return data

def _save_config() -> None:
    """Persist current _api_key_store to config.json (excludes empty keys)."""
    try:
        payload = {
            "provider":   _api_key_store["provider"],
            "gemini_key": _api_key_store["gemini_key"],
            "groq_key":   _api_key_store["groq_key"],
            "openai_key": _api_key_store["openai_key"],
            "nvidia_key": _api_key_store["nvidia_key"],
        }
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        logger.info("Config saved to config.json")
    except Exception as e:
        logger.error(f"Failed to save config.json: {e}")

# Load persisted config into the in-memory store
_api_key_store: dict = _load_config()

# Per-video in-memory log store  {video_db_id: ["timestamp msg", ...]}
_video_logs: dict[int, list[str]] = {}

# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def get_provider() -> str:
    return _api_key_store.get("provider", "gemini")

def get_api_key(provider: str) -> str:
    return _api_key_store.get(f"{provider}_key", "").strip()

def _log(video_db_id: int, msg: str):
    """Append a timestamped log line for a video (capped at 200 lines)."""
    ts = datetime.utcnow().strftime("%H:%M:%S")
    entry = f"[{ts}] {msg}"
    logger.info(f"[Video#{video_db_id}] {msg}")
    store = _video_logs.setdefault(video_db_id, [])
    store.append(entry)
    if len(store) > 200:
        store.pop(0)


def _analyze_video_background(video_id_db: int):
    """
    Background thread: analyze a YouTube video.
    Pipeline: YouTube Transcript API → AI extraction → save results.

    No audio download is needed — transcripts are fetched directly from YouTube.
    If a transcript is unavailable (captions disabled or missing), the video
    will be marked as an error with a clear reason.
    """
    with app.app_context():
        video = db.session.get(Video, video_id_db)
        if not video:
            return

        provider = get_provider()
        api_key = get_api_key(provider)
        if not api_key:
            video.status = "error"
            video.error_message = f"No API key configured for {provider.title()}. Go to Settings and add your key."
            db.session.commit()
            return

        video.status = "processing"
        db.session.commit()

        vid_id = video.video_id
        service = SERVICE_MAP.get(provider, gemini_service)

        try:
            # ── Step 1: Fetch transcript from YouTube ──────────
            logger.info(f"[{vid_id}] Fetching transcript via YouTube Transcript API...")
            video.status = "processing:transcript"
            db.session.commit()

            transcript_result = fetch_transcript(vid_id)

            if not transcript_result["success"]:
                raise Exception(transcript_result.get("reason", "No transcript available for this video."))

            transcript_text = transcript_result["text"]
            word_count = len(transcript_text.split())
            _log(video_id_db, f"Transcript fetched — {len(transcript_text):,} chars / ~{word_count:,} words ({transcript_result['language']})")

            video.status = "processing:analyzing"
            video.transcript_snippet = transcript_text[:500]
            db.session.commit()

            # ── Step 2: Extract stock recommendations with AI ──
            def _ai_log(msg: str):
                _log(video_id_db, msg)

            _log(video_id_db, f"🤖 Using {PROVIDER_CONFIG.get(provider, {}).get('name', provider)} ({PROVIDER_CONFIG.get(provider, {}).get('model', '')})...")
            recommendations_data = service.extract_from_transcript(transcript_text, api_key, log_callback=_ai_log)

            if not recommendations_data or not recommendations_data["success"]:
                raise Exception(recommendations_data.get("reason", "AI extraction failed.") if recommendations_data else "No response from AI service.")

            # ── Step 3: Save results ───────────────────────────
            recs = recommendations_data["recommendations"]
            logger.info(f"[{vid_id}] Extracted {len(recs)} stock recommendations.")

            for rec in recs:
                stock_rec = StockRecommendation(
                    video_id=video_id_db,
                    stock_name=rec["stock_name"],
                    ticker=rec.get("ticker"),
                    action=rec.get("action"),
                    target_price=rec.get("target_price"),
                    stop_loss=rec.get("stop_loss"),
                    current_price=rec.get("current_price"),
                    time_horizon=rec.get("time_horizon"),
                    cap_category=rec.get("cap_category"),
                    sector=rec.get("sector"),
                    rationale=rec.get("rationale"),
                    confidence=rec.get("confidence"),
                )
                db.session.add(stock_rec)

            video.status = "done"
            video.processing_method = "transcript"
            video.analyzed_at = datetime.utcnow()
            db.session.commit()

        except Exception as e:
            logger.error(f"[{vid_id}] Analysis failed: {e}")
            video.status = "error"
            video.error_message = str(e)
            db.session.commit()


# ─────────────────────────────────────────────────────────────
# Routes — Pages
# ─────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ─────────────────────────────────────────────────────────────
# Routes — Settings API
# ─────────────────────────────────────────────────────────────

@app.route("/api/settings", methods=["GET"])
def get_settings():
    active = get_provider()
    providers_status = {}
    for pid, pinfo in PROVIDER_CONFIG.items():
        key = get_api_key(pid)
        providers_status[pid] = {
            "name":        pinfo["name"],
            "model":       pinfo["model"],
            "url":         pinfo["url"],
            "has_key":     bool(key),
            "is_active":   pid == active,
            "key_preview": f"...{key[-6:]}" if len(key) > 6 else ("set" if key else ""),
        }
    active_key = get_api_key(active)
    return jsonify({
        "active_provider": active,
        "providers": providers_status,
        # Keep legacy fields for banner check
        "provider":        active,
        "has_api_key":     bool(active_key),
        "api_key_preview": providers_status.get(active, {}).get("key_preview", ""),
    })


@app.route("/api/settings/api-key", methods=["POST"])
def set_api_key():
    data = request.get_json()
    provider = (data or {}).get("provider", "").strip()
    key      = (data or {}).get("api_key",  "").strip()

    if provider not in PROVIDER_CONFIG:
        return jsonify({"error": f"Unknown provider '{provider}'. Valid: {list(PROVIDER_CONFIG)}"}), 400
    if not key:
        return jsonify({"error": "API key cannot be empty"}), 400

    service = SERVICE_MAP[provider]
    validation = service.validate_api_key(key)

    if not validation["valid"]:
        return jsonify({"error": f"Invalid API key: {validation.get('reason', 'Unknown error')}"}), 400

    # Save key and auto-activate this provider
    _api_key_store[f"{provider}_key"] = key
    _api_key_store["provider"] = provider
    _save_config()   # persist to config.json

    response = {"success": True, "message": f"{PROVIDER_CONFIG[provider]['name']} key saved and activated."}
    if validation.get("warning"):
        response["warning"] = validation["warning"]
    return jsonify(response)


@app.route("/api/settings/activate", methods=["POST"])
def activate_provider():
    """Switch the active provider without changing the key."""
    data = request.get_json()
    provider = (data or {}).get("provider", "").strip()
    if provider not in PROVIDER_CONFIG:
        return jsonify({"error": f"Unknown provider '{provider}'"}), 400
    if not get_api_key(provider):
        return jsonify({"error": f"No API key set for {PROVIDER_CONFIG[provider]['name']}. Add a key first."}), 400
    _api_key_store["provider"] = provider
    _save_config()   # persist to config.json
    return jsonify({"success": True, "message": f"{PROVIDER_CONFIG[provider]['name']} is now active."})


# ─────────────────────────────────────────────────────────────
# Routes — Videos API
# ─────────────────────────────────────────────────────────────

@app.route("/api/videos", methods=["GET"])
def list_videos():
    videos = Video.query.order_by(Video.created_at.desc()).all()
    return jsonify([v.to_dict() for v in videos])


@app.route("/api/videos", methods=["POST"])
def add_video():
    data = request.get_json()
    urls = data.get("urls", [])
    if isinstance(urls, str):
        urls = [urls]

    if not urls:
        return jsonify({"error": "No URLs provided"}), 400

    added = []
    errors = []

    for url in urls:
        url = url.strip()
        if not url:
            continue

        vid_id = extract_video_id(url)
        if not vid_id:
            errors.append({"url": url, "error": "Invalid YouTube URL"})
            continue

        # Check duplicate
        existing = Video.query.filter_by(video_id=vid_id).first()
        if existing:
            errors.append({"url": url, "error": "Video already added", "video": existing.to_dict()})
            continue

        # Fetch metadata
        meta = get_video_metadata(vid_id)

        video = Video(
            url=url,
            video_id=vid_id,
            title=meta["title"],
            channel=meta["channel"],
            thumbnail=meta["thumbnail"],
            status="pending",
        )
        db.session.add(video)
        db.session.flush()  # Get the ID before commit

        added.append(video.to_dict())

    db.session.commit()

    return jsonify({"added": added, "errors": errors}), 201


@app.route("/api/videos/<int:vid_db_id>", methods=["DELETE"])
def delete_video(vid_db_id):
    video = db.session.get(Video, vid_db_id)
    if not video:
        return jsonify({"error": "Video not found"}), 404
    db.session.delete(video)
    db.session.commit()
    return jsonify({"success": True})


@app.route("/api/videos/<int:vid_db_id>/analyze", methods=["POST"])
def analyze_video(vid_db_id):
    video = db.session.get(Video, vid_db_id)
    if not video:
        return jsonify({"error": "Video not found"}), 404

    if video.status == "processing":
        return jsonify({"error": "Video is already being processed"}), 409

    provider = get_provider()
    if not get_api_key(provider):
        return jsonify({"error": f"No API key set for {provider.title()}. Go to Settings to add your key."}), 400

    # Reset previous results
    StockRecommendation.query.filter_by(video_id=vid_db_id).delete()
    video.status = "processing"
    video.error_message = None
    db.session.commit()

    # Run in background thread
    thread = threading.Thread(target=_analyze_video_background, args=(vid_db_id,), daemon=True)
    thread.start()

    return jsonify({"success": True, "message": "Analysis started"})


@app.route("/api/videos/<int:vid_db_id>", methods=["GET"])
def get_video(vid_db_id):
    video = db.session.get(Video, vid_db_id)
    if not video:
        return jsonify({"error": "Video not found"}), 404
    return jsonify(video.to_dict())


@app.route("/api/videos/<int:vid_db_id>/logs", methods=["GET"])
def get_video_logs(vid_db_id):
    """Return accumulated processing log lines for a video."""
    logs = _video_logs.get(vid_db_id, [])
    return jsonify({"logs": logs})


# ─────────────────────────────────────────────────────────────
# Routes — Recommendations API
# ─────────────────────────────────────────────────────────────

@app.route("/api/recommendations", methods=["GET"])
def list_recommendations():
    query = StockRecommendation.query.join(Video)

    # Filters
    action = request.args.get("action")
    cap = request.args.get("cap")
    sector = request.args.get("sector")
    horizon = request.args.get("horizon")
    search = request.args.get("search", "").strip()
    video_id_filter = request.args.get("video_id")

    if action and action != "ALL":
        query = query.filter(StockRecommendation.action == action.upper())
    if cap and cap != "ALL":
        query = query.filter(StockRecommendation.cap_category == cap)
    if sector and sector != "ALL":
        query = query.filter(StockRecommendation.sector == sector)
    if horizon and horizon != "ALL":
        query = query.filter(StockRecommendation.time_horizon == horizon)
    if search:
        query = query.filter(
            db.or_(
                StockRecommendation.stock_name.ilike(f"%{search}%"),
                StockRecommendation.ticker.ilike(f"%{search}%"),
            )
        )
    if video_id_filter:
        query = query.filter(StockRecommendation.video_id == int(video_id_filter))

    recs = query.order_by(StockRecommendation.created_at.desc()).all()
    return jsonify([r.to_dict() for r in recs])


@app.route("/api/stats", methods=["GET"])
def get_stats():
    total_videos = Video.query.count()
    done_videos = Video.query.filter_by(status="done").count()
    error_videos = Video.query.filter_by(status="error").count()
    processing_videos = Video.query.filter(Video.status.like("processing%")).count()

    total_recs = StockRecommendation.query.count()
    buy_count = StockRecommendation.query.filter_by(action="BUY").count()
    sell_count = StockRecommendation.query.filter_by(action="SELL").count()
    hold_count = StockRecommendation.query.filter_by(action="HOLD").count()
    watch_count = StockRecommendation.query.filter_by(action="WATCH").count()

    return jsonify({
        "videos": {
            "total": total_videos,
            "done": done_videos,
            "error": error_videos,
            "processing": processing_videos,
        },
        "recommendations": {
            "total": total_recs,
            "buy": buy_count,
            "sell": sell_count,
            "hold": hold_count,
            "watch": watch_count,
        },
    })


@app.route("/api/export/csv", methods=["GET"])
def export_csv():
    import csv
    import io
    from flask import Response

    recs = StockRecommendation.query.join(Video).order_by(StockRecommendation.created_at.desc()).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Stock Name", "Ticker", "Action", "Target Price", "Stop Loss",
        "Current Price", "Time Horizon", "Cap Category", "Sector",
        "Confidence", "Rationale", "Source Video", "Video URL", "Date Extracted"
    ])

    for r in recs:
        writer.writerow([
            r.stock_name, r.ticker or "", r.action or "", r.target_price or "",
            r.stop_loss or "", r.current_price or "", r.time_horizon or "",
            r.cap_category or "", r.sector or "", r.confidence or "",
            r.rationale or "", r.video.title if r.video else "", r.video.url if r.video else "",
            r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        ])

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=stock_recommendations.csv"},
    )


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        logger.info("Database initialized.")

    print("\n" + "=" * 60)
    print("  [StockLens] Indian Stock Market YouTube Analyzer")
    print("  Open: http://localhost:5000")
    print("=" * 60 + "\n")

    app.run(debug=True, host="0.0.0.0", port=5000, use_reloader=False)

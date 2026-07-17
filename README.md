# 📈 StockLens — Indian Stock Market YouTube Analyzer

A full-stack Flask web app that extracts **stock recommendations** from Indian stock market YouTube videos using AI.

## ✨ Features

- 🎬 Paste any YouTube video URL — transcripts are fetched automatically (no downloads needed)
- 🤖 Multi-provider AI support: **Google Gemini**, **Groq LLaMA**, **OpenAI GPT-4o-mini**, **NVIDIA NIM**
- 📊 Extracts: stock name, ticker, action (BUY/SELL/HOLD/WATCH), target price, stop loss, time horizon, sector & more
- 🔍 Filter & search across all extracted recommendations
- 📥 Export recommendations to CSV
- 💾 Persistent SQLite database

## 🚀 Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/divyanshu-nagpal/Stock_Trader.git
cd Stock_Trader
```

### 2. Create a virtual environment
```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure API keys
```bash
cp .env.example .env
# Edit .env and add your API key(s)
```

You only need **one** API key for whichever provider you want to use.

| Provider | Where to get the key |
|---|---|
| Google Gemini | https://aistudio.google.com/app/apikey |
| Groq LLaMA | https://console.groq.com/keys |
| OpenAI | https://platform.openai.com/api-keys |
| NVIDIA NIM | https://build.nvidia.com |

### 5. Run the app
```bash
python app.py
```

Open [http://localhost:5000](http://localhost:5000) in your browser.

> **Tip**: You can also set your API keys directly from the **Settings** panel in the UI — no need to restart the server.

## 🏗️ Project Structure

```
Stock_Trader/
├── app.py                  # Flask backend & API routes
├── models.py               # SQLAlchemy models (Video, StockRecommendation)
├── services/
│   ├── gemini_service.py   # Google Gemini integration
│   ├── groq_service.py     # Groq LLaMA integration
│   ├── openai_service.py   # OpenAI integration
│   ├── nvidia_service.py   # NVIDIA NIM integration
│   └── youtube_service.py  # YouTube transcript fetcher
├── templates/
│   └── index.html          # Single-page frontend
├── static/
│   └── style.css           # UI styles
├── .env.example            # Environment variable template
└── requirements.txt        # Python dependencies
```

## 🔒 Security

- API keys are **never** committed to the repository
- Keys are stored locally in `config.json` (gitignored) or `.env` (gitignored)
- The `.env.example` file contains only placeholder values

## 📦 Requirements

- Python 3.9+
- Flask
- See `requirements.txt` for full list

## 📄 License

MIT

# 🌍 TripTics – Budget-Friendly Trip Planner using Data Analytics

> **B.Tech Data Analytics Essentials – Semester Project**
> Developer: Chowdary Yashwanth · [chowdaryyashwanth18@gmail.com](mailto:chowdaryyashwanth18@gmail.com)
> GitHub: [github.com/chowdary-yashwanth18/TripTics](https://github.com/chowdary-yashwanth18/TripTics)

---

## 📌 Project Overview

**TripTics** is a data-driven web application that helps budget-conscious travelers plan trips across India. A user enters their total budget, number of days, number of travelers, and trip preferences — the system then recommends the top 3 matching destinations with a full cost breakdown and analytics dashboard.

The project demonstrates how data analytics concepts (filtering, scoring, aggregation, and visualization) can be applied to a real-world problem that students and young travelers face every day.

---

## 🚨 Problem Statement

Planning a budget trip in India is difficult. Travelers often:

- Don't know which destinations are affordable for their group size
- Can't easily estimate hotel + food + transport costs per trip
- Have no data-backed way to compare destinations by budget level or trip type

**TripTics** solves this by combining a curated travel cost dataset, a rule-based recommendation engine, and an interactive analytics dashboard into a single Flask web app.

---

## 📊 Why This Fits Data Analytics Essentials

| Analytics Concept | How TripTics Uses It |
|---|---|
| Data Collection | 125-row CSV dataset with real-world cost estimates |
| Data Cleaning | Pandas type coercion, normalization, null handling in `data_loader.py` |
| Descriptive Analytics | KPI cards: cheapest daily cost, avg hotel rate, best trip type |
| Exploratory Analysis | 7 interactive Plotly charts on the analytics dashboard |
| Rule-based Scoring | 100-point scoring model in `recommender.py` |
| Aggregation | `groupby` for type-wise and state-wise cost comparisons |
| Data Storytelling | Key Insights section derived automatically from dataset |

---

## ✨ Key Features

- 🎯 **Smart Recommendation Engine** – Scores destinations using 4 factors: trip type match, budget fit comfort, days relevance, and budget level preference
- 💰 **Accurate Cost Calculation** – Formula: `Travel + (Hotel × days) + (Food × travelers × days) + (Local Transport × days)`
- 📊 **Analytics Dashboard** – 7 interactive Plotly charts with KPI cards and auto-generated insights
- 🖼️ **Dynamic Image Crawler** – Built-in DuckDuckGo Image API crawler that fetches high-resolution, contextually accurate landscape photos for every destination on the fly
- 🔍 **No-match Handling** – When budget is too low, shows nearest alternatives and actionable suggestions
- 🏷️ **Crowd Level & Family Tags** – Optional metadata on each recommendation card
- 📱 **Responsive Design** – Works on desktop, tablet, and mobile

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.x, Flask, urllib (DuckDuckGo Image Crawler) |
| Data Processing | Pandas, NumPy |
| Visualization | Plotly (interactive), Plotly Express |
| Frontend | HTML5, Bootstrap 5, Vanilla CSS |
| Data Source | CSV file (125 Indian destinations) |
| Font | Google Fonts – Outfit |

---

## 📁 Folder Structure

```
TripTics/
│
├── app.py                  ← Flask app entry point (routes + request handling)
├── requirements.txt        ← Python dependencies
├── generate_data.py        ← Script used to generate destinations.csv
├── smoke_test.py           ← Quick backend test script
│
├── data/
│   └── destinations.csv    ← Main dataset (125 Indian travel destinations)
│
├── utils/
│   ├── data_loader.py      ← CSV loading + data type normalization
│   ├── recommender.py      ← Cost calculator + scoring engine
│   └── analytics.py        ← Plotly chart generation + KPI/insights functions
│
├── templates/
│   ├── base.html           ← Shared navbar + layout
│   ├── index.html          ← Home / landing page
│   ├── planner.html        ← Trip planner form
│   ├── results.html        ← Recommendation results page
│   └── dashboard.html      ← Analytics dashboard
│
└── static/
    └── css/
        └── style.css       ← Custom CSS (glassmorphism + dashboard styles)
```

---

## 🗂️ Dataset Description

**File:** `data/destinations.csv`
**Rows:** 125 Indian travel destinations

| Column | Type | Description |
|---|---|---|
| `Destination` | String | Name of the place |
| `State` | String | Indian state |
| `Type` | String | Beach / Hill / Nature / Temple / City |
| `Avg_Travel_Cost` | Integer | One-way travel cost estimate (₹) |
| `Avg_Hotel_Per_Day` | Integer | Avg hotel/night cost (₹) |
| `Avg_Food_Per_Day_Per_Person` | Integer | Avg food cost per person per day (₹) |
| `Avg_Local_Travel_Per_Day` | Integer | Local transport cost per day (₹) |
| `Best_Season` | String | Winter / Summer / Monsoon / All |
| `Budget_Level` | String | Low / Medium / High |
| `Recommended_Days` | Integer | Suggested trip duration |
| `Crowd_Level` | String | Low / Medium / High |
| `Family_Friendly` | String | Yes / No |

**Coverage:** Andhra Pradesh, Telangana, Tamil Nadu, Karnataka, Kerala, Goa, Maharashtra

---

## 🧠 Recommendation Logic Overview

### Step 1 – Cost Calculation
```
Total = Travel + (Hotel × days) + (Food × travelers × days) + (Local × days)
```

### Step 2 – 100-Point Scoring
| Factor | Max Points | Logic |
|---|---|---|
| Trip type match | 30 | 30 if exact match, 20 if "Any" selected |
| Budget fit comfort | 25 | 25 if uses 75–100% of budget, less for under-usage |
| Days relevance | 25 | Compares user days vs `Recommended_Days` column |
| Budget level match | 20 | 20 for exact match, 8 for adjacent level |

### Step 3 – Ranking
- Destinations within budget → sorted by **Score DESC**
- If no match → top 3 over-budget alternatives + actionable suggestions

---

## 📈 Dashboard / Analytics Overview

| Chart | Purpose |
|---|---|
| Top 10 Cheapest Destinations | Horizontal bar – daily running cost comparison |
| Destinations by Trip Type | Donut – dataset category distribution |
| Hotel vs Food Cost by Type | Grouped bar – side-by-side cost comparison |
| Avg Full Trip Cost by Budget Level | Bar – Low vs Medium vs High full trip cost |
| Top States by Destination Count | Horizontal bar – geographic coverage |
| Avg Recommended Duration by Type | Bar – days by trip category |
| Budget Level Mix | Donut – Low/Medium/High dataset split |

**KPI Cards (auto-calculated from dataset):**
- Total Destinations
- Cheapest Daily Cost
- Avg Hotel/Night
- Most Affordable Trip Type

---

## 🚀 How to Run Locally (Windows PowerShell & Agentic Setup — AGENTRON 2026)

### 1. Clone & Navigate
```powershell
git clone https://github.com/chowdary-yashwanth18/TripTics.git
cd TripTics
```

### 2. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Configure Environment Variables (`.env`)
Copy `.env.example` to `.env` and add optional keys (never commit `.env`):
```powershell
Copy-Item .env.example .env
```
Supported keys in `.env`:
- `FLASK_SECRET_KEY` (strong random secret for production)
- `GEMINI_API_KEY` & `GEMINI_MODEL=gemini-3.5-flash-lite` (modern `google-genai` SDK reasoning; deterministic fallback if omitted)
- `GROQ_API_KEY` & `GROQ_WHISPER_MODEL=whisper-large-v3-turbo` (Groq Whisper STT; falls back to browser Web Speech Recognition)
- `EDGE_TTS_ENABLED=1` (Edge neural TTS; falls back to browser `speechSynthesis`)
- `GOOGLE_PLACES_API_KEY` (optional verified routing & place details)
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` (Test Mode payment verification in Trip Diary)
- `GMAIL_SMTP_USER`, `GMAIL_APP_PASSWORD` (forgot-password OTP emails)

### 4. Run the Application
```powershell
python app.py
```
Open **http://localhost:5000** in Chrome or Edge.

### 5. Run Automated Tests
```powershell
python -m unittest tests.test_hackathon_suite tests.test_payment_gateway tests.test_auth_and_admin -v
python -m unittest tests.test_accuracy_validation -v
```

### Core Agentic Upgrades (AGENTRON 2026)
- **Multilingual Voice Concierge (`static/js/voice_agent.js`, `utils/agents/orchestrator.py`):** Supports English, Telugu, Hindi, and Tenglish / mixed Telugu-English commands with persistent session memory, missing-slot clarification, and dimensional 6-state Voice Orb.
- **Restricted Tool Registry (`utils/agents/tool_registry.py`):** 15 schema-validated backend tools (`search_destinations`, `create_trip_plan`, `get_current_trip`, `update_trip_budget`, `change_trip_duration`, `change_traveler_count`, `add_attraction`, `remove_attraction`, `regenerate_itinerary`, `compare_hotels`, `compare_cabs`, `show_travel_options`, `save_trip_to_diary`, `show_expense_summary`, `navigate_to_page`) with confirmation gates and zero arbitrary code/URL execution.
- **Intelligent Autocomplete (`/api/locations/autocomplete`, `static/js/location_autocomplete.js`):** Real dataset + Indian spelling aliases (`Vizag` ↔ `Visakhapatnam`, `Aruku` ↔ `Araku`, `Bangalore` ↔ `Bengaluru`).
- **Low-Cost Cab Comparison (`/travel/cabs`, `/api/rides`):** 3 honest pricing states (`Live Quote`, `Estimated Fare`, `Price Unavailable`), passenger/luggage capacity rejection, and sorting.
- **Light & Dark Mode (`templates/base.html`, `static/css/style.css`):** Zero-flash theme switcher saved in `localStorage`.

---

## 🧪 Example User Inputs & Outputs

| Input | Value |
|---|---|
| Total Budget | ₹15,000 |
| Number of Days | 3 |
| Number of Travelers | 2 |
| Trip Type | Beach |
| Budget Style | Low |

**Example Output:**
1. 🏖️ **Suryalanka, Andhra Pradesh** – Score: 93/100 – Total: ₹8,053
2. 🏖️ **Tarkarli, Maharashtra** – Score: 88/100 – Total: ₹11,985
3. 🏖️ **Gokarna, Karnataka** – Score: 88/100 – Total: ₹14,269

---

## 📸 Screenshots

> *(Take screenshots after running the app and place them in a `screenshots/` folder)*

| Page | Preview |
|---|---|
| Home Page | `screenshots/home.png` |
| Planner Form | `screenshots/planner.png` |
| Results Page | `screenshots/results.png` |
| Analytics Dashboard | `screenshots/dashboard.png` |

---

## ⚠️ Limitations

- Travel cost data is estimated — not fetched from live APIs
- Prices are static (no inflation adjustment or seasonal pricing)
- No user authentication or saved trip history
- Recommendation engine is rule-based, not ML-based
- Dataset covers only 7 Indian states (extendable)
- Does not consider flight/train booking or real-time availability

---

## 🔭 Future Scope

- Integrate live transport cost APIs (IRCTC, MakeMyTrip)
- Add a user account system to save and compare trip plans
- Introduce ML-based recommendation using collaborative filtering
- Expand dataset to cover all 28 Indian states
- Add PDF trip report export feature
- Add travel time estimation from starting city

---

## 📄 License

This project is submitted as an academic semester project.
Feel free to fork and build upon it with attribution.

---

## 🚀 Standalone Startup, Trip Rescue, Demo Script & Deployment

### Single-Command Startup (Standalone Flask + Built-in Voice Concierge)
TripTics runs standalone on Flask with zero mandatory external voice servers:
```powershell
Set-Location "c:\Users\chowd\OneDrive\Desktop\TRIP TICS NEW VERSION\TripTics"
pip install -r requirements.txt
Copy-Item .env.example .env   # add GEMINI_API_KEY / GROQ_API_KEY if available
python app.py
```
Open **http://127.0.0.1:5000** in Chrome or Edge.
- The built-in floating **Voice Concierge** (`vt2-trigger-btn`) connects directly to `/api/voice-agent/*` (Gemini / Groq / Ollama / deterministic Tenglish-Telugu-English fallback + Browser Web Speech API).
- External NOVA integration on port `:8000` is strictly optional (`ENABLE_EXTERNAL_NOVA=1` in `.env`).

### Mandatory Demo Workflow (6 Verified Steps)
1. **Multilingual Plan:** Speak or type `"Vizag nunchi Araku ki 3 days trip plan cheyyi, two members, 15000 rupees budget."` -> creates an active 3-day itinerary for 2 travelers under ₹15,000.
2. **Lock Must-Visit Spot:** Speak or type `"Add Borra Caves and don't remove it."` -> adds and locks `"Borra Caves"` inside `locked_attractions` (protected from removals and rescue trims).
3. **Unexpected Expense → Health Monitor:** Speak or type `"I spent an unexpected 3000 rupees."` -> records ₹3,000 actual spend separately from estimates and updates Trip Health Monitor (`GREEN` → `ORANGE`/`RED`).
4. **Trip Rescue Audit:** Speak or type `"Optimize my trip without removing Borra Caves."` (or visit `/trip-rescue`) -> calculates verified lower-cost stay, RTC bus/train, and local transit swaps while preserving locked attractions.
5. **Review Savings:** Displays **Original Projected Cost**, **Revised Projected Cost**, **Estimated Savings**, **Remaining Budget** (or honest deficit), and **🔒 Protected Attractions**.
6. **Confirm & Apply:** Speak `"Yes, confirm"` or click **Apply Trip Rescue** -> applies changes and recalculates Trip Health & budget totals.

### Production Deployment Guide (Render / Railway / VPS)
1. Set environment variables (`FLASK_SECRET_KEY`, `FLASK_DEBUG=0`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `ENABLE_EXTERNAL_NOVA=0`, and optional Razorpay/SMTP keys).
2. Run with a production WSGI server (`gunicorn -w 2 -b 0.0.0.0:$PORT app:app` on Linux containers).
3. Keep HTTPS enabled in production so Chrome/Edge microphone access and Web Speech Recognition work smoothly.

### Privacy Safeguards & Honest Remaining Limitations
- **Mic & Privacy:** Microphone opens only on explicit user click; no raw audio recordings are stored on disk. Conversations can be cleared via the Reset button (`POST /api/voice-agent/reset`).
- **Session Isolation & Guest Mode:** Trip memories are scoped per session cookie + client session ID; `/api/trip-rescue/export` excludes PII and private payment IDs.
- **Provider API Limits:** Uber/Ola/Rapido public live fare APIs require partner approval; TripTics separates indicative city-tariff calculations from live quotes and uses official deep links for final booking.
- **Legal/Compliance Disclaimer:** Automated privacy controls are implemented at application level; formal regulatory certification requires independent review before commercial launch.

### Optional Dual-Server External NOVA Mode (Windows PowerShell)
Only needed if you explicitly enable `ENABLE_EXTERNAL_NOVA=1` in `.env`:

```powershell
# Terminal 1: Start NOVA FastAPI backend (allowing TripTics localhost:5000 origin via CORS)
$env:NOVA_ALLOWED_ORIGINS = "http://127.0.0.1:5000,http://localhost:5000"
Set-Location "C:\Users\chowd\OneDrive\Desktop\NOVA_Integration"
python -m uvicorn server.app:app --host 127.0.0.1 --port 8000

# Terminal 2: Start TripTics Flask backend
$env:ENABLE_EXTERNAL_NOVA = "1"
Set-Location "c:\Users\chowd\OneDrive\Desktop\TRIP TICS NEW VERSION\TripTics"
python app.py
```

### Autonomous Modules, Free Local AI & Ride Providers
- **Modular Architecture:**
  - `integrations/`: Centralized `ProviderRegistry`, `RapidoAdapter`, `UberAdapter`, `OlaAdapter`, `HotelProviderAdapter`, and rate-limited/cached OSM `LocationService` (`Nominatim` + `Photon` + `OSRM`).
  - `automation/`: Reusable Playwright Chromium `BrowserAutomationController`, `BrowserSessionManager`, and `SafePageInteractor` (strict domain allowlist; detects CAPTCHA/anti-bot walls cleanly without bypassing).
  - `services/`: `RideSearchService`, `RideComparisonEngine` (`LIVE_VERIFIED` vs `ESTIMATED` vs `UNAVAILABLE`), `TaskExecutorService`, optional free local **Ollama** (`qwen2.5:3b` / `qwen3`), optional **Faster-Whisper** local STT, and **Piper TTS** / **Edge TTS**.
  - `utils/agents/trip_rescue.py`: Live `compute_trip_health` (`GREEN`/`ORANGE`/`RED`) and non-destructive `propose_trip_rescue` / `apply_trip_rescue` protecting locked attractions.
  - `utils/agents/intent_agent.py`: Multilingual (`EN` / `TE` / `HI` / `Tenglish`) `IntentUnderstandingAgent` converting natural commands into structured JSON schemas.
- **Playwright Browser Setup (Windows PowerShell):**
  ```powershell
  pip install -r requirements.txt
  python -m playwright install chromium
  ```
- **Free Local AI Mode via Ollama (Optional):**
  Install from https://ollama.com/ and run `ollama pull qwen2.5:3b` (configure `OLLAMA_BASE_URL` / `OLLAMA_MODEL` in `.env`).
- **Provider Integration Limitations:**
  - **Rapido:** No public self-serve fare API exists; defaults to `OFFICIAL_LINK_ONLY` (`https://rapido.bike/`) with separate distance estimates.
  - **Uber / Ola:** Live fares require authorized developer/partner credentials (`UBER_OAUTH_TOKEN` + `UBER_ALLOW_PRICE_API=1`, `OLA_APP_TOKEN`); otherwise official booking deep links and separate estimates are shown honestly without fake live quotes.

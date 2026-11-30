# VoiceKhata — Speak. Record. Remind. Collect.

**VoiceKhata** is a voice-first digital credit ledger (*khata*) built for Indian kirana stores and small neighborhood merchants under the **Livelihoods and Small Business** hackathon theme.

It runs locally or in Docker with **zero required API keys** and **zero `.env` configuration**, serving both the FastAPI backend and mobile-first React UI on **`http://localhost:3000`**.

---

## Problem

Millions of Indian kirana shops and small merchants extend daily informal credit (*udhaar*) to neighborhood customers using handwritten paper notebooks:
- **Forgotten or delayed entries** during busy counter hours directly reduce shopkeeper income.
- **Manual addition errors** lead to customer disputes and lost trust.
- **Low digital literacy & typing friction** make traditional English-only accounting apps slow at a crowded shop counter.
- **Awkward manual follow-ups** delay monthly collections and hurt working capital.

---

## Solution

**VoiceKhata** lets a merchant speak natural **English**, **Hinglish**, or **Tenglish** commands at the counter (e.g., *"Ramesh took products worth 100 rupees"*, *"Ramesh khata lo 100 rupees add cheyyi"*, *"Suresh ke account mein 100 rupees add karo"*, *"Show Suresh's transactions"*), hears back and reviews the **Current Balance → Transaction → Projected Balance** before confirming, stores every rupee as **exact integer paise** in SQLite, and prepares localized **monthly reminder previews**.

---

## Key Features

- **Multilingual Voice Assistant (`en-IN`, `hi-IN`, `te-IN`, persisted in `localStorage`)**:
  - Uses browser Web Speech API (`SpeechRecognition` + `speechSynthesis`) with an **offline open-source eSpeak NG (`POST /api/tts`) audio fallback** paired with a deterministic Python parser ([`backend/voice_parser.py`](backend/voice_parser.py)) supporting natural conversational English, Hindi/Hinglish (Romanized + Devanagari), and Telugu/Tenglish (Romanized + Telugu script).
  - Handles credit additions (including automatic new-customer creation on confirmation), payments/deductions, customer balance enquiries, read-only voice transaction history (*"Show Suresh's transactions"*), shop summary checks, adding new customers, and removing customers.
  - Safely clarifies or blocks conflicting/ambiguous commands (e.g., *"took 100 and paid 50"*, *"I paid Ramesh 100"*) without committing.
  - **Dedicated Spoken Confirmation Workflow**: Speaks localized confirmation prompts (automatically playing offline **eSpeak NG** WAV audio whenever the host browser/OS lacks compatible Telugu or Hindi voices, such as Windows lacking native `te-IN`/`hi-IN` voices), waits for audio completion + a short settling pause, and listens in confirmation mode (`maxAlternatives: 5`) for multilingual affirmations (**English: `Okay`** / `Yes` / `Go ahead`, **Hindi: `Haan`** / `Haan ji` / `Theek hai`, **Telugu: `Avunu`** / `Avuni` / `Sare`) or cancellations (**`No`**, **`Nahi`**, **`Vaddu`**), with up to 3 controlled retries and visible **Confirm** / **Cancel** buttons throughout.
- **Financial Safety & Integrity**:
  - **Explicit confirmation** with live **Current → Amount → Projected Balance** breakdown (both visual and spoken TTS) before any ledger commit, customer creation, or deletion.
  - **Duplicate-name disambiguation** (e.g., prompts the merchant to choose between *Ramesh Kumar* and *Ramesh Reddy*).
  - **Integer-paise arithmetic** converted via Python `Decimal` (never floats).
  - **Idempotent commits** via `client_tx_id` + SQLite `BEGIN IMMEDIATE` transactions preventing duplicate saves on double-taps or network retries.
  - **Manual edit & text fallback** when the environment is noisy or mic access is unavailable.
- **Interactive Merchant Dashboard**:
  - Editable shop name, pending *udhaar* KPIs, today's pulse, credit recovery progress meter, 1-tap voice sample chips, quick customer jump, 1-tap *Settle* actions, and filterable recent activity.
- **Customer Passbooks & Simulated Monthly Reminders**:
  - Searchable customer list, reminder consent toggles, full passbook transaction history with running balances, and localized reminder previews clearly labeled as **Simulated Delivery (No Real SMS/WhatsApp Sent)**.

---

## Architecture

```text
┌──────────────────────────────────────────────────────────┐
│                 Browser (Chrome / Edge)                  │
│  React + TypeScript + Tailwind CSS (Mobile-First SPA)    │
│  Web Speech API + HTMLAudio Fallback (/api/tts)          │
└───────────────────────────┬──────────────────────────────┘
                            │ Same-origin HTTP / JSON (:3000)
┌───────────────────────────▼──────────────────────────────┐
│               FastAPI Backend (Port 3000)                │
│  • Serves compiled Vite dist (/ , /assets/*)             │
│  • voice_parser.py    -> Deterministic multilingual NLP    │
│  • ledger_service.py  -> Integer-paise atomic ledger     │
│  • tts_service.py     -> Offline eSpeak NG WAV fallback  │
│  • reminder_service.py-> Simulated localized reminders   │
└───────────────────────────┬──────────────────────────────┘
                            │ SQLite WAL + BEGIN IMMEDIATE
┌───────────────────────────▼──────────────────────────────┐
│        Persistent SQLite Volume (/app/data/*.db)         │
│  customers | transactions | reminder_logs | shop_settings│
└──────────────────────────────────────────────────────────┘
```

---

## Tech Stack

- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Lucide Icons, Web Speech API, HTMLAudioElement fallback
- **Backend**: Python 3.12+ (tested on 3.14 & 3.12), FastAPI, Pydantic v2, Uvicorn, SQLite (WAL mode), eSpeak NG (`espeak-ng` offline WAV TTS)
- **Packaging & Testing**: Docker, Docker Compose, Pytest, HTTPX, Node Test Runner

---

## Setup & Running

### Option 1: Docker Compose (Recommended — Zero Config)

```bash
git clone https://github.com/Harinath2112/VoiceKhata.git
cd VoiceKhata
docker compose up --build
```

Open **`http://localhost:3000`** in Chrome or Edge.
- No `.env` file or API keys are needed (optional overrides are documented in [`.env.example`](.env.example)).
- The Docker runtime image automatically installs **`espeak-ng`**, enabling offline Telugu (`te-IN`) and Hindi (`hi-IN`) audio announcements out of the box.
- SQLite data persists across restarts in the `voicekhata_data` Docker volume.

### Option 2: Local Development

**1. Build the Frontend**
```bash
cd frontend
npm install
npm run build
cd ..
```

**2. Install Backend Dependencies & Offline TTS (Optional on Windows/Linux)**
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r backend/requirements.txt

# Offline Telugu/Hindi TTS fallback (when host browser lacks regional OS voices):
# Windows: winget install eSpeak-NG.eSpeak-NG (or set VOICEKHATA_ESPEAK_PATH)
# Debian/Ubuntu: sudo apt-get install espeak-ng

uvicorn backend.main:app --host 127.0.0.1 --port 3000
```

**3. Run Automated Tests**
```bash
# Backend ledger, parser & offline TTS tests (18 tests):
pytest backend/tests -v

# Frontend confirmation classifier, TTS fallback & Web Speech lifecycle tests (15 tests):
cd frontend
npm test
```

---

## Project Structure

```text
VoiceKhatha/
├── backend/
│   ├── main.py              # FastAPI REST API + compiled SPA serving (:3000)
│   ├── database.py          # SQLite WAL connection, schema, seed & transactions
│   ├── models.py            # Integer-paise helpers, enums & domain models
│   ├── schemas.py           # Pydantic v2 request/response contracts
│   ├── voice_parser.py      # Deterministic English/Hinglish/Tenglish parser
│   ├── ledger_service.py    # Transactional ledger, disambiguation & idempotency
│   ├── tts_service.py       # Offline eSpeak NG WAV synthesis fallback (te/hi/en)
│   ├── reminder_service.py  # Simulated monthly reminder generator & audit log
│   ├── requirements.txt
│   └── tests/               # Parser, ledger precision & API integration tests
├── frontend/
│   └── src/
│       ├── components/      # DashboardView, VoiceAssistantView, CustomersView, RemindersView
│       ├── hooks/           # useVoiceSession state machine & voice confirmation
│       ├── services/        # API client & Web Speech API wrapper
│       ├── types/           # TypeScript API contracts
│       └── utils/           # Localization & formatting helpers
├── docs/
│   ├── VoiceKhata_Pitch_Deck.pdf  # Final 8-slide Round 2 submission pitch deck
│   └── generate_pitch_deck.py     # Historical script for earlier 7-slide draft (archived)
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── .gitignore
```

---

## Limitations

- **Browser Speech Recognition Dependency**: Live microphone recognition relies on browser Web Speech API (`SpeechRecognition`), which is best supported in **Chrome / Edge** and typically requires internet access for cloud speech recognition; VoiceKhata includes full manual text/form input and edit controls as an immediate fallback.
- **TTS Accent / Host Voice Differences**: Spoken English uses native browser voices when present, while Telugu (`te-IN`) and Hindi (`hi-IN`) seamlessly fall back to offline **`eSpeak NG`** WAV synthesis (`POST /api/tts`) if the user's browser/OS lacks regional TTS voices (robotic formant cadence compared to neural voices, though clear and zero-key/offline).
- **Noisy Shop Environments & Regional Phrasing**: Heavy background counter noise or strong regional pronunciation variants can misrecognize short words (`Yes`, `Haan`, `Avunu`); all financial actions therefore enforce spoken/visual confirmation (`Okay` / `No`, `Haan` / `Nahi`, `Avunu` / `Vaddu`), controlled retries, and manual buttons before committing.
- **Simulated Reminders**: Monthly SMS/WhatsApp reminders are **simulated previews and local audit logs** (no external paid messaging gateway is connected in this zero-key build).

---

## Future Scope

- **WhatsApp Business & SMS Gateway Integration**: One-tap real delivery of opted-in monthly reminders with embedded **UPI payment links / QR codes**.
- **Offline On-Device Speech Models**: Plug in Whisper / Bhashini / Vosk behind the parser interface for fully offline noisy-shop transcription across additional Indian languages (Tamil, Kannada, Marathi, Bengali).
- **GST / Daily Khata Export**: Printable PDF/CSV monthly customer statements and daily cash-vs-credit reconciliation reports.

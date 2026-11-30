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
  - Uses browser Web Speech API (`SpeechRecognition` + `speechSynthesis`) paired with a deterministic Python parser ([`backend/voice_parser.py`](backend/voice_parser.py)) supporting natural conversational English, Hinglish (Romanized + Devanagari), and Tenglish (Romanized + Telugu script).
  - Handles credit additions (including automatic new-customer creation on confirmation), payments/deductions, customer balance enquiries, read-only voice transaction history (*"Show Suresh's transactions"*), shop summary checks, adding new customers, and removing customers.
  - Safely clarifies or blocks conflicting/ambiguous commands (e.g., *"took 100 and paid 50"*, *"I paid Ramesh 100"*) without committing.
  - **Dedicated Spoken Confirmation Workflow**: After TTS finishes speaking + a short audio-settling pause, listens in confirmation mode (`maxAlternatives: 5`) for multilingual affirmations (`Yes`, `Okay`, `Go ahead`, `Haan`, `Haan ji`, `Theek hai`, `Avunu`, `Avuni`, `Sare`) or cancellations (`No`, `Cancel`, `Don't add`, `Nahi`, `Mat karo`, `Vaddu`), performs up to 3 controlled retries on unclear speech with a controlled English fallback option, and keeps **Confirm**, **Cancel**, and manual confirmation buttons available throughout.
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
│  Web Speech API (SpeechRecognition + speechSynthesis)    │
└───────────────────────────┬──────────────────────────────┘
                            │ Same-origin HTTP / JSON (:3000)
┌───────────────────────────▼──────────────────────────────┐
│               FastAPI Backend (Port 3000)                │
│  • Serves compiled Vite dist (/ , /assets/*)             │
│  • voice_parser.py    -> Deterministic multilingual NLP    │
│  • ledger_service.py  -> Integer-paise atomic ledger     │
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

- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Lucide Icons, Web Speech API
- **Backend**: Python 3.12+ (tested on 3.14 & 3.12), FastAPI, Pydantic v2, Uvicorn, SQLite (WAL mode)
- **Packaging & Testing**: Docker, Docker Compose, Pytest, HTTPX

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
- SQLite data persists across restarts in the `voicekhata_data` Docker volume.

### Option 2: Local Development

**1. Build the Frontend**
```bash
cd frontend
npm install
npm run build
cd ..
```

**2. Install Backend Dependencies & Run**
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r backend/requirements.txt
uvicorn backend.main:app --host 127.0.0.1 --port 3000
```

**3. Run Automated Tests**
```bash
# Backend ledger & parser tests (16 tests):
pytest backend/tests -v

# Frontend confirmation classifier & mocked Web Speech lifecycle tests (10 tests):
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

- **Browser Speech API Dependency**: Live microphone recognition uses browser Web Speech API (`SpeechRecognition`), which works best in **Chrome / Edge** with internet connectivity for browser speech services; a manual text/form fallback is built in for offline or unsupported browsers.
- **Noisy Shop Environments**: Heavy street or counter background noise can affect speech recognition accuracy; all financial actions therefore require explicit confirmation and offer inline editing.
- **Simulated Reminders**: Monthly SMS/WhatsApp reminders are **simulated previews and local audit logs** (no external paid messaging gateway is connected in this zero-key build).

---

## Future Scope

- **WhatsApp Business & SMS Gateway Integration**: One-tap real delivery of opted-in monthly reminders with embedded **UPI payment links / QR codes**.
- **Offline On-Device Speech Models**: Plug in Whisper / Bhashini / Vosk behind the parser interface for fully offline noisy-shop transcription across additional Indian languages (Tamil, Kannada, Marathi, Bengali).
- **GST / Daily Khata Export**: Printable PDF/CSV monthly customer statements and daily cash-vs-credit reconciliation reports.

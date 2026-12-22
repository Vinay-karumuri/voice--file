# Voice-First Field Sales and Support Logger Using AI

A full-stack Flask + SQLite + vanilla HTML/CSS/JS application built strictly around your existing workbook **`Hackathon_Master_Data.xlsx`** (Track 2: `T2 Instructions` & `T2 Data`).

The original Excel workbook is **never modified, overwritten, or deleted**. A read-only byte-identical copy lives at `data/Hackathon_Master_Data.xlsx` (SHA-256 verified), and all application records (visits, audio metadata, drafts, and non-destructive client corrections) are stored in SQLite (`instance/app.db`).

---

## Dataset Structure (`Hackathon_Master_Data.xlsx`)

The workbook contains 6 sheets across 3 hackathon tracks:
- `T1 Instructions`, `T1 Data` (Track 1: Smart B2B Order Intake Assistant)
- **`T2 Instructions`, `T2 Data`** (**Track 2: Voice-First Field Sales and Support Logger** — active source)
- `T3 Instructions`, `T3 Data` (Track 3: Expense Claim Auditor)

### `T2 Instructions` Rules Implemented
- **Reference date**: `Tuesday, 22 December 2026` (`2026-12-22`), configurable via `REFERENCE_DATE`.
- **Follow-up date rule**: `"Next <weekday>"` resolves strictly to the first such weekday *after* the reference date. Left **blank** if no date is mentioned.
- **Client matching rule**: Matches against the master client list and flags **new/unmatched** (`NEW`) or **ambiguous** names (e.g., `Sharma ji` -> `CL001` vs `CL002`; `Srinivas` -> `CL003` vs `CL023`).

### `T2 Data` Tables
1. **Client list (28 rows, `CL001`–`CL028`, 15 columns)**:
   `client_id`, `company`, `contact_person`, `called_as`, `designation`, `city`, `area`, `preferred_language` (`Telugu`, `Hindi`, `English`), `client_type`, `phone`, `email`, `products_of_interest` (semicolon-separated references to Product list), `last_visit_date` (Excel serial date decoded to `YYYY-MM-DD`), `status` (`Active`, `Dormant`, `Prospect`), `open_note`.
2. **Product list (10 items)**:
   `OPC 53 Cement`, `PPC Cement`, `TMT Bars`, `AAC Blocks`, `Wall Putty`, `Waterproofing Compound`, `Tile Adhesive`, `PVC Pipes`, `Roofing Sheets`, `Vitrified Tiles`.
3. **Visit log fields (8 schema rules)**:
   `client_id`, `client_name`, `visit_date`, `summary` (max 2 sentences), `mood` (`positive|neutral|at_risk|unclear`), `concerns`, `next_action`, `follow_up_date` (`YYYY-MM-DD` or blank).

---

## Features
- **Dashboard**: Real logged visit KPIs (zero fake pre-seeded visits), pending/overdue/upcoming follow-up reminders, recent visits, and rich customer statistics built directly from the 28 master clients (status, language, product demand, open notes, dormant attention queue).
- **New Visit (Voice-First)**: Live browser recording (`MediaRecorder`), playback, Whisper STT with multilingual hint (`Auto / Mixed`, `English`, `Telugu`, `Hindi`), AI extraction supporting **multiple customers in one recording**, editable review cards with ambiguity candidate pickers, and manual visit logging.
- **Upload Audio**: Drag-and-drop uploader for `.mp3`, `.wav`, `.m4a`, `.webm`, `.ogg`, `.flac`, `.aac`, `.mp4`, `.mpeg`, `.mpga`, inline playback, Audio Library, and re-processing.
- **Customer Details**: Searchable/filterable master client directory, interactive Customer Name Matcher tester, Dataset Schema viewer, and non-destructive manual corrections (stored in SQLite `client_overrides` with one-click revert to original Excel).
- **Visit History**: View, search, filter, edit (including canonical re-linking to prevent duplicates), play attached audio, and delete saved records. Persists across refreshes and restarts.
- **Follow-ups**: Overdue / Today / Upcoming / Completed / No Date Set tracking, plus **WhatsApp & Email** draft generator in **English** and **Telugu**, strictly grounded in transcript + dataset facts, editable, copyable, and **never sent automatically**.

---

## Setup & Running Locally

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and set your API key(s):
```bash
copy .env.example .env
```
Required for live AI transcription, extraction, and follow-up drafts:
- `OPENAI_API_KEY`: Your OpenAI API key (never exposed to frontend code).
- Optional overrides: `OPENAI_BASE_URL`, `STT_API_KEY`, `STT_BASE_URL`, `WHISPER_MODEL` (default `whisper-1`), `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` (default `gpt-4o-mini`).

> **Honesty guarantee**: If API keys are missing, the app returns an explicit `503` error explaining how to configure `.env`. It never fakes transcripts, extracted data, or drafts.

### 3. Run the Server
```bash
python run.py
```
Open `http://127.0.0.1:5000` in your browser.

---

## Running Automated Tests
```bash
python -m unittest discover -s tests -v
```
Tests verify:
- Byte-for-byte dataset preservation & exact `T2 Data` parsing
- Exact, `called_as`, ambiguous (`Sharma`, `Srinivas`), context-disambiguated, and unmatched (`NEW`) client matching
- Deterministic relative dates anchored to `Tuesday, 22 December 2026`
- Multi-customer recording extraction & Telugu-English mixed speech normalization
- Missing follow-up date handling
- Unsupported/empty audio rejection & honest `503` error behavior when API keys are unconfigured
- Full SQLite CRUD persistence, canonical linking, non-destructive client overrides, and draft safety (`auto_sent: false`)

---

## Project Structure
- `app/config.py` — Environment-driven settings
- `app/database.py` — SQLite schema & connection helpers
- `app/services/dataset_loader.py` — Read-only `T2 Data` Excel parser
- `app/services/client_matcher.py` — Multi-signal client & product matching with ambiguity flags
- `app/services/date_resolver.py` — Deterministic relative date resolver
- `app/services/ai_service.py` — Real OpenAI Whisper STT & LLM extraction/drafting clients
- `app/services/validation.py` — Schema normalization & input validation
- `app/routes/` — Modular Flask blueprints (`pages`, `dashboard`, `clients`, `audio`, `visits`, `followups`)
- `templates/index.html`, `static/css/styles.css`, `static/js/` — Minimalist responsive white/navy/blue SPA
- `tests/test_app.py` — Automated test suite

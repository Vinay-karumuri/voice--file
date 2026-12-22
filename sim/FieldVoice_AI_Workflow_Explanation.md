# FieldVoice AI — Complete Workflow & Technical Documentation

> Companion Markdown document to [FieldVoice_AI_Complete_Workflow.pdf](FieldVoice_AI_Complete_Workflow.pdf).

## 1. Project Overview
**Voice-First Field Sales and Support Logger Using AI (FieldVoice AI)** converts raw voice recordings or uploaded audio files in **English, Telugu, Hindi, and mixed code-switched speech** into structured, verified visit records matched against your existing **`Hackathon_Master_Data.xlsx`** (`T2 Instructions` & `T2 Data`), and generates editable **WhatsApp & Email follow-up drafts** in English and Telugu without ever sending messages automatically.

### Core Guarantees
- **Original Excel untouched:** Read-only copy in `data/Hackathon_Master_Data.xlsx` (identical SHA-256 checksum).
- **Zero fake data:** Dashboard starts honestly with `0` logged visits while displaying real statistics from the 28 master clients.
- **No invented details:** Follow-up dates stay blank when unmentioned; unclear audio or missing API keys return explicit errors (`400`/`422`/`503`).
- **API key security:** Loaded strictly from `.env` on the Flask backend; never exposed to frontend code.
- **Never auto-sends:** Drafts are editable and copyable only (`auto_sent: false`).

---

## 2. Dataset Structure (`T2 Instructions` & `T2 Data`)
`Hackathon_Master_Data.xlsx` has **6 sheets** across 3 tracks (`T1`, `T2`, `T3`). This app reads **Track 2**:
1. **Client list (28 rows, `CL001`–`CL028`, 15 columns):** `client_id`, `company`, `contact_person`, `called_as`, `designation`, `city`, `area`, `preferred_language`, `client_type`, `phone`, `email`, `products_of_interest`, `last_visit_date`, `status`, `open_note`.
   - Status: `Active` (14), `Prospect` (9), `Dormant` (5)
   - Preferred Language: `Telugu` (11), `English` (9), `Hindi` (8)
2. **Product list (10 items):** `OPC 53 Cement`, `PPC Cement`, `TMT Bars`, `AAC Blocks`, `Wall Putty`, `Waterproofing Compound`, `Tile Adhesive`, `PVC Pipes`, `Roofing Sheets`, `Vitrified Tiles`.
3. **Visit log fields (8 rules):** `client_id`, `client_name`, `visit_date`, `summary` (max 2 sentences), `mood` (`positive|neutral|at_risk|unclear`), `concerns`, `next_action`, `follow_up_date` (`YYYY-MM-DD` or blank).
4. **Reference date:** `Tuesday, 22 December 2026` (`2026-12-22`). `"Next <weekday>"` is always the first such day strictly *after* the reference date.

---

## 3. End-to-End Pipeline (6 Steps)
1. **Capture & Validate Audio:** Live browser recording (`MediaRecorder`) or drag-and-drop upload (`.mp3`, `.wav`, `.m4a`, `.webm`, `.ogg`, `.flac`, `.aac`, `.mp4`, `.mpeg`, `.mpga`; max 25 MB; rejects `<128 B` or invalid extensions). Stored in `uploads/` with UUID filenames and logged in SQLite `audio_files`.
2. **Speech-to-Text (`ai_service.py`):** Auto-detects **Google Gemini** (`gemini-3.5-flash-lite` multimodal audio) for `AQ.…` / `AIza…` keys or **OpenAI Whisper** (`whisper-1`) for `sk-…` keys. Passes a compact domain vocabulary hint (company/nickname/product terms) so mixed-language names transcribe accurately.
3. **AI Structured Extraction:** Calls Gemini or OpenAI JSON mode (`temperature: 0.0`). Splits **multiple customers from a single recording** into separate visit objects, keeps `summary` ≤ 2 sentences, flags unclear/unrelated audio honestly, and extracts `requirements`, `concerns`, `next_action`, `mood`, `follow_up_date`, and `transcript_excerpt`.
4. **Deterministic Post-Processing:**
   - **Customer Matcher (`client_matcher.py`):** Exact ID → exact company/contact/`called_as` → honorific stripping (`garu`, `ji`, `bhai`, `anna`, `paaji`, etc.) → token overlap → fuzzy match → city/area context boost → ambiguity flag (`CL001` vs `CL002`, `CL003` vs `CL023`) or `NEW / UNMATCHED`.
   - **Relative Date Resolver (`date_resolver.py`):** Mathematically resolves `"tomorrow"`/`"repu"` (`2026-12-23`), `"next Friday"` (`2026-12-25`), `"next Monday"` (`2026-12-28`), `"next Tuesday"` (`2026-12-29`), or leaves blank `""` when unmentioned.
   - **Product Matcher:** Maps spoken terms and aliases to the 10 master catalog products.
5. **Human Review UI:** Editable cards per extracted customer with candidate quick-pick buttons to resolve ambiguities before saving.
6. **Persist & Follow Up:** Saves single or bulk records to SQLite `visits` (canonicalizing names when linked to `CL###` to prevent duplicates), updates Dashboard & Follow-ups, and generates editable grounded English/Telugu WhatsApp & Email drafts saved in `follow_up_drafts`.

---

## 4. Storage & Database Schema (`instance/app.db`)
- **`audio_files`** — Audio metadata, source type (`record`/`upload`), transcript, detected language, status/error.
- **`visits`** — Core visit records linked optionally to `audio_files`, including match metadata, JSON lists (`requirements`, `concerns`, `matched_products`, `match_candidates`), mood, follow-up date & status.
- **`client_overrides`** — Non-destructive manual corrections to master clients (original Excel never modified; revertible).
- **`follow_up_drafts`** — Saved editable WhatsApp/Email drafts (`english`/`telugu`) with `grounded_facts_json` (`ON DELETE CASCADE` from `visits`).

---

## 5. Verification Summary
- **Unit tests (`python -m unittest discover -s tests -v`):** **8/8 passed** (dataset integrity, relative dates, matching/ambiguity/unmatched, multi-customer Telugu-English extraction, invalid audio & missing-key `503`, CRUD persistence, client overrides, draft safety).
- **Live Gemini verification (`gemini-3.5-flash-lite`):** Mixed Telugu-English 2-customer note split cleanly into `CL005` (`Reddy Cement Depot`, `OPC 53 Cement`, `at_risk`, `"Next Friday"` → `2026-12-25`) and `CL002` (`Sharma Traders`, `Begum Bazaar` disambiguation, `Roofing Sheets`, `follow_up_date: ""`).

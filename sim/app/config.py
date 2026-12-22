import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-local-session-key-change-in-production")

    # Dataset path: defaults to read-only workspace copy so the original file is never touched.
    DATASET_PATH = Path(
        os.getenv("DATASET_PATH", str(BASE_DIR / "data" / "Hackathon_Master_Data.xlsx"))
    )

    # SQLite storage for application records (visits, drafts, manual client corrections).
    DATABASE_PATH = Path(
        os.getenv("DATABASE_PATH", str(BASE_DIR / "instance" / "app.db"))
    )

    # Audio uploads
    UPLOAD_FOLDER = Path(os.getenv("UPLOAD_FOLDER", str(BASE_DIR / "uploads")))
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_UPLOAD_MB", "25")) * 1024 * 1024
    ALLOWED_AUDIO_EXTENSIONS = {
        "mp3", "wav", "m4a", "mp4", "mpeg", "mpga", "webm", "ogg", "oga", "flac", "aac"
    }

    # Reference date from T2 Instructions: Tuesday, 22 December 2026
    REFERENCE_DATE = os.getenv("REFERENCE_DATE", "2026-12-22")

    # AI Provider selection: auto | openai | gemini
    AI_PROVIDER = os.getenv("AI_PROVIDER", "auto").strip().lower()

    # OpenAI / OpenAI-compatible credentials (read strictly from env; never exposed to frontend)
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "").strip() or None

    STT_API_KEY = (os.getenv("STT_API_KEY", "") or OPENAI_API_KEY).strip()
    STT_BASE_URL = (os.getenv("STT_BASE_URL", "") or os.getenv("OPENAI_BASE_URL", "")).strip() or None
    WHISPER_MODEL = os.getenv("WHISPER_MODEL", "whisper-1").strip()

    LLM_API_KEY = (os.getenv("LLM_API_KEY", "") or OPENAI_API_KEY).strip()
    LLM_BASE_URL = (os.getenv("LLM_BASE_URL", "") or os.getenv("OPENAI_BASE_URL", "")).strip() or None
    LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()

    # Google Gemini credentials (supports both AIza... and AQ.... keys)
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    GEMINI_STT_MODEL = os.getenv("GEMINI_STT_MODEL", GEMINI_MODEL).strip()
    GEMINI_BASE_URL = os.getenv(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
    ).strip().rstrip("/")

    REQUEST_TIMEOUT_SECONDS = int(os.getenv("AI_TIMEOUT_SECONDS", "90"))

    # Authentication & cookie security
    AUTH_REQUIRED = os.getenv("AUTH_REQUIRED", "true").lower() != "false"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Initial seeded accounts (used ONLY if the users table is empty on startup)
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip()
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
    ADMIN_FULL_NAME = os.getenv("ADMIN_FULL_NAME", "Admin Manager").strip()

    USER_USERNAME = os.getenv("USER_USERNAME", "user").strip()
    USER_PASSWORD = os.getenv("USER_PASSWORD", "user123")
    USER_FULL_NAME = os.getenv("USER_FULL_NAME", "Field Sales Rep").strip()

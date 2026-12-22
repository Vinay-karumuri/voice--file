import sqlite3
from pathlib import Path
from flask import current_app, g


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS audio_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stored_filename TEXT NOT NULL UNIQUE,
    original_filename TEXT NOT NULL,
    mime_type TEXT,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    source_type TEXT NOT NULL DEFAULT 'upload',
    transcript TEXT,
    detected_language TEXT,
    transcription_status TEXT NOT NULL DEFAULT 'uploaded',
    transcription_error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audio_file_id INTEGER,
    client_id TEXT NOT NULL DEFAULT 'NEW',
    client_name TEXT NOT NULL DEFAULT '',
    raw_mentioned_name TEXT DEFAULT '',
    match_status TEXT NOT NULL DEFAULT 'unmatched',
    match_confidence REAL,
    match_reason TEXT DEFAULT '',
    match_candidates_json TEXT DEFAULT '[]',
    visit_date TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    requirements_json TEXT DEFAULT '[]',
    concerns_json TEXT DEFAULT '[]',
    matched_products_json TEXT DEFAULT '[]',
    next_action TEXT DEFAULT '',
    follow_up_date TEXT DEFAULT '',
    follow_up_status TEXT NOT NULL DEFAULT 'pending',
    mood TEXT NOT NULL DEFAULT 'unclear',
    transcript TEXT DEFAULT '',
    source_language TEXT DEFAULT '',
    is_ambiguous INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (audio_file_id) REFERENCES audio_files(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS client_overrides (
    client_id TEXT PRIMARY KEY,
    company TEXT,
    contact_person TEXT,
    called_as TEXT,
    designation TEXT,
    city TEXT,
    area TEXT,
    preferred_language TEXT,
    client_type TEXT,
    phone TEXT,
    email TEXT,
    products_of_interest TEXT,
    status TEXT,
    open_note TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS follow_up_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    language TEXT NOT NULL,
    subject TEXT DEFAULT '',
    body TEXT NOT NULL,
    grounded_facts_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (visit_id) REFERENCES visits(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
    is_active INTEGER NOT NULL DEFAULT 1,
    last_login_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_visits_client_id ON visits(client_id);
CREATE INDEX IF NOT EXISTS idx_visits_follow_up_date ON visits(follow_up_date);
CREATE INDEX IF NOT EXISTS idx_visits_visit_date ON visits(visit_date);
"""


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = _connect(Path(current_app.config["DATABASE_PATH"]))
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(db_path: Path, seed_users=None):
    from werkzeug.security import generate_password_hash

    conn = _connect(Path(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        # Seed initial Admin and User accounts only when the table is empty
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0 and seed_users:
            for u in seed_users:
                conn.execute(
                    "INSERT OR IGNORE INTO users (username, full_name, password_hash, role, is_active) "
                    "VALUES (?, ?, ?, ?, 1)",
                    (
                        u["username"].strip().lower(),
                        u["full_name"].strip(),
                        generate_password_hash(u["password"]),
                        u["role"],
                    ),
                )
        conn.commit()
    finally:
        conn.close()

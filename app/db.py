"""SQLite persistence layer — Team Edition (users, per-user settings)."""
import os
import sqlite3
import time
import uuid

DATA_DIR = os.environ.get("DELAYLENS_DATA", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))
DB_PATH = os.path.join(DATA_DIR, "delaylens.db")

os.makedirs(DATA_DIR, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT, pw_hash TEXT,
  is_admin INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS user_settings (
  user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT,
  PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '',
  created_by TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, filename TEXT, filetype TEXT,
  status TEXT DEFAULT 'pending', char_count INTEGER DEFAULT 0, pages INTEGER DEFAULT 0,
  source TEXT DEFAULT 'upload', doc_date TEXT DEFAULT '', doc_ref TEXT DEFAULT '',
  error TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS analyses (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, user_id TEXT DEFAULT '',
  topic TEXT, provider TEXT, model TEXT,
  status TEXT DEFAULT 'queued', progress REAL DEFAULT 0, message TEXT DEFAULT '',
  docs_total INTEGER DEFAULT 0, docs_done INTEGER DEFAULT 0,
  created_at REAL, completed_at REAL
);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, analysis_id TEXT,
  event_date TEXT, date_precision TEXT DEFAULT 'day', title TEXT, description TEXT,
  event_type TEXT, parties TEXT DEFAULT '', source_doc_id TEXT, source_ref TEXT DEFAULT '',
  quote TEXT DEFAULT '', relevance TEXT DEFAULT 'medium', confidence TEXT DEFAULT 'medium',
  included INTEGER DEFAULT 1, notes TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with get_conn() as c:
        c.executescript(SCHEMA)


def new_id():
    return uuid.uuid4().hex[:12]


def now():
    return time.time()


def rows_to_dicts(rows):
    return [dict(r) for r in rows]


# ---------- global settings (secret key, invite code) ----------
def get_global(key, default=""):
    with get_conn() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_global(key, value):
    with get_conn() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# ---------- per-user settings ----------
DEFAULT_SETTINGS = {
    "anthropic_api_key": "",
    "gemini_api_key": "",
    "default_provider": "claude",
    "claude_model": "claude-sonnet-4-5",
    "gemini_model": "gemini-2.5-flash",
    "chunk_size": "12000",
}


def get_user_settings(user_id):
    with get_conn() as c:
        rows = c.execute("SELECT key, value FROM user_settings WHERE user_id=?", (user_id,)).fetchall()
    s = dict(DEFAULT_SETTINGS)
    s.update({r["key"]: r["value"] for r in rows})
    return s


def save_user_settings(user_id, updates: dict):
    with get_conn() as c:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS and v is not None:
                c.execute("INSERT INTO user_settings(user_id,key,value) VALUES(?,?,?) "
                          "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
                          (user_id, k, str(v)))


# ---------- storage paths ----------
def project_upload_dir(project_id):
    p = os.path.join(DATA_DIR, "uploads", project_id)
    os.makedirs(p, exist_ok=True)
    return p


def doc_text_path(project_id, doc_id):
    p = os.path.join(DATA_DIR, "extracted", project_id)
    os.makedirs(p, exist_ok=True)
    return os.path.join(p, doc_id + ".txt")

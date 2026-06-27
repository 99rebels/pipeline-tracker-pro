"""
db.py — SQLite helper module for Pipeline Tracker Pro.

All database operations go through this module. Other scripts import from here.
Handles: connection management, initialization, config, and low-level helpers.
"""

import sqlite3
import uuid
import json
import os
from datetime import datetime, timezone
from pathlib import Path

# ─── Constants ────────────────────────────────────────────────────────────────

DB_PATH = os.environ.get(
    "PTP_DB_PATH",
    str(Path(__file__).resolve().parent.parent / "pipeline.db"),
)

SCHEMA_PATH = str(Path(__file__).resolve().parent.parent / "schema.json")

VALID_STATUSES = ["lead", "qualified", "proposal_sent", "negotiation", "won", "lost"]

STAGE_ORDER = ["lead", "qualified", "proposal_sent", "negotiation", "won"]

STAGE_PROBABILITY_DEFAULTS = {
    "lead": 10,
    "qualified": 25,
    "proposal_sent": 50,
    "negotiation": 75,
    "won": 100,
    "lost": 0,
}

# Valid transitions: from -> set of allowed targets
# Can't skip from lead directly to won/lost without going through stages
VALID_TRANSITIONS = {
    "lead": {"qualified", "lost"},
    "qualified": {"proposal_sent", "lead", "lost"},
    "proposal_sent": {"negotiation", "qualified", "won", "lost"},
    "negotiation": {"won", "lost", "proposal_sent"},
    "won": {"lost"},  # can reopen by going to lost then back? No — won is terminal-ish
    "lost": {"lead", "qualified"},  # can revive a lost deal
}

# ─── Connection Management ────────────────────────────────────────────────────

def get_conn():
    """Get a SQLite connection with foreign keys enabled."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def db_exists():
    """Check if the database file exists."""
    return os.path.exists(DB_PATH)


def now_iso():
    """Return current UTC time in ISO 8601."""
    return datetime.now(timezone.utc).isoformat()


def new_id():
    """Generate a UUID4 string."""
    return str(uuid.uuid4())


# ─── Initialization ───────────────────────────────────────────────────────────

DDL = """
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'lead',
    date_added TEXT NOT NULL,
    date_updated TEXT NOT NULL,
    status_since TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_data (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    field_key TEXT NOT NULL,
    value TEXT,
    value_type TEXT NOT NULL DEFAULT 'text',
    date_updated TEXT NOT NULL,
    UNIQUE(lead_id, field_key)
);
CREATE INDEX IF NOT EXISTS idx_lead_data_lead ON lead_data(lead_id);
CREATE INDEX IF NOT EXISTS idx_lead_data_key ON lead_data(field_key);

CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    name TEXT,
    email TEXT,
    phone TEXT,
    job_title TEXT,
    role TEXT DEFAULT 'contact',
    notes TEXT,
    date_added TEXT NOT NULL,
    date_updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contacts_lead ON contacts(lead_id);

CREATE TABLE IF NOT EXISTS interactions (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    date TEXT NOT NULL,
    notes TEXT,
    outcome TEXT,
    next_steps TEXT,
    date_created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_interactions_lead ON interactions(lead_id);
CREATE INDEX IF NOT EXISTS idx_interactions_date ON interactions(date);

CREATE TABLE IF NOT EXISTS tags (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    category TEXT
);

CREATE TABLE IF NOT EXISTS lead_tags (
    lead_id TEXT,
    tag_id TEXT,
    PRIMARY KEY (lead_id, tag_id)
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    lead_id TEXT,
    task_name TEXT,
    status TEXT DEFAULT 'todo',
    priority TEXT DEFAULT 'medium',
    due_date TEXT,
    notes TEXT,
    is_deliverable INTEGER DEFAULT 0,
    remind_at TEXT,
    date_created TEXT NOT NULL,
    date_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_log (
    id TEXT PRIMARY KEY,
    lead_id TEXT,
    action TEXT,
    details TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def init_db():
    """Initialize the database with DDL and default config."""
    conn = get_conn()
    try:
        conn.executescript(DDL)
        # Set default config if not present
        defaults = {
            "currency": "USD",
            "schema_version": "1",
            "preset": "default",
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)",
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()
    return True


def ensure_db():
    """Ensure database exists, auto-init if not."""
    if not db_exists():
        init_db()
        return True
    # Make sure tables exist even if file was touched
    conn = get_conn()
    try:
        conn.execute("SELECT 1 FROM config LIMIT 1")
    except sqlite3.OperationalError:
        conn.close()
        init_db()
        return True
    conn.close()
    return False


# ─── Config ───────────────────────────────────────────────────────────────────

def get_config(key=None):
    """Get a config value, or all config as dict if key=None."""
    ensure_db()
    conn = get_conn()
    try:
        if key:
            row = conn.execute(
                "SELECT value FROM config WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else None
        rows = conn.execute("SELECT key, value FROM config").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def set_config(key, value):
    """Set a config value (upsert)."""
    ensure_db()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = ?",
            (key, str(value), str(value)),
        )
        conn.commit()
    finally:
        conn.close()
    return True


# ─── Activity Logging ────────────────────────────────────────────────────────

def log_activity(lead_id, action, details=""):
    """Log an activity entry."""
    ensure_db()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO activity_log (id, lead_id, action, details, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (new_id(), lead_id, action, details, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


# ─── Lead Data (EAV) Helpers ──────────────────────────────────────────────────

def set_lead_data(lead_id, field_key, value, value_type="text"):
    """Insert or update a lead_data EAV row."""
    ensure_db()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO lead_data (id, lead_id, field_key, value, value_type, date_updated) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(lead_id, field_key) DO UPDATE SET "
            "value = ?, value_type = ?, date_updated = ?",
            (
                new_id(), lead_id, field_key, str(value), value_type, now_iso(),
                str(value), value_type, now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_lead_data(lead_id, field_key=None):
    """
    Get extended field data for a lead.
    If field_key given, return single value or None.
    If field_key=None, return dict of all field_key -> {value, value_type, date_updated}.
    """
    ensure_db()
    conn = get_conn()
    try:
        if field_key:
            row = conn.execute(
                "SELECT value FROM lead_data WHERE lead_id = ? AND field_key = ?",
                (lead_id, field_key),
            ).fetchone()
            return row["value"] if row else None
        rows = conn.execute(
            "SELECT field_key, value, value_type, date_updated "
            "FROM lead_data WHERE lead_id = ?",
            (lead_id,),
        ).fetchall()
        return {
            r["field_key"]: {
                "value": r["value"],
                "value_type": r["value_type"],
                "date_updated": r["date_updated"],
            }
            for r in rows
        }
    finally:
        conn.close()


def get_numeric_field(lead_id, field_key):
    """Get a field value cast to float, or None if missing/invalid."""
    val = get_lead_data(lead_id, field_key)
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


# ─── Validation ───────────────────────────────────────────────────────────────

def validate_transition(current_status, new_status):
    """
    Check if transitioning from current_status to new_status is valid.
    Returns (True, None) or (False, reason).
    """
    if new_status not in VALID_STATUSES:
        return False, f"Invalid status '{new_status}'. Must be one of: {', '.join(VALID_STATUSES)}"

    if current_status == new_status:
        return True, None  # no-op is fine

    allowed = VALID_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        return False, (
            f"Cannot transition from '{current_status}' to '{new_status}' directly. "
            f"Allowed transitions from '{current_status}': {', '.join(sorted(allowed))}"
        )

    return True, None


# ─── Schema JSON Loading ──────────────────────────────────────────────────────

def load_schema():
    """Load schema.json from disk."""
    with open(SCHEMA_PATH, "r") as f:
        return json.load(f)


def save_schema(schema):
    """Save schema.json to disk."""
    with open(SCHEMA_PATH, "w") as f:
        json.dump(schema, f, indent=2)


def get_active_fields():
    """Return list of field keys that are active in the current schema."""
    schema = load_schema()
    active = []
    for category, fields in schema.get("fields", {}).items():
        for field in fields:
            if field.get("active", True):
                active.append(field["key"])
    return active


def get_field_info(field_key):
    """Get metadata for a specific field from schema.json."""
    schema = load_schema()
    for category, fields in schema.get("fields", {}).items():
        for field in fields:
            if field["key"] == field_key:
                return field
    return None


# ─── Tag Helpers ──────────────────────────────────────────────────────────────

def get_or_create_tag(name, category=None):
    """Get existing tag or create new one. Returns tag id."""
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
        if row:
            return row["id"]
        tag_id = new_id()
        conn.execute(
            "INSERT INTO tags (id, name, category) VALUES (?, ?, ?)",
            (tag_id, name, category),
        )
        conn.commit()
        return tag_id
    finally:
        conn.close()


def tag_lead(lead_id, tag_name, category=None):
    """Associate a tag with a lead."""
    ensure_db()
    tag_id = get_or_create_tag(tag_name, category)
    conn = get_conn()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO lead_tags (lead_id, tag_id) VALUES (?, ?)",
            (lead_id, tag_id),
        )
        conn.commit()
    finally:
        conn.close()


def untag_lead(lead_id, tag_name):
    """Remove a tag from a lead."""
    ensure_db()
    conn = get_conn()
    try:
        conn.execute(
            "DELETE FROM lead_tags WHERE lead_id = ? AND tag_id = "
            "(SELECT id FROM tags WHERE name = ?)",
            (lead_id, tag_name),
        )
        conn.commit()
    finally:
        conn.close()


def get_lead_tags(lead_id):
    """Get list of tag names for a lead."""
    ensure_db()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT t.name, t.category FROM tags t "
            "JOIN lead_tags lt ON lt.tag_id = t.id "
            "WHERE lt.lead_id = ?",
            (lead_id,),
        ).fetchall()
        return [{"name": r["name"], "category": r["category"]} for r in rows]
    finally:
        conn.close()


# ─── Utility ──────────────────────────────────────────────────────────────────

def touch_lead(lead_id):
    """Update the date_updated timestamp on a lead."""
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE leads SET date_updated = ? WHERE id = ?",
            (now_iso(), lead_id),
        )
        conn.commit()
    finally:
        conn.close()

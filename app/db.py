"""SQLite access and schema. One file, WAL, one connection per call."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  country TEXT NOT NULL DEFAULT 'IN',
  risk_state TEXT NOT NULL DEFAULT 'none',          -- none | elevated | crisis
  risk_updated_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  started_at TEXT NOT NULL,
  last_activity_at TEXT NOT NULL,
  ended_at TEXT,
  end_reason TEXT,                                   -- gap | date_change | button | logout
  summary TEXT,
  summary_status TEXT NOT NULL DEFAULT 'open',       -- open | pending | done | failed | skipped_crisis
  summary_model TEXT,
  summary_prompt_version TEXT,
  summary_upto_message_id INTEGER,
  rolling_summary TEXT,                              -- D51: note of the part of an OPEN chat beyond the window
  rolling_upto_seq INTEGER NOT NULL DEFAULT 0,       -- last message seq folded into rolling_summary
  safe_message_id INTEGER                            -- D70: first message sent after "I'm safe right now"
);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id, started_at);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  client_turn_id TEXT,
  role TEXT NOT NULL,                                -- user | assistant
  content TEXT NOT NULL,
  rendered_json TEXT,                                -- final segments + labels exactly as shown
  created_at_app TEXT NOT NULL,
  created_at_wall TEXT NOT NULL,
  route TEXT,
  safety_label TEXT,
  risk TEXT,
  prompt_version TEXT,
  run_id TEXT,
  embed_model TEXT,
  text_hash TEXT,
  exclude_from_memory INTEGER NOT NULL DEFAULT 0,
  UNIQUE(session_id, seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_turn ON messages(user_id, client_turn_id, role)
  WHERE client_turn_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_messages_user ON messages(user_id, created_at_app);
CREATE TABLE IF NOT EXISTS facts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  fact_type TEXT NOT NULL,       -- goal | value | planned_activity | completed_activity | mood_rating | support_contact
  slot_key TEXT NOT NULL,        -- identifies "the same thing" across updates, e.g. activity:walk:2026-12-14
  value_text TEXT NOT NULL,      -- e.g. "15-minute walk"
  status TEXT NOT NULL,          -- planned | done | skipped | cancelled | rescheduled | active | retracted
  event_date TEXT,               -- resolved ISO date by code, never by the LLM
  numeric_value REAL,            -- mood rating etc.
  reported_at TEXT NOT NULL,     -- app-clock timestamp when the user said it
  source_message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
  session_id INTEGER,
  supersedes_id INTEGER REFERENCES facts(id),
  is_current INTEGER NOT NULL DEFAULT 1,
  change_kind TEXT NOT NULL DEFAULT 'new',  -- new | update | correction | status_change | retraction
  confidence REAL
);
CREATE INDEX IF NOT EXISTS ix_facts_user ON facts(user_id, is_current);
CREATE UNIQUE INDEX IF NOT EXISTS ux_facts_current_slot ON facts(user_id, slot_key) WHERE is_current = 1;
CREATE TABLE IF NOT EXISTS ba_chunks(
  chunk_id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  doc_label TEXT NOT NULL,
  source_url TEXT,
  page INTEGER NOT NULL,
  section_heading TEXT,
  doc_group TEXT,
  audience TEXT,
  content_type TEXT,
  safety_flag INTEGER NOT NULL DEFAULT 0,
  is_case_example INTEGER NOT NULL DEFAULT 0,
  text TEXT NOT NULL,
  embed_text TEXT,
  n_tokens INTEGER,
  text_hash TEXT,
  embed_model TEXT,
  extractor_version TEXT
);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON ba_chunks(doc_id, page);
CREATE VIRTUAL TABLE IF NOT EXISTS ba_chunks_fts USING fts5(chunk_id UNINDEXED, text);
CREATE TABLE IF NOT EXISTS agent_runs(
  run_id TEXT PRIMARY KEY,
  user_id INTEGER,
  session_id INTEGER,
  started_at TEXT NOT NULL,
  route TEXT,
  llm_calls INTEGER DEFAULT 0,
  embed_calls INTEGER DEFAULT 0,
  tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0,
  tokens_thinking INTEGER DEFAULT 0,
  tokens_cached INTEGER DEFAULT 0,
  est_cost_usd REAL DEFAULT 0,
  latency_ms INTEGER,
  retries INTEGER DEFAULT 0,
  degraded INTEGER DEFAULT 0,
  error_type TEXT,
  prompt_version TEXT
);
CREATE TABLE IF NOT EXISTS llm_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  user_id INTEGER,
  ts TEXT NOT NULL,
  step TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT,
  tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0,
  tokens_thinking INTEGER DEFAULT 0,
  tokens_cached INTEGER DEFAULT 0,
  truncated_blocks INTEGER DEFAULT 0,
  est_cost_usd REAL DEFAULT 0,
  latency_ms INTEGER,
  status TEXT,
  finish_reason TEXT,
  retries INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_llm_ts ON llm_calls(ts);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  user_hash TEXT,
  action TEXT NOT NULL,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS embed_cache(
  cache_key TEXT PRIMARY KEY,   -- sha256(text)|model|task|dim
  text_hash TEXT NOT NULL,
  vector BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_embed_text ON embed_cache(text_hash);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """New connection with WAL, busy timeout, FK enforcement, secure_delete."""
    p = str(path)
    if p != ":memory:":
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA secure_delete=ON")
    return conn


_ADDED_COLUMNS = {   # columns added after a table first shipped: (table, column) -> definition (D51)
    ("sessions", "rolling_summary"): "TEXT",
    ("sessions", "rolling_upto_seq"): "INTEGER NOT NULL DEFAULT 0",
    ("sessions", "safe_message_id"): "INTEGER",                     # D70
}


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Existing databases get new columns in place (CREATE TABLE IF NOT EXISTS never changes a table)."""
    for (table, col), ddl in _ADDED_COLUMNS.items():
        if col not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.commit()


def _rekey_fact_slots(conn: sqlite3.Connection) -> None:
    """D56, once per database: facts written before the new key normaliser get their text slot keys re-made, so a
    reworded repeat of an old plan is still recognised. Every version of a slot shares one old key, so history
    chains stay together. A key that would collide with another current fact is left as it was."""
    conn.execute("CREATE TABLE IF NOT EXISTS migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    if conn.execute("SELECT 1 FROM migrations WHERE name='d56_rekey_slots'").fetchone():
        return
    from app.memory.slots import renormalise_key
    with tx(conn):
        pairs = conn.execute("SELECT DISTINCT user_id, slot_key FROM facts").fetchall()
        for r in pairs:
            new = renormalise_key(r["slot_key"])
            if new == r["slot_key"]:
                continue
            taken = conn.execute("SELECT 1 FROM facts WHERE user_id=? AND slot_key=? LIMIT 1",
                                 (r["user_id"], new)).fetchone()
            if not taken:
                conn.execute("UPDATE facts SET slot_key=? WHERE user_id=? AND slot_key=?", (new, r["user_id"], r["slot_key"]))
        conn.execute("INSERT INTO migrations(name, applied_at) VALUES('d56_rekey_slots', datetime('now'))")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
    _add_missing_columns(conn)
    _rekey_fact_slots(conn)
    # Databases created before D38 stored vectors as BLOB columns: move them into the Chroma store and drop the columns.
    if any(r[1] == "embedding" for t in ("ba_chunks", "messages") for r in conn.execute(f"PRAGMA table_info({t})")):
        from app.vectorstore import migrate_blobs
        migrate_blobs(conn)


@contextmanager
def tx(conn: sqlite3.Connection):
    """Explicit transaction: commit on success, rollback on error."""
    try:
        conn.execute("BEGIN IMMEDIATE") if not conn.in_transaction else None
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def vec_to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def blob_to_vec(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)

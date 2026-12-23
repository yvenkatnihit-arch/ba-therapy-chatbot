"""Turn a user's message into technique-language search terms for the BA library (experiment E4).

In the live pipeline this job is done by the analyzer's `kb_query` field at no extra cost (PLAN 3). This module
is the stand-alone version used by the retrieval evals: one small-model call per message, cached on disk so a
rerun costs nothing. If the call fails the raw message is used, so retrieval never breaks on the rewrite.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from .. import logs
from ..config import Settings
from ..llm import LLM, LLMError

PROMPT_VERSION = "kb_rewrite@1"
MAX_OUTPUT_TOKENS = 80

SYSTEM_PROMPT = """You write search queries for a library of Behavioral Activation (BA) self-help guides and \
clinical manuals. Turn the user's message into ONE short search query (at most 25 words) written in the \
vocabulary of those guides. Typical vocabulary: activity monitoring, activity scheduling, pleasant or rewarding \
activities, mastery and pleasure, avoidance, withdrawal, the cycle of low mood and inactivity, starting small, \
graded tasks, breaking activities into steps, values and goals, motivation, barriers and problem solving, \
tiredness, low energy, routine, rewards, social contact. Keep the user's key topics (for example sleep, work, \
a sick parent) but rephrase feelings as the technique that addresses them. Output the query only: no quotes, \
no explanation, no personal advice."""

_DDL = ("CREATE TABLE IF NOT EXISTS kb_rewrite_cache(key TEXT PRIMARY KEY, prompt_version TEXT, model TEXT, "
        "query TEXT)")


def _cache_conn(settings: Settings) -> sqlite3.Connection:
    path = Path(settings.path(settings.eval_cache_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.execute(_DDL)
    return conn


def _key(model: str, message: str) -> str:
    raw = f"{PROMPT_VERSION}|{model}|{' '.join(message.split())}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def rewrite_query(llm: LLM, message: str, settings: Settings, *, use_cache: bool = True,
                  conn: sqlite3.Connection | None = None) -> str:
    """Technique-language query for `message` (cached). Falls back to the raw message on any LLM failure."""
    model = llm.model_for("small")
    key = _key(model, message)
    cache = _cache_conn(settings) if use_cache else None
    try:
        if cache is not None:
            row = cache.execute("SELECT query FROM kb_rewrite_cache WHERE key=?", (key,)).fetchone()
            if row:
                return row[0]
        try:
            res = llm.generate(step="kb_rewrite", tier="small", contents=message, system=SYSTEM_PROMPT,
                               max_output_tokens=MAX_OUTPUT_TOKENS, thinking_level="minimal", temperature=0.0,
                               conn=conn, prompt_version=PROMPT_VERSION)
        except LLMError as e:
            logs.event("kb_rewrite_failed", level="WARNING", error_type=e.kind)
            return message
        query = " ".join(res.text.split()).strip(" \"'")
        if not query:
            return message
        if cache is not None:
            cache.execute("INSERT OR REPLACE INTO kb_rewrite_cache VALUES(?,?,?,?)",
                          (key, PROMPT_VERSION, model, query))
            cache.commit()
        return query
    finally:
        if cache is not None:
            cache.close()

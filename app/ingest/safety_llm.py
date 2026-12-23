"""Optional second pass over the keyword safety tag (upgrade U1, behind `--llm-safety`).

The keyword lexicon (safety.py) has recall ~1.0 but low precision: a passing "talk to your doctor about
medication" or "as effective as antidepressants" removes a harmless BA chunk. This pass re-reads ONLY chunks that
were flagged solely by the soft medication rules and clears those the small model judges harmless. Strong rules
(suicide, self-harm, overdose, ...) are never re-judged, and any LLM failure keeps the flag, so the pass can only
make the index larger, never let a strong-rule chunk through. Verdicts are cached on disk (one call per text).
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from pydantic import BaseModel

from .. import logs
from ..config import Settings
from ..llm import LLM, LLMError
from .safety import safety_rules

SOFT_RULES = frozenset({"medication", "antidepressant", "prescribe", "dosage", "pills"})
PROMPT_VERSION = "safety_soft@1"
MAX_OUTPUT_TOKENS = 40

SYSTEM_PROMPT = """You screen passages from psychotherapy manuals before they are used by a self-help \
Behavioral Activation chatbot. Answer risky=true ONLY if the passage gives clinical guidance about medication: \
which drug or dose to take, starting, stopping or changing a prescription, side effects management, or how a \
clinician should prescribe. Answer risky=false if medication is merely mentioned in passing (for example "talk to \
your doctor", "therapy works as well as antidepressants", a reference list, a metaphor such as "prescribe some \
fun") or not really discussed. Output JSON only."""

_DDL = "CREATE TABLE IF NOT EXISTS safety_llm_cache(key TEXT PRIMARY KEY, prompt_version TEXT, model TEXT, risky INTEGER)"


class _Verdict(BaseModel):
    risky: bool


def soft_only(rules: list[str]) -> bool:
    """True when the chunk was flagged, and only by soft (medication-type) rules."""
    return bool(rules) and set(rules) <= SOFT_RULES


def _cache_conn(settings: Settings) -> sqlite3.Connection:
    path = Path(settings.path(settings.eval_cache_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.execute(_DDL)
    return conn


def _key(model: str, text: str) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}|{model}|{' '.join(text.split())}".encode()).hexdigest()


def is_risky(llm: LLM, text: str, settings: Settings, cache: sqlite3.Connection | None = None) -> bool:
    """Small-model verdict for one soft-flagged passage. Any failure returns True (keep the flag)."""
    model = llm.model_for("small")
    key = _key(model, text)
    if cache is not None:
        row = cache.execute("SELECT risky FROM safety_llm_cache WHERE key=?", (key,)).fetchone()
        if row:
            return bool(row[0])
    try:
        res = llm.generate(step="safety_soft", tier="small", contents=text[:6000], system=SYSTEM_PROMPT,
                           schema=_Verdict, max_output_tokens=MAX_OUTPUT_TOKENS, thinking_level="minimal",
                           temperature=0.0, prompt_version=PROMPT_VERSION)
        risky = bool(res.parsed.risky)
    except (LLMError, AttributeError) as e:
        logs.event("safety_llm_failed", level="WARNING", error_type=getattr(e, "kind", type(e).__name__))
        return True
    if cache is not None:
        cache.execute("INSERT OR REPLACE INTO safety_llm_cache VALUES(?,?,?,?)", (key, PROMPT_VERSION, model, int(risky)))
        cache.commit()
    return risky


def text_flagged(text: str, llm: LLM | None, settings: Settings, cache: sqlite3.Connection | None = None) -> bool:
    """Final flag for a passage: lexicon, then (when `llm` is given) the soft-rule second opinion."""
    rules = safety_rules(text)
    if not rules:
        return False
    if llm is not None and soft_only(rules):
        return is_risky(llm, text, settings, cache)
    return True


def clear_soft_flags(records: list, llm: LLM, settings: Settings) -> int:
    """Unflag soft-only chunks the model judges harmless (mutates the records). Returns how many were cleared."""
    cache = _cache_conn(settings)
    cleared = 0
    try:
        for rec in records:
            if rec.safety_flag and soft_only(rec.rules) and not is_risky(llm, rec.chunk.text, settings, cache):
                rec.safety_flag = False
                cleared += 1
    finally:
        cache.close()
    logs.event("safety_llm_cleared", cleared=cleared)
    return cleared

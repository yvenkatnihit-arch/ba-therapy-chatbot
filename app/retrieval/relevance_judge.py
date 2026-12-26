"""LLM relevance judge for the "nothing found" decision (upgrade U6, behind a flag the caller owns).

Baseline: `nothing_found` when the best dense cosine is below BA_MIN_SCORE. Embedding cosines of this corpus sit
in a narrow band, so the threshold separates answerable from unanswerable queries poorly (see
docs/approaches-and-metrics.md, E7). This judge asks the small model one yes/no question over the top excerpts.
Costs one extra small-model call per turn, so call it only when you need the answer. Fails open: on any LLM error
it returns True (treat as answerable), because the composer still has to cite the excerpts it is given.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from pydantic import BaseModel

from .. import logs
from ..config import Settings
from ..llm import LLM, LLMError
from ..types import BAHit

PROMPT_VERSION = "ba_relevance@1"
MAX_OUTPUT_TOKENS = 40
EXCERPT_CHARS = 700

SYSTEM_PROMPT = """You check whether excerpts from Behavioral Activation (BA) guides can support an answer. \
You get a person's message and up to four numbered excerpts. Answer answers=true if at least one excerpt \
contains guidance that directly addresses what the person is asking about (the technique, or the situation they \
describe). Answer answers=false if the excerpts only discuss BA or low mood in general, or cover a different \
technique or population, so that any answer would have to go beyond them. Output JSON only."""

_DDL = "CREATE TABLE IF NOT EXISTS ba_relevance_cache(key TEXT PRIMARY KEY, prompt_version TEXT, model TEXT, answers INTEGER)"


class _Verdict(BaseModel):
    answers: bool


def _cache_conn(settings: Settings) -> sqlite3.Connection:
    path = Path(settings.path(settings.eval_cache_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.execute(_DDL)
    return conn


def _key(model: str, message: str, hits: list[BAHit]) -> str:
    raw = f"{PROMPT_VERSION}|{model}|{' '.join(message.split())}|" + ",".join(h.chunk_id for h in hits)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def judge_relevance(llm: LLM, message: str, hits: list[BAHit], settings: Settings, *,
                    use_cache: bool = True) -> bool:
    """True when the top excerpts can support an answer to `message`. No hits means False without a call."""
    if not hits:
        return False
    model = llm.model_for("small")
    key = _key(model, message, hits)
    cache = _cache_conn(settings) if use_cache else None
    try:
        if cache is not None:
            row = cache.execute("SELECT answers FROM ba_relevance_cache WHERE key=?", (key,)).fetchone()
            if row:
                return bool(row[0])
        body = "\n\n".join(f"[{i}] {h.text[:EXCERPT_CHARS]}" for i, h in enumerate(hits[:4], 1))
        try:
            res = llm.generate(step="ba_relevance", tier="small", contents=f"Message:\n{message}\n\nExcerpts:\n{body}",
                               system=SYSTEM_PROMPT, schema=_Verdict, max_output_tokens=MAX_OUTPUT_TOKENS,
                               thinking_level="minimal", temperature=0.0, prompt_version=PROMPT_VERSION)
            answers = bool(res.parsed.answers)
        except (LLMError, AttributeError) as e:
            logs.event("ba_relevance_failed", level="WARNING", error_type=getattr(e, "kind", type(e).__name__))
            return True
        if cache is not None:
            cache.execute("INSERT OR REPLACE INTO ba_relevance_cache VALUES(?,?,?,?)",
                          (key, PROMPT_VERSION, model, int(answers)))
            cache.commit()
        return answers
    finally:
        if cache is not None:
            cache.close()

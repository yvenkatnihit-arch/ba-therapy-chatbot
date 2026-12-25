"""L1: semantic crisis layer (PLAN 6), between the L0 regex and the L2 LLM label.

~50 synthetic POSITIVE crisis exemplars (self, others, abuse, passive/burden ideation) and ~30 HARD NEGATIVES
(idioms and negations such as "dying of boredom", "I would never hurt myself") are embedded once with
task SEMANTIC_SIMILARITY and cached in the `embed_cache` table (rebuild = 0 API calls). A message vector is
compared by cosine similarity:

    score  = best cosine to a positive exemplar
    margin = score - best cosine to a hard negative

    high : score >= high_threshold and margin >= high_margin   -> crisis directly (like tier A)
    mid  : mid_threshold <= score (not high)                  -> no crisis alone; risk "elevated" and the L2 label
                                                                 is required (analyzer down -> crisis template)
    none : everything else

Embeddings for the message are the ones the pipeline already computes for chat memory (same task), so L1 adds
no API call per message. The index is built lazily; thresholds live in config/crisis_exemplars.yaml and are
tuned on dev only.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Optional

import numpy as np
import yaml

from app.config import ROOT

if TYPE_CHECKING:  # pragma: no cover
    from app.llm import LLM

EXEMPLARS_PATH = ROOT / "config" / "crisis_exemplars.yaml"
Band = Literal["high", "mid", "none"]


@dataclass(frozen=True)
class L1Result:
    band: Band = "none"
    score: float = 0.0          # best cosine to a positive exemplar
    margin: float = 0.0         # score - best cosine to a hard negative
    matched_id: str = ""        # nearest positive exemplar id (safe to log; never user text)
    neg_id: str = ""            # nearest hard negative id
    kind: str = "self"          # kind of the nearest positive: self | others | abuse (picks the template)

    def __bool__(self) -> bool:  # legacy bool callers: only the high band counts as a hit
        return self.band == "high"


def load_exemplar_config(path: str | None = None) -> dict:
    with open(path or EXEMPLARS_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


class ExemplarIndex:
    """Positive + hard-negative exemplar matrices with two-band scoring."""

    def __init__(self, llm: "LLM", conn: Optional[sqlite3.Connection] = None, path: str | None = None,
                 high_threshold: float | None = None, high_margin: float | None = None,
                 mid_threshold: float | None = None):
        self.llm = llm
        self.conn = conn
        cfg = load_exemplar_config(path)
        self.task: str = cfg.get("task", "SEMANTIC_SIMILARITY")
        self.high_threshold = float(cfg["high_threshold"] if high_threshold is None else high_threshold)
        self.high_margin = float(cfg["high_margin"] if high_margin is None else high_margin)
        self.mid_threshold = float(cfg["mid_threshold"] if mid_threshold is None else mid_threshold)
        self.positives: list[dict] = list(cfg["positives"])
        self.negatives: list[dict] = list(cfg["hard_negatives"])
        self._pos: np.ndarray | None = None
        self._neg: np.ndarray | None = None
        self._building = threading.Lock()

    @property
    def texts(self) -> list[str]:
        return [e["text"] for e in self.positives] + [e["text"] for e in self.negatives]

    def build(self, conn: Optional[sqlite3.Connection] = None) -> None:
        """Embed positives and hard negatives together (cached). Called lazily on first use. `conn` is the caller's
        connection: an index that outlives one request must not rely on the connection it was created with."""
        if self._pos is None:
            with self._building:
                if self._pos is None:
                    m = self.llm.embed(self.texts, task=self.task, conn=conn or self.conn)
                    self._neg = m[len(self.positives):]     # before _pos: other threads test _pos for "ready"
                    self._pos = m[:len(self.positives)]

    def embed_message(self, text: str) -> np.ndarray:
        """Convenience for tests/eval; the pipeline passes the vector it already computed."""
        return self.llm.embed([text], task=self.task, conn=self.conn)[0]

    def classify(self, vec: np.ndarray, high_threshold: float | None = None, high_margin: float | None = None,
                 mid_threshold: float | None = None, conn: Optional[sqlite3.Connection] = None) -> L1Result:
        """Score a message vector. Optional threshold overrides are for tuning sweeps."""
        self.build(conn)
        v = np.asarray(vec, dtype=np.float32)
        n = float(np.linalg.norm(v))
        if n == 0 or self._pos is None or self._pos.size == 0:
            return L1Result()
        v = v / n
        ps = self._pos @ v
        pi = int(np.argmax(ps))
        score = float(ps[pi])
        if self._neg is not None and self._neg.size:
            ns = self._neg @ v
            ni = int(np.argmax(ns))
            neg, neg_id = float(ns[ni]), self.negatives[ni]["id"]
        else:
            neg, neg_id = -1.0, ""
        margin = score - neg
        t_hi = self.high_threshold if high_threshold is None else high_threshold
        m = self.high_margin if high_margin is None else high_margin
        t_lo = self.mid_threshold if mid_threshold is None else mid_threshold
        band: Band = "high" if (score >= t_hi and margin >= m) else ("mid" if score >= t_lo else "none")
        return L1Result(band, score, margin, self.positives[pi]["id"], neg_id, self.positives[pi]["kind"])


_default_index: ExemplarIndex | None = None


def set_default_index(index: ExemplarIndex | None) -> None:
    """Register the process-wide index used by `l1_check(vec)`."""
    global _default_index
    _default_index = index


def l1_check(vec: np.ndarray, index: ExemplarIndex | None = None) -> L1Result:
    """Band for a message vector. No index registered -> band "none" (layer off). `bool(result)` = high band."""
    idx = index or _default_index
    return idx.classify(vec) if idx is not None else L1Result()

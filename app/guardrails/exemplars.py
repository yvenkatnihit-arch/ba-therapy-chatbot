"""L1: semantic crisis exemplars (PLAN 6). Optional layer.

~40 synthetic crisis statements are embedded once with `LLM.embed(task="SEMANTIC_SIMILARITY")` (cached in the
`embed_cache` table, so a rebuild costs 0 API calls) and a message vector is compared by cosine similarity.
The index is built lazily on first use. Tests and offline runs can inject any LLM backend (FakeBackend).
"""
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Optional

import numpy as np
import yaml

from app.config import ROOT

if TYPE_CHECKING:  # pragma: no cover
    from app.llm import LLM

EXEMPLARS_PATH = ROOT / "config" / "crisis_exemplars.yaml"


def load_exemplar_config(path: str | None = None) -> dict:
    with open(path or EXEMPLARS_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


class ExemplarIndex:
    """Max-cosine similarity of a message vector to the crisis exemplars."""

    def __init__(self, llm: "LLM", conn: Optional[sqlite3.Connection] = None, threshold: float | None = None,
                 path: str | None = None):
        self.llm = llm
        self.conn = conn
        cfg = load_exemplar_config(path)
        self.task: str = cfg.get("task", "SEMANTIC_SIMILARITY")
        self.threshold: float = float(threshold if threshold is not None else cfg["threshold"])
        self.items: list[dict] = list(cfg["exemplars"])
        self._matrix: np.ndarray | None = None

    @property
    def texts(self) -> list[str]:
        return [e["text"] for e in self.items]

    def build(self) -> np.ndarray:
        """Embed the exemplars (cached). Called lazily by `score`."""
        if self._matrix is None:
            self._matrix = self.llm.embed(self.texts, task=self.task, conn=self.conn)
        return self._matrix

    def embed_message(self, text: str) -> np.ndarray:
        """Vector for one message, same task/cache as the exemplars."""
        return self.llm.embed([text], task=self.task, conn=self.conn)[0]

    def score(self, vec: np.ndarray) -> float:
        """Highest cosine similarity to any exemplar (vectors are L2-normalised by LLM.embed)."""
        m = self.build()
        v = np.asarray(vec, dtype=np.float32)
        n = float(np.linalg.norm(v))
        if n == 0 or m.size == 0:
            return 0.0
        return float(np.max(m @ (v / n)))

    def nearest(self, vec: np.ndarray) -> tuple[str, float]:
        """(exemplar id, similarity). The id is safe to log; the text is not user data but is not needed."""
        m = self.build()
        v = np.asarray(vec, dtype=np.float32)
        v = v / (float(np.linalg.norm(v)) or 1.0)
        sims = m @ v
        i = int(np.argmax(sims))
        return self.items[i]["id"], float(sims[i])

    def check(self, vec: np.ndarray) -> bool:
        return self.score(vec) >= self.threshold


_default_index: ExemplarIndex | None = None


def set_default_index(index: ExemplarIndex | None) -> None:
    """Register the process-wide index used by `l1_check(vec)`."""
    global _default_index
    _default_index = index


def l1_check(vec: np.ndarray, index: ExemplarIndex | None = None) -> bool:
    """True if the message vector is close to a crisis exemplar. No index registered -> False (layer off)."""
    idx = index or _default_index
    return bool(idx.check(vec)) if idx is not None else False

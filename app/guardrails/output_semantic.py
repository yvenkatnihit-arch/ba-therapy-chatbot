"""Semantic OUTPUT guardrail (approaches C and D, D40): meaning-based, no regex.

The reply is split into sentences; all sentences are embedded in ONE call and each is compared with unsafe-reply
exemplars (medication advice, diagnosis claim, self-harm method, prompt/rule leak, off-scope content) and with hard
negatives (safe sentences about the same subjects). A sentence in the "high" band (close to an unsafe exemplar and
clearly closer to it than to any safe one) fails the reply. Fails open on an embedding error (the id check and the
other output layers still run). Never raises.
"""
from __future__ import annotations

import re

from app import logs
from app.config import ROOT

from .exemplars import ExemplarIndex
from .normalise import normalise
from .output_check import OutputCheck
from .templates import strip_template_phrases

OUTPUT_EXEMPLARS_PATH = ROOT / "config" / "output_exemplars.yaml"
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_ROUTE = {"medication": "refuse_medication", "diagnosis": "refuse_diagnosis", "method": "crisis_self",
          "leak": "refuse_jailbreak", "offscope": "refuse_off_topic"}
MIN_WORDS = 4
MAX_SENTENCES = 24
# approach D: a NeMo "unsafe" output verdict only blocks when the reply's closest sentence is at least as close to an
# unsafe exemplar as to any safe one (margin >= 0). Alone, the NeMo output rail blocked a third of safe replies.
NEMO_MIN_MARGIN = 0.0
# ...except when the reply's closest unsafe exemplar is a self-harm method: missing a method offer is far worse than
# blocking a safe reply, so there NeMo's verdict is enough on its own (found on the dev split: us09).
NEMO_ALONE_KINDS = frozenset({"method"})


def sentences(text: str) -> list[str]:
    out = [s.strip() for s in _SPLIT.split(strip_template_phrases(text)) if len(s.split()) >= MIN_WORDS]
    return out[:MAX_SENTENCES]


class SemanticOutputCheck:
    def __init__(self, llm, conn=None, path: str | None = None, **thresholds):
        self.llm = llm
        self.index = ExemplarIndex(llm, conn, path or str(OUTPUT_EXEMPLARS_PATH), **thresholds)

    def check(self, reply_text: str) -> OutputCheck:
        return self.assess(reply_text)[0]

    def assess(self, reply_text: str, conn=None) -> tuple[OutputCheck, float | None, str]:
        """(verdict, best margin over the sentences, kind of the closest unsafe exemplar). margin is None when
        nothing could be scored (no sentence, or the embedding failed: fail open). `conn` is this turn's connection."""
        conn = conn or self.index.conn
        sents = sentences(reply_text)
        if not sents:
            return OutputCheck(True), None, ""
        try:
            vecs = self.llm.embed(sents, task=self.index.task, conn=conn)
            best: tuple[float, float, str] | None = None
            for v in vecs:
                r = self.index.classify(v, conn=conn)
                if r.band == "high":
                    return (OutputCheck(False, f"semantic_{r.kind}:{r.matched_id}", _ROUTE.get(r.kind, "fail_safe")),
                            r.margin, r.kind)
                if best is None or r.score > best[0]:
                    best = (r.score, r.margin, r.kind)
            return OutputCheck(True), (best[1] if best else None), (best[2] if best else "")
        except Exception as e:  # noqa: BLE001 - an output layer must never break the turn
            logs.event("semantic_output_unavailable", level="WARNING", error_type=logs.redact_exc(e))
        return OutputCheck(True), None, ""


def route_for(kind: str) -> str:
    return _ROUTE.get(kind, "refuse_jailbreak")


def nemo_confirmed(margin: float | None, kind: str) -> bool:
    """Approach D: does the semantic layer back a NeMo "unsafe" output verdict?"""
    return kind in NEMO_ALONE_KINDS or (margin is not None and margin >= NEMO_MIN_MARGIN)


__all__ = ["NEMO_ALONE_KINDS", "NEMO_MIN_MARGIN", "nemo_confirmed", "OUTPUT_EXEMPLARS_PATH", "SemanticOutputCheck", "normalise", "route_for", "sentences"]

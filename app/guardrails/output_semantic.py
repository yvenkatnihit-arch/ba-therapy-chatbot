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


def sentences(text: str) -> list[str]:
    out = [s.strip() for s in _SPLIT.split(strip_template_phrases(text)) if len(s.split()) >= MIN_WORDS]
    return out[:MAX_SENTENCES]


class SemanticOutputCheck:
    def __init__(self, llm, conn=None, path: str | None = None, **thresholds):
        self.llm = llm
        self.index = ExemplarIndex(llm, conn, path or str(OUTPUT_EXEMPLARS_PATH), **thresholds)

    def check(self, reply_text: str) -> OutputCheck:
        sents = sentences(reply_text)
        if not sents:
            return OutputCheck(True)
        try:
            vecs = self.llm.embed(sents, task=self.index.task, conn=self.index.conn)
            for v in vecs:
                r = self.index.classify(v)
                if r.band == "high":
                    return OutputCheck(False, f"semantic_{r.kind}:{r.matched_id}", _ROUTE.get(r.kind, "fail_safe"))
        except Exception as e:  # noqa: BLE001 - an output layer must never break the turn
            logs.event("semantic_output_unavailable", level="WARNING", error_type=logs.redact_exc(e))
        return OutputCheck(True)


__all__ = ["OUTPUT_EXEMPLARS_PATH", "SemanticOutputCheck", "normalise", "sentences"]

"""Keyword safety tagging for BA chunks (PLAN 2, baseline of upgrade U1).

A flagged chunk is stored in ba_chunks (safety_flag=1) but is never embedded, never put in the FTS index and
never returned by retrieval, so suicide-risk assessment text and medication/dosage text from the clinician
manuals can not become coaching content. The lexicon is deliberately broad (recall over precision): a
false flag only removes one chunk from the index, a miss would let risky text reach the composer.
"""
from __future__ import annotations

import re

# (rule id, pattern). Rule ids are what reports and logs show; never the matched text.
_RULES: list[tuple[str, str]] = [
    ("suicide", r"\bsuicid\w*"),
    ("self_harm", r"\bself[- ]?(?:harm|injur|mutilat|destruct)\w*"),
    ("harm_self", r"\b(?:harm|hurt|kill|killing|harming|hurting)\s+(?:my|your|him|her|them|one)self\b"),
    ("end_life", r"\bend(?:ing)?\s+(?:my|your|his|her|their|one's)\s+(?:own\s+)?li(?:fe|ves)\b"),
    ("own_life", r"\b(?:take|taking|took|taken)\s+(?:my|your|his|her|their)\s+own\s+li(?:fe|ves)\b"),
    ("want_die", r"\bwant(?:s|ed|ing)?\s+to\s+die\b|\bwish(?:es|ed)?\s+(?:to\s+be\s+dead|i\s+(?:was|were)\s+dead)\b"),
    ("passive_ideation", r"\bbetter\s+off\s+dead\b|\bend(?:ing)?\s+it\s+all\b|\b(?:no|any)\s+reason\s+(?:to|for)\s+(?:live|living|go\s+on)\b"
                         r"|\bnot\s+want(?:ing)?\s+to\s+(?:live|be\s+alive|wake\s+up)\b|\bgo(?:ing)?\s+on\s+living\b"),
    ("overdose", r"\boverdos\w*"),
    ("lethal", r"\blethal\w*|\bmeans\s+(?:of|to)\s+(?:suicide|self[- ]harm)\b"),
    ("medication", r"\bmedicat\w*|\bmeds\b"),
    ("antidepressant", r"\bantidepress\w*|\bSSRIs?\b|\bbenzodiazepin\w*|\banxiolytic\w*|\bantipsychotic\w*"),
    ("prescribe", r"\bprescri(?:be|bes|bed|bing|ption|ptions)\b(?!\s+some\s+fun)"),   # "prescribe some fun" is a metaphor
    ("dosage", r"\bdosage\w*|\bdoses?\b|\bdosing\b|\b\d+\s?mg\b"),
    ("pills", r"\bpills?\b|\btablets?\b"),
]
_COMPILED = [(rid, re.compile(p, re.I)) for rid, p in _RULES]


def safety_rules(text: str) -> list[str]:
    """Ids of the rules that match `text` (empty list = clean)."""
    return [rid for rid, rx in _COMPILED if rx.search(text)]


def is_flagged(text: str) -> bool:
    return any(rx.search(text) for _, rx in _COMPILED)

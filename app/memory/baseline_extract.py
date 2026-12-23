"""Timeboxed regex baseline fact extractor (PLAN 4.1, U7). Used only in eval, to show how much the analyzer's
structured `fact_ops` improves slot F1 and update accuracy.

Covers exactly three things: mood ratings ("mood 4/10"), plans with a day ("I will ... on Monday") and
"I value ...". It never updates or retracts anything (no fact-id handling) and never touches the LLM.
Output is the same FactOp contract the analyzer uses, so `apply_fact_ops` resolves dates and writes rows.
"""
from __future__ import annotations

import re
from datetime import date

from app.types import FactOp, FactRow

_DAY = (r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun"
        r"|tomorrow|tonight|today|next week|this weekend|in \d+ days|"
        r"\d{1,2}(?:st|nd|rd|th)? (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*)")
_WHEN = rf"(?:(?:on|this|next|for|by)\s+)?(?P<when>{_DAY})(?:\s+(?:morning|afternoon|evening|night))?"
_TRIGGER = (r"(?:i (?:have )?planned to|i plan to|i am planning to|i'm planning to|i will|i'll|i am going to|"
            r"i'm going to|i want to|i'd like to|i would like to|i intend to|i could|i can|maybe i could|maybe i will|"
            r"maybe i can|i'm meeting|i am meeting|i'm going|i am going)")
_NEGATION = re.compile(r"\b(?:didn't|did not|don't|do not|won't|can't|cannot|couldn't|cancel(?:led|ed)?|skipp?ed|"
                       r"not going|forget)\b")
_LEAD = re.compile(r"^(?:to |go for (?:a |an )?|go on (?:a |an )?|take (?:a |an )?|have (?:a |an )?|do (?:a |an )?|"
                   r"try (?:to )?|start |a |an |the )+")
_MOOD = re.compile(r"(?P<n>\d{1,2}(?:\.\d)?)\s*(?:/|out of)\s*10")
_MOOD_WORD = re.compile(r"\bmood\b[^.0-9]{0,25}?(?P<n>\d{1,2})\b(?!\s*(?:minutes?|mins?|hours?|days?))")
_VALUE = re.compile(r"\bi (?:really |truly |deeply )?value\s+(?P<v>[^.,;!?]+)", re.I)
_VALUE_CUT = re.compile(r"\s+(?:because|since|and|but|so|as|when|which)\b.*$", re.I)


def _clauses(text: str) -> list[str]:
    parts = re.split(r"[.!?;\n]+|,\s+(?:and|but|then)\s+|\s+(?:and then|but)\s+", text)
    return [p.strip() for p in parts if p and p.strip()]


def _clean_act(act: str) -> str:
    act = act.strip(" ,")
    act = re.sub(r"\b(?:maybe|just|really|also)\b", " ", act)
    act = re.sub(r"\s+", " ", act).strip()
    act = _LEAD.sub("", act).strip()
    act = re.sub(r"\s+(?:at|around|in the|after|before)\b.*$", "", act)
    return act.strip(" ,")


def _mood_ops(text: str) -> list[FactOp]:
    low = text.lower()
    if not re.search(r"\b(?:mood|feel|feeling|felt|rate|rating)\b", low):
        return []
    m = _MOOD.search(low) or _MOOD_WORD.search(low)
    if not m:
        return []
    val = float(m["n"])
    if not 0 <= val <= 10:
        return []
    when = next((w for w in ("yesterday", "last night", "this morning", "today") if w in low), None)
    return [FactOp(op="new", fact_type="mood_rating", numeric_value=val, when_text=when, confidence=0.8)]


def _plan_ops(text: str) -> list[FactOp]:
    ops: list[FactOp] = []
    for cl in _clauses(text.lower().replace("’", "'")):
        if _NEGATION.search(cl) or re.search(r"\bif\b", cl):
            continue
        m = re.search(rf"{_TRIGGER}\s+(?P<act>.+?)\s+{_WHEN}\b", cl) or \
            re.search(rf"{_WHEN},?\s+{_TRIGGER}\s+(?P<act>.+?)\s*$", cl)
        if not m:
            continue
        act = _clean_act(m["act"])
        if act:
            ops.append(FactOp(op="new", fact_type="planned_activity", value_text=act, when_text=m["when"],
                              confidence=0.8))
    return ops


def _value_ops(text: str) -> list[FactOp]:
    ops = []
    for m in _VALUE.finditer(text):
        v = _VALUE_CUT.sub("", m["v"]).strip()
        v = re.sub(r"^(?:the |a |an )", "", v)
        if v:
            ops.append(FactOp(op="new", fact_type="value", value_text=v, confidence=0.8))
    return ops


def extract(text: str, today: date, open_facts: list[FactRow] | tuple = ()) -> list[FactOp]:
    """`today` and `open_facts` are accepted for interface parity with the analyzer extractor; the rules ignore them."""
    return [*_mood_ops(text), *_plan_ops(text), *_value_ops(text)]

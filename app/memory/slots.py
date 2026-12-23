"""Slot keys: identify "the same thing" across repeats, updates and corrections (PLAN 4.1).

  activity:<normalised value>:<date>   planned/completed activity (same activity + same day = same slot)
  goal:<n>                             nth distinct goal (a repeated goal text reuses its slot)
  value:<normalised value>
  mood:<date>                          one mood rating per day (a second one that day is a correction)
  contact:<normalised value>           support contact
"""
from __future__ import annotations

import re
from datetime import date

_STOP = {
    "a", "an", "the", "my", "some", "our", "your", "to", "for", "go", "going", "goes", "take", "taking",
    "do", "doing", "have", "having", "get", "getting", "try", "trying", "of", "in", "on", "at", "short",
    "quick", "little", "small", "bit", "about", "around", "minute", "minutes", "min", "mins", "hour",
    "hours", "hr", "hrs", "and", "i", "ill", "will", "would", "like", "want", "also", "just", "maybe",
}


def _stem(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ing"):
        tok = tok[:-3]
        if len(tok) > 2 and tok[-1] == tok[-2] and tok[-1] not in "sl":
            tok = tok[:-1]
    elif len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    return tok


def normalise_value(text: str) -> str:
    """'a 15-minute walk' / 'Walking' / 'walk 20 mins' -> 'walk'. Durations, articles and filler are dropped."""
    toks = re.findall(r"[a-z0-9]+", text.lower())
    kept = [_stem(t) for t in toks if t not in _STOP and not t.isdigit()]
    if not kept:
        kept = [_stem(t) for t in toks if not t.isdigit()] or toks
    return " ".join(kept)


def _date_part(d: date | None) -> str:
    return d.isoformat() if d else "undated"


def activity_slot(value_text: str, event_date: date | None) -> str:
    return f"activity:{normalise_value(value_text)}:{_date_part(event_date)}"


def value_slot(value_text: str) -> str:
    return f"value:{normalise_value(value_text)}"


def mood_slot(d: date) -> str:
    return f"mood:{d.isoformat()}"


def contact_slot(value_text: str) -> str:
    return f"contact:{normalise_value(value_text)}"


def goal_slot(n: int) -> str:
    return f"goal:{n}"


def goal_number(slot_key: str) -> int:
    m = re.fullmatch(r"goal:(\d+)", slot_key)
    return int(m[1]) if m else 0


def value_signature(text: str) -> str:
    """Normalised value plus its numbers: '15-minute walk' == 'a 15 minute walk' != '20-minute walk'."""
    nums = ",".join(t for t in re.findall(r"[a-z0-9]+", text.lower()) if t.isdigit())
    return f"{normalise_value(text)}|{nums}"

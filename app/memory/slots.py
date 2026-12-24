"""Slot keys: identify "the same thing" across repeats, updates and corrections (PLAN 4.1).

  activity:<normalised value>:<date>   planned/completed activity (same activity + same day = same slot)
  goal:<n>                             nth distinct goal (a repeated goal text reuses its slot)
  value:<normalised value>
  mood:<date>                          one mood rating per day (a second one that day is a correction)
  contact:<normalised value>           support contact

The normalised value is a sorted set of content-word stems, so wording, tense and word order do not split one
thing into two slots (D56): "meeting Anita for lunch" == "lunch with Anita", "walked" == "walk", "gave my
brother a call" == "call brother". Keys are internal; the user always sees the text they wrote.
"""
from __future__ import annotations

import re
from datetime import date

_STOP = {
    "a", "an", "the", "my", "some", "our", "your", "to", "for", "go", "going", "goes", "take", "taking",
    "do", "doing", "have", "having", "get", "getting", "try", "trying", "of", "in", "on", "at", "short",
    "quick", "little", "small", "bit", "about", "around", "minute", "minutes", "min", "mins", "hour",
    "hours", "hr", "hrs", "and", "i", "ill", "will", "would", "like", "want", "also", "just", "maybe",
    # D56: light verbs and time words carry no identity (the date is its own part of an activity key)
    "with", "this", "that", "be", "give", "make", "meet", "come", "today", "tonight", "tomorrow", "morning",
    "evening", "afternoon", "night", "week", "weekend", "month", "daily", "day", "every", "each", "once",
    "twice", "again", "more", "next", "last",
}
# common irregular past forms -> base form (then the stop list applies: "went" -> "go" -> dropped)
_IRREGULAR = {"went": "go", "gone": "go", "met": "meet", "ran": "run", "swam": "swim", "ate": "eat",
              "made": "make", "saw": "see", "had": "have", "took": "take", "got": "get", "did": "do", "done": "do",
              "gave": "give", "rode": "ride", "wrote": "write", "came": "come", "sang": "sing", "drove": "drive",
              "spoke": "speak", "slept": "sleep", "bought": "buy", "taught": "teach", "read": "read"}
# kinship and relationship words: "my cousin Rohan" and "Rohan" are one support contact (only for contacts)
_RELATION = {"cousin", "neighbour", "neighbor", "friend", "best", "sister", "brother", "mum", "mom", "mother",
             "dad", "father", "aunt", "aunty", "auntie", "uncle", "colleague", "coworker", "partner", "wife",
             "husband", "daughter", "son", "grandma", "grandmother", "grandpa", "grandfather", "flatmate",
             "roommate"}


def _stem(tok: str) -> str:
    tok = _IRREGULAR.get(tok, tok)
    if len(tok) > 5 and tok.endswith("ing"):
        tok = tok[:-3]
        if len(tok) > 2 and tok[-1] == tok[-2] and tok[-1] not in "sl":
            tok = tok[:-1]
    elif len(tok) > 4 and tok.endswith("ied"):               # tried -> try, studied -> study
        tok = tok[:-3] + "y"
    elif len(tok) > 4 and tok.endswith("ed") and not tok.endswith("eed"):   # walked -> walk (need stays)
        tok = tok[:-2]
        if len(tok) > 2 and tok[-1] == tok[-2] and tok[-1] not in "sl":   # jogged -> jog
            tok = tok[:-1]
    elif len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    if len(tok) > 3 and tok.endswith("e") and not tok.endswith("ee"):    # dance/danced/dancing -> danc
        tok = tok[:-1]
    return tok


_STOP_STEMS = _STOP | {_stem(w) for w in _STOP}
_RELATION_STEMS = {_stem(r) for r in _RELATION}


def normalise_value(text: str, kind: str = "") -> str:
    """'a 15-minute walk' / 'Walking' / 'walked 20 mins' -> 'walk'. Durations, articles, filler, light verbs and
    time words are dropped; the stems are de-duplicated and sorted. kind="contact" also drops relationship
    words when a name remains ('my cousin Rohan' -> 'rohan', 'my sister' -> 'sister')."""
    toks = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if not t.isdigit()]
    kept = {s for t in toks if t not in _STOP and (s := _stem(t)) not in _STOP_STEMS}
    if kind == "contact" and kept - _RELATION_STEMS:
        kept -= _RELATION_STEMS
    if not kept:
        kept = {_stem(t) for t in toks} or set(re.findall(r"[a-z0-9]+", text.lower()))
    return " ".join(sorted(kept))


def _date_part(d: date | None) -> str:
    return d.isoformat() if d else "undated"


def activity_slot(value_text: str, event_date: date | None) -> str:
    return f"activity:{normalise_value(value_text)}:{_date_part(event_date)}"


def value_slot(value_text: str) -> str:
    return f"value:{normalise_value(value_text)}"


def mood_slot(d: date) -> str:
    return f"mood:{d.isoformat()}"


def contact_slot(value_text: str) -> str:
    return f"contact:{normalise_value(value_text, 'contact')}"


def goal_slot(n: int) -> str:
    return f"goal:{n}"


def goal_number(slot_key: str) -> int:
    m = re.fullmatch(r"goal:(\d+)", slot_key)
    return int(m[1]) if m else 0


def kind_for(fact_type: str) -> str:
    return "contact" if fact_type == "support_contact" else ""


def value_signature(text: str, kind: str = "") -> str:
    """Normalised value plus its numbers: '15-minute walk' == 'a 15 minute walk' != '20-minute walk'."""
    nums = ",".join(t for t in re.findall(r"[a-z0-9]+", text.lower()) if t.isdigit())
    return f"{normalise_value(text, kind)}|{nums}"


def renormalise_key(slot_key: str) -> str:
    """Re-key a hand-written or stored slot key with the current normaliser ('activity:lunch with anita:2026-12-11'
    -> 'activity:anita lunch:2026-12-11'). Mood and goal keys carry no text and are returned unchanged."""
    kind, _, rest = slot_key.partition(":")
    if kind == "activity":
        value, _, d = rest.rpartition(":")
        return f"activity:{normalise_value(value)}:{d}"
    if kind in ("value", "contact"):
        return f"{kind}:{normalise_value(rest, 'contact' if kind == 'contact' else '')}"
    return slot_key

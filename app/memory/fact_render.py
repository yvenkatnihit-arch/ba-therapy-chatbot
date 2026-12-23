"""Code-rendered fact lines (PLAN 4.1 "Quoting"). The composer references facts by ID; it never writes these."""
from __future__ import annotations

import re
from datetime import date

from app.types import FactRow

from .dates import short_date, weekday_name

_COUNTABLE = {"walk", "run", "jog", "call", "visit", "class", "session", "workout", "swim", "ride", "hike",
              "stretch", "chat", "meeting", "lunch", "dinner", "meal", "cycle", "game", "lesson", "break",
              "trip", "date"}
_STATUS_TAG = {
    "done": "you did it", "skipped": "you skipped it", "cancelled": "you cancelled it",
    "rescheduled": "you rescheduled it", "retracted": "you withdrew this",
}


def _article(value: str) -> str:
    v = value.strip()
    first = v.split()[0].lower() if v else ""
    if first in {"a", "an", "the", "my", "some", "your", "our"}:
        return v
    m = re.match(r"(\d+)", v)
    if m:
        n = int(m[1])
        vowel = n in (8, 11, 18) or (80 <= n <= 89 and len(m[1]) == 2)
        return f"{'an' if vowel else 'a'} {v}"
    words = re.findall(r"[a-z]+", v.lower())
    if words and (words[0] in _COUNTABLE or (len(words) > 1 and words[-1] in _COUNTABLE)):
        return f"{'an' if words[0][0] in 'aeiou' else 'a'} {v}"
    return v


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def _on(d: date, today: date) -> str:
    return f"{weekday_name(d)}, {short_date(d, with_year=d.year != today.year)}"


def fact_label_line(f: FactRow, today: date) -> str:
    """e.g. 'You planned a 15-minute walk for Monday, 14 Dec (noted 10 Dec)'."""
    noted = short_date(f.reported_at.date(), with_year=f.reported_at.year != today.year)
    tag = _STATUS_TAG.get(f.status)
    note = f"({tag}; noted {noted})" if tag and f.fact_type in {"planned_activity", "completed_activity",
                                                                  "goal"} else f"(noted {noted})"
    if f.status == "retracted":
        note = f"(you withdrew this; noted {noted})"
    d = f.event_date
    if f.fact_type == "planned_activity":
        when = f" for {_on(d, today)}" if d else ""
        core = f"You planned {_article(f.value_text)}{when}"
    elif f.fact_type == "completed_activity":
        verb = {"skipped": "skipped", "cancelled": "cancelled"}.get(f.status, "did")
        when = f" on {_on(d, today)}" if d else ""
        core = f"You {verb} {_article(f.value_text)}{when}"
        note = f"(noted {noted})"
    elif f.fact_type == "goal":
        core = f"Your goal: {f.value_text}"
    elif f.fact_type == "value":
        core = f"You value {f.value_text}"
    elif f.fact_type == "mood_rating":
        score = f"{_num(f.numeric_value)}/10" if f.numeric_value is not None else f.value_text
        when = f" on {_on(d, today)}" if d else ""
        core = f"You rated your mood {score}{when}"
    elif f.fact_type == "support_contact":
        core = f"You named {f.value_text} as someone you can turn to"
    else:
        core = f.value_text
    return f"{core} {note}"

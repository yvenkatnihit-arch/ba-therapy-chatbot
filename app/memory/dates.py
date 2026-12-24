"""Deterministic date resolution (PLAN 4.1). The LLM never outputs a date: it gives `when_text`, code resolves it.

Rules (also listed as README assumptions):
- A weekday name means the next occurrence strictly after today ("Monday" said on a Monday = next Monday).
- "this <weekday>" behaves like the bare name; "next <weekday>" is the occurrence in the next calendar
  week (Mon-Sun); "last <weekday>" is the most recent occurrence strictly before today.
- "next week" = next Monday. "this weekend" = the coming Saturday (today when it is already Sat/Sun).
- "15 Dec", "Dec 15", "15th December 2026", ISO "2026-12-15": year defaults to the one that puts the date
  closest to today.
- "2 days ago", "a week ago", "three weeks ago": counted back from today.
- "the 10th" (day of the month only): the most recent 10th up to today for past facts, else the next one from today.
- Spans ("earlier this week", "last weekend") have no single date: resolve_date returns None (the bot asks),
  resolve_time_range returns the span for recalling earlier chats.
- Anything else returns None, and the caller asks the user.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WD_ALIASES = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTH_ALIASES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
              "eight": 8, "nine": 9, "ten": 10}
_TIME_OF_DAY = r"(?:morning|afternoon|evening|night|noon|midday|lunchtime|after work|before work)"
_WD_RE = "|".join(sorted(_WD_ALIASES, key=len, reverse=True))
_MON_RE = "|".join(sorted(_MONTH_ALIASES, key=len, reverse=True))


# ---------------------------------------------------------------------------------- formatting helpers
def short_date(d: date, with_year: bool = False) -> str:
    """'14 Dec' (no zero padding, locale independent)."""
    s = f"{d.day} {MONTHS[d.month - 1]}"
    return f"{s} {d.year}" if with_year else s


def weekday_name(d: date) -> str:
    return WEEKDAYS[d.weekday()].capitalize()


def weekday_abbr(d: date) -> str:
    return weekday_name(d)[:3]


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _next_weekday(today: date, wd: int) -> date:
    """Next occurrence strictly after today."""
    delta = (wd - today.weekday()) % 7
    return today + timedelta(days=delta or 7)


def _prev_weekday(today: date, wd: int) -> date:
    """Most recent occurrence strictly before today."""
    delta = (today.weekday() - wd) % 7
    return today - timedelta(days=delta or 7)


def _norm(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[,.!?;]+", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _closest_year(day: int, month: int, today: date) -> date | None:
    cands = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            cands.append(date(y, month, day))
        except ValueError:
            continue
    return min(cands, key=lambda c: abs((c - today).days)) if cands else None


def _num(tok: str) -> int | None:
    return int(tok) if tok.isdigit() else _NUM_WORDS.get(tok)


# ---------------------------------------------------------------------------------- resolve_date
def resolve_date(when_text: str | None, today: date, *, past: bool = False) -> date | None:
    """Resolve a short time phrase to a date, or None when unsure (the caller asks the user).

    past=True (past-tense facts such as "I did it on Monday"): a bare/"this" weekday name means the most recent
    occurrence up to today (today's own weekday name is today) instead of the next one.
    """
    if not when_text or not when_text.strip():
        return None
    t = _norm(when_text)
    if t in {"this morning", "this afternoon", "this evening", "this noon", "later today", "tonight",
             "this lunchtime"}:
        return today
    if t in {"last night", "yesterday evening", "yesterday morning", "yesterday afternoon"}:
        return today - timedelta(days=1)
    t = re.sub(rf"\b(?:in the |at )?{_TIME_OF_DAY}\b", " ", t)       # "monday morning" -> "monday"
    t = re.sub(r"\bat \d{1,2}(?::\d{2})?\s*(?:am|pm)?\b", " ", t)    # "monday at 5pm" -> "monday"
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:on|by|for|until|till|this coming|coming)\s+", "", t)
    if not t:
        return None

    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None

    if t in {"today", "tonight", "this morning", "this afternoon", "this evening", "now", "later today"}:
        return today
    if t in {"tomorrow", "tmrw", "tomorrow morning", "tomorrow evening"}:
        return today + timedelta(days=1)
    if t in {"day after tomorrow", "the day after tomorrow"}:
        return today + timedelta(days=2)
    if t in {"yesterday", "last night"}:
        return today - timedelta(days=1)
    if t in {"day before yesterday", "the day before yesterday"}:
        return today - timedelta(days=2)
    if t in {"next week", "next wk"}:
        return monday_of(today) + timedelta(days=7)
    if t in {"this weekend", "the weekend", "weekend", "over the weekend"}:
        if past:              # a done activity "over the weekend": two possible days, so ask (never a future date)
            return None
        return today if today.weekday() >= 5 else _next_weekday(today, 5)
    if t == "next weekend":
        return monday_of(today) + timedelta(days=7 + 5)

    m = re.fullmatch(r"in (\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten) "
                     r"(day|days|week|weeks)", t)
    if m:
        n = _num(m[1])
        if n is not None:
            return today + timedelta(days=n * (7 if m[2].startswith("week") else 1))
    m = re.fullmatch(r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten) "
                     r"(day|days|week|weeks) (?:from now|later)", t)
    if m:
        n = _num(m[1])
        if n is not None:
            return today + timedelta(days=n * (7 if m[2].startswith("week") else 1))

    m = re.fullmatch(r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten) (day|days|week|weeks) ago", t)
    if m:
        n = _num(m[1])
        if n is not None:
            return today - timedelta(days=n * (7 if m[2].startswith("week") else 1))

    m = re.fullmatch(r"(?:the )?(\d{1,2})(?:st|nd|rd|th)(?: of (?:the |this |last )?month)?", t)
    if m:
        return _day_of_month(int(m[1]), today, past)

    m = re.fullmatch(rf"(this|next|last)? ?({_WD_RE})", t)
    if m:
        wd = _WD_ALIASES[m[2]]
        if m[1] == "last":
            return _prev_weekday(today, wd)
        if m[1] == "next":
            return monday_of(today) + timedelta(days=7 + wd)
        if past and wd == today.weekday():       # D56: "Thursday" said on a Thursday about a past fact is today,
            return today                         # as "the 10th" on the 10th is; "last Thursday" is a week back
        return _prev_weekday(today, wd) if past else _next_weekday(today, wd)

    m = re.fullmatch(rf"(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({_MON_RE})(?: (\d{{4}}))?", t)
    if m:
        return _day_month(int(m[1]), _MONTH_ALIASES[m[2]], m[3], today)
    m = re.fullmatch(rf"({_MON_RE}) (\d{{1,2}})(?:st|nd|rd|th)?(?: (\d{{4}}))?", t)
    if m:
        return _day_month(int(m[2]), _MONTH_ALIASES[m[1]], m[3], today)
    return None


def _day_of_month(day: int, today: date, past: bool) -> date | None:
    """'the 10th': the most recent such day up to today (past) or the next one from today (plans)."""
    if not 1 <= day <= 31:
        return None
    y, mth = today.year, today.month
    for _ in range(13):                       # walk month by month; skips months without that day (31st)
        try:
            d = date(y, mth, day)
        except ValueError:
            d = None
        if d and ((past and d <= today) or (not past and d >= today)):
            return d
        y, mth = (y, mth - 1) if past else (y, mth + 1)
        if mth == 0:
            y, mth = y - 1, 12
        if mth == 13:
            y, mth = y + 1, 1
    return None


def _day_month(day: int, month: int, year: str | None, today: date) -> date | None:
    if year:
        try:
            return date(int(year), month, day)
        except ValueError:
            return None
    return _closest_year(day, month, today)


# ---------------------------------------------------------------------------------- time ranges (past)
def resolve_time_range(time_ref: str | None, today: date) -> tuple[date, date] | None:
    """Past-looking phrase from the analyzer's `time_ref` -> inclusive (start, end), or None."""
    if not time_ref or not time_ref.strip():
        return None
    t = _norm(time_ref)
    t = re.sub(r"^(?:on|from|during|in)\s+", "", t)
    this_mon = monday_of(today)
    if t in {"last week", "previous week", "the week before", "last wk"}:
        return this_mon - timedelta(days=7), this_mon - timedelta(days=1)
    if t == "this week":
        return this_mon, today
    if t in {"today", "earlier today"}:
        return today, today
    if t in {"yesterday", "last night"}:
        d = today - timedelta(days=1)
        return d, d
    if t in {"last month", "previous month"}:
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if t == "this month":
        return today.replace(day=1), today
    if t in {"a few days ago", "recently", "the other day"}:
        return today - timedelta(days=7), today
    if t in {"earlier this week", "earlier in the week", "this past week"}:
        if t == "this past week":
            return today - timedelta(days=7), today
        return (this_mon, today - timedelta(days=1)) if today > this_mon else None
    if t in {"last weekend", "the weekend", "over the weekend", "at the weekend", "the past weekend"}:
        sat = this_mon - timedelta(days=2)         # the weekend before this Monday
        return sat, sat + timedelta(days=1)
    m = re.fullmatch(r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten) (day|days|week|weeks) ago", t)
    if m:
        n = _num(m[1])
        if n is not None:
            d = today - timedelta(days=n * (7 if m[2].startswith("week") else 1))
            return d, d
    m = re.fullmatch(rf"(?:last |this past |past )?({_WD_RE})", t)
    if m:
        d = _prev_weekday(today, _WD_ALIASES[m[1]])
        return d, d
    d = resolve_date(t, today, past=True)          # a recall phrase looks back ("the 10th" = the last 10th)
    return (d, d) if d else None


# ---------------------------------------------------------------------------------- relative_phrase
def relative_phrase(d: date, today: date) -> str:
    """Calendar-rule phrase used by the bot ("last week you said ..."). Deterministic.

    today / yesterday / tomorrow; "N days ago" earlier in the current Mon-Sun week; "last week" anywhere in the
    previous Mon-Sun week; otherwise "on Thu 10 Dec" (with the year when it is not the current year).
    """
    delta = (today - d).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "yesterday"
    if delta == -1:
        return "tomorrow"
    this_mon = monday_of(today)
    if this_mon <= d < today:
        return f"{delta} days ago"
    if this_mon - timedelta(days=7) <= d < this_mon:
        return "last week"
    return f"on {weekday_abbr(d)} {short_date(d, with_year=d.year != today.year)}"


def history_day(created_at: str | datetime, today: date) -> str:
    """Day label for a recent turn that was written on an EARLIER day (a continued old chat, D53), e.g.
    "Thu 10 Dec, last week"; "" for today's turns, so a normal chat's prompt does not change. Code-made, so the
    model can tell that a "tomorrow" in that turn meant the day after it was written."""
    d = (created_at if isinstance(created_at, datetime) else datetime.fromisoformat(created_at)).date()
    if d >= today:
        return ""
    rel = relative_phrase(d, today)
    day = f"{weekday_abbr(d)} {short_date(d, with_year=d.year != today.year)}"
    return day if rel.startswith("on ") else f"{day}, {rel}"

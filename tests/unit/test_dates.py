from datetime import date, timedelta

import pytest

from app.memory.dates import relative_phrase, resolve_date, resolve_time_range

THU = date(2026, 12, 10)
WD = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def test_anchor_weekday_is_thursday():
    assert THU.weekday() == 3


def test_monday_on_thursday_is_14_dec():
    assert resolve_date("Monday", THU) == date(2026, 12, 14)


@pytest.mark.parametrize("offset", range(14))  # every "today" across two weeks
@pytest.mark.parametrize("wd", range(7))
def test_weekday_is_next_occurrence_strictly_after_today(offset, wd):
    today = date(2026, 12, 7) + timedelta(days=offset)         # 7 Dec 2026 is a Monday
    got = resolve_date(WD[wd], today)
    assert got.weekday() == wd and 1 <= (got - today).days <= 7


def test_monday_said_on_monday_is_next_monday():
    assert resolve_date("Monday", date(2026, 12, 14)) == date(2026, 12, 21)


@pytest.mark.parametrize("text,expected", [
    ("today", date(2026, 12, 10)), ("tonight", date(2026, 12, 10)), ("this evening", date(2026, 12, 10)),
    ("tomorrow", date(2026, 12, 11)), ("Tomorrow morning", date(2026, 12, 11)),
    ("day after tomorrow", date(2026, 12, 12)), ("yesterday", date(2026, 12, 9)),
    ("next week", date(2026, 12, 14)), ("in 3 days", date(2026, 12, 13)), ("in two days", date(2026, 12, 12)),
    ("in a week", date(2026, 12, 17)), ("in 2 weeks", date(2026, 12, 24)),
    ("this weekend", date(2026, 12, 12)), ("next weekend", date(2026, 12, 19)),
    ("on Monday", date(2026, 12, 14)), ("Monday morning", date(2026, 12, 14)), ("mon", date(2026, 12, 14)),
    ("this Friday", date(2026, 12, 11)), ("next Friday", date(2026, 12, 18)),
    ("next Monday", date(2026, 12, 14)), ("last Monday", date(2026, 12, 7)),
    ("Monday at 5pm", date(2026, 12, 14)),
    ("15 Dec", date(2026, 12, 15)), ("Dec 15", date(2026, 12, 15)), ("15th December", date(2026, 12, 15)),
    ("December 15th, 2026", date(2026, 12, 15)), ("2026-12-15", date(2026, 12, 15)),
    ("1 Jan", date(2027, 1, 1)), ("20 Nov", date(2026, 11, 20)),
])
def test_phrases(text, expected):
    assert resolve_date(text, THU) == expected


def test_this_weekend_when_already_weekend():
    assert resolve_date("this weekend", date(2026, 12, 12)) == date(2026, 12, 12)
    assert resolve_date("this weekend", date(2026, 12, 13)) == date(2026, 12, 13)


def test_next_week_from_a_sunday_is_the_following_day():
    assert resolve_date("next week", date(2026, 12, 13)) == date(2026, 12, 14)


@pytest.mark.parametrize("text", [None, "", "  ", "sometime", "soon", "whenever", "31 Feb", "the 5th", "Monday or Tuesday",
                                  "next month"])
def test_unsure_returns_none(text):
    assert resolve_date(text, THU) is None


def test_past_flag_makes_bare_weekday_mean_last_occurrence():
    assert resolve_date("Monday", THU, past=True) == date(2026, 12, 7)
    assert resolve_date("Thursday", THU, past=True) == date(2026, 12, 3)
    assert resolve_date("tomorrow", THU, past=True) == date(2026, 12, 11)


def test_relative_phrase_scenario():
    d10, today17 = date(2026, 12, 10), date(2026, 12, 17)
    assert relative_phrase(d10, today17) == "last week"
    assert relative_phrase(d10, d10) == "today"
    assert relative_phrase(date(2026, 12, 9), d10) == "yesterday"
    assert relative_phrase(date(2026, 12, 14), d10) == "on Mon 14 Dec"      # future date: plain label


def test_relative_phrase_week_boundaries():
    today = date(2026, 12, 17)                                    # Thursday; week = 14..20 Dec
    assert relative_phrase(date(2026, 12, 15), today) == "2 days ago"
    assert relative_phrase(date(2026, 12, 14), today) == "3 days ago"
    assert relative_phrase(date(2026, 12, 13), today) == "last week"   # Sunday of the previous week
    assert relative_phrase(date(2026, 12, 7), today) == "last week"    # Monday of the previous week
    assert relative_phrase(date(2026, 12, 6), today) == "on Sun 6 Dec"
    assert relative_phrase(date(2025, 12, 17), today) == "on Wed 17 Dec 2025"


def test_relative_phrase_is_pure():
    assert relative_phrase(date(2026, 12, 1), THU) == relative_phrase(date(2026, 12, 1), THU)


def test_time_ranges():
    today = date(2026, 12, 17)
    assert resolve_time_range("last week", today) == (date(2026, 12, 7), date(2026, 12, 13))
    assert resolve_time_range("yesterday", today) == (date(2026, 12, 16),) * 2
    assert resolve_time_range("on Thursday", today) == (date(2026, 12, 10),) * 2     # strictly before today
    assert resolve_time_range("last month", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert resolve_time_range("3 days ago", today) == (date(2026, 12, 14),) * 2
    assert resolve_time_range("blue", today) is None and resolve_time_range(None, today) is None

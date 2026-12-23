"""Single app clock. Every timestamp in the app goes through here (PLAN 4.3).

If an override date is set, `now()` returns that date at the real time of day
plus any manual offset, so timestamps stay monotonic within a session.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta


class Clock:
    def __init__(self, override_date: str | date | None = None):
        self._override: date | None = None
        self._offset = timedelta(0)
        if override_date:
            self.set_date(override_date)

    def set_date(self, d: str | date | None) -> None:
        if not d:
            self._override = None
        else:
            self._override = d if isinstance(d, date) else date.fromisoformat(str(d))
        self._offset = timedelta(0)

    def advance(self, **kwargs: float) -> None:
        """Move the clock forward (tests: simulate a 40-minute gap)."""
        self._offset += timedelta(**kwargs)

    def now(self) -> datetime:
        real = datetime.now().replace(microsecond=0)
        if self._override is None:
            return real + self._offset
        base = datetime.combine(self._override, real.time())
        return base + self._offset

    def today(self) -> date:
        return self.now().date()

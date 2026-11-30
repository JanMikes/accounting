from __future__ import annotations

from datetime import date, datetime


class SystemClock:
    def today(self) -> date:
        return date.today()

    def now(self) -> datetime:
        return datetime.now().astimezone().replace(microsecond=0)


class FixedClock:
    """Deterministic clock for tests and reproducible runs."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def today(self) -> date:
        return self._now.date()

    def now(self) -> datetime:
        return self._now

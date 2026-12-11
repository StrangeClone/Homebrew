"""Fantasy calendars (``settings/<setting>/<setting>.calendar.json``) and in-game time.

The date math used to live inside the calendar MCP server; it is here so that resting or studying
a spell can move the clock in the same step.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .errors import InvalidAction

MINUTES_PER_DAY = 24 * 60


class Calendar:
    def __init__(self, data: dict):
        self.data = data
        self.months: list[str] = list(data["months"])
        self.month_len: dict[str, int] = dict(data["month_len"])
        self.weekdays: list[str] = list(data["weekdays"])
        self.first_day: int = int(data.get("first_day", 0))

    @classmethod
    def load(cls, settings_dir: str | Path, setting: str) -> "Calendar":
        folder = Path(settings_dir) / setting
        path = folder / f"{setting}.calendar.json"
        if not path.is_file():
            matches = list(folder.glob("*.calendar.json")) if folder.is_dir() else []
            if not matches:
                raise InvalidAction(f"no calendar file for setting '{setting}' (expected {path})")
            path = matches[0]
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @property
    def year_len(self) -> int:
        return sum(self.month_len[m] for m in self.months)

    def month_index(self, month: int | str) -> int:
        """1-based month number from a number or a (case-insensitive) name."""
        if isinstance(month, int):
            if not 1 <= month <= len(self.months):
                raise InvalidAction(f"there is no month {month}; this calendar has {len(self.months)}")
            return month
        for i, name in enumerate(self.months, 1):
            if name.lower() == str(month).strip().lower():
                return i
        raise InvalidAction(f"unknown month '{month}'; months are {', '.join(self.months)}")

    def days_before(self, month: int) -> int:
        return sum(self.month_len[m] for m in self.months[: month - 1])

    def weekday(self, t: "GameTime") -> str:
        days = t.year * self.year_len + self.days_before(t.month) + t.day - 1
        return self.weekdays[(self.first_day + days) % len(self.weekdays)]


@dataclass(frozen=True)
class GameTime:
    year: int
    month: int
    day: int
    minute: int = 0  # minutes since midnight

    @classmethod
    def from_dict(cls, data: dict) -> "GameTime":
        return cls(int(data["year"]), int(data["month"]), int(data["day"]), int(data.get("minute", 0)))

    def to_dict(self) -> dict:
        return {"year": self.year, "month": self.month, "day": self.day, "minute": self.minute}

    @classmethod
    def create(cls, calendar: Calendar, year: int, month: int | str, day: int, hour: int = 0,
               minute: int = 0) -> "GameTime":
        m = calendar.month_index(month)
        length = calendar.month_len[calendar.months[m - 1]]
        if not 1 <= day <= length:
            raise InvalidAction(f"{calendar.months[m - 1]} has {length} days")
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise InvalidAction("hour must be 0-23 and minute 0-59")
        return cls(year, m, day, hour * 60 + minute)

    def absolute_minutes(self, calendar: Calendar) -> int:
        days = self.year * calendar.year_len + calendar.days_before(self.month) + self.day - 1
        return days * MINUTES_PER_DAY + self.minute

    @classmethod
    def from_absolute(cls, calendar: Calendar, minutes: int) -> "GameTime":
        days, minute = divmod(minutes, MINUTES_PER_DAY)
        year, day_of_year = divmod(days, calendar.year_len)
        month = 1
        for name in calendar.months:
            if day_of_year < calendar.month_len[name]:
                break
            day_of_year -= calendar.month_len[name]
            month += 1
        return cls(year, month, day_of_year + 1, minute)

    def advance(self, calendar: Calendar, minutes: int = 0, hours: int = 0, days: int = 0, months: int = 0,
                years: int = 0) -> "GameTime":
        """Adds time. Months and years move the date by calendar units, keeping the day where possible."""
        t = self
        if months or years:
            total = t.month - 1 + months
            year = t.year + years + total // len(calendar.months)
            month = total % len(calendar.months) + 1
            day = min(t.day, calendar.month_len[calendar.months[month - 1]])
            t = GameTime(year, month, day, t.minute)
        delta = minutes + 60 * hours + MINUTES_PER_DAY * days
        return GameTime.from_absolute(calendar, t.absolute_minutes(calendar) + delta)

    def format(self, calendar: Calendar) -> str:
        return (f"{self.minute // 60:02d}:{self.minute % 60:02d} of {calendar.weekday(self)} {self.day} of "
                f"{calendar.months[self.month - 1]} {self.year}")

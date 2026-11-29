"""Free appointment slots from engineers' weekly hours, time off and bookings.

Pure functions: no database, no clock. All arithmetic is done in UTC, so a job that
crosses a clock change keeps its real length; weekly hours are read as local wall-clock
times of the business's timezone.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class Interval:
    start: datetime  # timezone-aware
    end: datetime

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return self.start < end and start < self.end


@dataclass(frozen=True, slots=True)
class WeeklyWindow:
    weekday: int  # 0 = Monday
    starts_at: time
    ends_at: time


@dataclass(frozen=True, slots=True)
class EngineerSchedule:
    engineer_id: uuid.UUID
    weekly: tuple[WeeklyWindow, ...]
    busy: tuple[Interval, ...] = ()  # bookings and time off


@dataclass(frozen=True, slots=True)
class Slot:
    start: datetime  # UTC
    end: datetime
    engineer_ids: tuple[uuid.UUID, ...] = field(default=())


def _local(day: date, at: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, at, tzinfo=tz).astimezone(UTC)


def free_slots(
    engineers: Iterable[EngineerSchedule],
    *,
    duration: timedelta,
    tz: str,
    earliest: datetime,
    latest: datetime,
    step: timedelta = timedelta(minutes=30),
) -> list[Slot]:
    """Every start time (on ``step`` from each window's opening) at which at least one
    engineer is working for the whole job and has nothing else booked."""
    zone = ZoneInfo(tz)
    earliest, latest = earliest.astimezone(UTC), latest.astimezone(UTC)
    free: dict[datetime, list[uuid.UUID]] = defaultdict(list)
    first_day = earliest.astimezone(zone).date()
    last_day = latest.astimezone(zone).date()
    for engineer in engineers:
        day = first_day
        while day <= last_day:
            for window in engineer.weekly:
                if window.weekday != day.weekday():
                    continue
                start = _local(day, window.starts_at, zone)
                close = _local(day, window.ends_at, zone)
                while start + duration <= close:
                    end = start + duration
                    if (
                        start >= earliest
                        and end <= latest
                        and not any(b.overlaps(start, end) for b in engineer.busy)
                    ):
                        free[start].append(engineer.engineer_id)
                    start += step
            day += timedelta(days=1)
    return [
        Slot(start, start + duration, tuple(dict.fromkeys(ids)))
        for start, ids in sorted(free.items())
    ]


class PartOfDay(StrEnum):
    ANY = "any"
    MORNING = "morning"  # before 12:00
    AFTERNOON = "afternoon"  # 12:00 to 17:00
    EVENING = "evening"  # from 17:00


def _in_part(local: datetime, part: PartOfDay) -> bool:
    hour = local.hour
    return {
        PartOfDay.ANY: True,
        PartOfDay.MORNING: hour < 12,
        PartOfDay.AFTERNOON: 12 <= hour < 17,
        PartOfDay.EVENING: hour >= 17,
    }[part]


def pick_options(
    slots: list[Slot],
    *,
    tz: str,
    preferred_day: date | None = None,
    part: PartOfDay = PartOfDay.ANY,
    max_options: int = 4,
    per_day: int = 2,
    spread: timedelta = timedelta(hours=3),
) -> list[Slot]:
    """A short, varied list to read out: earliest days first (from the preferred day if
    given), at most ``per_day`` per day, and those spread apart (e.g. 9:00 and 13:00)."""
    zone = ZoneInfo(tz)
    by_day: dict[date, list[Slot]] = defaultdict(list)
    for slot in slots:
        local = slot.start.astimezone(zone)
        if _in_part(local, part) and (preferred_day is None or local.date() >= preferred_day):
            by_day[local.date()].append(slot)
    chosen: list[Slot] = []
    for day in sorted(by_day):
        taken: list[Slot] = []
        for slot in by_day[day]:
            if len(taken) == per_day:
                break
            if not taken or slot.start - taken[-1].start >= spread:
                taken.append(slot)
        chosen.extend(taken)
        if len(chosen) >= max_options:
            break
    return chosen[:max_options]


def describe(slot_start: datetime, tz: str) -> str:
    """'Tuesday 2 December at 9am' / '... at 1:30pm' (UK style, for speaking)."""
    local = slot_start.astimezone(ZoneInfo(tz))
    hour = local.hour % 12 or 12
    clock = f"{hour}{local:%p}".lower() if local.minute == 0 else f"{hour}:{local:%M%p}".lower()
    return f"{local:%A} {local.day} {local:%B} at {clock}"

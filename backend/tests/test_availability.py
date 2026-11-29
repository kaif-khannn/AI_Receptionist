"""Availability engine: pure scheduling rules (no database)."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.scheduling.availability import (
    EngineerSchedule,
    Interval,
    PartOfDay,
    Slot,
    WeeklyWindow,
    describe,
    free_slots,
    pick_options,
)

TZ = "Europe/London"
LONDON = ZoneInfo(TZ)
ALICE, BOB = uuid.UUID(int=1), uuid.UUID(int=2)
HOUR = timedelta(hours=1)
# Monday 7 December 2026 (GMT, no clock change).
MONDAY = date(2026, 12, 7)


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=LONDON)


def weekdays(start: int, end: int) -> tuple[WeeklyWindow, ...]:
    return tuple(WeeklyWindow(d, time(start), time(end)) for d in range(5))


def starts(slots: list[Slot]) -> list[str]:
    return [s.start.astimezone(LONDON).strftime("%a %H:%M") for s in slots]


def one_day(engineers: list[EngineerSchedule], duration: timedelta = HOUR) -> list[Slot]:
    return free_slots(
        engineers, duration=duration, tz=TZ, earliest=at(MONDAY, 0), latest=at(MONDAY, 23)
    )


def test_slots_fill_the_working_window_on_the_half_hour() -> None:
    slots = one_day([EngineerSchedule(ALICE, weekdays(9, 12))])
    assert starts(slots) == ["Mon 09:00", "Mon 09:30", "Mon 10:00", "Mon 10:30", "Mon 11:00"]
    assert all(s.end - s.start == HOUR for s in slots)


def test_long_jobs_must_fit_inside_the_window() -> None:
    slots = one_day([EngineerSchedule(ALICE, weekdays(9, 12))], duration=timedelta(hours=3))
    assert starts(slots) == ["Mon 09:00"]
    assert one_day([EngineerSchedule(ALICE, weekdays(9, 11))], duration=3 * HOUR) == []


def test_bookings_and_time_off_block_overlapping_slots_only() -> None:
    busy = (
        Interval(at(MONDAY, 10), at(MONDAY, 11)),  # a booking
        Interval(at(MONDAY, 14), at(MONDAY, 17)),  # afternoon off
    )
    slots = one_day([EngineerSchedule(ALICE, weekdays(9, 17), busy)])
    assert starts(slots) == [
        "Mon 09:00",  # ends 10:00, touching the booking is fine
        "Mon 11:00",
        "Mon 11:30",
        "Mon 12:00",
        "Mon 12:30",
        "Mon 13:00",  # ends 14:00, touching the time off is fine
    ]


def test_slots_list_every_free_engineer() -> None:
    alice = EngineerSchedule(ALICE, weekdays(9, 11))
    bob = EngineerSchedule(BOB, weekdays(10, 12), (Interval(at(MONDAY, 10), at(MONDAY, 11)),))
    slots = one_day([alice, bob])
    assert {starts([s])[0]: s.engineer_ids for s in slots} == {
        "Mon 09:00": (ALICE,),
        "Mon 09:30": (ALICE,),
        "Mon 10:00": (ALICE,),
        "Mon 11:00": (BOB,),
    }


def test_weekends_and_notice_period_respected() -> None:
    slots = free_slots(
        [EngineerSchedule(ALICE, weekdays(9, 10))],
        duration=HOUR,
        tz=TZ,
        earliest=at(MONDAY, 9, 1),  # just missed Monday's only slot
        latest=at(MONDAY + timedelta(days=7), 23),
    )
    assert starts(slots) == ["Tue 09:00", "Wed 09:00", "Thu 09:00", "Fri 09:00", "Mon 09:00"]


def test_clock_change_keeps_local_hours_and_real_length() -> None:
    # Sunday 29 March 2026: clocks go forward at 01:00 GMT. Sunday hours 09:00-11:00.
    sunday = date(2026, 3, 29)
    engineer = EngineerSchedule(ALICE, (WeeklyWindow(6, time(9), time(11)),))
    slots = free_slots(
        [engineer], duration=HOUR, tz=TZ, earliest=at(sunday, 0), latest=at(sunday, 23)
    )
    assert starts(slots) == ["Sun 09:00", "Sun 09:30", "Sun 10:00"]
    assert slots[0].start == datetime(2026, 3, 29, 8, 0, tzinfo=UTC)  # 09:00 BST
    assert all(s.end - s.start == HOUR for s in slots)


def test_options_are_few_varied_and_from_the_preferred_day() -> None:
    slots = free_slots(
        [EngineerSchedule(ALICE, weekdays(8, 17))],
        duration=HOUR,
        tz=TZ,
        earliest=at(MONDAY, 0),
        latest=at(MONDAY + timedelta(days=4), 23),
    )
    assert starts(pick_options(slots, tz=TZ)) == [
        "Mon 08:00",
        "Mon 11:00",  # spread at least 3 h from the first
        "Tue 08:00",
        "Tue 11:00",
    ]
    wednesday = MONDAY + timedelta(days=2)
    assert starts(pick_options(slots, tz=TZ, preferred_day=wednesday, max_options=2)) == [
        "Wed 08:00",
        "Wed 11:00",
    ]
    afternoons = pick_options(slots, tz=TZ, part=PartOfDay.AFTERNOON, max_options=3)
    assert starts(afternoons) == ["Mon 12:00", "Mon 15:00", "Tue 12:00"]


def test_describe_for_speech() -> None:
    assert describe(at(MONDAY, 9), TZ) == "Monday 7 December at 9am"
    assert describe(at(MONDAY, 13, 30), TZ) == "Monday 7 December at 1:30pm"
    assert describe(at(MONDAY, 12), TZ) == "Monday 7 December at 12pm"

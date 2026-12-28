import zoneinfo
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from merge_carlo.simulation.calendars import (
    DutyCalendar,
    LocalAbsence,
    UTCInterval,
    WeeklySchedule,
    WeeklyTime,
    WeeklyWindow,
    _local_to_utc,
    materialize_run_bounds,
    time_zone,
)


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


@pytest.mark.unit
@pytest.mark.parametrize("end", ["9999-12-31T00:00", "9999-12-31T22:00"])
def test_max_date_overnight_window_after_exclusive_end_is_excluded(end: str) -> None:
    calendar = DutyCalendar("UTC", (WeeklyWindow("Friday night", 4, time(22), time(3)),))
    assert calendar.materialize(UTCInterval(utc("9999-12-30T00:00"), utc(end))) == ()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("start", "expected"),
    [
        ("2026-03-22", [("2026-03-22T08:00", "2026-03-22T16:00"), ("2026-03-29T07:00", "2026-03-29T15:00")]),
        ("2026-10-18", [("2026-10-18T07:00", "2026-10-18T15:00"), ("2026-10-25T08:00", "2026-10-25T16:00")]),
    ],
)
def test_weekly_windows_keep_local_hours_across_dst(start: str, expected: list[tuple[str, str]]) -> None:
    bounds = materialize_run_bounds(datetime.fromisoformat(start), "Europe/Berlin", horizon_days=8)
    calendar = DutyCalendar("Europe/Berlin", (WeeklyWindow("Sunday", 6, time(9), time(17)),))

    assert calendar.materialize(bounds.observation) == tuple(UTCInterval(utc(a), utc(b)) for a, b in expected)


@pytest.mark.unit
def test_local_to_utc_returns_a_canonical_utc_datetime() -> None:
    result = _local_to_utc(datetime(2026, 1, 1, 9), ZoneInfo("America/New_York"))

    assert result == datetime(2026, 1, 1, 14, tzinfo=UTC)
    assert result.tzinfo is UTC


@pytest.mark.unit
def test_intervals_are_normalized_to_utc_not_the_host_timezone(pin_host_timezone: Callable[[str], None]) -> None:
    pin_host_timezone("Europe/Berlin")
    absence = LocalAbsence(
        datetime.fromisoformat("2026-06-01T09:00+02:00"), datetime.fromisoformat("2026-06-01T10:00+02:00")
    )

    interval = absence.materialize("America/New_York")

    assert interval == UTCInterval(utc("2026-06-01T07:00"), utc("2026-06-01T08:00"))
    assert interval.start.tzinfo is UTC
    assert interval.end.tzinfo is UTC


@pytest.mark.unit
def test_absences_split_trim_and_remove_duty_with_half_open_edges() -> None:
    calendar = DutyCalendar(
        "UTC",
        (WeeklyWindow("Monday", 0, time(9), time(17)),),
        tuple(
            LocalAbsence(datetime.fromisoformat(a), datetime.fromisoformat(b))
            for a, b in [
                ("2026-06-01T08:00", "2026-06-01T10:00"),
                ("2026-06-01T12:00", "2026-06-01T13:00"),
                ("2026-06-01T12:30", "2026-06-01T14:00"),
                ("2026-06-01T16:00", "2026-06-02T00:00"),
                ("2026-06-08T00:00", "2026-06-09T00:00"),
                ("2026-06-01T07:00", "2026-06-01T09:00"),
            ]
        ),
    )
    interval = UTCInterval(utc("2026-06-01"), utc("2026-06-09"))
    assert calendar.materialize(interval) == (
        UTCInterval(utc("2026-06-01T10:00"), utc("2026-06-01T12:00")),
        UTCInterval(utc("2026-06-01T14:00"), utc("2026-06-01T16:00")),
    )


@pytest.mark.unit
def test_empty_calendar_is_an_empty_interval_sequence() -> None:
    assert DutyCalendar("UTC", ()).materialize(UTCInterval(utc("2026-06-01"), utc("2026-06-02"))) == ()


@pytest.mark.unit
def test_overnight_carry_in_clipping_and_overlapping_windows_are_unioned() -> None:
    calendar = DutyCalendar(
        "UTC",
        (
            WeeklyWindow("late", 0, time(22), time(3)),
            WeeklyWindow("early", 1, time(2), time(5)),
            WeeklyWindow("adjacent", 1, time(5), time(6)),
        ),
    )
    assert calendar.materialize(UTCInterval(utc("2026-06-02T01:00"), utc("2026-06-02T05:30"))) == (
        UTCInterval(utc("2026-06-02T01:00"), utc("2026-06-02T05:30")),
    )


@pytest.mark.unit
def test_overnight_window_ends_on_the_following_day() -> None:
    calendar = DutyCalendar("UTC", (WeeklyWindow("late", 0, time(22), time(3)),))
    assert calendar.materialize(UTCInterval(utc("2026-06-01"), utc("2026-06-08"))) == (
        UTCInterval(utc("2026-06-01T22:00"), utc("2026-06-02T03:00")),
    )


@pytest.mark.unit
@pytest.mark.parametrize("outside", [(time(6), time(7)), (time(20), time(21))])
def test_window_outside_the_span_does_not_hide_a_later_declared_window(outside: tuple[time, time]) -> None:
    calendar = DutyCalendar("UTC", (WeeklyWindow("outside", 0, *outside), WeeklyWindow("inside", 0, time(9), time(17))))
    assert calendar.materialize(UTCInterval(utc("2026-06-01T08:00"), utc("2026-06-01T18:00"))) == (
        UTCInterval(utc("2026-06-01T09:00"), utc("2026-06-01T17:00")),
    )


@pytest.mark.unit
@pytest.mark.parametrize(("day", "error"), [("2026-03-29", "nonexistent"), ("2026-10-25", "ambiguous")])
def test_rejects_dst_boundaries_in_windows_absences_and_run_bounds(day: str, error: str) -> None:
    local = datetime.fromisoformat(f"{day}T02:30")
    with pytest.raises(ValueError, match=error):
        materialize_run_bounds(local, "Europe/Berlin", horizon_days=1)
    for window in (WeeklyWindow("start", 6, time(2, 30), time(4)), WeeklyWindow("end", 6, time(1), time(2, 30))):
        with pytest.raises(ValueError, match=error):
            DutyCalendar("Europe/Berlin", (window,)).materialize(UTCInterval(utc(day), utc(day) + timedelta(days=1)))
    with pytest.raises(ValueError, match=error):
        DutyCalendar("Europe/Berlin", (), (LocalAbsence(local, local + timedelta(hours=2)),))
    with pytest.raises(ValueError, match=error):
        DutyCalendar("Europe/Berlin", (), (LocalAbsence(local - timedelta(hours=2), local),))


@pytest.mark.unit
@pytest.mark.parametrize(("start", "end"), [(time(1), time(2)), (time(2), time(2, 30))])
def test_subday_fall_back_span_rejects_possibly_overlapping_ambiguous_windows(start: time, end: time) -> None:
    calendar = DutyCalendar("Europe/Berlin", (WeeklyWindow("fold", 6, start, end),))
    span = UTCInterval(utc("2026-10-25T00:45"), utc("2026-10-25T01:15"))
    with pytest.raises(ValueError, match="ambiguous local boundary .* in Europe/Berlin"):
        calendar.materialize(span)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("window", "span", "error"),
    [
        # Each span overlaps the window under only one reading of its 02:30 or 02:00 boundary.
        ((time(2, 30), time(4)), ("2026-03-29T00:00", "2026-03-29T01:00"), "nonexistent"),
        ((time(1), time(2, 30)), ("2026-03-29T00:45", "2026-03-29T03:00"), "nonexistent"),
        ((time(2), time(2, 30)), ("2026-10-25T00:15", "2026-10-25T00:45"), "ambiguous"),
    ],
)
def test_span_overlapping_one_reading_of_a_dst_boundary_is_rejected(
    window: tuple[time, time], span: tuple[str, str], error: str
) -> None:
    calendar = DutyCalendar("Europe/Berlin", (WeeklyWindow("shift", 6, *window),))
    with pytest.raises(ValueError, match=error):
        calendar.materialize(UTCInterval(utc(span[0]), utc(span[1])))


@pytest.mark.unit
def test_ambiguous_windows_wholly_outside_the_utc_span_do_not_fail() -> None:
    calendar = DutyCalendar("Europe/Berlin", (WeeklyWindow("fold", 6, time(2), time(2, 30)),))
    for span in (
        UTCInterval(utc("2026-10-24T21:00"), utc("2026-10-25T00:00")),
        UTCInterval(utc("2026-10-25T01:30"), utc("2026-10-25T04:00")),
    ):
        assert calendar.materialize(span) == ()


@pytest.mark.unit
@pytest.mark.parametrize(("start", "seconds"), [("2026-03-28T12:00", 169200), ("2026-10-24T12:00", 176400)])
def test_horizon_and_warmup_are_local_increments_with_exact_utc_elapsed(start: str, seconds: int) -> None:
    local = datetime.fromisoformat(start)
    bounds = materialize_run_bounds(local, "Europe/Berlin", horizon_days=2, warmup_days=2)
    assert bounds.observation.seconds == seconds
    assert bounds.warmup_seconds == 172800
    assert bounds.warmup_start == bounds.observation.start - timedelta(days=2)
    assert bounds.observation.start == local.replace(tzinfo=UTC) - timedelta(hours=1 if local.month == 3 else 2)
    assert bounds.observation.end == (local + timedelta(days=2)).replace(tzinfo=UTC) - timedelta(
        hours=2 if local.month == 3 else 1
    )
    after = materialize_run_bounds(local + timedelta(days=2), "Europe/Berlin", horizon_days=1, warmup_days=2)
    assert after.warmup_seconds == seconds
    assert after.warmup_start == bounds.observation.start
    no_warmup = materialize_run_bounds(local, "Europe/Berlin", horizon_days=1)
    assert no_warmup.warmup_seconds == 0
    assert no_warmup.warmup_start == no_warmup.observation.start


@pytest.mark.unit
def test_run_increment_endpoints_are_validated() -> None:
    with pytest.raises(ValueError, match="nonexistent"):
        materialize_run_bounds(datetime(2026, 3, 28, 2, 30), "Europe/Berlin", horizon_days=1)
    with pytest.raises(ValueError, match="ambiguous"):
        materialize_run_bounds(datetime(2026, 10, 26, 2, 30), "Europe/Berlin", horizon_days=1, warmup_days=1)


@pytest.fixture
def no_system_zones() -> Iterator[None]:
    """Hide the system's time-zone database. zoneinfo caches zones, so forget them on both sides."""
    paths = zoneinfo.TZPATH
    zoneinfo.reset_tzpath(to=())
    ZoneInfo.clear_cache()
    yield
    zoneinfo.reset_tzpath(to=paths)
    ZoneInfo.clear_cache()


@pytest.mark.unit
@pytest.mark.usefixtures("no_system_zones")
def test_named_zones_work_without_a_system_database() -> None:
    sundays = DutyCalendar("Europe/Berlin", (WeeklyWindow("Sunday", 6, time(9), time(17)),))
    # Berlin's clocks change on the second Sunday.
    duty = sundays.materialize(UTCInterval(utc("2026-03-22T00:00"), utc("2026-03-30T00:00")))
    assert [interval.start for interval in duty] == [utc("2026-03-22T08:00"), utc("2026-03-29T07:00")]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("name", "shown"),
    [
        # A folder of the tzdata package, two names that Python would import from it, and a file in it that is no zone.
        ("Europe", "'Europe'"),
        ("America.Argentina/Buenos_Aires", "'America.Argentina/Buenos_Aires'"),
        ("America/__init__/New_York", "'America/__init__/New_York'"),
        ("__init__.py", "'__init__.py'"),
        ("a/" * 300 + "UTC", f"'{'a/' * 25}…{'a/' * 13}UTC'"),
        ("Mars/\x1b[31m", r"'Mars/\x1b[31m'"),
    ],
)
def test_a_name_that_is_no_zone_is_refused_and_named(name: str, shown: str) -> None:
    with pytest.raises(ValueError) as refusal:
        time_zone(name)
    assert str(refusal.value) == f"unknown timezone: {shown}"


@pytest.mark.unit
def test_invalid_contracts_fail_clearly() -> None:
    for weekday in (-1, 7):
        with pytest.raises(ValueError, match="weekday"):
            WeeklyWindow("bad", weekday, time(9), time(17))
    with pytest.raises(ValueError, match="name"):
        WeeklyWindow("", 0, time(9), time(17))
    with pytest.raises(ValueError, match="distinct"):
        WeeklyWindow("empty", 0, time(9), time(9))
    with pytest.raises(ValueError, match="naive"):
        WeeklyWindow("aware", 0, time(9, tzinfo=UTC), time(17))
    with pytest.raises(ValueError, match="unknown timezone: 'Not/AZone'"):
        DutyCalendar("Not/AZone", ())
    with pytest.raises(ValueError, match="unique"):
        DutyCalendar("UTC", (WeeklyWindow("same", 0, time(9), time(17)),) * 2)
    with pytest.raises(ValueError, match="after"):
        LocalAbsence(datetime(2026, 1, 2), datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="after"):
        LocalAbsence(datetime(2026, 1, 1), datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="UTC"):
        UTCInterval(datetime(2026, 1, 1), datetime(2026, 1, 2))
    with pytest.raises(ValueError, match="after"):
        UTCInterval(utc("2026-01-01"), utc("2026-01-01"))
    for horizon, warmup in ((0, 0), (-1, 0), (1, -1)):
        with pytest.raises(ValueError, match="days"):
            materialize_run_bounds(datetime(2026, 1, 1), "UTC", horizon_days=horizon, warmup_days=warmup)
    with pytest.raises(ValueError, match="naive"):
        materialize_run_bounds(utc("2026-01-01"), "UTC", horizon_days=1)


@pytest.mark.property
@given(start_hour=st.integers(0, 22), length=st.integers(1, 12))
def test_absence_subtraction_conserves_available_seconds(start_hour: int, length: int) -> None:
    day = datetime(2026, 6, 1)
    absence_start = day + timedelta(hours=start_hour)
    absence_end = absence_start + timedelta(hours=length)
    calendar = DutyCalendar(
        "UTC", (WeeklyWindow("work", 0, time(9), time(17)),), (LocalAbsence(absence_start, absence_end),)
    )
    span = UTCInterval(utc("2026-06-01"), utc("2026-06-02"))
    intervals = calendar.materialize(span)
    removed_hours = max(0, min(17, start_hour + length) - max(9, start_hour))
    assert sum(interval.seconds for interval in intervals) == (8 - removed_hours) * 3600
    assert all(a.end < b.start for a, b in zip(intervals, intervals[1:], strict=False))
    assert intervals == calendar.materialize(span)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2026-10-25T02:30+02:00", "2026-10-25T02:15+01:00", [(0, 30), (1, 15)]),
        ("2026-10-25T01:30", "2026-10-25T02:15+01:00", [(-1, 30), (1, 15)]),
    ],
)
def test_absence_offsets_resolve_fold_and_mixed_local_boundaries(
    start: str, end: str, expected: list[tuple[int, int]]
) -> None:
    calendar = DutyCalendar(
        "Europe/Berlin",
        (WeeklyWindow("Sunday", 6, time(1), time(4)),),
        (LocalAbsence(datetime.fromisoformat(start), datetime.fromisoformat(end)),),
    )
    midnight = utc("2026-10-25")
    left, right = (midnight + timedelta(hours=h, minutes=m) for h, m in expected)
    assert calendar.materialize(UTCInterval(midnight - timedelta(hours=2), midnight + timedelta(hours=4))) == (
        UTCInterval(midnight - timedelta(hours=1), left),
        UTCInterval(right, midnight + timedelta(hours=3)),
    )


@pytest.mark.unit
def test_absence_order_is_checked_after_timezone_resolution() -> None:
    with pytest.raises(ValueError, match="after"):
        DutyCalendar(
            "Europe/Berlin",
            (),
            (LocalAbsence(datetime.fromisoformat("2026-06-01T09:00+00:00"), datetime(2026, 6, 1, 10)),),
        )


class OffsetlessZone(tzinfo):
    def utcoffset(self, dt: datetime | None) -> None:
        return None

    def dst(self, dt: datetime | None) -> None:
        return None

    def tzname(self, dt: datetime | None) -> None:
        return None


@pytest.mark.unit
@pytest.mark.parametrize("zone", [ZoneInfo("Europe/Berlin"), OffsetlessZone()])
@pytest.mark.parametrize("aware_start", [True, False])
def test_absence_rejects_non_explicit_offsets(zone: tzinfo, aware_start: bool) -> None:
    start = datetime(2026, 10, 25, 2, 30)
    end = datetime(2026, 10, 25, 4)
    with pytest.raises(ValueError, match="fixed offset"):
        LocalAbsence(
            start.replace(tzinfo=zone) if aware_start else start, end if aware_start else end.replace(tzinfo=zone)
        )


@pytest.mark.unit
def test_weekly_times_keep_local_hours_across_dst_within_a_half_open_span() -> None:
    times = (WeeklyTime(6, time(1)), WeeklyTime(6, time(9)), WeeklyTime(0, time(0, 30)), WeeklyTime(0, time(0)))
    span = UTCInterval(utc("2026-03-22T08:00"), utc("2026-03-29T22:30"))
    # Sunday 01:00 on 22 March is before the span, and Monday 00:30 on 30 March is exactly its excluded end.
    # Monday 00:00 on 30 March is within it, on a later date than its UTC time.
    sundays = ("2026-03-22T08:00", "2026-03-29T00:00", "2026-03-29T07:00")
    mondays = ("2026-03-22T23:00", "2026-03-22T23:30", "2026-03-29T22:00")
    assert WeeklySchedule("Europe/Berlin", times).materialize(span) == tuple(sorted(map(utc, sundays + mondays)))


@pytest.mark.unit
@pytest.mark.parametrize(("day", "error"), [("2026-03-29", "nonexistent"), ("2026-10-25", "ambiguous")])
def test_weekly_times_reject_dst_changes_only_within_the_span(day: str, error: str) -> None:
    schedule = WeeklySchedule("Europe/Berlin", (WeeklyTime(6, time(2, 30)),))
    start = utc(day)
    with pytest.raises(ValueError, match=f"{error} local boundary {day}T02:30:00 in Europe/Berlin"):
        schedule.materialize(UTCInterval(start, start + timedelta(days=1)))
    week = schedule.materialize(UTCInterval(start + timedelta(days=1), start + timedelta(days=8)))
    assert len(week) == 1


@pytest.mark.unit
def test_invalid_weekly_schedules_fail_clearly() -> None:
    nine = WeeklyTime(0, time(9))
    with pytest.raises(ValueError, match="unknown timezone"):
        WeeklySchedule("Mars/Base", (nine,))
    for times in ((), (nine, nine)):
        with pytest.raises(ValueError, match="at least one weekly time, each only once"):
            WeeklySchedule("UTC", times)
    with pytest.raises(ValueError, match="weekday must be between"):
        WeeklyTime(7, time(9))
    with pytest.raises(ValueError, match="weekly times must be naive"):
        WeeklyTime(0, time(9, tzinfo=UTC))

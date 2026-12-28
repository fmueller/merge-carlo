"""Materialize local weekly duty and absences into half-open UTC intervals.

Ambiguous and nonexistent local boundaries are rejected, never guessed. Call
materialize before starting a simulation so boundary errors fail before a run.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from datetime import timezone as FixedOffset
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from merge_carlo.simulation.messages import quoted


def time_zone(name: str) -> ZoneInfo:
    """Return a zone by its IANA name, from the system's database or else from the `tzdata` package."""
    folder = name.rpartition("/")[0]
    try:
        # zoneinfo imports a folder of the package as a module, which would also find a.b/c and a/b/__init__/c.
        if "." not in folder and "__init__" not in folder:
            return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError, RecursionError):
        pass  # An OSError if the name is a folder, such as Europe. A RecursionError if it has hundreds of folders.
    raise ValueError(f"unknown timezone: {quoted(name)}")


def _local_to_utc(local: datetime, zone: ZoneInfo) -> datetime:
    if local.tzinfo is not None:
        raise ValueError("local boundaries must be naive; supply the calendar timezone separately")
    candidates = set()
    for fold in (0, 1):
        candidate = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(candidate)
    if not candidates:
        raise ValueError(
            f"nonexistent local boundary {local.isoformat()} in {zone.key}; "
            "a time change skips it, so choose another time"
        )
    if len(candidates) > 1:
        raise ValueError(
            f"ambiguous local boundary {local.isoformat()} in {zone.key}; "
            "a time change repeats it, so choose another time"
        )
    return candidates.pop()


def _utc_readings(local: datetime, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """Return the earliest and latest reading of a local time, which differ only around a change of the UTC offset."""
    earliest, latest = sorted(local.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1))
    return earliest, latest


@dataclass(frozen=True, slots=True)
class UTCInterval:
    """A nonempty half-open UTC interval; seconds are elapsed, not wall time."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if any(value.utcoffset() != timedelta(0) for value in (self.start, self.end)):
            raise ValueError("interval boundaries must be UTC")
        # Normalize even zero-offset ZoneInfo values before datetime arithmetic.
        object.__setattr__(self, "start", self.start.astimezone(UTC))
        object.__setattr__(self, "end", self.end.astimezone(UTC))
        if self.end <= self.start:
            raise ValueError("interval end must be after start")

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


def _local_dates(span: UTCInterval, zone: ZoneInfo) -> Iterator[date]:
    """Yield the local dates of a span, and the one before it for what starts then and lasts into the span."""
    day = span.start.astimezone(zone).date()
    # There is no preceding representable date at the lower range limit.
    if day > date.min:
        day -= timedelta(days=1)
    last_day = span.end.astimezone(zone).date()
    while day < last_day:
        yield day
        day += timedelta(days=1)
    yield last_day


@dataclass(frozen=True, slots=True)
class WeeklyWindow:
    """Named window, Monday=0; an earlier end means the following local day."""

    name: str
    weekday: int
    start: time
    end: time

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("window name must not be empty")
        if not 0 <= self.weekday <= 6:
            raise ValueError("weekday must be between 0 (Monday) and 6 (Sunday)")
        if self.start.tzinfo is not None or self.end.tzinfo is not None:
            raise ValueError("weekly window times must be naive")
        if self.start == self.end:
            raise ValueError("weekly window boundaries must be distinct")


@dataclass(frozen=True, slots=True)
class LocalAbsence:
    """Half-open absence: naive boundaries use the calendar zone, aware ones their offset."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        for boundary in (self.start, self.end):
            if boundary.tzinfo is not None and not isinstance(boundary.tzinfo, FixedOffset):
                raise ValueError("absence boundaries must be naive or carry an explicit fixed offset")
        if self.start.tzinfo is None and self.end.tzinfo is None and self.end <= self.start:
            raise ValueError("absence end must be after start")

    def materialize(self, timezone: str) -> UTCInterval:
        """Resolve each boundary, then validate elapsed ordering in UTC."""
        zone = time_zone(timezone)
        start = self.start.astimezone(UTC) if self.start.tzinfo is not None else _local_to_utc(self.start, zone)
        end = self.end.astimezone(UTC) if self.end.tzinfo is not None else _local_to_utc(self.end, zone)
        return UTCInterval(start, end)


@dataclass(frozen=True, slots=True)
class RunBounds:
    """Observation bounds and the preceding warm-up's UTC start."""

    observation: UTCInterval
    warmup_start: datetime

    @property
    def warmup_seconds(self) -> float:
        return (self.observation.start - self.warmup_start).total_seconds()


def materialize_run_bounds(
    observation_start: datetime,
    timezone: str,
    *,
    horizon_days: int,
    warmup_days: int = 0,
) -> RunBounds:
    """Add horizon days and subtract warm-up days in local calendar time."""

    if horizon_days <= 0 or warmup_days < 0:
        raise ValueError("horizon days must be positive and warmup days nonnegative")
    zone = time_zone(timezone)
    start = _local_to_utc(observation_start, zone)
    end = _local_to_utc(observation_start + timedelta(days=horizon_days), zone)
    warmup_start = _local_to_utc(observation_start - timedelta(days=warmup_days), zone)
    return RunBounds(UTCInterval(start, end), warmup_start)


@dataclass(frozen=True, slots=True)
class DutyCalendar:
    """One reviewer's availability; no windows means no duty, not capacity zero."""

    timezone: str
    windows: tuple[WeeklyWindow, ...]
    absences: tuple[LocalAbsence, ...] = ()

    def __post_init__(self) -> None:
        time_zone(self.timezone)
        if len({window.name for window in self.windows}) != len(self.windows):
            raise ValueError("weekly window names must be unique within a calendar")
        for absence in self.absences:
            absence.materialize(self.timezone)

    def materialize(self, span: UTCInterval) -> tuple[UTCInterval, ...]:
        """Return sorted, disjoint duty clipped to span after subtracting absences.

        Overlapping or touching windows are unioned to avoid double-counting
        duty. Include the preceding local date for overnight carry-in shifts.
        """

        zone = time_zone(self.timezone)
        intervals: list[UTCInterval] = []
        for day in _local_dates(span, zone):
            for window in self.windows:
                if day.weekday() != window.weekday:
                    continue
                local_start = datetime.combine(day, window.start)
                # Check possible overlap in UTC: wall time can move backwards
                # within span. Both folds bound all possible interpretations;
                # overlapping boundaries still undergo strict validation below.
                earliest_start, _ = _utc_readings(local_start, zone)
                if earliest_start >= span.end:
                    continue
                end_day = day + timedelta(days=1) if window.end < window.start else day
                local_end = datetime.combine(end_day, window.end)
                _, latest_end = _utc_readings(local_end, zone)
                if latest_end <= span.start:
                    continue
                start = max(span.start, _local_to_utc(local_start, zone))
                end = min(span.end, _local_to_utc(local_end, zone))
                if start < end:
                    intervals.append(UTCInterval(start, end))

        merged: list[UTCInterval] = []
        for interval in sorted(intervals, key=lambda interval: interval.start):
            if merged and interval.start <= merged[-1].end:
                merged[-1] = UTCInterval(merged[-1].start, max(merged[-1].end, interval.end))
            else:
                merged.append(interval)
        for absence in self.absences:
            absent = absence.materialize(self.timezone)
            absent_start, absent_end = absent.start, absent.end
            remaining: list[UTCInterval] = []
            for interval in merged:
                if absent_end <= interval.start or absent_start >= interval.end:
                    remaining.append(interval)
                    continue
                if interval.start < absent_start:
                    remaining.append(UTCInterval(interval.start, absent_start))
                if absent_end < interval.end:
                    remaining.append(UTCInterval(absent_end, interval.end))
            merged = remaining
        return tuple(merged)


@dataclass(frozen=True, slots=True)
class WeeklyTime:
    """One local time on a weekday, Monday=0."""

    weekday: int
    at: time

    def __post_init__(self) -> None:
        if not 0 <= self.weekday <= 6:
            raise ValueError("weekday must be between 0 (Monday) and 6 (Sunday)")
        if self.at.tzinfo is not None:
            raise ValueError("weekly times must be naive")


@dataclass(frozen=True, slots=True)
class WeeklySchedule:
    """Local times that recur every week in one timezone."""

    timezone: str
    times: tuple[WeeklyTime, ...]

    def __post_init__(self) -> None:
        time_zone(self.timezone)
        if not self.times or len(set(self.times)) != len(self.times):
            raise ValueError("a weekly schedule needs at least one weekly time, each only once")

    def materialize(self, span: UTCInterval) -> tuple[datetime, ...]:
        """Return the sorted UTC times within the half-open span, by the rules for duty boundaries."""
        zone = time_zone(self.timezone)
        found = []
        for day in _local_dates(span, zone):
            for item in self.times:
                if day.weekday() != item.weekday:
                    continue
                local = datetime.combine(day, item.at)
                earliest, latest = _utc_readings(local, zone)
                if latest < span.start or earliest >= span.end:
                    continue
                found.append(_local_to_utc(local, zone))
        return tuple(sorted(found))

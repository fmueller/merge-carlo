"""Declared flaky verification and merge conflicts of integration batches, and the measures of both.

The assumptions do not depend on the integration gate. Durations are elapsed seconds, never active effort.
"""

import math
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from datetime import datetime
from enum import StrEnum
from fractions import Fraction
from typing import Literal, get_args

from merge_carlo.attribution import ProvenanceBasis
from merge_carlo.simulation.metrics import Metric, MetricWindow
from merge_carlo.simulation.packaging import check_basis

# "Response curves" in docs/limitations.md defines each input and when it is read.
CurveInput = Literal["branch_age_seconds", "batch_size", "intervening_integrations"]
CurveParameter = Literal["flake_probability", "conflict_probability", "conflict_delay_seconds"]


@dataclass(frozen=True, slots=True)
class CurveFit:
    """What the operator supplies about a curve that was fitted elsewhere. Nothing here is checked against data."""

    evidence: str
    # The holdout is the history from the cutoff to its end.
    training_cutoff: datetime
    holdout_end: datetime
    holdout_status: Literal["pass", "fail", "insufficient_evidence"]

    def __post_init__(self) -> None:
        if not self.evidence.strip():
            raise ValueError("the evidence of a fitted curve must not be empty")
        if self.training_cutoff.utcoffset() is None or self.holdout_end.utcoffset() is None:
            raise ValueError("training_cutoff and holdout_end need a UTC offset")
        if self.holdout_end <= self.training_cutoff:
            raise ValueError("a temporal holdout must end after training_cutoff")
        if self.holdout_status != "pass":
            raise ValueError(
                "a fitted curve that did not pass its temporal holdout is unsupported; "
                "declare explicit assumptions with the basis assumed instead"
            )


@dataclass(frozen=True, slots=True)
class CurvePoint:
    at: float
    value: float


@dataclass(frozen=True, slots=True)
class ResponseCurve:
    """Straight lines between declared points; outside them, the value of the nearest point."""

    input: CurveInput
    points: tuple[CurvePoint, ...]
    fit: CurveFit | None = None

    def __post_init__(self) -> None:
        if self.input not in get_args(CurveInput):
            raise ValueError(f"a curve's input must be one of {', '.join(get_args(CurveInput))}")
        if any(not 0 <= number < math.inf for point in self.points for number in (point.at, point.value)):
            raise ValueError("curve points must be finite and nonnegative")
        inputs = [point.at for point in self.points]
        if len(inputs) < 2 or any(first >= second for first, second in zip(inputs, inputs[1:], strict=False)):
            raise ValueError("a curve needs at least two points in increasing order of at")

    def read(self, at: Fraction) -> tuple[float, bool]:
        """Return the value and whether it is extrapolated; the first and last point are inside the range."""
        first, last = self.points[0], self.points[-1]
        if at <= first.at:
            return first.value, at < first.at
        if at >= last.at:
            return last.value, at > last.at
        index = bisect_right(self.points, at, key=lambda point: Fraction(point.at))
        low, high = self.points[index - 1], self.points[index]
        share = (at - Fraction(low.at)) / (Fraction(high.at) - Fraction(low.at))
        return float(Fraction(low.value) + share * (Fraction(high.value) - Fraction(low.value))), False


def _check_curve(name: str, curve: ResponseCurve, basis: ProvenanceBasis) -> None:
    declared = basis in ("assumed", "synthetic")
    if curve.fit is None and not declared:
        raise ValueError(
            f"{name} is a curve with the basis {basis}, so it was fitted from history; that is unsupported "
            "unless fit supplies its evidence and temporal holdout"
        )
    if curve.fit is not None and declared:
        raise ValueError(f"{name} supplies a fit, so its basis must be observed, derived or proxy")


def _check_probability(name: str, value: float | ResponseCurve, basis: ProvenanceBasis) -> None:
    if isinstance(value, ResponseCurve):
        _check_curve(name, value, basis)
        values = [point.value for point in value.points]
    else:
        values = [value]
    if any(not 0 <= probability <= 1 for probability in values):
        raise ValueError(f"{name} must be between zero and one")


@dataclass(frozen=True, slots=True)
class RetriesBasis:
    """Where each value comes from; the model never reads it."""

    flake_probability: ProvenanceBasis
    max_attempts: ProvenanceBasis

    def __post_init__(self) -> None:
        check_basis(astuple(self))


@dataclass(frozen=True, slots=True)
class FlakyVerification:
    """An attempt without a failing increment can flake. `max_attempts` counts the first attempt and its retries."""

    flake_probability: float | ResponseCurve
    max_attempts: int
    basis: RetriesBasis

    def __post_init__(self) -> None:
        _check_probability("flake_probability", self.flake_probability, self.basis.flake_probability)
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")


@dataclass(frozen=True, slots=True)
class ConflictsBasis:
    """Where each value comes from; the model never reads it."""

    probability: ProvenanceBasis
    delay_seconds: ProvenanceBasis

    def __post_init__(self) -> None:
        check_basis(astuple(self))


@dataclass(frozen=True, slots=True)
class Conflicts:
    """Each increment can conflict when its batch would reach trunk.

    `delay_seconds` replaces the rework delay after a conflict: equally weighted samples, a curve,
    or None to keep the rework delay.
    """

    probability: float | ResponseCurve
    delay_seconds: tuple[float, ...] | ResponseCurve | None
    basis: ConflictsBasis

    def __post_init__(self) -> None:
        _check_probability("probability", self.probability, self.basis.probability)
        if isinstance(self.delay_seconds, ResponseCurve):
            _check_curve("delay_seconds", self.delay_seconds, self.basis.delay_seconds)
        elif self.delay_seconds is not None and (
            not isinstance(self.delay_seconds, tuple)
            or not self.delay_seconds
            or any(not 0 <= seconds < math.inf for seconds in self.delay_seconds)
        ):
            raise ValueError("delay_seconds must be a nonempty tuple of finite, nonnegative seconds, or a curve")


@dataclass(frozen=True, slots=True)
class Friction:
    """None means that the scenario does not model that kind of friction."""

    retries: FlakyVerification | None = None
    conflicts: Conflicts | None = None

    def __post_init__(self) -> None:
        if self.retries is None and self.conflicts is None:
            raise ValueError("friction needs retries, conflicts or both")

    def curves(self) -> dict[CurveParameter, ResponseCurve]:
        declared: dict[CurveParameter, object] = {}
        if self.retries is not None:
            declared["flake_probability"] = self.retries.flake_probability
        if self.conflicts is not None:
            declared["conflict_probability"] = self.conflicts.probability
            declared["conflict_delay_seconds"] = self.conflicts.delay_seconds
        return {name: value for name, value in declared.items() if isinstance(value, ResponseCurve)}


class AttemptOutcome(StrEnum):
    """How a verification attempt ended."""

    PASSED = "passed"
    INCREMENT_FAILURE = "increment_failure"
    # Flaked, and the next attempt started at once.
    FLAKY_RETRY = "flaky_retry"
    # Flaked as the last allowed attempt.
    RETRY_EXHAUSTED = "retry_exhausted"


@dataclass(frozen=True, slots=True)
class VerificationAttempt:
    """One attempt of a batch, numbered over all its verifications.

    Without an outcome, its batch closed when it ended, or it was unfinished when the run ended.
    """

    batch_id: str
    number: int
    started_at: float
    ended_at: float | None
    outcome: AttemptOutcome | None


@dataclass(frozen=True, slots=True)
class Conflict:
    """A check that stopped a batch, and the delay after it. Without an end, the delay was unfinished."""

    batch_id: str
    at: float
    # Those that conflicted.
    increments: tuple[str, ...]
    delay_ended_at: float | None


@dataclass(frozen=True, slots=True)
class CurveValue:
    """One value read from a response curve."""

    batch_id: str
    at: float
    parameter: CurveParameter
    input_value: float
    value: float
    extrapolated: bool


@dataclass(frozen=True, slots=True)
class FrictionLog:
    """What happened over the whole run, in the order in which it started."""

    attempts: tuple[VerificationAttempt, ...]
    conflicts: tuple[Conflict, ...]
    curve_values: tuple[CurveValue, ...]


@dataclass(frozen=True, slots=True)
class FrictionMetrics:
    """Verification and conflicts of batches; "Friction measures" in docs/limitations.md defines each field."""

    attempts_per_integrated_increment: Metric
    # Attempts with a result in the window: the denominator of the three below. A build of a merge queue verifies
    # several batches, so all five counts of attempts are undefined with one.
    finished_attempts: int | Metric
    failed_attempts: int | Metric
    flaky_retries: Metric
    exhausted_verifications: Metric
    unfinished_attempts_end: int | Metric
    conflicts: Metric
    # Batch-seconds inside the window.
    conflict_delay_seconds: Metric
    conflict_delay_per_integrated_increment: Metric
    conflict_delays_unfinished_end: Metric
    # Over the whole run, warm-up included.
    curve_values: Metric
    extrapolated_values: Metric


def measure_friction(
    log: FrictionLog,
    friction: Friction | None,
    integrated: Iterable[tuple[str, int, int]],
    window: MetricWindow,
    *,
    queued: bool,
) -> FrictionMetrics:
    """Measure a complete run, whose window ends at the horizon.

    `integrated` has the identifier, increments and attempts of each batch that integrates in the window. With
    `queued`, a merge queue verified the batches.
    """
    integrated = tuple(integrated)
    increments = sum(size for _, size, _ in integrated)
    delays: defaultdict[str, float] = defaultdict(float)
    for conflict in log.conflicts:
        if conflict.delay_ended_at is not None:
            delays[conflict.batch_id] += conflict.delay_ended_at - conflict.at
    outcomes = Counter(
        attempt.outcome for attempt in log.attempts if attempt.ended_at is not None and attempt.ended_at >= window.start
    )
    del outcomes[None]

    def declared(value: float, part: object, reason: str) -> Metric:
        return Metric(value) if part else Metric(None, reason)

    def attempted[T](value: T) -> T | Metric:
        return Metric(None, "verified_in_merge_queue") if queued else value

    def per_increment(total: float) -> Metric:
        return Metric(total / increments) if increments else Metric(None, "no_integrated_increments")

    retries, conflicts = (None, None) if friction is None else (friction.retries, friction.conflicts)
    curves = {} if friction is None else friction.curves()
    inside = (
        (window.end if conflict.delay_ended_at is None else conflict.delay_ended_at) - max(conflict.at, window.start)
        for conflict in log.conflicts
    )
    return FrictionMetrics(
        per_increment(sum(size * attempts for _, size, attempts in integrated)),
        attempted(outcomes.total()),
        attempted(outcomes[AttemptOutcome.INCREMENT_FAILURE]),
        attempted(declared(outcomes[AttemptOutcome.FLAKY_RETRY], retries, "no_flaky_verification")),
        attempted(declared(outcomes[AttemptOutcome.RETRY_EXHAUSTED], retries, "no_flaky_verification")),
        attempted(sum(attempt.ended_at is None for attempt in log.attempts)),
        declared(sum(conflict.at >= window.start for conflict in log.conflicts), conflicts, "no_declared_conflicts"),
        declared(math.fsum(max(0.0, seconds) for seconds in inside), conflicts, "no_declared_conflicts"),
        per_increment(math.fsum(size * delays[name] for name, size, _ in integrated))
        if conflicts
        else Metric(None, "no_declared_conflicts"),
        declared(sum(c.delay_ended_at is None for c in log.conflicts), conflicts, "no_declared_conflicts"),
        declared(len(log.curve_values), curves, "no_response_curve"),
        declared(sum(value.extrapolated for value in log.curve_values), curves, "no_response_curve"),
    )

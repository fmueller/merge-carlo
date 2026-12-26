"""Deploy integrated batches to production, one run at a time and in the order in which they integrated.

The pipeline reads a finished integration and changes nothing about it. Times are seconds from
the run start. At one time: integrations are settled, a run or fix-forward delay ends, then a
run starts. Nothing happens at the horizon itself.
"""

import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import astuple, dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Literal, get_args

from merge_carlo.attribution import ProvenanceBasis
from merge_carlo.simulation.calendars import UTCInterval, WeeklySchedule
from merge_carlo.simulation.metrics import Metric, MetricWindow, median_p95
from merge_carlo.simulation.packaging import WorkIncrement, check_basis
from merge_carlo.simulation.randomness import random_stream

PipelineTrigger = Literal["per_integration", "scheduled"]


@dataclass(frozen=True, slots=True)
class PipelineBasis:
    """Where each value of a pipeline comes from; the model never reads it."""

    trigger: ProvenanceBasis
    cadence_seconds: ProvenanceBasis
    calendar: ProvenanceBasis
    duration_seconds: ProvenanceBasis
    increment_failure_probability: ProvenanceBasis
    flake_probability: ProvenanceBasis
    max_run_attempts: ProvenanceBasis
    fix_forward_seconds: ProvenanceBasis
    max_deployment_attempts: ProvenanceBasis

    def __post_init__(self) -> None:
        check_basis(astuple(self))


@dataclass(frozen=True, slots=True)
class PipelinePolicy:
    """Assumed speed and reliability of deployments, without runner capacity or rollback.

    Durations are equally weighted elapsed-second samples, drawn for every attempt; a singleton
    is constant. `max_run_attempts` counts the first attempt of a run and its flaky retries.
    `max_deployment_attempts` is the safety limit on the attempts that carry one increment.
    A schedule is either a cadence, in whole multiples after the run start, or a calendar.
    """

    trigger: PipelineTrigger
    duration_seconds: tuple[float, ...]
    increment_failure_probability: float
    flake_probability: float
    max_run_attempts: int
    fix_forward_seconds: float
    basis: PipelineBasis
    cadence_seconds: int | None = None
    calendar: WeeklySchedule | None = None
    max_deployment_attempts: int = 100

    def __post_init__(self) -> None:
        if self.trigger not in get_args(PipelineTrigger):
            raise ValueError(f"trigger must be one of {', '.join(get_args(PipelineTrigger))}")
        schedules = (self.cadence_seconds is not None) + (self.calendar is not None)
        if self.trigger == "per_integration" and schedules:
            raise ValueError("the trigger per_integration takes neither cadence_seconds nor calendar")
        if self.trigger == "scheduled" and schedules != 1:
            raise ValueError("the trigger scheduled needs either cadence_seconds or calendar")
        if self.cadence_seconds is not None and (type(self.cadence_seconds) is not int or self.cadence_seconds < 1):
            raise ValueError("cadence_seconds must be a positive whole number")
        if (
            not isinstance(self.duration_seconds, tuple)
            or not self.duration_seconds
            or any(not 0 <= seconds < math.inf for seconds in self.duration_seconds)
        ):
            raise ValueError("duration_seconds must be a nonempty tuple of finite, nonnegative seconds")
        if not 0 <= self.fix_forward_seconds < math.inf:
            raise ValueError("fix_forward_seconds must be finite and nonnegative")
        for name in ("increment_failure_probability", "flake_probability"):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f"{name} must be between zero and one")
        for name in ("max_run_attempts", "max_deployment_attempts"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class IntegratedBatch:
    """One batch that reached trunk, with the increments that integrated in it."""

    batch_id: str
    integrated_at: float
    increments: tuple[WorkIncrement, ...]


class RunOutcome(StrEnum):
    """How a deployment run ended; every value except deployed is a failure reason."""

    DEPLOYED = "deployed"
    INCREMENT_FAILURE = "increment_failure"
    RETRY_EXHAUSTED = "retry_exhausted"


@dataclass(frozen=True, slots=True)
class DeploymentRun:
    """One run with its flaky retries. Without an outcome it was unfinished at the horizon or at truncation."""

    trigger: PipelineTrigger
    started_at: float
    batches: tuple[str, ...]
    attempts: int
    ended_at: float | None
    outcome: RunOutcome | None
    # Those that failed the run; empty for any other outcome.
    failed_increments: tuple[str, ...]
    censored: bool


@dataclass(frozen=True, slots=True)
class IncrementDeployment:
    """What became of one integrated increment. Censored means that it was not deployed before the horizon."""

    increment_id: str
    ready_at: float
    integrated_at: float
    # Attempts that carried it, also in failed and unfinished runs.
    attempts: int
    deployed_at: float | None
    censored: bool


@dataclass(frozen=True, slots=True)
class PipelineLog:
    """Runs in the order they started and increments in the order they integrated, over the whole run.

    A truncated log is a diagnostic without a usable outcome. The integration it reads stays usable.
    """

    runs: tuple[DeploymentRun, ...]
    increments: tuple[IncrementDeployment, ...]
    engine_truncated: bool


@dataclass(frozen=True, slots=True)
class PipelineMetrics:
    """Deployments in the window, also of work that integrated before; docs/limitations.md defines each field."""

    # Undeployed at the start + integrated = deployed + undeployed at the end.
    undeployed_increments_start: int
    # The sample of the two times and of the attempts.
    deployed_increments: int
    undeployed_increments_end: int
    ready_to_deployment_median: Metric
    ready_to_deployment_p95: Metric
    integration_to_deployment_median: Metric
    integration_to_deployment_p95: Metric
    attempts_per_deployed_increment: Metric
    # Runs that end in the window: the denominator of the failure rate.
    finished_runs: int
    increment_failure_runs: int
    retry_exhausted_runs: int
    run_failure_rate: Metric
    increments_per_successful_run: Metric
    blocked_seconds: float


def _next_start(policy: PipelinePolicy, span: UTCInterval) -> Callable[[Fraction], Fraction | None]:
    """Return the function that gives the first time at or after another one at which the trigger can start a run."""
    if (cadence := policy.cadence_seconds) is not None:
        return lambda at: Fraction(max(1, math.ceil(at / cadence)) * cadence)
    if policy.calendar is not None:
        declared = [Fraction((at - span.start).total_seconds()) for at in policy.calendar.materialize(span)]

        def following(at: Fraction) -> Fraction | None:
            index = bisect_left(declared, at)
            return declared[index] if index < len(declared) else None

        return following
    return lambda at: at


def run_pipeline(
    batches: Iterable[IntegratedBatch], policy: PipelinePolicy, *, span: UTCInterval, root_seed: int, replication: int
) -> PipelineLog:
    """Deploy batches that integrated within [0, span.seconds).

    An increment draws a failure when a run first carries it, and again only after it failed one.
    An attempt draws its duration and flake by its leading increment, the first of the oldest
    batch, and by the number of attempts that carried that increment. An attempt that would carry
    an increment more often than `max_deployment_attempts` truncates the log instead.
    """
    horizon = Fraction(span.seconds)
    waiting = sorted(batches, key=lambda batch: (batch.integrated_at, batch.batch_id))
    next_start = _next_start(policy, span)
    failures: Counter[str] = Counter()
    passed: set[str] = set()
    attempts: Counter[str] = Counter()
    deployed_at: dict[str, float] = {}
    runs: list[DeploymentRun] = []
    truncated = False

    def fires(probability: float, *key: str | int) -> bool:
        return random_stream(root_seed, replication, *key).random() < probability

    def reached(at: Fraction) -> bool:
        # As in the integration model, a time that rounds to the horizon belongs to it.
        return at >= horizon or float(at) == horizon

    first = 0
    free_at = Fraction(0)
    while first < len(waiting):
        start = next_start(max(free_at, Fraction(waiting[first].integrated_at)))
        if start is None or reached(start):
            break
        end = bisect_right(waiting, start, lo=first, key=lambda batch: Fraction(batch.integrated_at))
        carried = waiting[first:end]
        members = [increment.increment_id for batch in carried for increment in batch.increments]
        failing = tuple(
            name
            for name in members
            if name not in passed
            and fires(policy.increment_failure_probability, name, failures[name] + 1, "deployment-failure")
        )
        passed.update(set(members).difference(failing))
        # The oldest batch was in every run since it integrated, so no other one has more attempts.
        oldest, leading = carried[0].batch_id, members[0]
        at, tries = start, 0
        outcome: RunOutcome | None = None
        while outcome is None:
            if attempts[oldest] == policy.max_deployment_attempts:
                truncated = True
                break
            tries += 1
            attempts.update(batch.batch_id for batch in carried)
            stream = random_stream(root_seed, replication, leading, attempts[oldest], "deployment-duration")
            at += Fraction(policy.duration_seconds[int(stream.integers(len(policy.duration_seconds)))])
            if reached(at):
                break
            if failing:
                outcome = RunOutcome.INCREMENT_FAILURE
            elif not fires(policy.flake_probability, leading, attempts[oldest], "deployment-flake"):
                outcome = RunOutcome.DEPLOYED
            elif tries == policy.max_run_attempts:
                outcome = RunOutcome.RETRY_EXHAUSTED
        if not tries:
            break
        runs.append(
            DeploymentRun(
                policy.trigger,
                float(start),
                tuple(batch.batch_id for batch in carried),
                tries,
                None if outcome is None else float(at),
                outcome,
                failing if outcome is RunOutcome.INCREMENT_FAILURE else (),
                censored=outcome is None and not truncated,
            )
        )
        if outcome is None:
            break
        if outcome is RunOutcome.DEPLOYED:
            deployed_at.update((batch.batch_id, float(at)) for batch in carried)
            first, free_at = end, at
        else:
            failures.update(failing)
            free_at = at + Fraction(policy.fix_forward_seconds)
            if policy.trigger == "scheduled":
                # A declared time starts one run, even if the run and the delay take no time. Declared times are a
                # microsecond apart, or slightly less after rounding.
                free_at = max(free_at, start + Fraction(1, 2_000_000))

    return PipelineLog(
        tuple(runs),
        tuple(
            IncrementDeployment(
                increment.increment_id,
                increment.ready_at,
                batch.integrated_at,
                attempts[batch.batch_id],
                deployed_at.get(batch.batch_id),
                censored=not truncated and batch.batch_id not in deployed_at,
            )
            for batch in waiting
            for increment in batch.increments
        ),
        truncated,
    )


def measure_pipeline(log: PipelineLog, policy: PipelinePolicy, window: MetricWindow) -> PipelineMetrics:
    """Measure a complete log, whose window ends at the horizon."""
    # Every deployment and every end of a run is before the horizon.
    deployed = [
        (item, item.deployed_at)
        for item in log.increments
        if item.deployed_at is not None and item.deployed_at >= window.start
    ]
    ended = [(run.outcome, run.ended_at) for run in log.runs if run.ended_at is not None]
    finished = Counter(outcome for outcome, at in ended if at >= window.start)
    failed = finished[RunOutcome.INCREMENT_FAILURE] + finished[RunOutcome.RETRY_EXHAUSTED]
    successful = finished[RunOutcome.DEPLOYED]
    blocked = (
        min(at + policy.fix_forward_seconds, window.end) - max(at, window.start)
        for outcome, at in ended
        if outcome is not RunOutcome.DEPLOYED
    )
    return PipelineMetrics(
        sum(
            item.integrated_at < window.start and (item.deployed_at is None or item.deployed_at >= window.start)
            for item in log.increments
        ),
        len(deployed),
        sum(item.censored for item in log.increments),
        *median_p95([at - item.ready_at for item, at in deployed], "no_deployed_increments"),
        *median_p95([at - item.integrated_at for item, at in deployed], "no_deployed_increments"),
        Metric(sum(item.attempts for item, _ in deployed) / len(deployed))
        if deployed
        else Metric(None, "no_deployed_increments"),
        finished.total(),
        finished[RunOutcome.INCREMENT_FAILURE],
        finished[RunOutcome.RETRY_EXHAUSTED],
        Metric(failed / finished.total()) if finished else Metric(None, "no_finished_runs"),
        Metric(len(deployed) / successful) if successful else Metric(None, "no_successful_runs"),
        math.fsum(max(0.0, seconds) for seconds in blocked),
    )

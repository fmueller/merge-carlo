"""Take packaged batches of work increments through verification and review to trunk.

This is a workflow model beside run_fifo, which stays the pull-request lifecycle. Times are
seconds from the run start. At one time: account preceding service, censor at the horizon,
let abandoned increments leave, finish reviews, start batches that packaging closed, settle
verification and rework, then start reviews.
"""

import heapq
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from typing import Literal, get_args

from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import PullRequest
from merge_carlo.simulation.engine import (
    Abandonment,
    ReviewBypass,
    ReviewCapacity,
    Reviewer,
    ReviewerAccounting,
    RevisionLoops,
    WaitingReview,
    resolve_service,
)
from merge_carlo.simulation.metrics import Metric, MetricWindow, ReviewService, median_p95, review_service
from merge_carlo.simulation.packaging import Batch, PackagingRule, WorkIncrement, package_increments
from merge_carlo.simulation.randomness import random_stream

IntegrationPolicy = Literal["direct_to_trunk", "short_lived_pull_request", "long_lived_pull_request"]
IntegrationGate = Literal["direct_verification", "merge_queue"]
ReviewPolicy = Literal["blocking_review", "continuous_post_integration_review"]


@dataclass(frozen=True, slots=True)
class IntegrationWorkflow:
    """Separate choices of how work is packaged, verified, reviewed and integrated.

    An invalid combination raises ValueError here. The two pull-request policies are names for
    declared packaging: the model derives no duration or other behavior from them.
    """

    policy: IntegrationPolicy
    packaging: PackagingRule
    gate: IntegrationGate
    review: ReviewPolicy
    bypass: ReviewBypass | None = None

    def __post_init__(self) -> None:
        for name, value, allowed in (
            ("policy", self.policy, get_args(IntegrationPolicy)),
            ("gate", self.gate, get_args(IntegrationGate)),
            ("review", self.review, get_args(ReviewPolicy)),
        ):
            if value not in allowed:
                raise ValueError(f"{name} must be one of {', '.join(allowed)}")
        if self.review == "continuous_post_integration_review":
            if self.bypass is not None:
                raise ValueError("review bypass cannot be combined with continuous_post_integration_review")
        elif self.policy == "direct_to_trunk" and self.bypass != ReviewBypass(1, 0):
            raise ValueError(
                "direct_to_trunk cannot be combined with blocking_review, "
                "unless a bypass with eligible fraction one and audit fraction zero removes every review"
            )


def check_supported(workflow: IntegrationWorkflow) -> None:
    """Raise ValueError for a valid workflow that needs a feature batches do not have yet."""
    for unsupported, name in (
        (workflow.gate == "merge_queue", "merge_queue"),
        (workflow.review == "continuous_post_integration_review", "continuous_post_integration_review"),
        (workflow.bypass is not None, "review bypass for batches"),
    ):
        if unsupported:
            raise ValueError(f"{name} is not yet supported in integration workflows")


class BatchState(StrEnum):
    """Where a batch is. Integrated, closed and censored are terminal."""

    OPEN = "open"
    VERIFYING = "verifying"
    REWORK = "rework"
    QUEUED_FOR_REVIEW = "queued_for_review"
    IN_REVIEW = "in_review"
    INTEGRATED = "integrated"
    # Every increment was abandoned.
    CLOSED = "closed"
    CENSORED = "censored"


@dataclass(frozen=True, slots=True)
class BatchResult:
    """What became of one batch.

    `increments` are those it still held when it ended, so exactly the integrated ones of an
    integrated batch. `abandoned` are all that left, also while packaging held the batch open.
    A verification that restarts without an abandoned increment counts once. In a truncated run,
    a batch that is still open shows its planned content.
    """

    batch: Batch
    state: BatchState
    increments: tuple[WorkIncrement, ...]
    abandoned: tuple[WorkIncrement, ...]
    # None only in a truncated run.
    ended_at: float | None
    verification_count: int
    review_visit_count: int
    active_review_seconds: float


@dataclass(frozen=True, slots=True)
class IntegrationMetrics:
    """Work in the window, also if it was ready before; docs/limitations.md defines each field."""

    # Open at the start + ready = integrated + abandoned + open at the end.
    open_increments_start: int
    ready_increments: int
    integrated_increments: int
    abandoned_increments: int
    open_increments_end: int
    # One sample per integrated increment.
    ready_to_integration_median: Metric
    ready_to_integration_p95: Metric
    # Batches that integrate in the window: the sample of the measures below.
    integrated_batches: int
    batch_size_median: Metric
    batch_size_p95: Metric
    # From the opening of a batch until packaging closes it.
    batch_age_median: Metric
    batch_age_p95: Metric
    # From the opening of a batch until it integrates.
    branch_lifetime_median: Metric
    branch_lifetime_p95: Metric
    open_batches_end: int


@dataclass(frozen=True, slots=True)
class BatchRunMetrics:
    integration: IntegrationMetrics
    review_service: ReviewService


@dataclass(frozen=True, slots=True)
class IntegrationResult:
    """Batches in the order of packaging. A truncated run is a diagnostic without a usable outcome."""

    batches: tuple[BatchResult, ...]
    reviewers: tuple[ReviewerAccounting, ...]
    engine_truncated: bool
    limitations: tuple[str, ...] = ()
    # None without a measurement window and in a truncated run.
    metrics: BatchRunMetrics | None = None


@dataclass(slots=True)
class _BatchRun:
    batch: Batch
    members: list[WorkIncrement]
    abandoned: list[WorkIncrement]
    state: BatchState = BatchState.OPEN
    # When the running verification or rework ends.
    due_at: Fraction | None = None
    queued_at: float = 0
    ended_at: float | None = None
    verification_count: int = 0
    review_visit_count: int = 0
    active_review: Fraction = field(default_factory=Fraction)

    def end(self, state: BatchState, at: Fraction) -> None:
        self.state = state
        self.due_at = None
        self.ended_at = float(at)

    def result(self) -> BatchResult:
        return BatchResult(
            self.batch,
            self.state,
            tuple(self.members),
            tuple(self.abandoned),
            self.ended_at,
            self.verification_count,
            self.review_visit_count,
            float(self.active_review),
        )


def draw_increments(
    arrivals: Iterable[PullRequest], abandonment: Abandonment | None, *, root_seed: int, replication: int
) -> tuple[WorkIncrement, ...]:
    """Turn arrivals into increments with the abandonment deadlines that run_fifo draws, rounded to floats.

    Do this once and give the same increments to every workflow, because packaging needs the deadlines.
    """
    increments = []
    for arrival in arrivals:
        if abandonment is not None:
            if arrival.abandonment_deadline is not None:
                raise ValueError(f"arrival {arrival.pr_id!r} already has a deadline")
            elapsed = abandonment.draw(arrival.pr_id, root_seed=root_seed, replication=replication)
            if elapsed is not None:
                arrival = replace(arrival, abandonment_deadline=arrival.ready_at + elapsed)
        increments.append(WorkIncrement.from_arrival(arrival))
    return tuple(increments)


def _measure(
    increments: tuple[WorkIncrement, ...], batches: tuple[BatchResult, ...], window: MetricWindow
) -> IntegrationMetrics:
    """Measure a complete run, whose window ends at the horizon."""
    ready = [increment.ready_at for increment in increments]
    integrated = [
        (result, result.ended_at)
        for result in batches
        if result.state is BatchState.INTEGRATED and result.ended_at is not None
    ]
    left = [i.abandonment_deadline for b in batches for i in b.abandoned if i.abandonment_deadline is not None]
    ended = [at for result, at in integrated for _ in result.increments] + left
    unfinished = [result for result in batches if result.state is BatchState.CENSORED]
    # Every end is before the horizon.
    inside = [(result, at) for result, at in integrated if at >= window.start]
    delays = [at - increment.ready_at for result, at in inside for increment in result.increments]

    def per_batch(values: list[float]) -> tuple[Metric, Metric]:
        return median_p95(values, "no_integrated_batches")

    return IntegrationMetrics(
        sum(at < window.start for at in ready) - sum(at < window.start for at in ended),
        sum(at >= window.start for at in ready),
        len(delays),
        sum(at >= window.start for at in left),
        sum(len(result.increments) for result in unfinished),
        *median_p95(delays, "no_integrated_increments"),
        len(inside),
        *per_batch([float(len(result.increments)) for result, _ in inside]),
        *per_batch([r.batch.closed_at - r.batch.opened_at for r, _ in inside if r.batch.closed_at is not None]),
        *per_batch([at - result.batch.opened_at for result, at in inside]),
        len(unfinished),
    )


def run_integration(
    increments: Iterable[WorkIncrement],
    reviewers: Iterable[Reviewer],
    *,
    span: UTCInterval,
    workflow: IntegrationWorkflow,
    service_seconds: float | Mapping[str, float],
    loops: RevisionLoops | None = None,
    root_seed: int = 0,
    replication: int = 0,
    measurement: MetricWindow | None = None,
) -> IntegrationResult:
    """Run pull-request batches with blocking review and direct verification over [0, span.seconds).

    `service_seconds` is the active effort per increment and review visit. In `loops`, the author
    response is the rework delay, and the limits apply per batch. Failures and requested changes
    are drawn per increment, so packaging does not change which work they hit. A valid workflow
    with another gate, another review policy or a review bypass raises ValueError as not yet
    supported. An increment that is ready at or after the horizon also raises ValueError.
    """
    check_supported(workflow)
    if measurement is not None and measurement.end != span.seconds:
        raise ValueError("measurement end must equal the simulation horizon")
    loops = RevisionLoops() if loops is None else loops
    increments = tuple(increments)
    batches = package_increments(
        increments, workflow.packaging, horizon=span.seconds, root_seed=root_seed, replication=replication
    )
    effort = resolve_service(service_seconds, {increment.increment_id for increment in increments})
    capacity = ReviewCapacity(reviewers, span)

    horizon = Fraction(span.seconds)
    runs = {batch.batch_id: _BatchRun(batch, list(batch.increments), list(batch.abandoned)) for batch in batches}
    packaged: dict[Fraction, list[_BatchRun]] = {}
    leaving: dict[Fraction, list[tuple[_BatchRun, WorkIncrement]]] = {}
    for run in runs.values():
        if run.batch.closed_at is None:
            continue
        packaged.setdefault(Fraction(run.batch.closed_at), []).append(run)
        for increment in run.batch.increments:
            if increment.abandonment_deadline is not None:
                leaving.setdefault(Fraction(increment.abandonment_deadline), []).append((run, increment))
    duty_changes = (at for intervals in capacity.duty.values() for interval in intervals for at in interval)
    # The run returns at the horizon, so later events have no effect.
    events = list({Fraction(0), horizon, *packaged, *leaving, *duty_changes})
    heapq.heapify(events)

    # By purpose, how likely the first draw of an increment and each later one is unfavorable.
    probabilities = {
        "verification": (loops.verification_failure_probability, loops.verification_failure_probability),
        "requested-change": (loops.first_change_probability, loops.repeat_change_probability),
    }
    draws: Counter[tuple[str, str]] = Counter()
    # Active seconds in the measurement window; a visit is demanded in full when it enters the queue.
    demanded = 0
    consumed = repeat_visits = Fraction(0)
    settled: set[tuple[str, str]] = set()

    # Verifications and rework by the time they end. A restart or closure leaves a stale entry behind.
    pending: dict[Fraction, list[_BatchRun]] = {}

    def fails(run: _BatchRun, purpose: str) -> bool:
        """Draw for each increment without a favorable result, which it keeps once it has one."""
        first, repeat = probabilities[purpose]
        failed = False
        for increment in run.members:
            key = (increment.increment_id, purpose)
            if key in settled:
                continue
            draws[key] += 1
            stream = random_stream(root_seed, replication, increment.increment_id, draws[key], purpose)
            if stream.random() < (first if draws[key] == 1 else repeat):
                failed = True
            else:
                settled.add(key)
        return failed

    def wait(run: _BatchRun, state: BatchState, at: Fraction, seconds: float) -> None:
        run.state = state
        run.due_at = at + Fraction(seconds)
        pending.setdefault(run.due_at, []).append(run)
        heapq.heappush(events, run.due_at)

    def verify(run: _BatchRun, at: Fraction) -> None:
        run.verification_count += 1
        wait(run, BatchState.VERIFYING, at, loops.verification_seconds)

    def review_effort(run: _BatchRun) -> int:
        return sum(effort[increment.increment_id] for increment in run.members)

    def result(*, truncated: bool) -> IntegrationResult:
        batches = tuple(run.result() for run in runs.values())
        return IntegrationResult(
            batches,
            capacity.accounting(),
            truncated,
            tuple(
                f"no_eligible_reviewer:{increment.increment_id}"
                for increment in sorted(increments, key=lambda increment: increment.increment_id)
                if not capacity.has_reviewer(increment.author_id, increment.ready_at)
            ),
            None
            if measurement is None or truncated
            else BatchRunMetrics(
                _measure(increments, batches, measurement),
                review_service(capacity.duty_within(measurement), demanded, consumed, repeat_visits),
            ),
        )

    previous = Fraction(0)
    while True:
        now = heapq.heappop(events)
        while events and events[0] == now:
            heapq.heappop(events)
        # As in run_fifo, a time that rounds to the horizon belongs to it.
        if now < horizon and float(now) == horizon:
            continue
        for batch_id, seconds in capacity.serve(previous, now).items():
            runs[batch_id].active_review += seconds
            if measurement is not None:
                # A reviewer works from the start of the interval, which every change of duty begins anew.
                inside = max(Fraction(0), previous + seconds - max(previous, Fraction(measurement.start)))
                consumed += inside
                repeat_visits += inside if runs[batch_id].review_visit_count > 1 else 0
        previous = now
        if now == horizon:
            for run in runs.values():
                if run.ended_at is None:
                    run.end(BatchState.CENSORED, now)
            return result(truncated=False)
        for run, increment in leaving.pop(now, []):
            if run.ended_at is not None:
                continue
            run.members.remove(increment)
            run.abandoned.append(increment)
            if not run.members:
                capacity.withdraw(run.batch.batch_id)
                run.end(BatchState.CLOSED, now)
            elif run.state is BatchState.VERIFYING:
                wait(run, BatchState.VERIFYING, now, loops.verification_seconds)
            elif run.state is BatchState.IN_REVIEW:
                capacity.change_effort(run.batch.batch_id, review_effort(run))
        for batch_id in capacity.finish():
            run = runs[batch_id]
            if fails(run, "requested-change"):
                wait(run, BatchState.REWORK, now, loops.author_response_seconds)
            else:
                run.end(BatchState.INTEGRATED, now)
        for run in packaged.pop(now, []):
            if run.members:
                verify(run, now)
            else:
                run.end(BatchState.CLOSED, now)
        # Without delays, a batch can fail and return several times at one moment.
        while now in pending:
            for run in pending.pop(now):
                if run.due_at != now:
                    continue
                run.due_at = None
                if run.state is BatchState.REWORK:
                    if run.verification_count >= loops.max_verification_attempts:
                        return result(truncated=True)
                    verify(run, now)
                elif fails(run, "verification"):
                    wait(run, BatchState.REWORK, now, loops.author_response_seconds)
                else:
                    run.state = BatchState.QUEUED_FOR_REVIEW
                    run.queued_at = float(now)
                    if measurement is not None and run.queued_at >= measurement.start:
                        demanded += review_effort(run)
        queue = sorted(
            (run for run in runs.values() if run.state is BatchState.QUEUED_FOR_REVIEW),
            key=lambda run: (run.queued_at, run.batch.batch_id),
        )
        waiting = [WaitingReview(run.batch.batch_id, run.batch.author_id, review_effort(run)) for run in queue]
        for batch_id in capacity.start(now, waiting):
            run = runs[batch_id]
            if run.review_visit_count >= loops.max_review_visits:
                return result(truncated=True)
            run.state = BatchState.IN_REVIEW
            run.review_visit_count += 1
        for at in capacity.next_events(now):
            heapq.heappush(events, at)

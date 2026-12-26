"""Take packaged batches of work increments through verification to trunk, with review before, after or not at all.

This is a workflow model beside run_fifo, which stays the pull-request lifecycle. Times are
seconds from the run start. At one time: account preceding service, censor at the horizon,
let abandoned increments leave, finish reviews, start batches that packaging closed, settle
verification, rework and conflict delays, settle the merge queue, then start reviews. A conflict is
checked when a batch would integrate or, with a merge queue, when its group starts. A batch reviewed
after integration creates its review item when it integrates.
"""

import heapq
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields, replace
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
from merge_carlo.simulation.friction import (
    AttemptOutcome,
    Conflict,
    CurveParameter,
    CurveValue,
    Friction,
    FrictionLog,
    FrictionMetrics,
    ResponseCurve,
    VerificationAttempt,
    measure_friction,
)
from merge_carlo.simulation.merge_queue import (
    ItemOutcomes,
    MergeQueue,
    MergeQueueLog,
    MergeQueuePolicy,
    QueueOutcome,
)
from merge_carlo.simulation.metrics import (
    MergeQueueMetrics,
    Metric,
    MetricWindow,
    ReviewService,
    median_p95,
    merge_queue_metrics,
    queue_length,
    review_service,
)
from merge_carlo.simulation.packaging import Batch, PackagingRule, WorkIncrement, package_increments
from merge_carlo.simulation.pipeline import (
    IntegratedBatch,
    PipelineLog,
    PipelineMetrics,
    PipelinePolicy,
    measure_pipeline,
    run_pipeline,
)
from merge_carlo.simulation.randomness import random_stream

IntegrationPolicy = Literal["direct_to_trunk", "short_lived_pull_request", "long_lived_pull_request"]
IntegrationGate = Literal["direct_verification", "merge_queue"]
ReviewPolicy = Literal["blocking_review", "continuous_post_integration_review"]

# Queue parameters that a batch takes from the assumptions of direct verification instead, and where it finds them.
QUEUE_OUTCOME_SOURCES = {
    "member_failure_probability": "verification_failure_probability in the assumptions",
    "merge_conflict_probability": "friction.conflicts.probability",
    "flake_probability": "friction.retries.flake_probability",
    "max_build_attempts": "friction.retries.max_attempts",
}


def reject_queue_outcomes(declared: Iterable[str]) -> None:
    """Raise ValueError for a queue parameter that would give one event of a batch two sources."""
    for name in declared:
        if name in QUEUE_OUTCOME_SOURCES:
            raise ValueError(
                f"merge_queue cannot set {name} with an integration policy, whose batches use "
                f"{QUEUE_OUTCOME_SOURCES[name]} with every gate; declare it only there. "
                "If << copies it, copy from a queue without it, because null does not remove it"
            )


@dataclass(frozen=True, slots=True)
class IntegrationWorkflow:
    """Separate choices of how work is packaged, verified, reviewed, integrated and then deployed.

    An invalid combination raises ValueError here. The two pull-request policies are names for
    declared packaging: the model derives no duration or other behavior from them.
    """

    policy: IntegrationPolicy
    packaging: PackagingRule
    gate: IntegrationGate
    review: ReviewPolicy
    bypass: ReviewBypass | None = None
    # None models no deployment.
    pipeline: PipelinePolicy | None = None
    # None models no flaky verification and no conflicts.
    friction: Friction | None = None
    # Exactly with the gate of that name.
    merge_queue: MergeQueuePolicy | None = None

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
        if self.policy == "direct_to_trunk" and self.friction is not None:
            for name, curve in self.friction.curves().items():
                if curve.input == "branch_age_seconds":
                    raise ValueError(
                        f"{name} is a curve over branch_age_seconds, but direct_to_trunk has no branch; "
                        "use batch_size or intervening_integrations"
                    )
        if self.merge_queue is None:
            if self.gate == "merge_queue":
                raise ValueError("the gate merge_queue needs merge_queue, which declares the queue")
        elif self.gate != "merge_queue":
            raise ValueError(f"merge_queue cannot be combined with the integration gate {self.gate}")
        else:
            reject_queue_outcomes(
                item.name for item in fields(MergeQueuePolicy) if getattr(self.merge_queue, item.name) != item.default
            )


class BatchState(StrEnum):
    """Where a batch is. Integrated, closed and censored are terminal."""

    OPEN = "open"
    VERIFYING = "verifying"
    REWORK = "rework"
    QUEUED_FOR_REVIEW = "queued_for_review"
    IN_REVIEW = "in_review"
    IN_MERGE_QUEUE = "in_merge_queue"
    INTEGRATED = "integrated"
    # Every increment was abandoned.
    CLOSED = "closed"
    CENSORED = "censored"


@dataclass(frozen=True, slots=True)
class BatchResult:
    """What became of one batch.

    `increments` are those it still held when it ended, so exactly the integrated ones of an
    integrated batch. `abandoned` are all that left, also while packaging held the batch open.
    `verification_count` counts attempts, flaky retries included. One that restarts without an
    abandoned increment counts once. With a merge queue, it counts the builds with the batch that
    ended with a result. In a truncated run, a batch that is still open shows its planned content.
    """

    batch: Batch
    state: BatchState
    increments: tuple[WorkIncrement, ...]
    abandoned: tuple[WorkIncrement, ...]
    # None only in a truncated run.
    ended_at: float | None
    verification_count: int
    # Reviews before integration. A review item holds the review after it.
    review_visit_count: int
    active_review_seconds: float
    # Integrated without any human review, before or after.
    review_bypassed: bool


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """The review of one batch after it integrated. Nothing here changes the batch.

    An item that is censored was unfinished at the horizon: it is review debt.
    """

    batch_id: str
    # When the batch integrated.
    queued_at: float
    started_at: float | None
    completed_at: float | None
    reviewer_id: str | None
    active_review_seconds: float
    # The increments for which the completed review has a finding.
    findings: tuple[str, ...]
    censored: bool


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
    # Integrated increments for which no human review is scheduled; undefined without a declared bypass.
    bypassed_increments: Metric
    batch_size_median: Metric
    batch_size_p95: Metric
    # From the opening of a batch until packaging closes it.
    batch_age_median: Metric
    batch_age_p95: Metric
    # From the opening of a batch until it integrates; undefined without a pull-request branch.
    branch_lifetime_median: Metric
    branch_lifetime_p95: Metric
    open_batches_end: int
    # Batches that wait for a blocking review to start, unlike the items that wait after integration.
    # These four are undefined if the workflow rules out every blocking review.
    blocking_review_queue_peak: Metric
    blocking_review_queue_time_average: Metric
    completed_blocking_reviews: Metric
    blocking_reviews_requesting_changes: Metric


@dataclass(frozen=True, slots=True)
class PostIntegrationReviewMetrics:
    """Review items in the window, also if created before; docs/limitations.md defines each field."""

    # Debt at the start + created = completed + debt at the end.
    review_debt_start: int
    created_items: int
    completed_items: int
    review_debt_end: int
    unreviewed_increments_end: int
    # From integration to the horizon, for the debt at the end.
    review_debt_age_median: Metric
    review_debt_age_p95: Metric
    # Reviews that start in the window: the sample of integration_to_review_start_*.
    started_reviews: int
    integration_to_review_start_median: Metric
    integration_to_review_start_p95: Metric
    integration_to_review_completion_median: Metric
    integration_to_review_completion_p95: Metric
    reviews_with_findings: int
    # Items whose review has not started, unlike review debt.
    waiting_items_peak: int
    waiting_items_time_average: float


@dataclass(frozen=True, slots=True)
class BatchRunMetrics:
    integration: IntegrationMetrics
    review_service: ReviewService
    friction: FrictionMetrics
    # None without review after integration.
    post_integration_review: PostIntegrationReviewMetrics | None = None
    # None without a pipeline and at the deployment limit.
    pipeline: PipelineMetrics | None = None
    # An increment needed more attempts than the pipeline allows. Everything else here is complete.
    deployment_limit_reached: bool = False
    # None without a merge queue. An entry is a batch.
    merge_queue: MergeQueueMetrics | None = None


@dataclass(frozen=True, slots=True)
class IntegrationResult:
    """Batches in the order of packaging. A truncated run is a diagnostic without a usable outcome.

    Only a limit of the integration truncates it. If the pipeline reaches its own limit, only the log
    of the pipeline is truncated.
    """

    batches: tuple[BatchResult, ...]
    reviewers: tuple[ReviewerAccounting, ...]
    engine_truncated: bool
    limitations: tuple[str, ...] = ()
    # None without a measurement window and in a truncated run.
    metrics: BatchRunMetrics | None = None
    # In the order of their batches; None without review after integration.
    review_items: tuple[ReviewItem, ...] | None = None
    # None without a pipeline, and in a run that was truncated before it.
    pipeline: PipelineLog | None = None
    # None without declared friction. Its attempts are empty with a merge queue, whose builds verify the batches.
    friction: FrictionLog | None = None
    # None without a merge queue. An item is a batch, and a revision counts its reworks from one.
    merge_queue: MergeQueueLog | None = None


@dataclass(slots=True)
class _ReviewItem:
    started_at: float | None = None
    completed_at: float | None = None
    reviewer_id: str | None = None
    active_review: Fraction = field(default_factory=Fraction)
    findings: tuple[str, ...] = ()


@dataclass(slots=True)
class _BatchRun:
    batch: Batch
    members: list[WorkIncrement]
    abandoned: list[WorkIncrement]
    state: BatchState = BatchState.OPEN
    # When the running verification, rework or conflict delay ends.
    due_at: Fraction | None = None
    # Attempts of the running verification, of which verification_count has the total.
    attempts: int = 0
    attempt_started_at: float | None = None
    # The running conflict delay.
    conflict: Conflict | None = None
    # In the merge queue; every rework makes a new one.
    revision: int = 1
    # When the batch last took trunk as its base.
    base_at: Fraction = field(default_factory=Fraction)
    queued_at: float = 0
    ended_at: float | None = None
    verification_count: int = 0
    review_visit_count: int = 0
    active_review: Fraction = field(default_factory=Fraction)
    review_bypassed: bool = False
    # Only for a batch that integrated before its review.
    item: _ReviewItem | None = None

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
            self.review_bypassed,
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


def _measure_blocking_reviews(
    waits: list[tuple[float, float | None]],
    reviews: list[tuple[float, bool]],
    window: MetricWindow,
    workflow: IntegrationWorkflow,
) -> tuple[Metric, Metric, Metric, Metric]:
    if workflow.review != "blocking_review":
        return (Metric(None, "reviewed_after_integration"),) * 4
    if workflow.bypass == ReviewBypass(1, 0):
        return (Metric(None, "every_review_bypassed"),) * 4
    peak, time_average = queue_length(waits, window)
    # Every completion is before the horizon.
    inside = [requested_changes for at, requested_changes in reviews if at >= window.start]
    return Metric(peak), Metric(time_average), Metric(len(inside)), Metric(sum(inside))


def _measure(
    increments: tuple[WorkIncrement, ...],
    batches: tuple[BatchResult, ...],
    waits: list[tuple[float, float | None]],
    reviews: list[tuple[float, bool]],
    window: MetricWindow,
    workflow: IntegrationWorkflow,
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

    lifetimes = (
        (Metric(None, "no_pull_request_branch"),) * 2
        if workflow.policy == "direct_to_trunk"
        else per_batch([at - result.batch.opened_at for result, at in inside])
    )
    return IntegrationMetrics(
        sum(at < window.start for at in ready) - sum(at < window.start for at in ended),
        sum(at >= window.start for at in ready),
        len(delays),
        sum(at >= window.start for at in left),
        sum(len(result.increments) for result in unfinished),
        *median_p95(delays, "no_integrated_increments"),
        len(inside),
        Metric(None, "no_review_bypass")
        if workflow.bypass is None
        else Metric(sum(len(result.increments) for result, _ in inside if result.review_bypassed)),
        *per_batch([float(len(result.increments)) for result, _ in inside]),
        *per_batch([r.batch.closed_at - r.batch.opened_at for r, _ in inside if r.batch.closed_at is not None]),
        *lifetimes,
        len(unfinished),
        *_measure_blocking_reviews(waits, reviews, window, workflow),
    )


def _measure_items(
    items: tuple[ReviewItem, ...], batches: tuple[BatchResult, ...], window: MetricWindow
) -> PostIntegrationReviewMetrics:
    """Measure the reviews of a complete run, whose window ends at the horizon."""
    # Every start and completion is before the horizon.
    started = [
        item.started_at - item.queued_at
        for item in items
        if item.started_at is not None and item.started_at >= window.start
    ]
    completed = [
        (item, item.completed_at - item.queued_at)
        for item in items
        if item.completed_at is not None and item.completed_at >= window.start
    ]
    debt = {item.batch_id: window.end - item.queued_at for item in items if item.censored}
    return PostIntegrationReviewMetrics(
        sum(
            item.queued_at < window.start and (item.completed_at is None or item.completed_at >= window.start)
            for item in items
        ),
        sum(item.queued_at >= window.start for item in items),
        len(completed),
        len(debt),
        sum(len(result.increments) for result in batches if result.batch.batch_id in debt),
        *median_p95(list(debt.values()), "no_review_debt"),
        len(started),
        *median_p95(started, "no_started_reviews"),
        *median_p95([elapsed for _, elapsed in completed], "no_completed_reviews"),
        sum(bool(item.findings) for item, _ in completed),
        *queue_length(((item.queued_at, item.started_at) for item in items), window),
    )


def _measure_queue(
    log: MergeQueueLog, policy: MergeQueuePolicy, friction: Friction | None, window: MetricWindow
) -> MergeQueueMetrics:
    """Measure a queue of batches. What its scenario does not declare has a reason instead of a zero."""
    measured = merge_queue_metrics(log, policy, window)
    if friction is None or friction.retries is None:
        undeclared = Metric(None, "no_flaky_verification")
        measured = replace(measured, flaky_retry_builds=undeclared, retry_exhausted_ejections=undeclared)
    if friction is None or friction.conflicts is None:
        measured = replace(measured, merge_conflict_ejections=Metric(None, "no_declared_conflicts"))
    return measured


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
    """Run batches through their gate over [0, span.seconds).

    `service_seconds` is the active effort per increment and review visit. In `loops`, the author
    response is the rework delay, and the limits apply per batch. Failures, requested changes,
    findings, conflicts and a bypass are drawn per increment, so with equal probabilities neither packaging nor the
    gate changes which work they hit, unless the horizon or a deadline comes first. With a merge queue, its group
    builds are the only verification: the verification time and its limit of attempts have no effect, and the queue has
    limits of its own.
    A finding of a review after integration is the first requested change of its increment, and
    has no consequence. A pipeline deploys what has integrated once the integration is complete,
    and changes nothing about it. An increment that is ready at or after the horizon raises ValueError.
    """
    if measurement is not None and measurement.end != span.seconds:
        raise ValueError("measurement end must equal the simulation horizon")
    loops = RevisionLoops() if loops is None else loops
    friction = workflow.friction
    retries, conflicts = (None, None) if friction is None else (friction.retries, friction.conflicts)
    increments = tuple(increments)
    batches = package_increments(
        increments, workflow.packaging, horizon=span.seconds, root_seed=root_seed, replication=replication
    )
    effort = resolve_service(service_seconds, {increment.increment_id for increment in increments})
    capacity = ReviewCapacity(reviewers, span)
    # Increments that need no human review of their own.
    exempt: set[str] = set()
    if workflow.bypass is not None:
        for increment in increments:
            eligible, audited = workflow.bypass.draw(
                increment.increment_id,
                labeled=increment.bypass_eligible,
                root_seed=root_seed,
                replication=replication,
            )
            if eligible and not audited:
                exempt.add(increment.increment_id)

    horizon = Fraction(span.seconds)
    runs = {
        batch.batch_id: _BatchRun(
            batch, list(batch.increments), list(batch.abandoned), base_at=Fraction(batch.opened_at)
        )
        for batch in batches
    }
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

    draws: Counter[tuple[str, str]] = Counter()
    # Active seconds in the measurement window; a visit is demanded in full when it enters the queue.
    demanded = 0
    consumed = repeat_visits = Fraction(0)
    settled: set[tuple[str, str]] = set()
    # How likely the first and each later verification draw of an increment fails.
    failure = (loops.verification_failure_probability, loops.verification_failure_probability)

    # Verifications, rework and conflict delays by the time they end. A restart or closure leaves a stale entry behind.
    pending: dict[Fraction, list[_BatchRun]] = {}
    # When batches reached trunk, in order.
    trunk: list[float] = []
    finished_attempts: list[VerificationAttempt] = []
    finished_conflicts: list[Conflict] = []
    curve_values: list[CurveValue] = []
    # When each wait for a blocking review began and ended, without an end at the horizon.
    review_waits: list[tuple[float, float | None]] = []
    # When each blocking review completed, and whether it requested changes.
    blocking_reviews: list[tuple[float, bool]] = []

    def undecided(run: _BatchRun, purpose: str) -> list[str]:
        """Return the increments without a favorable result, which are the ones that draw."""
        return [i.increment_id for i in run.members if (i.increment_id, purpose) not in settled]

    def next_unfavorable(run: _BatchRun, purpose: str, first: float, repeat: float) -> tuple[str, ...]:
        """Return the increments whose next draw is unfavorable, without using it up.

        `first` is how likely the first draw of an increment is unfavorable, and `repeat` each later one.
        """
        failed = []
        for name in undecided(run, purpose):
            number = draws[name, purpose] + 1
            stream = random_stream(root_seed, replication, name, number, purpose)
            if stream.random() < (first if number == 1 else repeat):
                failed.append(name)
        return tuple(failed)

    def unfavorable(run: _BatchRun, purpose: str, first: float, repeat: float) -> tuple[str, ...]:
        """Draw for each increment without a favorable result, which it keeps; return those that still have none."""
        failed = next_unfavorable(run, purpose, first, repeat)
        for name in undecided(run, purpose):
            draws[name, purpose] += 1
            if name not in failed:
                settled.add((name, purpose))
        return failed

    def resolve(value: float | ResponseCurve, parameter: CurveParameter, run: _BatchRun, at: Fraction) -> float:
        """Return a declared value, or the one that its curve gives this batch now."""
        if not isinstance(value, ResponseCurve):
            return value
        inputs = {
            "branch_age_seconds": at - Fraction(run.batch.opened_at),
            "batch_size": Fraction(len(run.members)),
            # Strictly between, so that the order within one moment has no effect. Saved times decide what one moment
            # is, because sums of the same decimal seconds can differ in their exact values.
            "intervening_integrations": Fraction(
                max(0, bisect_left(trunk, float(at)) - bisect_right(trunk, float(run.base_at)))
            ),
        }
        read, extrapolated = value.read(inputs[value.input])
        curve_values.append(
            CurveValue(run.batch.batch_id, float(at), parameter, float(inputs[value.input]), read, extrapolated)
        )
        return read

    def wait(run: _BatchRun, state: BatchState, at: Fraction, seconds: float) -> None:
        run.state = state
        run.due_at = at + Fraction(seconds)
        pending.setdefault(run.due_at, []).append(run)
        heapq.heappush(events, run.due_at)

    def attempt(run: _BatchRun, at: Fraction) -> bool:
        """Start a verification attempt; return False if the batch has no attempt left."""
        if run.verification_count >= loops.max_verification_attempts:
            return False
        run.verification_count += 1
        run.attempts += 1
        run.attempt_started_at = float(at)
        wait(run, BatchState.VERIFYING, at, loops.verification_seconds)
        return True

    def finish_attempt(run: _BatchRun, at: Fraction | None, outcome: AttemptOutcome | None) -> None:
        if run.attempt_started_at is not None:
            ended_at = None if at is None else float(at)
            finished_attempts.append(
                VerificationAttempt(
                    run.batch.batch_id, run.verification_count, run.attempt_started_at, ended_at, outcome
                )
            )
            run.attempt_started_at = None

    def finish_conflict(run: _BatchRun, at: Fraction | None) -> None:
        if run.conflict is not None:
            finished_conflicts.append(replace(run.conflict, delay_ended_at=None if at is None else float(at)))
            run.conflict = None

    def settle_attempt(run: _BatchRun, at: Fraction) -> AttemptOutcome:
        """Draw how the attempt that ends now ended; a failing increment comes before a flake."""
        outcome = AttemptOutcome.PASSED
        if unfavorable(run, "verification", *failure):
            outcome = AttemptOutcome.INCREMENT_FAILURE
        elif retries is not None:
            flakes = resolve(retries.flake_probability, "flake_probability", run, at)
            # A batch has the identifier of the increment that opened it, so packaging policies can share this draw.
            stream = random_stream(
                root_seed, replication, run.batch.batch_id, run.verification_count, "verification-flake"
            )
            if stream.random() < flakes:
                exhausted = run.attempts >= retries.max_attempts
                outcome = AttemptOutcome.RETRY_EXHAUSTED if exhausted else AttemptOutcome.FLAKY_RETRY
        finish_attempt(run, at, outcome)
        return outcome

    def stopped_by_conflict(run: _BatchRun, at: Fraction) -> bool:
        """Check the batch for conflicts; if one of its increments has one, the batch waits for the conflict delay."""
        if conflicts is None:
            return False
        probability = resolve(conflicts.probability, "conflict_probability", run, at)
        conflicting = unfavorable(run, "integration-conflict", probability, probability)
        if not conflicting:
            return False
        run.conflict = Conflict(run.batch.batch_id, float(at), conflicting, None)
        delay = conflicts.delay_seconds
        if delay is None:
            seconds = loops.author_response_seconds
        elif isinstance(delay, ResponseCurve):
            seconds = resolve(delay, "conflict_delay_seconds", run, at)
        else:
            number = draws[conflicting[0], "integration-conflict"]
            stream = random_stream(root_seed, replication, conflicting[0], number, "conflict-delay")
            seconds = delay[int(stream.integers(len(delay)))]
        wait(run, BatchState.REWORK, at, seconds)
        return True

    def integrate(run: _BatchRun, at: Fraction) -> None:
        trunk.append(float(at))
        run.end(BatchState.INTEGRATED, at)
        if workflow.review == "blocking_review":
            run.review_bypassed = run.review_visit_count == 0
        else:
            run.item = _ReviewItem()
            demand_review(run, at)

    def review_effort(run: _BatchRun) -> int:
        return sum(effort[increment.increment_id] for increment in run.members)

    def demand_review(run: _BatchRun, at: Fraction) -> None:
        nonlocal demanded
        run.queued_at = float(at)
        if measurement is not None and run.queued_at >= measurement.start:
            demanded += review_effort(run)

    def stop_waiting(run: _BatchRun, at: float | None) -> None:
        if run.state is BatchState.QUEUED_FOR_REVIEW:
            review_waits.append((run.queued_at, at))

    def go_on(run: _BatchRun, at: Fraction) -> None:
        """Take a batch on that is verified or has a merge queue ahead: to a blocking review it needs, or to trunk."""
        # A batch that was reviewed once needs its later reviews too, whoever left it.
        exempted = run.review_visit_count == 0 and exempt.issuperset(i.increment_id for i in run.members)
        if workflow.review == "blocking_review" and not exempted:
            run.state = BatchState.QUEUED_FOR_REVIEW
            demand_review(run, at)
        else:
            approach_trunk(run, at)

    def approach_trunk(run: _BatchRun, at: Fraction) -> None:
        if queue is not None:
            run.state = BatchState.IN_MERGE_QUEUE
            queue.enqueue(run.batch.batch_id, run.revision, at)
        elif not stopped_by_conflict(run, at):
            integrate(run, at)

    def start(run: _BatchRun, at: Fraction) -> bool:
        """Start a batch after packaging or rework; return False if a limit stops the run."""
        if queue is None:
            return attempt(run, at)
        go_on(run, at)
        return not queue.limit_reached

    def conflicts_in_queue(batch_id: str, at: Fraction) -> bool:
        run = runs[batch_id]
        # An increment that has passed its check keeps that result, so a curve has nothing left to decide.
        return bool(undecided(run, "integration-conflict")) and stopped_by_conflict(run, at)

    def fails_in_queue(batch_id: str) -> bool:
        # The draw is used up only when the batch leaves, because several builds can ask for it.
        return bool(next_unfavorable(runs[batch_id], "verification", *failure))

    def flake_probability_in_queue(batch_ids: tuple[str, ...], at: Fraction) -> float:
        if retries is None:
            return 0
        return max(resolve(retries.flake_probability, "flake_probability", runs[name], at) for name in batch_ids)

    def settle_queue(at: Fraction) -> bool:
        """Apply what the merge queue decides now; return whether any batch left it."""
        if queue is None:
            return False
        departures = queue.advance(at)
        for batch_id, outcome in departures:
            run = runs[batch_id]
            if outcome is QueueOutcome.MERGED:
                integrate(run, at)
            elif outcome is QueueOutcome.RETRY_EXHAUSTED:
                approach_trunk(run, at)
            elif outcome is QueueOutcome.MEMBER_FAILURE:
                unfavorable(run, "verification", *failure)
                wait(run, BatchState.REWORK, at, loops.author_response_seconds)
            # The check for conflicts has already sent a batch with one to wait.
        return bool(departures)

    queue_policy = workflow.merge_queue
    if queue_policy is not None and retries is not None:
        queue_policy = replace(queue_policy, max_build_attempts=retries.max_attempts)
    queue = (
        None
        if queue_policy is None
        else MergeQueue(
            queue_policy,
            root_seed=root_seed,
            replication=replication,
            outcomes=ItemOutcomes(
                conflicts=conflicts_in_queue, fails=fails_in_queue, flake_probability=flake_probability_in_queue
            ),
        )
    )

    def result(*, truncated: bool) -> IntegrationResult:
        queue_log = None if queue is None else queue.log()
        if queue_log is not None:
            for build in queue_log.builds:
                if build.outcome not in (None, "invalidated"):
                    for batch_id, *_ in build.members:
                        runs[batch_id].verification_count += 1
        batches = tuple(run.result() for run in runs.values())
        items = (
            None
            if workflow.review == "blocking_review"
            else tuple(
                ReviewItem(
                    run.batch.batch_id,
                    run.queued_at,
                    item.started_at,
                    item.completed_at,
                    item.reviewer_id,
                    float(item.active_review),
                    item.findings,
                    censored=not truncated and item.completed_at is None,
                )
                for run in runs.values()
                if (item := run.item) is not None
            )
        )
        policy = workflow.pipeline
        log = (
            None
            if policy is None or truncated
            else run_pipeline(
                (
                    IntegratedBatch(result.batch.batch_id, result.ended_at, result.increments)
                    for result in batches
                    if result.state is BatchState.INTEGRATED and result.ended_at is not None
                ),
                policy,
                span=span,
                root_seed=root_seed,
                replication=replication,
            )
        )
        limit_reached = log is not None and log.engine_truncated
        for run in runs.values():
            finish_attempt(run, None, None)
            finish_conflict(run, None)
        friction_log = FrictionLog(
            tuple(sorted(finished_attempts, key=lambda item: (item.started_at, item.batch_id, item.number))),
            tuple(sorted(finished_conflicts, key=lambda item: (item.at, item.batch_id))),
            tuple(curve_values),
        )
        return IntegrationResult(
            batches,
            capacity.accounting(),
            truncated,
            tuple(
                f"no_eligible_reviewer:{increment.increment_id}"
                for increment in sorted(increments, key=lambda increment: increment.increment_id)
                if increment.increment_id not in exempt
                and not capacity.has_reviewer(increment.author_id, increment.ready_at)
            ),
            None
            if measurement is None or truncated
            else BatchRunMetrics(
                _measure(increments, batches, review_waits, blocking_reviews, measurement, workflow),
                review_service(capacity.duty_within(measurement), demanded, consumed, repeat_visits),
                measure_friction(
                    friction_log,
                    friction,
                    (
                        (result.batch.batch_id, len(result.increments), result.verification_count)
                        for result in batches
                        if result.state is BatchState.INTEGRATED
                        and result.ended_at is not None
                        and result.ended_at >= measurement.start
                    ),
                    measurement,
                    queued=queue is not None,
                ),
                None if items is None else _measure_items(items, batches, measurement),
                None if policy is None or log is None or limit_reached else measure_pipeline(log, policy, measurement),
                limit_reached,
                None
                if queue_log is None or queue_policy is None
                else _measure_queue(queue_log, queue_policy, friction, measurement),
            ),
            items,
            log,
            None if friction is None else friction_log,
            queue_log,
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
            reviewed = runs[batch_id].item or runs[batch_id]
            reviewed.active_review += seconds
            if measurement is not None:
                # A reviewer works from the start of the interval, which every change of duty begins anew.
                inside = max(Fraction(0), previous + seconds - max(previous, Fraction(measurement.start)))
                consumed += inside
                repeat_visits += inside if runs[batch_id].review_visit_count > 1 else 0
        previous = now
        if now == horizon:
            for run in runs.values():
                if run.ended_at is None:
                    stop_waiting(run, None)
                    run.end(BatchState.CENSORED, now)
            return result(truncated=False)
        for run, increment in leaving.pop(now, []):
            if run.ended_at is not None:
                continue
            run.members.remove(increment)
            run.abandoned.append(increment)
            if not run.members:
                capacity.withdraw(run.batch.batch_id)
                if queue is not None:
                    queue.withdraw(run.batch.batch_id, QueueOutcome.ABANDONED, now)
                finish_attempt(run, now, None)
                finish_conflict(run, now)
                stop_waiting(run, float(now))
                run.end(BatchState.CLOSED, now)
            elif run.state is BatchState.VERIFYING:
                wait(run, BatchState.VERIFYING, now, loops.verification_seconds)
            elif run.state is BatchState.IN_REVIEW:
                capacity.change_effort(run.batch.batch_id, review_effort(run))
            elif queue is not None and run.state is BatchState.IN_MERGE_QUEUE:
                queue.change(run.batch.batch_id, now)
        for batch_id in capacity.finish():
            run = runs[batch_id]
            changes = unfavorable(
                run, "requested-change", loops.first_change_probability, loops.repeat_change_probability
            )
            if run.item is not None:
                run.item.completed_at = float(now)
                run.item.findings = changes
            else:
                blocking_reviews.append((float(now), bool(changes)))
                if changes:
                    wait(run, BatchState.REWORK, now, loops.author_response_seconds)
                else:
                    approach_trunk(run, now)
        for run in packaged.pop(now, []):
            if run.members:
                start(run, now)
            else:
                run.end(BatchState.CLOSED, now)
        # Without delays, a batch can fail and return several times at one moment.
        while now in pending or settle_queue(now):
            for run in pending.pop(now, []):
                if run.due_at != now:
                    continue
                run.due_at = None
                if run.state is BatchState.REWORK:
                    if run.conflict is not None:
                        finish_conflict(run, now)
                        run.base_at = now
                    run.attempts = 0
                    run.revision += 1
                    outcome = None
                else:
                    outcome = settle_attempt(run, now)
                if outcome in (None, AttemptOutcome.FLAKY_RETRY):
                    if not start(run, now):
                        return result(truncated=True)
                elif outcome is AttemptOutcome.PASSED:
                    go_on(run, now)
                else:
                    wait(run, BatchState.REWORK, now, loops.author_response_seconds)
        if queue is not None:
            if queue.limit_reached:
                return result(truncated=True)
            if (due := queue.next_event()) is not None:
                heapq.heappush(events, due)
        review_queue = sorted(
            (
                run
                for run in runs.values()
                if run.state is BatchState.QUEUED_FOR_REVIEW or (run.item is not None and run.item.started_at is None)
            ),
            key=lambda run: (run.queued_at, run.batch.batch_id),
        )
        waiting = [WaitingReview(run.batch.batch_id, run.batch.author_id, review_effort(run)) for run in review_queue]
        for batch_id, reviewer_id in capacity.start(now, waiting).items():
            run = runs[batch_id]
            if run.item is not None:
                run.item.started_at = float(now)
                run.item.reviewer_id = reviewer_id
                continue
            if run.review_visit_count >= loops.max_review_visits:
                return result(truncated=True)
            stop_waiting(run, float(now))
            run.state = BatchState.IN_REVIEW
            run.review_visit_count += 1
        for at in capacity.next_events(now):
            heapq.heappush(events, at)

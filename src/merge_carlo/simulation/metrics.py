"""Measurement-window accounting without pooled PR summaries; only the merge queue is measured from its log."""

import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

import numpy as np

from merge_carlo.simulation.domain import PullRequest
from merge_carlo.simulation.domain import PullRequestState as State
from merge_carlo.simulation.merge_queue import MergeQueueLog, MergeQueuePolicy, QueueOutcome, QueueVisit

# What one arrival or merge counts. Differences between counts need the same unit on both sides.
type WorkUnit = Literal["pull_request", "batch"]
# One visit may need up to 1.8e308 s, the largest float. Beyond this limit, sums and differences could overflow.
MAX_DEMANDED_SECONDS = 1e300


@dataclass(frozen=True, slots=True)
class Metric:
    value: float | None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class MetricWindow:
    start: float
    end: float
    fixed_horizon_seconds: float
    backlog_threshold: int

    def __post_init__(self) -> None:
        if not all(math.isfinite(t) for t in (self.start, self.end, self.fixed_horizon_seconds)):
            raise ValueError("measurement times must be finite")
        if not 0 <= self.start < self.end or self.fixed_horizon_seconds <= 0:
            raise ValueError("measurement window and fixed horizon must be positive")
        if type(self.backlog_threshold) is not int or self.backlog_threshold < 0:
            raise ValueError("backlog threshold must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class HorizonShare:
    total: int
    eligible: int
    excluded: int
    share: Metric


@dataclass(frozen=True, slots=True)
class MetricDictionary:
    arrivals: int
    merges: int
    abandonments: int
    wip_start: int
    wip_end: int
    queue_peak: int
    queue_time_average: float
    backlog_exceeded: int
    first_review_median: Metric
    first_review_p95: Metric
    ready_to_merge_median: Metric
    ready_to_merge_p95: Metric
    queue_wait_seconds: float
    reviewed: HorizonShare
    merged: HorizonShare
    unresolved_share: Metric
    review_utilization: Metric
    requested_changes: int
    unreviewed_merges: int
    # First reviews decided in the window: the sample of first_review_* and first_decision_*.
    first_decisions: int
    first_decision_median: Metric
    first_decision_p95: Metric
    # Merges in the window after human review: the sample of every per-PR clock below.
    reviewed_merges: int
    reviewed_merge_median: Metric
    reviewed_merge_p95: Metric
    ready_to_first_review_median: Metric
    ready_to_first_review_p95: Metric
    first_review_to_merge_median: Metric
    first_review_to_merge_p95: Metric
    initial_verification_median: Metric
    initial_verification_p95: Metric
    first_queue_wait_median: Metric
    first_queue_wait_p95: Metric
    repeat_queue_wait_median: Metric
    repeat_queue_wait_p95: Metric
    active_review_median: Metric
    active_review_p95: Metric
    review_visits_median: Metric
    review_visits_p95: Metric
    author_response_median: Metric
    author_response_p95: Metric
    # Open work is every ready PR until merge or closure. Its sample at arrivals is `arrivals`.
    wip_time_average: float
    arrival_wip_median: Metric
    arrival_wip_p95: Metric
    # Mean number of checks of the merged PRs, including checks before the window.
    verification_attempts_per_merge: Metric


@dataclass(frozen=True, slots=True)
class ReviewService:
    """Reviewer seconds in the window over all work, including carry-in."""

    duty_seconds: float
    # The whole effort of each visit that enters the review queue in the window, finished or not.
    demanded_seconds: Metric
    # Service given in the window, also to visits that entered the queue before it.
    consumed_seconds: float
    repeat_visit_seconds: float


@dataclass(frozen=True, slots=True)
class MergeQueueMetrics:
    """The merge queue in the window over all work; "Merge queue measures" in docs/limitations.md defines each field."""

    # Merges in the window, from the enqueue time of the entry that merged.
    enqueue_to_merge_median: Metric
    enqueue_to_merge_p95: Metric
    # Entries whose group starts in the window: the sample of enqueue_to_start_*.
    started_entries: int
    enqueue_to_start_median: Metric
    enqueue_to_start_p95: Metric
    # Builds that start in the window. The five causes add up to all of them.
    builds: int
    builds_per_merge: Metric
    new_group_builds: int
    bisect_builds: int
    # This one and the conflicts and exhausted retries below have a reason if batches do not declare such friction.
    flaky_retry_builds: int | Metric
    member_left_builds: int
    earlier_ejection_builds: int
    # Members of the first build of each group: one sample per new_group build.
    group_size_p05: Metric
    group_size_median: Metric
    group_size_p95: Metric
    member_failure_ejections: int
    merge_conflict_ejections: int | Metric
    retry_exhausted_ejections: int | Metric
    abandoned_ejections: int
    superseded_ejections: int
    # Every entry in the queue: waiting, building, or passed behind an earlier group.
    length_peak: int
    length_time_average: float
    # Share of the declared build slots in use, not of runner capacity.
    build_concurrency_utilization: float
    censored_entries: int


@dataclass(frozen=True, slots=True)
class RunMetrics:
    all_work: MetricDictionary
    new_ready: MetricDictionary
    review_service: ReviewService
    # None without a merge queue.
    merge_queue: MergeQueueMetrics | None = None


@dataclass(frozen=True, slots=True)
class MetricSummary:
    total: int
    defined: int
    excluded: int
    median: Metric
    low: Metric
    high: Metric


def _quantile(values: list[float], q: float, reason: str) -> Metric:
    return Metric(float(np.quantile(values, q))) if values else Metric(None, reason)


def median_p95(values: list[float], reason: str) -> tuple[Metric, Metric]:
    if not values:
        return Metric(None, reason), Metric(None, reason)
    median, p95 = np.quantile(values, (0.5, 0.95))
    return Metric(float(median)), Metric(float(p95))


def _clipped(spans: Iterable[tuple[float, float | None]], window: MetricWindow) -> list[tuple[float, float]]:
    """Return the part of each span in the window; a span without an end lasts until the horizon."""
    parts = ((max(start, window.start), window.end if end is None else end) for start, end in spans)
    return [(start, end) for start, end in parts if start < end]


def queue_length(stays: Iterable[tuple[float, float | None]], window: MetricWindow) -> tuple[int, float]:
    """Return the peak and the time average of how many entries are in a queue, from when each enters and leaves.

    The peak is settled after every event at one time: an entry that leaves makes room for one that enters.
    """
    inside = _clipped(stays, window)
    entered, departed = sorted(start for start, _ in inside), sorted(end for _, end in inside)
    return (
        max((bisect_right(entered, at) - bisect_right(departed, at) for at in entered), default=0),
        math.fsum(end - start for start, end in inside) / (window.end - window.start),
    )


def review_service(duty: Fraction, demanded: float, consumed: Fraction, repeat_visits: Fraction) -> ReviewService:
    return ReviewService(
        float(duty),
        Metric(float(demanded)) if demanded <= MAX_DEMANDED_SECONDS else Metric(None, "exceeds_number_range"),
        float(consumed),
        float(repeat_visits),
    )


def summarize_metrics(metrics: Iterable[Metric]) -> MetricSummary:
    """Median and central 90% of run-level values, using linear quantiles.

    Consumers select a field from persisted replication rows, separately for
    each assumption/scenario/level. Undefined runs are counted, never imputed.
    """
    rows = tuple(metrics)
    values = [m.value for m in rows if m.value is not None]
    return MetricSummary(
        len(rows),
        len(values),
        len(rows) - len(values),
        *(_quantile(values, q, "no_defined_replications") for q in (0.5, 0.05, 0.95)),
    )


def merge_queue_metrics(log: MergeQueueLog, policy: MergeQueuePolicy, window: MetricWindow) -> MergeQueueMetrics:
    """Measure a complete run; its window ends at the horizon, where entries without an outcome are censored."""

    def inside(at: float) -> bool:
        return window.start <= at < window.end

    left = [(v, v.left_at) for v in log.visits if v.left_at is not None and inside(v.left_at)]
    merge_delays = [at - v.enqueued_at for v, at in left if v.outcome is QueueOutcome.MERGED]
    outcomes = Counter(v.outcome for v, _ in left)
    first_builds = [build for build in log.builds if build.cause == "new_group"]
    group_starts = {member: build.started_at for build in first_builds for member in build.members}

    def group_start(visit: QueueVisit) -> float | None:
        # An entry with a conflict leaves when its group starts, so no build includes it.
        if visit.outcome is QueueOutcome.MERGE_CONFLICT:
            return visit.left_at
        return group_starts.get((visit.item_id, visit.revision, visit.attempt))

    waits = [at - v.enqueued_at for v in log.visits if (at := group_start(v)) is not None and inside(at)]
    causes = Counter(build.cause for build in log.builds if inside(build.started_at))
    sizes = [float(len(build.members)) for build in first_builds if inside(build.started_at)]
    length_peak, length_time_average = queue_length(((v.enqueued_at, v.left_at) for v in log.visits), window)
    # Exact, so that rounding cannot push the share of the slots above one.
    building = sum(
        Fraction(end) - Fraction(start)
        for start, end in _clipped(((b.started_at, b.ended_at) for b in log.builds), window)
    )
    slots = policy.max_concurrent_builds * (Fraction(window.end) - Fraction(window.start))
    merge_median, merge_p95 = median_p95(merge_delays, "no_merges")
    start_median, start_p95 = median_p95(waits, "no_started_entries")
    return MergeQueueMetrics(
        enqueue_to_merge_median=merge_median,
        enqueue_to_merge_p95=merge_p95,
        started_entries=len(waits),
        enqueue_to_start_median=start_median,
        enqueue_to_start_p95=start_p95,
        builds=causes.total(),
        builds_per_merge=Metric(causes.total() / len(merge_delays)) if merge_delays else Metric(None, "no_merges"),
        new_group_builds=causes["new_group"],
        bisect_builds=causes["bisect"],
        flaky_retry_builds=causes["flaky_retry"],
        member_left_builds=causes["member_left"],
        earlier_ejection_builds=causes["earlier_ejection"],
        group_size_p05=_quantile(sizes, 0.05, "no_started_groups"),
        group_size_median=_quantile(sizes, 0.5, "no_started_groups"),
        group_size_p95=_quantile(sizes, 0.95, "no_started_groups"),
        member_failure_ejections=outcomes[QueueOutcome.MEMBER_FAILURE],
        merge_conflict_ejections=outcomes[QueueOutcome.MERGE_CONFLICT],
        retry_exhausted_ejections=outcomes[QueueOutcome.RETRY_EXHAUSTED],
        abandoned_ejections=outcomes[QueueOutcome.ABANDONED],
        superseded_ejections=outcomes[QueueOutcome.SUPERSEDED],
        length_peak=length_peak,
        length_time_average=length_time_average,
        build_concurrency_utilization=float(building / slots),
        censored_entries=sum(v.outcome is None for v in log.visits),
    )


class Measurement:
    """Internal engine accumulator: interval integrals and first completions."""

    def __init__(self, window: MetricWindow) -> None:
        self.window = window
        self.queue_area = [0.0, 0.0]
        self.queue_peak = [0, 0]
        # Exact, so that rounding cannot push the service above the duty.
        self.service = [Fraction(0), Fraction(0)]
        self.repeat_service = Fraction(0)
        self.demanded = 0.0
        self.changes = [0, 0]
        self.first_completed: dict[str, float] = {}

    def advance(
        self, states: Mapping[str, PullRequest], previous: Fraction, now: Fraction, served: Mapping[str, Fraction]
    ) -> None:
        """Add one interval between events, none of which is after the end of the window.

        `served` has the seconds of each review, counted from the start of the interval.
        """
        before_window = max(Fraction(0), Fraction(self.window.start) - previous)
        for pr_id, seconds in served.items():
            if seconds <= before_window:
                continue
            inside = seconds - before_window
            self.service[0] += inside
            if states[pr_id].ready_at >= self.window.start:
                self.service[1] += inside
            if states[pr_id].review_visit_count > 1:
                self.repeat_service += inside
        duration = max(0.0, min(float(now), self.window.end) - max(float(previous), self.window.start))
        if not duration:
            return
        for level in (0, 1):
            selected = [p for p in states.values() if level == 0 or p.ready_at >= self.window.start]
            queued = sum(p.state is State.QUEUED_FOR_REVIEW for p in selected)
            self.queue_area[level] += queued * duration
            self.queue_peak[level] = max(self.queue_peak[level], queued)

    def queued_visit(self, at: float, service_seconds: float) -> None:
        if self.window.start <= at < self.window.end:
            self.demanded += service_seconds

    def completed_review(self, p: PullRequest, at: float, requested_changes: bool) -> None:
        self.first_completed.setdefault(p.pr_id, at)
        if self.window.start <= at < self.window.end and requested_changes:
            self.changes[0] += 1
            if p.ready_at >= self.window.start:
                self.changes[1] += 1

    def finish(
        self, proposals: tuple[PullRequest, ...], duty: Fraction, merge_queue: MergeQueueMetrics | None
    ) -> RunMetrics:
        window = self.window
        service = review_service(duty, self.demanded, self.service[0], self.repeat_service)

        def dictionary(level: int) -> MetricDictionary:
            # Operational population: carry-in plus new arrivals, excluding
            # work resolved before measurement. Censoring is not resolution.
            selected = [
                p
                for p in proposals
                if p.ready_at < window.end
                and (level == 0 or p.ready_at >= window.start)
                and (p.terminal_at is None or p.censored or p.terminal_at >= window.start)
            ]
            merged = [
                p
                for p in selected
                if p.state is State.MERGED and p.terminal_at is not None and window.start <= p.terminal_at < window.end
            ]
            abandoned = sum(
                p.state is State.CLOSED_WITHOUT_MERGE
                and p.terminal_at is not None
                and window.start <= p.terminal_at < window.end
                for p in selected
            )
            arrivals = sum(p.ready_at >= window.start for p in selected)
            carry = sum(p.ready_at < window.start for p in selected)
            unresolved = len(selected) - len(merged) - abandoned
            first_reviews = [
                (p.first_review_at - p.ready_at, self.first_completed[p.pr_id] - p.ready_at)
                for p in selected
                if p.first_review_at is not None
                and p.pr_id in self.first_completed
                and window.start <= self.first_completed[p.pr_id] < window.end
            ]
            review_delays = [start for start, _ in first_reviews]
            merge_delays = [p.terminal_at - p.ready_at for p in merged if p.terminal_at is not None]
            reviewed = [
                (p, p.first_review_at, p.terminal_at)
                for p in merged
                if p.first_review_at is not None and p.terminal_at is not None
            ]

            def clock(values: list[float]) -> tuple[Metric, Metric]:
                return median_p95(values, "no_reviewed_merges")

            spans = [(p.ready_at, p.terminal_at) for p in selected if p.terminal_at is not None]
            ready = sorted(start for start, _ in spans)
            ended = sorted(end for _, end in spans)
            # Strict comparisons leave out every event at the arrival's own time, on both sides.
            seen = [float(bisect_left(ready, t) - bisect_left(ended, t)) for t in ready if t >= window.start]

            def share(review: bool) -> HorizonShare:
                # A deadline exactly at the half-open end is not observable.
                eligible = [p for p in selected if p.ready_at + window.fixed_horizon_seconds < window.end]
                successes = 0
                for p in eligible:
                    at = (
                        self.first_completed.get(p.pr_id)
                        if review
                        else (p.terminal_at if p.state is State.MERGED else None)
                    )
                    successes += at is not None and at <= p.ready_at + window.fixed_horizon_seconds
                return HorizonShare(
                    len(selected),
                    len(eligible),
                    len(selected) - len(eligible),
                    Metric(successes / len(eligible)) if eligible else Metric(None, "no_eligible_cohort"),
                )

            return MetricDictionary(
                arrivals,
                len(merged),
                abandoned,
                carry,
                unresolved,
                self.queue_peak[level],
                self.queue_area[level] / (window.end - window.start),
                int(self.queue_peak[level] > window.backlog_threshold),
                _quantile(review_delays, 0.5, "no_completed_reviews"),
                _quantile(review_delays, 0.95, "no_completed_reviews"),
                _quantile(merge_delays, 0.5, "no_merges"),
                _quantile(merge_delays, 0.95, "no_merges"),
                self.queue_area[level],
                share(True),
                share(False),
                Metric(unresolved / len(selected)) if selected else Metric(None, "no_eligible_cohort"),
                Metric(float(self.service[level]) / service.duty_seconds)
                if service.duty_seconds
                else Metric(None, "no_declared_review_capacity"),
                self.changes[level],
                sum(p.first_review_at is None for p in merged),
                len(first_reviews),
                *median_p95([decision for _, decision in first_reviews], "no_completed_reviews"),
                len(reviewed),
                *clock([end - p.ready_at for p, _, end in reviewed]),
                *clock([start - p.ready_at for p, start, _ in reviewed]),
                *clock([end - start for _, start, end in reviewed]),
                *clock([p.initial_verification_seconds for p, _, _ in reviewed]),
                *clock([p.first_queue_wait_seconds for p, _, _ in reviewed]),
                *clock([p.repeat_queue_wait_seconds for p, _, _ in reviewed]),
                *clock([p.active_review_seconds for p, _, _ in reviewed]),
                *clock([float(p.review_visit_count) for p, _, _ in reviewed]),
                *clock([p.author_response_seconds for p, _, _ in reviewed]),
                math.fsum(end - max(start, window.start) for start, end in spans) / (window.end - window.start),
                *median_p95(seen, "no_arrivals"),
                Metric(sum(p.verification_count for p in merged) / len(merged))
                if merged
                else Metric(None, "no_merges"),
            )

        return RunMetrics(dictionary(0), dictionary(1), service, merge_queue)

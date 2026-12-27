"""Event-scheduled constant-service FIFO slice; times are seconds from span.start.

At equal timestamps: account preceding service, censor at the horizon, abandon
due proposals, finish reviews, admit arrivals, settle verification/author events,
advance the merge queue, then dispatch by reviewer ID. Inputs are fresh READY
proposals, not saved runs.
"""

import heapq
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from fractions import Fraction

from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import LifecycleEvent as Event
from merge_carlo.simulation.domain import PullRequest, PullRequestState, WorkOrigin
from merge_carlo.simulation.merge_queue import MergeQueue, MergeQueueLog, MergeQueuePolicy, QueueOutcome
from merge_carlo.simulation.metrics import Measurement, MetricWindow, RunMetrics, merge_queue_metrics
from merge_carlo.simulation.randomness import random_stream


@dataclass(frozen=True, slots=True)
class ReviewBypass:
    """Assumed eligibility and independent audit probabilities, not a classifier.

    None eligibility uses operator-supplied PullRequest.bypass_eligible labels.
    Audit flags are always resolved by the engine, once per item and before any review.
    """

    eligible_fraction: float | None
    audit_fraction: float

    def __post_init__(self) -> None:
        if self.eligible_fraction is not None and not 0 <= self.eligible_fraction <= 1:
            raise ValueError("eligible fraction must be between zero and one")
        if not 0 <= self.audit_fraction <= 1:
            raise ValueError("audit fraction must be between zero and one")

    def draw(self, item_id: str, *, labeled: bool, root_seed: int, replication: int) -> tuple[bool, bool]:
        """Return whether this item is eligible, and whether it is eligible but audited."""
        eligible = (
            labeled
            if self.eligible_fraction is None
            else random_stream(root_seed, replication, item_id, "bypass-eligibility").random() < self.eligible_fraction
        )
        audited = (
            eligible and random_stream(root_seed, replication, item_id, "bypass-audit").random() < self.audit_fraction
        )
        return eligible, audited


@dataclass(frozen=True, slots=True)
class Abandonment:
    """Assumed deadline probability and equally weighted elapsed-second samples.

    A singleton is a constant distribution. These are exogenous assumptions,
    not inferred from review effort; sampling occurs once per admitted proposal.
    """

    probability: float
    elapsed_seconds: tuple[float, ...]

    def __post_init__(self) -> None:
        if not 0 <= self.probability <= 1:
            raise ValueError("abandonment probability must be between zero and one")
        if not self.elapsed_seconds or any(not math.isfinite(t) or t <= 0 for t in self.elapsed_seconds):
            raise ValueError("abandonment durations must be nonempty, finite and positive")

    def draw(self, item_id: str, *, root_seed: int, replication: int) -> float | None:
        """Return the seconds from readiness until this item is given up, or None if it never is."""
        if random_stream(root_seed, replication, item_id, "abandonment-occurrence").random() >= self.probability:
            return None
        stream = random_stream(root_seed, replication, item_id, "abandonment-duration")
        return self.elapsed_seconds[int(stream.integers(len(self.elapsed_seconds)))]


@dataclass(frozen=True, slots=True)
class RevisionLoops:
    """Assumed loop parameters, not measured effort or calibrated probabilities.

    Delays are constant aggregate elapsed seconds, independent of duty and
    runner capacity. Limits are inclusive per proposal across all revisions.
    Zero delays preserve the original instant-success default.
    """

    verification_seconds: float = 0
    author_response_seconds: float = 0
    verification_failure_probability: float = 0
    first_change_probability: float = 0
    repeat_change_probability: float = 0
    max_review_visits: int = 100
    max_verification_attempts: int = 100

    def __post_init__(self) -> None:
        for delay in (self.verification_seconds, self.author_response_seconds):
            if not math.isfinite(delay) or delay < 0:
                raise ValueError("loop delays must be finite and nonnegative")
        for probability in (
            self.verification_failure_probability,
            self.first_change_probability,
            self.repeat_change_probability,
        ):
            if not 0 <= probability <= 1:
                raise ValueError("loop probabilities must be between zero and one")
        for limit in (self.max_review_visits, self.max_verification_attempts):
            if type(limit) is not int or limit < 1:
                raise ValueError("loop limits must be positive integers")


@dataclass(frozen=True, slots=True)
class OriginOverride:
    """Resolved assumptions for single pull requests of one declared origin.

    The probabilities replace those of RevisionLoops. The caller applies the
    factor to the active effort of each visit before it reaches run_fifo.
    """

    origin: WorkOrigin
    first_change_probability: float
    repeat_change_probability: float
    effort_factor: float = 1

    def __post_init__(self) -> None:
        if not 0 <= self.first_change_probability <= 1 or not 0 <= self.repeat_change_probability <= 1:
            raise ValueError("origin probabilities must be between zero and one")
        if isinstance(self.effort_factor, bool) or not math.isfinite(self.effort_factor) or self.effort_factor <= 0:
            raise ValueError("origin effort factor must be finite and positive")


@dataclass(frozen=True, slots=True)
class Reviewer:
    reviewer_id: str
    duty: tuple[UTCInterval, ...]

    def __post_init__(self) -> None:
        if not self.reviewer_id:
            raise ValueError("reviewer identifier must not be empty")
        if any(a.end > b.start for a, b in zip(self.duty, self.duty[1:], strict=False)):
            raise ValueError("duty intervals must be sorted and disjoint")


@dataclass(frozen=True, slots=True)
class ReviewerAccounting:
    reviewer_id: str
    active_seconds: float
    duty_seconds: float


@dataclass(frozen=True, slots=True)
class WaitingReview:
    """An item that is ready for review, with the active seconds that one visit takes."""

    item_id: str
    author_id: str
    effort_seconds: int


@dataclass(slots=True)
class _Review:
    item_id: str
    effort_seconds: int
    served: Fraction = Fraction(0)


class ReviewCapacity:
    """Mutable capacity of one replication: who reviews which item, and for how long.

    Reviewers work only on duty, never on their own item, and on one item at a time. They keep an
    interrupted review until they are on duty again. An item is whatever the caller has reviewed.
    Times are exact seconds from the run start.
    """

    def __init__(self, reviewers: Iterable[Reviewer], span: UTCInterval) -> None:
        ordered = sorted(reviewers, key=lambda r: r.reviewer_id)
        if len({r.reviewer_id for r in ordered}) != len(ordered):
            raise ValueError("reviewer identifiers must be unique")
        horizon = Fraction(span.seconds)
        self.duty = {
            r.reviewer_id: tuple(
                (
                    max(Fraction(0), Fraction((i.start - span.start).total_seconds())),
                    min(horizon, Fraction((i.end - span.start).total_seconds())),
                )
                for i in r.duty
                if i.start < span.end and i.end > span.start
            )
            for r in ordered
        }
        self._active = dict.fromkeys(self.duty, Fraction(0))
        # The review of each busy reviewer, in the order in which they started.
        self._reviews: dict[str, _Review] = {}

    def serve(self, since: Fraction, until: Fraction) -> dict[str, Fraction]:
        """Account active service between two consecutive events; return it for each item on which work continued."""
        served = {}
        for reviewer_id, review in self._reviews.items():
            if self._duty_end(reviewer_id, since) is None:
                continue
            seconds = min(until - since, review.effort_seconds - review.served)
            review.served += seconds
            self._active[reviewer_id] += seconds
            served[review.item_id] = seconds
        return served

    def withdraw(self, item_id: str) -> None:
        """End the review of this item without a result, if there is one."""
        self._reviews = {reviewer: review for reviewer, review in self._reviews.items() if review.item_id != item_id}

    def change_effort(self, item_id: str, effort_seconds: int) -> None:
        """Set the effort of a running review; service already spent counts toward it, even if it is more."""
        for review in self._reviews.values():
            if review.item_id == item_id:
                review.effort_seconds = effort_seconds

    def finish(self) -> list[str]:
        """End the reviews that have received their full effort; return their items in start order."""
        finished = [review.item_id for review in self._reviews.values() if review.served >= review.effort_seconds]
        for item_id in finished:
            self.withdraw(item_id)
        return finished

    def start(self, at: Fraction, queue: Iterable[WaitingReview]) -> dict[str, str]:
        """Give each free reviewer on duty, by identifier, the first item in the queue that is not their own.

        Return the reviewer of each item whose review starts, in that order.
        """
        waiting = list(queue)
        started = {}
        for reviewer_id in self.duty:
            if reviewer_id in self._reviews or self._duty_end(reviewer_id, at) is None:
                continue
            item = next((item for item in waiting if item.author_id != reviewer_id), None)
            if item is not None:
                waiting.remove(item)
                self._reviews[reviewer_id] = _Review(item.item_id, item.effort_seconds)
                started[item.item_id] = reviewer_id
        return started

    def next_events(self, at: Fraction) -> list[Fraction]:
        """When each review that is being worked on finishes, or stops because duty ends."""
        return [
            min(duty_end, at + review.effort_seconds - review.served)
            for reviewer_id, review in self._reviews.items()
            if (duty_end := self._duty_end(reviewer_id, at)) is not None
        ]

    def accounting(self) -> tuple[ReviewerAccounting, ...]:
        return tuple(
            ReviewerAccounting(
                reviewer_id, float(self._active[reviewer_id]), float(sum(end - start for start, end in intervals))
            )
            for reviewer_id, intervals in self.duty.items()
        )

    def duty_within(self, window: MetricWindow) -> Fraction:
        """Add up the declared duty of all reviewers in the window."""
        return sum(
            (
                max(Fraction(0), min(end, Fraction(window.end)) - max(start, Fraction(window.start)))
                for intervals in self.duty.values()
                for start, end in intervals
            ),
            Fraction(0),
        )

    def has_reviewer(self, author_id: str, ready_at: float) -> bool:
        """Whether anyone but the author has duty after the work is ready."""
        return any(
            reviewer_id != author_id and any(end > ready_at for _, end in intervals)
            for reviewer_id, intervals in self.duty.items()
        )

    def _duty_end(self, reviewer_id: str, at: Fraction) -> Fraction | None:
        return next((end for start, end in self.duty[reviewer_id] if start <= at < end), None)


@dataclass(frozen=True, slots=True)
class Boundary:
    at: float
    arrivals: int
    merges: int
    work_in_progress: int
    unresolved: int
    closed_without_merge: int = 0


@dataclass(frozen=True, slots=True)
class FIFOResult:
    pull_requests: tuple[PullRequest, ...]
    reviewers: tuple[ReviewerAccounting, ...]
    boundaries: tuple[Boundary, ...]
    limitations: tuple[str, ...]
    engine_truncated: bool = False
    modeled_review_effort_avoided_seconds: float = 0
    metrics: RunMetrics | None = None
    merge_queue: MergeQueueLog | None = None


@dataclass(frozen=True, slots=True)
class ReplicationSummary:
    """Pooled counts from nontruncated runs only; not a policy recommendation."""

    completed_replications: int
    engine_truncated_count: int
    merged: int | None
    unresolved: int | None
    closed_without_merge: int | None = None

    @property
    def comparison_incomplete(self) -> bool:
        return self.engine_truncated_count > 0 or self.completed_replications == 0

    @property
    def policy_ranking_enabled(self) -> bool:
        """Truncation gate only; downstream validity gates must also pass."""
        return not self.comparison_incomplete


def summarize_replications(results: tuple[FIFOResult, ...]) -> ReplicationSummary:
    """Exclude whole truncated replications, including any earlier merges."""
    complete = tuple(result for result in results if not result.engine_truncated)
    return ReplicationSummary(
        len(complete),
        len(results) - len(complete),
        sum(p.state is PullRequestState.MERGED for result in complete for p in result.pull_requests)
        if complete
        else None,
        sum(p.censored for result in complete for p in result.pull_requests) if complete else None,
        sum(p.state is PullRequestState.CLOSED_WITHOUT_MERGE for result in complete for p in result.pull_requests)
        if complete
        else None,
    )


def resolve_service(service_seconds: float | Mapping[str, float], item_ids: set[str]) -> dict[str, int]:
    """Return whole active seconds per visit for every item, from one constant or one value per item."""
    if isinstance(service_seconds, Mapping):
        if set(service_seconds) != item_ids:
            raise ValueError("per-proposal service must cover exactly the supplied proposals")
        if any(isinstance(value, bool) or not math.isfinite(value) or value < 1 for value in service_seconds.values()):
            raise ValueError("service must be finite and at least one second")
        return {item_id: math.ceil(value) for item_id, value in service_seconds.items()}
    if isinstance(service_seconds, bool) or not math.isfinite(service_seconds) or service_seconds < 1:
        raise ValueError("constant service must be finite and at least one second")
    return dict.fromkeys(item_ids, math.ceil(service_seconds))


def run_fifo(
    proposals: tuple[PullRequest, ...],
    reviewers: tuple[Reviewer, ...],
    *,
    span: UTCInterval,
    service_seconds: float | Mapping[str, float],
    loops: RevisionLoops | None = None,
    origin_overrides: Mapping[WorkOrigin, OriginOverride] | None = None,
    abandonment: Abandonment | None = None,
    bypass: ReviewBypass | None = None,
    coordination_seconds: float = 0,
    root_seed: int = 0,
    replication: int = 0,
    measurement: MetricWindow | None = None,
    merge_queue: MergeQueuePolicy | None = None,
) -> FIFOResult:
    """Run over [0, span.seconds), retaining partial service at the horizon.

    Duty comes from DutyCalendar.materialize (or disjoint UTC fixtures). No
    reviewer can release an interrupted review to another reviewer. Proposals
    at/after the horizon are excluded; pre-run work and supplied deadlines are
    rejected. Abandonment samples an elapsed deadline once at entry, using
    proposal-keyed probability and duration streams independent of loop draws.
    An origin without an override uses the probabilities of loops.
    Bypass is opt-in; eligibility and audit draws omit revision and scenario.
    Coordination is assumed elapsed delay after either approval or bypass. With a
    merge queue, a pull request then enters the queue instead of merging. A deadline
    also removes it from the queue.
    """
    loops = RevisionLoops() if loops is None else loops
    origin_overrides = {} if origin_overrides is None else origin_overrides
    if measurement is not None and measurement.end != span.seconds:
        raise ValueError("measurement end must equal the simulation horizon")
    meter = Measurement(measurement) if measurement is not None else None
    if not math.isfinite(coordination_seconds) or coordination_seconds < 0:
        raise ValueError("coordination delay must be finite and nonnegative")
    if root_seed < 0 or replication < 0:
        raise ValueError("root seed and replication must be non-negative")
    if len({p.pr_id for p in proposals}) != len(proposals):
        raise ValueError("pull request identifiers must be unique")
    service_by_pr = resolve_service(service_seconds, {p.pr_id for p in proposals})
    capacity = ReviewCapacity(reviewers, span)
    for p in proposals:
        fresh = PullRequest(
            p.pr_id,
            p.author_id,
            p.origin,
            p.ready_at,
            revision=p.revision,
            bypass_eligible=p.bypass_eligible,
            bypass_audited=p.bypass_audited,
        )
        if p != fresh or p.ready_at < 0:
            raise ValueError("engine requires fresh READY proposals without abandonment deadlines")

    # Exact internal arithmetic prevents a fractional completion from rounding
    # back to the same event time with a tiny positive amount of service left.
    horizon = Fraction(span.seconds)
    arrivals: dict[Fraction, list[PullRequest]] = {}
    for p in sorted(proposals, key=lambda p: p.pr_id):
        if p.ready_at < horizon:
            arrivals.setdefault(Fraction(p.ready_at), []).append(p)
    times = {Fraction(0), horizon, *arrivals}
    for intervals in capacity.duty.values():
        for start, end in intervals:
            times.update((start, end))
    events = list(times)
    heapq.heapify(events)
    states: dict[str, PullRequest] = {}
    total_service: dict[str, Fraction] = {}
    pending: dict[Fraction, list[str]] = {}
    deadlines: dict[Fraction, list[str]] = {}
    boundaries: list[Boundary] = []
    engine_truncated = False
    avoided_seconds = 0
    trunk_queue = (
        MergeQueue(merge_queue, root_seed=root_seed, replication=replication) if merge_queue is not None else None
    )

    def schedule(pr_id: str, at: Fraction, delay: float) -> None:
        due = at + Fraction(delay)
        if due < horizon:
            pending.setdefault(due, []).append(pr_id)
            if due != at:
                heapq.heappush(events, due)

    def settle_merge_queue(at: Fraction) -> bool:
        """Apply merges and ejections; return whether any pull request left the queue."""
        nonlocal engine_truncated
        if trunk_queue is None:
            return False
        departures = trunk_queue.advance(at)
        for pr_id, outcome in departures:
            if outcome is QueueOutcome.MERGED:
                states[pr_id] = states[pr_id].transition(Event.MERGE_COMPLETED, at=float(at))
            elif outcome is QueueOutcome.RETRY_EXHAUSTED:
                # The revision and its approval stay valid, so it enters the queue again at once.
                schedule(pr_id, at, 0)
            else:
                states[pr_id] = states[pr_id].transition(Event.EJECTED, at=float(at))
                schedule(pr_id, at, loops.author_response_seconds)
        engine_truncated = trunk_queue.limit_reached
        return bool(departures)

    previous = Fraction(0)
    while events:
        now = heapq.heappop(events)
        while events and events[0] == now:
            heapq.heappop(events)
        # An exact sum can fall just short of the cutoff but round to it in
        # traces and metrics. Let the horizon event account for the full interval.
        if now < horizon and float(now) == horizon:
            continue
        served = capacity.serve(previous, now)
        if meter is not None:
            meter.advance(states, float(previous), float(now), set(served))
        for pr_id, seconds in served.items():
            assert seconds >= 0
            total_service[pr_id] += seconds
            # Rounding can leave the stored time one float step above the exact total. The next
            # event can be closer than that step, and then there is nothing to add yet.
            states[pr_id] = states[pr_id].consume_review_service(
                max(0.0, float(total_service[pr_id]) - states[pr_id].active_review_seconds)
            )
        if now == horizon:
            for pr_id, p in states.items():
                if not p.terminal:
                    states[pr_id] = p.transition(Event.HORIZON_REACHED, at=float(now))
        else:
            for pr_id in deadlines.pop(now, []):
                p = states[pr_id]
                if not p.terminal:
                    states[pr_id] = p.transition(Event.ABANDONED, at=float(now))
                    capacity.withdraw(pr_id)
                    if trunk_queue is not None:
                        trunk_queue.withdraw(pr_id, QueueOutcome.ABANDONED, now)
            for pr_id in capacity.finish():
                p = states[pr_id]
                changes = origin_overrides.get(p.origin, loops)
                probability = (
                    changes.first_change_probability if p.review_visit_count == 1 else changes.repeat_change_probability
                )
                draw = random_stream(root_seed, replication, pr_id, p.review_visit_count, "requested-change").random()
                if meter is not None:
                    meter.completed_review(p, float(now), draw < probability)
                if draw < probability:
                    states[pr_id] = p.transition(Event.CHANGES_REQUESTED, at=float(now))
                    schedule(pr_id, now, loops.author_response_seconds)
                else:
                    states[pr_id] = p.transition(Event.REVIEW_APPROVED, at=float(now))
                    schedule(pr_id, now, coordination_seconds)
            for p in arrivals.get(now, []):
                if bypass is not None:
                    eligible, audited = bypass.draw(
                        p.pr_id, labeled=p.bypass_eligible, root_seed=root_seed, replication=replication
                    )
                    p = replace(p, bypass_eligible=eligible, bypass_audited=audited)
                if (
                    abandonment is not None
                    and (patience := abandonment.draw(p.pr_id, root_seed=root_seed, replication=replication))
                    is not None
                ):
                    deadline = now + Fraction(patience)
                    p = replace(p, abandonment_deadline=float(deadline))
                    if deadline < horizon:
                        deadlines.setdefault(deadline, []).append(p.pr_id)
                        heapq.heappush(events, deadline)
                states[p.pr_id] = p.transition(Event.START_VERIFICATION, at=float(now))
                total_service[p.pr_id] = Fraction(0)
                schedule(p.pr_id, now, loops.verification_seconds)
            while not engine_truncated and (now in pending or settle_merge_queue(now)):
                for pr_id in sorted(pending.pop(now, [])):
                    p = states[pr_id]
                    if p.terminal:
                        continue
                    if p.state is PullRequestState.APPROVED_WAITING_MERGE:
                        if trunk_queue is None:
                            states[pr_id] = p.transition(Event.MERGE_COMPLETED, at=float(now))
                        else:
                            trunk_queue.enqueue(pr_id, p.revision, now)
                    elif p.state is PullRequestState.AUTHOR_RESPONSE:
                        if p.verification_count >= loops.max_verification_attempts:
                            engine_truncated = True
                            break
                        states[pr_id] = p.transition(Event.REVISION_SUBMITTED, at=float(now))
                        schedule(pr_id, now, loops.verification_seconds)
                    else:
                        draw = random_stream(root_seed, replication, pr_id, p.revision, "verification").random()
                        if draw < loops.verification_failure_probability:
                            states[pr_id] = p.transition(Event.VERIFICATION_FAILED, at=float(now))
                            schedule(pr_id, now, loops.author_response_seconds)
                        else:
                            states[pr_id] = p.transition(Event.VERIFICATION_PASSED, at=float(now))
                            if bypass is not None and p.bypass_eligible and not p.bypass_audited:
                                states[pr_id] = states[pr_id].transition(Event.REVIEW_BYPASSED, at=float(now))
                                avoided_seconds += service_by_pr[pr_id]
                                schedule(pr_id, now, coordination_seconds)
                            elif meter is not None:
                                meter.queued_visit(float(now), service_by_pr[pr_id])
            if trunk_queue is not None and (due := trunk_queue.next_event()) is not None and due < horizon:
                heapq.heappush(events, due)
            queue = sorted(
                (p for p in states.values() if p.state is PullRequestState.QUEUED_FOR_REVIEW),
                key=lambda p: (p.queue_entered_at, p.pr_id, p.revision),
            )
            if not engine_truncated:
                waiting = [WaitingReview(p.pr_id, p.author_id, service_by_pr[p.pr_id]) for p in queue]
                for pr_id in capacity.start(now, waiting):
                    if states[pr_id].review_visit_count >= loops.max_review_visits:
                        engine_truncated = True
                        break
                    states[pr_id] = states[pr_id].transition(Event.REVIEW_STARTED, at=float(now))
                for due in capacity.next_events(now):
                    heapq.heappush(events, due)
        merged = sum(p.state is PullRequestState.MERGED for p in states.values())
        closed = sum(p.state is PullRequestState.CLOSED_WITHOUT_MERGE for p in states.values())
        unresolved = sum(p.censored for p in states.values())
        wip = sum(not p.terminal for p in states.values())
        assert len(states) == merged + closed + unresolved + wip
        boundaries.append(Boundary(float(now), len(states), merged, wip, unresolved, closed))
        if engine_truncated:
            break
        previous = now
    queue_log = trunk_queue.log() if trunk_queue is not None else None
    return FIFOResult(
        tuple(states[key] for key in sorted(states)),
        capacity.accounting(),
        tuple(boundaries),
        tuple(
            f"no_eligible_reviewer:{p.pr_id}"
            for p in sorted(states.values(), key=lambda p: p.pr_id)
            if not (bypass is not None and p.bypass_eligible and not p.bypass_audited)
            and not capacity.has_reviewer(p.author_id, p.ready_at)
        ),
        engine_truncated,
        float(avoided_seconds),
        meter.finish(
            tuple(states.values()),
            capacity.duty_within(meter.window),
            merge_queue_metrics(queue_log, merge_queue, meter.window)
            if merge_queue is not None and queue_log is not None
            else None,
        )
        if meter is not None and not engine_truncated
        else None,
        queue_log,
    )

"""Batch workflow fixtures calculated by hand from the spec, its invariants, and agreement with run_fifo."""

import os
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast, get_args

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.random import Generator

from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import PullRequest, PullRequestState, WorkOrigin
from merge_carlo.simulation.engine import Abandonment, ReviewBypass, Reviewer, RevisionLoops, run_fifo
from merge_carlo.simulation.friction import (
    AttemptOutcome,
    Conflicts,
    ConflictsBasis,
    CurveInput,
    CurvePoint,
    CurveValue,
    FlakyVerification,
    Friction,
    FrictionMetrics,
    ResponseCurve,
    RetriesBasis,
    VerificationAttempt,
)
from merge_carlo.simulation.integration import (
    BatchState,
    IntegrationMetrics,
    IntegrationPolicy,
    IntegrationResult,
    IntegrationWorkflow,
    PostIntegrationReviewMetrics,
    ReviewItem,
    ReviewPolicy,
    draw_increments,
    run_integration,
)
from merge_carlo.simulation.merge_queue import MergeQueuePolicy
from merge_carlo.simulation.metrics import MergeQueueMetrics, Metric, MetricWindow, ReviewService
from merge_carlo.simulation.packaging import (
    BoundedPackaging,
    OneIncrementPerBatch,
    PackagingBasis,
    PackagingRule,
    WorkIncrement,
    package_increments,
)
from merge_carlo.simulation.pipeline import PipelineBasis, PipelinePolicy
from merge_carlo.simulation.randomness import random_stream

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)
VERIFICATION, CHANGE = "verification", "requested-change"
FLAKE, CONFLICT, QUEUE_FLAKE = "verification-flake", "integration-conflict", "queue-flake"
SHORT: Any = "short_lived_pull_request"


def span(start: float, end: float) -> UTCInterval:
    return UTCInterval(START + timedelta(seconds=start), START + timedelta(seconds=end))


def work(
    name: str, ready: float = 0, deadline: float | None = None, author: str = "ada", *, eligible: bool = False
) -> WorkIncrement:
    return WorkIncrement(name, author, WorkOrigin.HUMAN, ready, deadline, bypass_eligible=eligible)


def pull_requests(rule: PackagingRule, policy: Any = "short_lived_pull_request") -> IntegrationWorkflow:
    return IntegrationWorkflow(policy, rule, gate="direct_verification", review="blocking_review")


def direct(rule: PackagingRule) -> IntegrationWorkflow:
    return IntegrationWorkflow("direct_to_trunk", rule, "direct_verification", "continuous_post_integration_review")


def pairs(count: int = 2) -> BoundedPackaging:
    assumed = PackagingBasis("assumed", "assumed", "assumed", "assumed", "assumed")
    return BoundedPackaging((count,), count, (9000,), 9000, None, assumed)


def flaky(probability: float | ResponseCurve = 0.4, attempts: int = 2) -> FlakyVerification:
    return FlakyVerification(probability, attempts, RetriesBasis("assumed", "assumed"))


def conflicting(
    probability: float | ResponseCurve = 0.4, delay: tuple[float, ...] | ResponseCurve | None = (300,)
) -> Conflicts:
    return Conflicts(probability, delay, ConflictsBasis("assumed", "assumed"))


def curve(over: CurveInput, *points: tuple[float, float]) -> ResponseCurve:
    return ResponseCurve(over, tuple(CurvePoint(*point) for point in points))


def rubbing(
    friction: Friction | None, workflow: Callable[[PackagingRule], IntegrationWorkflow] = pull_requests
) -> Callable[[PackagingRule], IntegrationWorkflow]:
    return lambda rule: replace(workflow(rule), friction=friction)


def queued(
    workflow: Callable[[PackagingRule], IntegrationWorkflow] = pull_requests, **policy: Any
) -> Callable[[PackagingRule], IntegrationWorkflow]:
    settings = MergeQueuePolicy(**{"build_seconds": (600,), **policy})
    return lambda rule: replace(workflow(rule), gate="merge_queue", merge_queue=settings)


def simulate(
    *increments: WorkIncrement,
    effort: float | dict[str, float] = 100,
    loops: RevisionLoops | None = None,
    duty: tuple[tuple[float, float], ...] = ((0, 9000),),
    reviewers: tuple[str, ...] = ("rob",),
    until: float = 9000,
    rule: PackagingRule | None = None,
    measurement: MetricWindow | None = None,
    workflow: Callable[[PackagingRule], IntegrationWorkflow] = pull_requests,
) -> IntegrationResult:
    return run_integration(
        increments,
        tuple(Reviewer(name, tuple(span(*times) for times in duty)) for name in reviewers),
        span=span(0, until),
        workflow=workflow(rule or pairs()),
        service_seconds=effort,
        loops=loops,
        root_seed=7,
        replication=3,
        measurement=measurement,
    )


def outcome(result: IntegrationResult) -> list[tuple[str, str, str, float | None]]:
    """The state of each batch, the increments it still held, those that left, and when it ended."""

    def names(increments: tuple[WorkIncrement, ...]) -> str:
        return " ".join(i.increment_id for i in increments)

    return [(b.state.value, names(b.increments), names(b.abandoned), b.ended_at) for b in result.batches]


@pytest.fixture
def adverse(monkeypatch: pytest.MonkeyPatch) -> set[tuple[str | int, ...]]:
    """Draws by increment, attempt and purpose that fail or request changes; all others do not.

    A bypass draws by increment and purpose only.
    """
    drawn: set[tuple[str | int, ...]] = set()

    class Draw:
        def __init__(self, value: float) -> None:
            self.value = value

        def random(self) -> float:
            return self.value

        def integers(self, count: int) -> int:
            return 0

    def stream(root_seed: int, replication: int, *key: str | int) -> Generator:
        assert (root_seed, replication) == (7, 3)
        return cast(Generator, Draw(0 if key in drawn else 0.5))

    monkeypatch.setattr("merge_carlo.simulation.integration.random_stream", stream)
    monkeypatch.setattr("merge_carlo.simulation.engine.random_stream", stream)
    monkeypatch.setattr("merge_carlo.simulation.merge_queue.random_stream", stream)
    return drawn


def loops(verification: float = 600, rework: float = 100, **limits: int) -> RevisionLoops:
    return RevisionLoops(verification, rework, 0.5, 0.5, 0.5, **limits)


def test_only_failed_increments_draw_again(adverse: set[tuple[str | int, ...]]) -> None:
    # Y passes with its first draw and would fail with a second one.
    adverse |= {("x", 1, VERIFICATION), ("y", 2, VERIFICATION)}
    result = simulate(work("x"), work("y"), loops=loops(rework=900))
    # Verified 0-600 and 1500-2100, then 200 seconds of review.
    assert outcome(result) == [("integrated", "x y", "", 2300)]
    assert (result.batches[0].verification_count, result.batches[0].review_visit_count) == (2, 1)


def test_requested_changes_verify_and_review_again_without_new_results(adverse: set[tuple[str | int, ...]]) -> None:
    # Neither Y's review result nor any verification result is drawn a second time.
    adverse |= {("x", 1, CHANGE), ("y", 2, CHANGE), ("x", 2, VERIFICATION), ("y", 2, VERIFICATION)}
    result = simulate(work("x"), work("y"), effort={"x": 100, "y": 200}, loops=loops())
    assert outcome(result) == [("integrated", "x y", "", 1900)]
    batch = result.batches[0]
    assert (batch.verification_count, batch.review_visit_count, batch.active_review_seconds) == (2, 2, 600)
    assert result.reviewers[0].active_seconds == 600


def test_repeated_requests_use_the_repeat_probability() -> None:
    only_first = RevisionLoops(first_change_probability=1, repeat_change_probability=0)
    assert simulate(work("x"), work("y"), loops=only_first).batches[0].review_visit_count == 2
    only_repeat = RevisionLoops(first_change_probability=0, repeat_change_probability=1)
    assert simulate(work("x"), work("y"), loops=only_repeat).batches[0].review_visit_count == 1


@pytest.mark.parametrize(
    "leaves,integrated",
    [
        # The verification restarts at 300, fails at 900, and passes 1800-2400.
        pytest.param(300, 2500, id="during verification"),
        # Leaving first restarts the verification that would end now: it fails at 1200 and passes 2100-2700.
        pytest.param(600, 2800, id="when verification ends"),
        # The rework runs until 1500, then the verification passes at 2100.
        pytest.param(1000, 2200, id="during rework"),
        pytest.param(1500, 2200, id="when rework ends"),
        # The second verification restarts at 1600.
        pytest.param(1600, 2300, id="during the second verification"),
    ],
)
def test_leaving_before_review(leaves: float, integrated: float, adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("x", 1, VERIFICATION)}
    # The attempt limit would truncate the run if a restart counted as an attempt.
    result = simulate(work("x"), work("y", 0, leaves), loops=loops(rework=900, max_verification_attempts=2))
    assert outcome(result) == [("integrated", "x", "y", integrated)]
    assert result.batches[0].verification_count == 2
    assert result.batches[0].active_review_seconds == 100


@pytest.mark.parametrize(
    "leaves,duty,integrated,active",
    [
        pytest.param(200, ((0, 9000),), 300, 300, id="before the remaining effort is done"),
        pytest.param(400, ((0, 9000),), 400, 400, id="after the remaining effort is done"),
        # Y's request for changes leaves with it.
        pytest.param(900, ((0, 9000),), 900, 900, id="when the review ends"),
        pytest.param(500, ((0, 400), (1000, 9000)), 500, 400, id="off duty, with nothing left to review"),
        pytest.param(500, ((0, 200), (1000, 9000)), 1100, 300, id="off duty, with effort left"),
        pytest.param(50, ((100, 9000),), 400, 300, id="while waiting for review"),
    ],
)
def test_leaving_around_review(
    leaves: float,
    duty: tuple[tuple[float, float], ...],
    integrated: float,
    active: float,
    adverse: set[tuple[str | int, ...]],
) -> None:
    adverse |= {("y", 1, CHANGE)}
    result = simulate(work("x"), work("y", 0, leaves), effort={"x": 300, "y": 600}, loops=loops(0), duty=duty)
    assert outcome(result) == [("integrated", "x", "y", integrated)]
    assert result.batches[0].active_review_seconds == result.reviewers[0].active_seconds == active


def test_leaving_affects_no_other_batch() -> None:
    result = simulate(
        *(work("a1"), work("a2", 0, 100)),
        *(work("b1", author="bob"), work("b2", author="bob")),
        *(work("c1", author="cat"), work("c2", 0, 200, author="cat")),
        *(work("d1", author="dan"), work("d2", author="dan")),
        effort={"a1": 300, "a2": 600, "b1": 300, "b2": 300, "c1": 100, "c2": 100, "d1": 100, "d2": 100},
        reviewers=("rob", "sue"),
    )
    assert outcome(result) == [
        ("integrated", "a1", "a2", 300),
        ("integrated", "b1 b2", "", 600),
        # Still ahead of D's batch, although C2 left while it was waiting.
        ("integrated", "c1", "c2", 400),
        ("integrated", "d1 d2", "", 600),
    ]


@pytest.mark.parametrize(
    "leaves,active",
    [
        pytest.param(300, 0, id="verifying"),
        pytest.param(600, 0, id="when verification ends"),
        pytest.param(650, 0, id="waiting for review"),
        pytest.param(750, 50, id="in review"),
        pytest.param(900, 200, id="when review ends"),
        pytest.param(950, 200, id="in rework"),
        pytest.param(1000, 200, id="when rework ends"),
    ],
)
def test_a_batch_closes_when_its_last_increment_leaves(
    leaves: float, active: float, adverse: set[tuple[str | int, ...]]
) -> None:
    adverse |= {("x", 1, CHANGE)}
    result = simulate(
        work("x", 0, leaves),
        work("y", 0, leaves),
        loops=loops(max_verification_attempts=1),
        duty=((700, 9000),),
    )
    assert outcome(result) == [("closed", "", "x y", leaves)]
    assert result.batches[0].active_review_seconds == active
    assert not result.engine_truncated


def test_a_closed_batch_releases_its_reviewer(adverse: set[tuple[str | int, ...]]) -> None:
    result = simulate(work("x", 0, 50), work("z", 10, author="bob"), loops=loops(0), rule=OneIncrementPerBatch())
    assert outcome(result) == [("closed", "", "x", 50), ("integrated", "z", "", 150)]


@pytest.mark.parametrize(
    "until,verifications,visits",
    [
        pytest.param(600, 1, 0, id="verification ends"),
        pytest.param(800, 1, 1, id="review ends"),
        pytest.param(900, 1, 1, id="rework ends"),
        pytest.param(850, 1, 1, id="the deadline is reached"),
    ],
)
def test_nothing_happens_at_the_horizon(
    until: float, verifications: int, visits: int, adverse: set[tuple[str | int, ...]]
) -> None:
    adverse |= {("x", 1, CHANGE)}
    limits = loops(max_verification_attempts=1)
    result = simulate(work("x", 0, 850 if until == 850 else None), work("y"), loops=limits, until=until)
    assert outcome(result) == [("censored", "x y", "", until)]
    assert not result.engine_truncated
    batch = result.batches[0]
    assert (batch.verification_count, batch.review_visit_count) == (verifications, visits)
    assert batch.active_review_seconds == 200 * visits


def test_every_departure_during_verification_restarts_it() -> None:
    result = simulate(
        # Integrates at 603. A1's deadline at 1200 then changes nothing, and B1 still leaves at that moment.
        *(work("a1", 0, 1200), work("a2"), work("a3")),
        *(work("b1", 1000, 1200, "bob"), work("b2", 1000, 1300, "bob"), work("b3", 1000, author="bob")),
        effort=1,
        loops=RevisionLoops(verification_seconds=600),
        rule=pairs(3),
    )
    # B's verification starts at 1000, 1200 and 1300, then one second of review follows.
    assert outcome(result) == [("integrated", "a1 a2 a3", "", 603), ("integrated", "b3", "b1 b2", 1901)]


def test_a_time_that_rounds_to_the_horizon_belongs_to_it() -> None:
    # The review would end just before 60, at a time that prints as 60.
    limits = RevisionLoops(verification_seconds=58.9)
    result = simulate(work("x", 0.1), effort=1, loops=limits, rule=OneIncrementPerBatch(), until=60)
    assert outcome(result) == [("censored", "x", "", 60)]


def test_batches_that_packaging_holds_open_or_empties_are_never_verified() -> None:
    result = simulate(work("x"), work("y", 0, 50, author="bob"))
    assert outcome(result) == [("censored", "x", "", 9000), ("closed", "", "y", 50)]
    assert [b.verification_count for b in result.batches] == [0, 0]


def test_batch_limits_are_drawn_for_this_run() -> None:
    increments = tuple(work(f"x{index:02}", index) for index in range(20))
    rule = replace(pairs(), batch_sizes=(1, 2, 3, 4), max_batch_size=4)
    expected = package_increments(increments, rule, horizon=9000, root_seed=7, replication=3)
    assert tuple(b.batch for b in simulate(*increments, rule=rule).batches) == expected
    for seed, replication in ((0, 3), (7, 0)):
        assert package_increments(increments, rule, horizon=9000, root_seed=seed, replication=replication) != expected


def test_an_integrated_batch_never_changes() -> None:
    result = simulate(work("x", 0, 201), work("y", 0, 200), work("z", 0, 500), rule=pairs(3))
    # When Y leaves at 200, X and Z have had their 200 seconds. Their own deadlines come too late.
    assert outcome(result) == [("integrated", "x z", "y", 200)]
    assert result.batches[0].active_review_seconds == 200


def test_simultaneous_reviews_do_not_multiply_the_work() -> None:
    # Handling each of two equal event times separately would double the number of events at every step.
    # A subprocess timeout makes that regression fail, not hang pytest.
    script = """
from tests.unit.simulation.integration_test import OneIncrementPerBatch, simulate, work
result = simulate(*(work(f"x{index:02}") for index in range(80)), reviewers=("rob", "sue"), rule=OneIncrementPerBatch())
assert [b.ended_at for b in result.batches] == [100 * (index // 2 + 1) for index in range(80)]
"""
    # The same import path as here, so that a mutated copy of the source is tested too.
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    subprocess.run([sys.executable, "-c", script], check=True, timeout=10, env=environment)


def test_policies_batch_the_same_work_differently(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("a2", 1, VERIFICATION)}
    increments = (work("a1"), work("a2", 100), work("b1", 0, author="bob"), work("b2", 2000, author="bob"))
    single = simulate(*increments, effort=50, loops=loops(), rule=OneIncrementPerBatch())
    assert outcome(single) == [
        ("integrated", "a1", "", 650),
        ("integrated", "b1", "", 700),
        # Fails at 700 and passes 800-1400.
        ("integrated", "a2", "", 1450),
        ("integrated", "b2", "", 2650),
    ]
    paired = simulate(*increments, effort=50, loops=loops(), rule=pairs())
    # A's batch closes at 100, fails at 700 because of the same increment, and passes 800-1400.
    assert outcome(paired) == [("integrated", "a1 a2", "", 1500), ("integrated", "b1 b2", "", 2700)]
    assert [b.verification_count for b in single.batches] == [1, 1, 2, 1]
    assert [b.verification_count for b in paired.batches] == [2, 1]


def test_an_attempt_limit_truncates_the_run(adverse: set[tuple[str | int, ...]]) -> None:
    # The other batch integrates at 700, before the limit is reached.
    increments = (work("x"), work("z", author="bob"))
    adverse |= {("x", 1, VERIFICATION), ("x", 2, VERIFICATION)}
    limits = loops(max_verification_attempts=2)
    truncated = simulate(*increments, loops=limits, rule=OneIncrementPerBatch())
    # Fails at 600 and 1300. The third attempt would start at 1400.
    assert truncated.engine_truncated
    assert outcome(truncated) == [("rework", "x", "", None), ("integrated", "z", "", 700)]
    # As in run_fifo, a run that ends before the third attempt starts is complete.
    censored = simulate(*increments, loops=limits, rule=OneIncrementPerBatch(), until=1400)
    assert not censored.engine_truncated
    assert outcome(censored) == [("censored", "x", "", 1400), ("integrated", "z", "", 700)]

    adverse.clear()
    adverse |= {("x", 1, CHANGE), ("x", 2, CHANGE)}
    truncated = simulate(*increments, loops=loops(max_review_visits=2), rule=OneIncrementPerBatch())
    assert truncated.engine_truncated
    assert outcome(truncated)[0] == ("queued_for_review", "x", "", None)
    assert truncated.batches[0].review_visit_count == 2


def test_each_increment_that_only_its_author_could_review_is_named() -> None:
    # Rob is the only reviewer and has duty until 9000. He cannot review his own work.
    result = simulate(work("x", author="rob"), work("y", author="rob"), work("z"))
    assert result.limitations == ("no_eligible_reviewer:x", "no_eligible_reviewer:y")


def test_measures_count_work_that_crosses_either_edge_of_the_window(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("e1", 1, CHANGE)}
    increments = (
        # Integrates at 800, before the window.
        *(work("g1", author="gus"), work("g2", author="gus")),
        # Reviewed 800-1000, so it integrates exactly when the window starts.
        *(work("a1"), work("a2", 200)),
        # Verified by 1100 and reviewed until 1300.
        *(work("b1", 200, author="bob"), work("b2", 500, author="bob")),
        # C1 leaves before the window and restarts the verification, which ends at 1200. C2 is reviewed 1300-1400.
        *(work("c1", 300, 600, "cat"), work("c2", 400, author="cat")),
        # D1 leaves in the window. D2 opens another batch, which stays open.
        *(work("d1", 900, 2500, "dan"), work("d2", 3000, author="dan")),
        # Reviewed 1600-1800 and, after requested changes, 2500-2700.
        *(work("e1", 1000, author="eve"), work("e2", 1000, author="eve")),
        # The review starts at 8900 and gets half of its effort.
        *(work("f1", 8300, author="fay"), work("f2", 8300, author="fay")),
        # Leaves exactly when the window starts, before its batch closes.
        work("h1", 950, 1000, "hal"),
    )
    result = simulate(*increments, loops=loops(), measurement=MetricWindow(1000, 9000, 60, 0))
    assert result.metrics is not None
    measured = result.metrics.integration
    assert measured == IntegrationMetrics(
        open_increments_start=7,  # A1, A2, B1, B2, C2, D1 and H1
        ready_increments=5,  # D2, E1, E2, F1 and F2
        integrated_increments=7,
        abandoned_increments=2,  # D1 and H1
        open_increments_end=3,  # D2, F1 and F2
        # A 1000 and 800, B 1100 and 800, C2 1000, E 1700 twice.
        ready_to_integration_median=Metric(1000),
        ready_to_integration_p95=Metric(1700),
        integrated_batches=4,
        bypassed_increments=Metric(None, "no_review_bypass"),
        batch_size_median=Metric(2),
        batch_size_p95=Metric(2),
        # A 200, B 300, C 100 and E 0.
        batch_age_median=Metric(150),
        batch_age_p95=measured.batch_age_p95,
        # A 1000, B 1100, C 1100 from the readiness of C1, and E 1700.
        branch_lifetime_median=Metric(1100),
        branch_lifetime_p95=measured.branch_lifetime_p95,
        open_batches_end=2,
        # Only C waits, from 1200 to 1300.
        blocking_review_queue_peak=Metric(1),
        blocking_review_queue_time_average=Metric(100 / 8000),
        completed_blocking_reviews=Metric(5),  # A as the window starts, B, C and E twice
        blocking_reviews_requesting_changes=Metric(1),
    )
    assert (measured.batch_age_p95.value, measured.branch_lifetime_p95.value) == pytest.approx((285, 1610))
    # Demanded: B 200, C 100, E 200 twice, F 200. F receives only 100 of it, and A's review ends as the window starts.
    assert result.metrics.review_service == ReviewService(8000, Metric(900), 800, 200)
    assert replace(result, metrics=None) == simulate(*increments, loops=loops())


def test_the_queue_for_blocking_review_counts_batches_until_a_review_starts(
    adverse: set[tuple[str | int, ...]],
) -> None:
    def two(name: str, ready: float, *leaves: float | None) -> list[WorkIncrement]:
        deadlines = leaves or (None, None)
        return [work(f"{name}{i}", ready, deadline, name) for i, deadline in enumerate(deadlines, 1)]

    adverse |= {("b1", 1, CHANGE), ("e1", 1, CHANGE), ("e2", 1, CHANGE)}
    # Batches enter the queue when they are ready. Rob is off duty from 1200 to 1300.
    increments = (
        *two("a", 800),  # Reviewed 800-1100.
        # Waits 900-1100, also after B2 left. Reviewed 1100-1200 and 1300-1350, and again at once 1450-1600.
        *two("b", 900, None, 1050),
        *two("c", 950, 1000, 1000),  # Leaves the queue as the window starts.
        *two("d", 1150, 1400, 1400),  # Waits 1150-1350. Its review ends without a result.
        *two("e", 1500),  # Waits 1500-1600, requests changes once at 1700 and waits again from 1800.
        *two("f", 1500),  # Waits 1500-1700. Its review would end at the horizon.
        *two("g", 1600, 1800, 1800),  # Enters as E leaves, and leaves as E enters.
        *two("i", 1900),  # Waits until the horizon.
    )
    per_increment = {"a": 150, "b": 150, "e": 50, "f": 150}
    result = simulate(
        *increments,
        effort={i.increment_id: per_increment.get(i.increment_id[0], 100) for i in increments},
        loops=loops(0),
        duty=((0, 1200), (1300, 2000)),
        until=2000,
        measurement=MetricWindow(1000, 2000, 60, 0),
    )
    assert result.metrics is not None
    measured = result.metrics.integration
    assert measured.blocking_review_queue_peak == Metric(2)
    # B 100, D 200, E 100 and 200, F 200, G 200 and I 100 seconds of 1000.
    assert measured.blocking_review_queue_time_average == Metric(1.1)
    assert measured.completed_blocking_reviews == Metric(4)  # A, B twice and E
    assert measured.blocking_reviews_requesting_changes == Metric(2)  # B and E


def test_a_visit_queued_as_the_window_starts_demands_its_effort(adverse: set[tuple[str | int, ...]]) -> None:
    # 999.9 + 0.1 is 1000 on paper and as a float, but the exact sum of the two floats is just below it.
    window = MetricWindow(1000, 9000, 60, 0)
    limits = loops(verification=0.1)
    metrics = simulate(work("x", 999.9), loops=limits, rule=OneIncrementPerBatch(), measurement=window).metrics
    assert metrics is not None
    assert metrics.review_service.demanded_seconds == Metric(100)
    assert metrics.review_service.consumed_seconds == pytest.approx(100)


def items(result: IntegrationResult) -> list[tuple[str, float, float | None, float | None]]:
    """When the review item of each batch was created, started and completed."""
    assert result.review_items is not None
    return [(i.batch_id, i.queued_at, i.started_at, i.completed_at) for i in result.review_items]


@pytest.mark.parametrize(
    "until,completed,active",
    [
        pytest.param(9000, 1300, 300, id="completes"),
        pytest.param(1300, None, 300, id="would end at the horizon"),
        pytest.param(1200, None, 200, id="is still running at the horizon"),
        pytest.param(1000, None, 0, id="would start at the horizon"),
    ],
)
@pytest.mark.parametrize("deadline", [None, 1100])
def test_a_verified_batch_integrates_before_its_review(
    until: float, completed: float | None, active: float, deadline: float | None
) -> None:
    """Neither the review, the horizon nor a deadline after integration changes what integrated at 600."""
    result = simulate(
        *(work("x", 0, deadline), work("y")),
        effort={"x": 100, "y": 200},
        loops=RevisionLoops(600),
        duty=((1000, 9000),),
        until=until,
        workflow=direct,
    )
    assert outcome(result) == [("integrated", "x y", "", 600)]
    batch = result.batches[0]
    assert (batch.verification_count, batch.review_visit_count, batch.active_review_seconds) == (1, 0, 0)
    started = 1000 if until > 1000 else None
    reviewer = None if started is None else "rob"
    assert result.review_items == (
        ReviewItem("x", 600, started, completed, reviewer, active, (), censored=completed is None),
    )
    assert result.reviewers[0].active_seconds == active


def test_a_finding_is_counted_and_changes_nothing_else(adverse: set[tuple[str | int, ...]]) -> None:
    increments = (work("x"), work("y"), work("z", 100))
    clean = simulate(*increments, loops=loops(), rule=pairs(3), workflow=direct)
    # Only the first requested-change draw of an increment decides, as in its first blocking review.
    adverse |= {("y", 1, CHANGE), ("z", 2, CHANGE)}
    found = simulate(*increments, loops=loops(max_review_visits=1), rule=pairs(3), workflow=direct)
    assert clean.review_items is not None and found.review_items is not None
    assert found.review_items == (replace(clean.review_items[0], findings=("y",)),)
    assert items(found) == [("x", 700, 700, 1000)]
    assert replace(found, review_items=None) == replace(clean, review_items=None)
    alone = simulate(*increments, loops=loops(), rule=OneIncrementPerBatch(), workflow=direct)
    assert alone.review_items is not None
    assert {i.batch_id: i.findings for i in alone.review_items} == {"x": (), "y": ("y",), "z": ()}


def test_findings_use_the_first_change_probability() -> None:
    for first, repeat, findings in ((1, 0, ("x", "y")), (0, 1, ())):
        limits = RevisionLoops(first_change_probability=first, repeat_change_probability=repeat)
        (item,) = simulate(work("x"), work("y"), loops=limits, workflow=direct).review_items or ()
        assert item.findings == findings


@pytest.mark.parametrize(
    "duty,starts",
    [
        # X is reviewed until 700, when Y integrates. Z has waited since 650, so it comes first.
        pytest.param(((0, 9000),), {"x": 600, "z": 700, "y": 800}, id="a review ends at an integration"),
        pytest.param(((600, 9000),), {"x": 600, "z": 700, "y": 800}, id="duty starts at an integration"),
        pytest.param(((0, 600), (900, 9000)), {"x": 900, "z": 1000, "y": 1100}, id="duty ends at an integration"),
        # X is interrupted at 650, after half of its effort, and keeps its reviewer.
        pytest.param(((600, 650), (900, 9000)), {"x": 600, "z": 950, "y": 1050}, id="duty interrupts a review"),
    ],
)
def test_simultaneous_events_around_an_integration(
    duty: tuple[tuple[float, float], ...], starts: dict[str, float]
) -> None:
    increments = (work("x"), work("y", 100), work("z", 50))
    result = simulate(*increments, loops=RevisionLoops(600), duty=duty, rule=OneIncrementPerBatch(), workflow=direct)
    assert {name: at for name, _, at, _ in items(result)} == starts
    assert {b.batch.batch_id: b.ended_at for b in result.batches} == {"x": 600, "z": 650, "y": 700}


def test_a_review_that_ends_at_an_integration_frees_its_reviewer_for_the_new_item() -> None:
    result = simulate(work("x"), work("y", 100), loops=RevisionLoops(600), rule=OneIncrementPerBatch(), workflow=direct)
    assert items(result) == [("x", 600, 600, 700), ("y", 700, 700, 800)]


def test_an_increment_that_leaves_as_its_verification_ends_does_not_integrate() -> None:
    result = simulate(work("x"), work("y", 0, 600), loops=RevisionLoops(600), workflow=direct)
    assert outcome(result) == [("integrated", "x", "y", 1200)]
    # Only X is reviewed.
    assert items(result) == [("x", 1200, 1200, 1300)]


def test_an_attempt_limit_keeps_the_items_of_a_truncated_run(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("x", 1, VERIFICATION)}
    limits = loops(max_verification_attempts=1)
    result = simulate(
        *(work("x"), work("z", author="bob")),
        effort=400,
        loops=limits,
        rule=OneIncrementPerBatch(),
        workflow=direct,
    )
    assert result.engine_truncated
    assert result.review_items == (ReviewItem("z", 600, 600, None, "rob", 100, (), censored=False),)


def test_measures_of_review_after_integration(adverse: set[tuple[str | int, ...]]) -> None:
    def two(name: str, ready: float, author: str = "", leaves: float | None = None) -> tuple[WorkIncrement, ...]:
        return work(f"{name}1", ready, author=author or name), work(f"{name}2", ready, leaves, author or name)

    # Both increments of D have a finding, which is still one review with findings. A completes before the window.
    adverse |= {(name, 1, CHANGE) for name in ("a1", "b1", "d1", "d2")}
    increments = (
        *two("a", 0),  # Created at 100, reviewed 100-500.
        *two("b", 100),  # Created at 200, reviewed 500-1000: it completes as the window starts.
        *two("c", 600),  # Created at 700, reviewed 1000-1200.
        *two("f", 900, "rob"),  # Created as the window starts. Rob cannot review it.
        *two("d", 1000),  # Created at 1100, reviewed 1200-1500.
        *two("e", 1500),  # Created at 1600, reviewed 1600-1700.
        *two("g", 1700),  # Created at 1800. Half of its effort is left at the horizon.
        *two("h", 1700, "", 1750),  # H2 leaves and the verification restarts, so H1 is created at 1850.
    )
    per_increment = {"a": 200, "b": 250, "c": 100, "d": 150, "e": 50, "f": 25, "g": 200, "h": 35}
    window = MetricWindow(1000, 2000, 60, 0)
    result = simulate(
        *increments,
        effort={i.increment_id: per_increment[i.increment_id[0]] for i in increments},
        loops=loops(100),
        until=2000,
        workflow=direct,
        measurement=window,
    )
    assert result.metrics is not None
    measured = result.metrics.post_integration_review
    assert measured is not None
    assert measured == PostIntegrationReviewMetrics(
        review_debt_start=2,  # B and C
        created_items=5,  # D to H
        completed_items=4,  # B to E
        review_debt_end=3,  # F, G and H
        unreviewed_increments_end=5,
        # F 1000, G 200 and H 150.
        review_debt_age_median=Metric(200),
        review_debt_age_p95=measured.review_debt_age_p95,
        started_reviews=4,
        # C 300, D 100, E 0 and G 0.
        integration_to_review_start_median=Metric(50),
        integration_to_review_start_p95=measured.integration_to_review_start_p95,
        # B 800, C 500, D 400 and E 100.
        integration_to_review_completion_median=Metric(450),
        integration_to_review_completion_p95=measured.integration_to_review_completion_p95,
        reviews_with_findings=2,  # B and D
        waiting_items_peak=2,  # F with D, and later F with H
        waiting_items_time_average=1.25,  # F 1000, D 100 and H 150 seconds of 1000
    )
    assert [
        measured.review_debt_age_p95.value,
        measured.integration_to_review_start_p95.value,
        measured.integration_to_review_completion_p95.value,
    ] == pytest.approx([920, 270, 755])
    # Demanded: F 50, D 300, E 100, G 400 and H 35. Consumed: C 200, D 300, E 100 and G 200.
    assert result.metrics.review_service == ReviewService(1000, Metric(885), 800, 0)
    integration = result.metrics.integration
    assert (integration.integrated_batches, integration.open_increments_end) == (5, 0)
    assert integration.bypassed_increments == Metric(None, "no_review_bypass")
    assert integration.blocking_review_queue_peak == Metric(None, "reviewed_after_integration")
    assert integration.branch_lifetime_median == Metric(None, "no_pull_request_branch")


def test_missing_review_capacity_gives_debt_and_no_latency() -> None:
    window = MetricWindow(0, 9000, 60, 0)
    # Rob has duty, but the only item is his own.
    result = simulate(work("x", author="rob"), work("y", author="rob"), workflow=direct, measurement=window)
    assert outcome(result) == [("integrated", "x y", "", 0)]
    assert result.limitations == ("no_eligible_reviewer:x", "no_eligible_reviewer:y")
    assert result.metrics is not None and result.metrics.post_integration_review is not None
    measured = result.metrics.post_integration_review
    assert (measured.created_items, measured.completed_items, measured.review_debt_end) == (1, 0, 1)
    assert (measured.waiting_items_peak, measured.waiting_items_time_average) == (1, 1)
    assert measured.integration_to_review_start_median == Metric(None, "no_started_reviews")
    assert measured.integration_to_review_completion_p95 == Metric(None, "no_completed_reviews")
    assert measured.review_debt_age_median == Metric(9000)
    reviewed = simulate(work("x"), work("y"), workflow=direct, measurement=window).metrics
    assert reviewed is not None and reviewed.post_integration_review is not None
    assert reviewed.post_integration_review.review_debt_age_median == Metric(None, "no_review_debt")


def bypassing(bypass: ReviewBypass) -> Callable[[PackagingRule], IntegrationWorkflow]:
    return lambda rule: replace(pull_requests(rule), bypass=bypass)


@pytest.mark.parametrize(
    "y,ends,visits",
    [
        pytest.param(work("y", eligible=True), 600, 0, id="every increment is eligible and none is audited"),
        pytest.param(work("y"), 1200, 1, id="one is ineligible"),
        pytest.param(work("audited", eligible=True), 1200, 1, id="one is audited"),
        pytest.param(work("y", 0, 300), 900, 0, id="the ineligible one leaves during verification"),
        pytest.param(work("y", 0, 600), 1200, 0, id="the ineligible one leaves as verification ends"),
        pytest.param(work("audited", 0, 300, eligible=True), 900, 0, id="the audited one leaves during verification"),
        # The batch keeps the review that it was given when it passed.
        pytest.param(work("y", 0, 700), 1100, 1, id="the ineligible one leaves while the batch waits"),
        pytest.param(work("y", 0, 1050), 1100, 1, id="the ineligible one leaves during review"),
    ],
)
def test_a_batch_bypasses_review_only_when_no_increment_needs_one(
    y: WorkIncrement, ends: float, visits: int, adverse: set[tuple[str | int, ...]]
) -> None:
    adverse |= {("audited", "bypass-audit")}
    result = simulate(
        *(work("x", eligible=True), y),
        loops=loops(),
        duty=((1000, 9000),),
        workflow=bypassing(ReviewBypass(None, 0.5)),
        measurement=MetricWindow(0, 9000, 60, 0),
    )
    (batch,) = result.batches
    assert (batch.state, batch.ended_at, batch.review_visit_count) == ("integrated", ends, visits)
    # Never both bypassed and reviewed, and never review debt.
    assert batch.review_bypassed == (visits == 0) == (batch.active_review_seconds == 0)
    assert result.review_items is None
    assert result.metrics is not None and result.metrics.post_integration_review is None
    assert result.metrics.integration.bypassed_increments == Metric(0 if visits else len(batch.increments))
    # This bypass allows reviews, so a run without one has a zero.
    assert result.metrics.integration.completed_blocking_reviews == Metric(visits)
    assert (result.metrics.review_service.demanded_seconds == Metric(0)) == batch.review_bypassed


def test_a_batch_that_was_reviewed_is_reviewed_again_after_its_ineligible_increment_left(
    adverse: set[tuple[str | int, ...]],
) -> None:
    adverse |= {("y", 1, CHANGE)}
    increments = (work("x", eligible=True), work("y", 0, 850))
    result = simulate(*increments, loops=loops(), workflow=bypassing(ReviewBypass(None, 0)))
    # Reviewed 600-800, reworked until 900, verified until 1500 and reviewed until 1600.
    assert outcome(result) == [("integrated", "x", "y", 1600)]
    assert (result.batches[0].review_visit_count, result.batches[0].review_bypassed) == (2, False)


def test_a_batch_that_fails_verification_bypasses_only_after_it_passes(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("x", 1, VERIFICATION)}
    result = simulate(work("x"), work("y"), loops=loops(), workflow=bypassing(ReviewBypass(1, 0)))
    assert outcome(result) == [("integrated", "x y", "", 1300)]
    assert result.batches[0].review_bypassed


def test_measures_without_a_sample_or_a_complete_run_are_undefined(adverse: set[tuple[str | int, ...]]) -> None:
    window = MetricWindow(0, 9000, 60, 0)
    metrics = simulate(work("x"), measurement=window).metrics
    assert metrics is not None
    measured = metrics.integration
    assert (measured.integrated_increments, measured.open_increments_end, measured.open_batches_end) == (0, 1, 1)
    assert measured.ready_to_integration_median == Metric(None, "no_integrated_increments")
    for value in (measured.batch_size_p95, measured.batch_age_median, measured.branch_lifetime_median):
        assert value == Metric(None, "no_integrated_batches")
    adverse |= {("x", 1, VERIFICATION)}
    once = loops(max_verification_attempts=1)
    truncated = simulate(work("x"), loops=once, rule=OneIncrementPerBatch(), measurement=window)
    assert truncated.engine_truncated and truncated.metrics is None
    with pytest.raises(ValueError, match="measurement end must equal"):
        simulate(work("x"), measurement=MetricWindow(0, 8999, 60, 0))


def test_pull_request_policies_differ_only_in_name() -> None:
    increments = tuple(work(f"x{index}", index * 50) for index in range(9))
    short, long = (
        run_integration(
            increments,
            (Reviewer("rob", (span(0, 9000),)),),
            span=span(0, 9000),
            workflow=pull_requests(pairs(), policy),
            service_seconds=60,
            loops=RevisionLoops(100, 200, 0.4, 0.4, 0.4),
        )
        for policy in ("short_lived_pull_request", "long_lived_pull_request")
    )
    assert short == long


@pytest.mark.parametrize(
    "review,bypass", [("continuous_post_integration_review", None), ("blocking_review", ReviewBypass(1, 0))]
)
def test_direct_to_trunk_integrates_when_pull_requests_do(review: Any, bypass: ReviewBypass | None) -> None:
    def run(policy: Any) -> IntegrationResult:
        return simulate(
            *(work("x"), work("y", 50)),
            loops=loops(),
            rule=OneIncrementPerBatch(),
            workflow=lambda rule: IntegrationWorkflow(policy, rule, "direct_verification", review, bypass),
            measurement=MetricWindow(0, 9000, 60, 0),
        )

    trunk, *branches = map(run, ("direct_to_trunk", "short_lived_pull_request", "long_lived_pull_request"))
    assert outcome(trunk) == [("integrated", "x", "", 600), ("integrated", "y", "", 650)]
    assert trunk.metrics is not None
    assert trunk.metrics.integration.branch_lifetime_median == Metric(None, "no_pull_request_branch")
    for result in branches:
        assert (result.batches, result.review_items) == (trunk.batches, trunk.review_items)
        assert result.metrics is not None and result.metrics.integration.branch_lifetime_median == Metric(600)


def test_items_created_together_are_reviewed_in_the_order_of_their_batches(
    adverse: set[tuple[str | int, ...]],
) -> None:
    # Both batches close at the cadence boundary 500 and integrate at 1100, although the later name opens first.
    result = simulate(
        *(work("z"), work("a", 100, author="sue")),
        loops=loops(),
        rule=replace(pairs(), cadence_seconds=500),
        workflow=direct,
    )
    assert [batch.ended_at for batch in result.batches] == [1100, 1100]
    assert result.review_items is not None
    assert {item.batch_id: item.started_at for item in result.review_items} == {"a": 1100, "z": 1200}


def test_a_bypassed_batch_needs_no_reviewer() -> None:
    result = simulate(work("x", author="rob"), workflow=bypassing(ReviewBypass(1, 0)), rule=OneIncrementPerBatch())
    assert result.batches[0].review_bypassed
    assert result.limitations == ()


@pytest.mark.parametrize(
    "policy,review,bypass,error",
    [
        ("direct_to_trunk", "blocking_review", None, "^direct_to_trunk cannot"),
        ("direct_to_trunk", "blocking_review", ReviewBypass(0.5, 0), "^direct_to_trunk cannot"),
        ("direct_to_trunk", "blocking_review", ReviewBypass(None, 0), "^direct_to_trunk cannot"),
        ("direct_to_trunk", "blocking_review", ReviewBypass(1, 0.1), "^direct_to_trunk cannot"),
        ("direct_to_trunk", "continuous_post_integration_review", ReviewBypass(1, 0), "^review bypass cannot"),
        ("short_lived_pull_request", "continuous_post_integration_review", ReviewBypass(1, 0), "^review bypass cannot"),
        ("trunk", "blocking_review", None, "^policy must"),
        ("short_lived_pull_request", "none", None, "^review must"),
    ],
)
def test_invalid_combinations_are_rejected(policy: Any, review: Any, bypass: ReviewBypass | None, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        IntegrationWorkflow(policy, OneIncrementPerBatch(), "direct_verification", review, bypass)


@pytest.mark.parametrize(
    "gate,queue,error",
    [
        ("merge_queue", None, "^the gate merge_queue needs merge_queue, which declares the queue"),
        ("direct_verification", {}, "^merge_queue cannot be combined with the integration gate direct_verification"),
        ("merge_queue", {"member_failure_probability": 0.1}, "member_failure_probability.*verification_failure_prob"),
        ("merge_queue", {"merge_conflict_probability": 0.1}, "merge_conflict_probability.*friction.conflicts.prob"),
        ("merge_queue", {"flake_probability": 0.1}, "flake_probability.*friction.retries.flake_probability"),
        ("merge_queue", {"max_build_attempts": 2}, "max_build_attempts.*friction.retries.max_attempts"),
    ],
)
def test_a_queue_and_its_gate_need_each_other_and_one_source_for_each_outcome(
    gate: Any, queue: dict[str, Any] | None, error: str
) -> None:
    policy = None if queue is None else MergeQueuePolicy((600,), **queue)
    with pytest.raises(ValueError, match=error):
        replace(direct(OneIncrementPerBatch()), gate=gate, merge_queue=policy)


def test_unknown_gates_are_invalid() -> None:
    with pytest.raises(ValueError, match="^gate must"):
        replace(pull_requests(OneIncrementPerBatch()), gate=cast(Any, "none"))


def test_deadlines_are_drawn_once_before_packaging() -> None:
    arrival = PullRequest("x", "ada", WorkOrigin.AI, 5)
    assert draw_increments((arrival,), Abandonment(1, (20,)), root_seed=0, replication=0) == (
        WorkIncrement("x", "ada", WorkOrigin.AI, 5, 25),
    )
    supplied = replace(arrival, abandonment_deadline=9)
    assert draw_increments((supplied,), None, root_seed=0, replication=0)[0].abandonment_deadline == 9
    with pytest.raises(ValueError, match="already has a deadline"):
        draw_increments((supplied,), Abandonment(1, (20,)), root_seed=0, replication=0)


@pytest.mark.parametrize(
    "drawn,attempts,verified",
    [
        # Verified 0-600 and 600-1200.
        pytest.param({("x", 1, FLAKE)}, 2, 1200, id="a retry passes"),
        # Exhausted at 1200, reworked until 1300, flaked again at 1900 and passed at 2500.
        pytest.param({("x", 1, FLAKE), ("x", 2, FLAKE), ("x", 3, FLAKE)}, 4, 2500, id="retries run out"),
        # The failing increment decides: rework 600-700, not a retry at 600.
        pytest.param({("x", 1, FLAKE), ("y", 1, VERIFICATION)}, 2, 1300, id="a failing increment and a flake"),
        # Y fails its second draw and X was never asked again.
        pytest.param({("y", 1, VERIFICATION), ("x", 2, FLAKE)}, 3, 1900, id="a flake after a failure"),
    ],
)
def test_flaky_verification_is_retried_at_once_and_draws_no_failure_again(
    drawn: set[tuple[str | int, ...]], attempts: int, verified: float, adverse: set[tuple[str | int, ...]]
) -> None:
    # Any second failure draw of X, or third one of Y, would fail.
    adverse |= drawn | {("x", 2, VERIFICATION), ("y", 3, VERIFICATION)}
    if ("y", 1, VERIFICATION) not in drawn:
        adverse.add(("y", 2, VERIFICATION))
    result = simulate(work("x"), work("y"), loops=loops(), workflow=rubbing(Friction(flaky())))
    # One review of 200 seconds follows, whatever happened before it.
    assert outcome(result) == [("integrated", "x y", "", verified + 200)]
    assert (result.batches[0].verification_count, result.batches[0].review_visit_count) == (attempts, 1)


@pytest.mark.parametrize("delay,waits", [((300,), 300), (None, 100), ((0,), 0)])
@pytest.mark.parametrize(
    "workflow,visits",
    [
        pytest.param(pull_requests, 3, id="blocking review"),
        pytest.param(direct, 0, id="review afterwards"),
        pytest.param(lambda rule: IntegrationWorkflow("direct_to_trunk", rule, *BYPASSED), 0, id="bypass"),
    ],
)
def test_a_conflict_is_checked_before_integration_and_waits_once(
    workflow: Callable[[PackagingRule], IntegrationWorkflow],
    visits: int,
    delay: tuple[float, ...] | None,
    waits: float,
    adverse: set[tuple[str | int, ...]],
) -> None:
    # Both conflict at the first check and Y again at the second. X passes that one and is not asked a third time.
    adverse |= {("x", 1, CONFLICT), ("y", 1, CONFLICT), ("y", 2, CONFLICT), ("x", 3, CONFLICT)}
    # Later draws of a passed verification or an approval would be unfavorable.
    adverse |= {(name, count, purpose) for name in "xy" for count in (2, 3) for purpose in (VERIFICATION, CHANGE)}
    friction = Friction(conflicts=conflicting(delay=delay))
    window = MetricWindow(0, 9000, 60, 0)
    result = simulate(*(work("x"), work("y")), loops=loops(), workflow=rubbing(friction, workflow), measurement=window)
    # Three rounds of 600 seconds of verification and any blocking review of 200, with two delays between them.
    integrated = 3 * 600 + visits * 200 + 2 * waits
    assert outcome(result) == [("integrated", "x y", "", integrated)]
    batch = result.batches[0]
    assert (batch.verification_count, batch.review_visit_count, batch.active_review_seconds) == (
        3,
        visits,
        200 * visits,
    )
    assert batch.review_bypassed == (workflow not in (pull_requests, direct))
    if visits:
        assert result.metrics is not None
        # Every review approves. A conflict is not a requested change.
        assert result.metrics.integration.completed_blocking_reviews == Metric(visits)
        assert result.metrics.integration.blocking_reviews_requesting_changes == Metric(0)
    # A batch that conflicts is not reviewed as if it had integrated.
    assert result.reviewers[0].active_seconds == 200 * (1 if workflow is direct else visits)
    if workflow is direct:
        assert items(result) == [("x", integrated, integrated, integrated + 200)]
    assert result.friction is not None
    first = 600 + (200 if visits else 0)
    assert [(c.at, c.increments, c.delay_ended_at) for c in result.friction.conflicts] == [
        (first, ("x", "y"), first + waits),
        (2 * first + waits, ("y",), 2 * first + 2 * waits),
    ]
    starts = (0, first + waits, 2 * first + 2 * waits)
    assert result.friction.attempts == tuple(
        VerificationAttempt("x", number, start, start + 600, AttemptOutcome.PASSED)
        for number, start in enumerate(starts, 1)
    )


@pytest.mark.parametrize(
    "leaves,ended",
    [
        # The retry restarts and passes at 1500. Conflict delay until 1800, then verification.
        pytest.param(900, 2400, id="during a retry"),
        # Leaves before the retry would end, so it restarts then and passes at 1800.
        pytest.param(1200, 2700, id="when a retry ends"),
        # Y's conflict sent the batch back. The delay runs until 1500 without it.
        pytest.param(1400, 2100, id="during a conflict delay"),
        pytest.param(1500, 2100, id="when a conflict delay ends"),
    ],
)
def test_leaving_during_friction(leaves: float, ended: float, adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("x", 1, FLAKE), ("x", 1, CONFLICT) if leaves <= 1200 else ("y", 1, CONFLICT)}
    # Three attempts are enough, because a restart is none.
    limits = loops(max_verification_attempts=3)
    friction = rubbing(Friction(flaky(), conflicting()), direct)
    assert outcome(simulate(work("x"), work("y", 0, leaves), loops=limits, workflow=friction)) == [
        ("integrated", "x", "y", ended)
    ]
    closed = simulate(work("x", 0, leaves), work("y", 0, leaves), loops=limits, workflow=friction)
    assert outcome(closed) == [("closed", "", "x y", leaves)]
    assert closed.friction is not None
    if leaves <= 1200:
        assert closed.friction.attempts[-1].ended_at == leaves and closed.friction.attempts[-1].outcome is None
    else:
        assert closed.friction.conflicts[-1].delay_ended_at == leaves


def test_the_attempt_limit_counts_retries_and_bounds_conflicts(adverse: set[tuple[str | int, ...]]) -> None:
    limits = loops(max_verification_attempts=2)
    adverse |= {("x", 1, FLAKE), ("x", 2, FLAKE)}
    retried = rubbing(Friction(flaky(attempts=3)))
    # The third attempt would start at 1200.
    assert simulate(work("x"), work("y"), loops=limits, workflow=retried).engine_truncated
    assert not simulate(work("x"), work("y"), loops=limits, workflow=retried, until=1200).engine_truncated
    always = simulate(work("x"), work("y"), loops=limits, workflow=rubbing(Friction(conflicts=conflicting(1)), direct))
    assert always.engine_truncated and always.metrics is None
    assert always.friction is not None and len(always.friction.conflicts) == 2


def test_packaging_does_not_change_which_increments_conflict() -> None:
    increments = [work(f"x{index:02}", index) for index in range(40)]
    friction = rubbing(Friction(conflicts=conflicting(0.5, (100, 200, 300))), direct)
    found = []
    for size in (1, 4):
        result = simulate(*increments, rule=pairs(size), workflow=friction)
        assert result.friction is not None
        assert {batch.state for batch in result.batches} == {BatchState.INTEGRATED}
        found.append(sorted(name for conflict in result.friction.conflicts for name in conflict.increments))
        # The first conflicting increment and the number of its conflict select the delay, not the batch's opener.
        numbers: Counter[str] = Counter()
        for conflict in result.friction.conflicts:
            numbers.update(conflict.increments)
            first = conflict.increments[0]
            stream = random_stream(7, 3, first, numbers[first], "conflict-delay")
            assert conflict.delay_ended_at == conflict.at + (100, 200, 300)[stream.integers(3)]
        assert max(numbers.values()) > 1
        assert (size == 1) == all(c.increments[0] == c.batch_id for c in result.friction.conflicts)
    assert found[0] == found[1] and len(set(found[0])) < len(found[0])


def test_curves_read_their_input_when_the_value_is_needed(adverse: set[tuple[str | int, ...]]) -> None:
    def read(
        over: CurveInput, *increments: WorkIncrement, rule: PackagingRule, workflow: Any = direct, takes: float = 600
    ) -> Any:
        flat = curve(over, (1, 0.4), (2, 0.4))
        friction = Friction(flaky(flat, 1), conflicting(flat, curve(over, (1, 300), (2, 300))))
        log = simulate(*increments, loops=loops(takes), rule=rule, workflow=rubbing(friction, workflow)).friction
        assert log is not None
        return {
            (value.parameter, value.at): (value.input_value, value.extrapolated)
            for value in log.curve_values
            if value.batch_id == "b"
        }

    flake, conflict, delay = "flake_probability", "conflict_probability", "conflict_delay_seconds"
    adverse |= {("b", 1, CONFLICT), ("b", 2, FLAKE)}
    # A verification of 600 seconds follows every opening. B opens at 600 and conflicts at 1200, waits until 1500,
    # flakes at 2100, is reworked until 2200 and integrates at 2800.
    others = {"a": 0, "b": 600, "c": 100, "aa": 600, "e": 900, "f": 1000, "g": 1100}
    singles = [work(name, ready, author=name) for name, ready in others.items()]
    # A integrates at 600, when B opens, and AA at 1200, just before B is checked. Only C, at 700, is between them. E at
    # 1500 is part of the new base, and F and G follow at 1600 and 1700. The rework does not move the base.
    assert read("intervening_integrations", *singles, rule=OneIncrementPerBatch()) == {
        **{(name, 1200): (1, False) for name in (flake, conflict, delay)},
        **{(name, at): (2, False) for name, at in ((flake, 2100), (flake, 2800), (conflict, 2800))},
    }
    adverse.remove(("b", 2, FLAKE))
    # Without a verification time, A integrates in the moment in which B opens and is checked, so nothing is between.
    now = read("intervening_integrations", work("a"), work("b", author="rob"), rule=OneIncrementPerBatch(), takes=0)
    assert {value for (_, at), value in now.items() if at == 0} == {(0, True)}
    # Nothing resets the age, neither the conflict nor the departure of B, which opened the batch.
    trio = (work("b", 600, 1300), work("c", 650), work("d", 700))
    ages = read("branch_age_seconds", *trio, rule=pairs(3), workflow=lambda rule: replace(direct(rule), policy=SHORT))
    # Closed at 700, conflict at 1300: B leaves first, so the verification restarts and ends at 1900.
    assert ages == {(name, 1900): (1300, True) for name in (flake, conflict)}
    adverse |= {("c", 1, CONFLICT)}
    # C conflicts at 1900 and D leaves during the delay until 2200. One is on the edge of the range, not beyond it.
    trio = (work("b", 600, 1300), work("c", 650), work("d", 700, 2000))
    assert read("batch_size", *trio, rule=pairs(3)) == {
        **{(name, 1900): (2, False) for name in (flake, conflict, delay)},
        **{(name, 2800): (1, False) for name in (flake, conflict)},
    }


def test_a_curve_sets_the_probability_and_the_delay() -> None:
    # Certain for two increments and impossible for one, whichever draws come up.
    friction = Friction(
        conflicts=conflicting(curve("batch_size", (1, 0), (2, 1)), curve("batch_size", (1, 0), (3, 500)))
    )
    result = simulate(work("x"), work("y", 0, 700), loops=RevisionLoops(600), workflow=rubbing(friction, direct))
    # The conflict at 600 costs 250 seconds, halfway along the curve.
    assert outcome(result) == [("integrated", "x", "y", 1450)]
    assert result.friction is not None
    assert result.friction.curve_values == (
        CurveValue("x", 600, "conflict_probability", 2, 1, False),
        CurveValue("x", 600, "conflict_delay_seconds", 2, 250, False),
        CurveValue("x", 1450, "conflict_probability", 1, 0, False),
    )


def test_friction_measures_count_what_crosses_either_edge_of_the_window(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("a1", 1, CONFLICT), ("b1", 1, FLAKE), ("b1", 2, FLAKE), ("c1", 1, CONFLICT), ("c1", 2, CONFLICT)}
    adverse |= {("d1", 1, CONFLICT), ("f1", 1, VERIFICATION), ("g1", 1, VERIFICATION), ("m1", 1, FLAKE)}
    adverse.add(("n1", 1, CONFLICT))

    def pair(name: str, ready: float, leaves: float | None = None, both: float | None = None) -> list[WorkIncrement]:
        return [work(f"{name}1", ready, both, author=name), work(f"{name}2", ready, leaves or both, author=name)]

    increments = (
        # Conflicts at 600 and waits until 900, before the window. Integrates at 1500 without A2.
        *pair("a", 0, leaves=700),
        # Flakes at 700 and as the last allowed attempt at 1300. Integrates at 2000.
        *pair("b", 100),
        # Waits 800-1100, across the start of the window, and 1700-2000. Integrates at 2600.
        *pair("c", 200),
        # Conflicts at 8800, and the horizon cuts the delay after 200 seconds.
        *pair("d", 8200),
        # Still being verified at the horizon.
        *pair("e", 8500),
        # Fails at 900, before the window, and integrates at 1600.
        *pair("f", 300),
        # Fails at 1600 and integrates at 2300.
        *pair("g", 1000),
        # Integrates exactly when the window starts.
        *pair("h", 400),
        # Closes during its verification, which has no result.
        *pair("k", 2000, both=2100),
        # Flakes at 1600 and integrates at 2200.
        *pair("m", 1000),
        # Conflicts exactly when the window starts, waits until 1300 and integrates at 1900.
        *pair("n", 400),
    )
    friction = Friction(flaky(), conflicting(curve("batch_size", (2, 0.4), (3, 0.4))))
    window = MetricWindow(1000, 9000, 60, 0)
    result = simulate(*increments, loops=loops(), workflow=rubbing(friction, direct), measurement=window)
    assert result.metrics is not None
    assert result.metrics.integration.integrated_increments == 15
    assert result.metrics.friction == FrictionMetrics(
        # A 2 once, B 3, C 3, F 2, G 2, H 1, M 2 and N 2 twice each.
        attempts_per_integrated_increment=Metric(32 / 15),
        finished_attempts=14,  # A, B twice, C twice, D, F, G twice, H, M twice and N twice
        failed_attempts=1,  # G
        flaky_retries=Metric(1),  # M
        exhausted_verifications=Metric(1),  # B
        unfinished_attempts_end=1,  # E
        conflicts=Metric(3),  # C at 1700, D and N
        conflict_delay_seconds=Metric(100 + 300 + 200 + 300),
        # A 300 once, C 600 twice and N 300 twice.
        conflict_delay_per_integrated_increment=Metric(2100 / 15),
        conflict_delays_unfinished_end=Metric(1),  # D
        # One check for each of B, D, F, G, H and M, two for A and N, three for C. A has one increment at its second.
        curve_values=Metric(13),
        extrapolated_values=Metric(1),
    )
    # Without friction there is nothing to retry or to conflict with, which is not a count of zero.
    plain = simulate(*increments, loops=loops(), workflow=direct, measurement=window)
    assert plain.friction is None and plain.metrics is not None
    measured = plain.metrics.friction
    assert (measured.finished_attempts, measured.failed_attempts, measured.unfinished_attempts_end) == (7, 1, 1)
    assert {measured.flaky_retries, measured.exhausted_verifications} == {Metric(None, "no_flaky_verification")}
    assert {
        measured.conflicts,
        measured.conflict_delay_seconds,
        measured.conflict_delay_per_integrated_increment,
        measured.conflict_delays_unfinished_end,
    } == {Metric(None, "no_declared_conflicts")}
    assert {measured.curve_values, measured.extrapolated_values} == {Metric(None, "no_response_curve")}
    # Only E, which does not integrate.
    late = simulate(*pair("e", 8500), loops=loops(), workflow=rubbing(friction, direct), measurement=window)
    assert late.metrics is not None
    none = Metric(None, "no_integrated_increments")
    assert late.metrics.friction.attempts_per_integrated_increment == none
    assert late.metrics.friction.conflict_delay_per_integrated_increment == none


def bypassed(rule: PackagingRule) -> IntegrationWorkflow:
    return IntegrationWorkflow("direct_to_trunk", rule, *BYPASSED)


def visits(result: IntegrationResult) -> list[tuple[str, int, int, float, float | None, str | None]]:
    assert result.merge_queue is not None
    return [
        (v.item_id, v.revision, v.attempt, v.enqueued_at, v.left_at, v.outcome and v.outcome.value)
        for v in result.merge_queue.visits
    ]


def builds(result: IntegrationResult) -> list[tuple[str, float, float | None, str, str | None]]:
    assert result.merge_queue is not None
    return [
        (" ".join(name for name, *_ in b.members), b.started_at, b.ended_at, b.cause, b.outcome)
        for b in result.merge_queue.builds
    ]


@pytest.mark.parametrize(
    "drawn,rounds,extra,count,left",
    [
        pytest.param((), 1, 0, 1, [], id="passes"),
        # A failed build and the rework.
        pytest.param((("x", 1, VERIFICATION),), 2, 600 + 100, 2, ["member_failure"], id="a failing increment"),
        # The conflict is found when the group starts. Its delay replaces the rework.
        pytest.param((("y", 1, CONFLICT),), 2, 300, 1, ["merge_conflict"], id="a conflict"),
        # Both builds of the first attempt flake. The unchanged batch returns at once and needs no review.
        pytest.param(
            (("x", 1, 1, 1, QUEUE_FLAKE), ("x", 1, 1, 2, QUEUE_FLAKE)), 1, 1200, 3, ["retry_exhausted"], id="flakes"
        ),
    ],
)
@pytest.mark.parametrize(
    "workflow,review",
    [
        pytest.param(pull_requests, 300, id="blocking review"),
        pytest.param(direct, 0, id="review afterwards"),
        pytest.param(bypassed, 0, id="bypass"),
    ],
)
def test_the_queue_build_is_the_only_verification(
    workflow: Callable[[PackagingRule], IntegrationWorkflow],
    review: float,
    drawn: tuple[tuple[str | int, ...], ...],
    rounds: int,
    extra: float,
    count: int,
    left: list[str],
    adverse: set[tuple[str | int, ...]],
) -> None:
    adverse |= set(drawn)
    # Whatever has passed or was approved would fail, conflict or request changes if it drew again.
    adverse |= {
        (name, 2, purpose)
        for name in "xy"
        for purpose in (VERIFICATION, CONFLICT, CHANGE)
        if (name, 1, purpose) not in drawn
    }
    result = simulate(
        *(work("x"), work("y")),
        effort=150,
        # Neither the time nor the limit of a verification outside the queue applies.
        loops=loops(verification=5000, max_verification_attempts=1),
        workflow=rubbing(Friction(flaky(), conflicting()), queued(workflow)),
    )
    # One review of 300 and one build of 600 seconds: 900, not 1500.
    integrated = rounds * review + extra + 600
    assert outcome(result) == [("integrated", "x y", "", integrated)]
    batch = result.batches[0]
    assert (batch.verification_count, batch.review_visit_count) == (count, rounds if review else 0)
    assert batch.active_review_seconds == rounds * review
    assert batch.review_bypassed == (workflow is bypassed)
    assert [visit[-1] for visit in visits(result)] == [*left, "merged"]
    if workflow is direct:
        assert items(result) == [("x", integrated, integrated, integrated + 300)]
    assert result.friction is not None and result.friction.attempts == ()


def test_requested_changes_are_verified_by_the_later_queue_build(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("x", 1, CHANGE), ("y", 2, CHANGE)}
    # Reviewed until 200, reworked until 300 and reviewed until 500.
    assert visits(simulate(work("x"), work("y"), loops=loops(), workflow=queued())) == [
        ("x", 2, 1, 500, 1100, "merged")
    ]


def test_entries_of_one_moment_are_ordered_by_batch_before_revision(adverse: set[tuple[str | int, ...]]) -> None:
    adverse.add(("a", 1, VERIFICATION))
    # A returns at 700, when B arrives.
    increments = (work("a"), work("b", 700, author="bob"))
    result = simulate(*increments, loops=loops(), rule=OneIncrementPerBatch(), workflow=queued(direct))
    assert [build[:2] for build in builds(result)] == [("a", 0), ("a", 700), ("b", 1300)]


def test_a_new_review_after_an_ejection_demands_the_effort_of_what_is_left(
    adverse: set[tuple[str | int, ...]],
) -> None:
    adverse.add(("x", 1, VERIFICATION))
    result = simulate(
        *(work("x"), work("y", 0, 1750)),
        effort=150,
        duty=((0, 200), (1000, 1200), (3000, 9000)),
        loops=loops(),
        workflow=queued(),
        measurement=MetricWindow(1050, 9000, 60, 0),
    )
    # Reviewed until 1100. The build fails at 1700, and Y leaves during the rework. Reviewed again from 3000 to 3150.
    assert outcome(result) == [("integrated", "x", "y", 3750)]
    assert result.metrics is not None
    # The first visit is demanded before the window, and 50 of its seconds fall inside.
    assert result.metrics.review_service == ReviewService(6150, Metric(150), 200, 150)
    measured = result.metrics.integration
    # It waits again from the end of the rework at 1800 until 3000. The ejection is not a requested change.
    assert measured.blocking_review_queue_time_average == Metric(1200 / 7950)
    assert measured.completed_blocking_reviews == Metric(2)
    assert measured.blocking_reviews_requesting_changes == Metric(0)


@pytest.mark.parametrize("leaves,visited,integrated", [(100, 0, 700), (101, 1, 800)])
def test_a_queued_batch_bypasses_review_if_all_it_holds_when_it_closes_is_eligible(
    leaves: float, visited: int, integrated: float
) -> None:
    result = simulate(
        *(work("x", eligible=True), work("y", 0, leaves)),
        rule=replace(pairs(3), batch_age_seconds=(100,)),
        workflow=queued(lambda rule: replace(pull_requests(rule), bypass=ReviewBypass(None, 0))),
    )
    assert outcome(result) == [("integrated", "x", "y", integrated)]
    assert (result.batches[0].review_visit_count, result.batches[0].review_bypassed) == (visited, not visited)


@pytest.mark.parametrize("policy", get_args(IntegrationPolicy))
@pytest.mark.parametrize("review", get_args(ReviewPolicy))
def test_an_ejected_batch_makes_later_groups_build_again(
    policy: Any, review: Any, adverse: set[tuple[str | int, ...]]
) -> None:
    adverse.add(("b", 1, VERIFICATION))
    bypass = ReviewBypass(1, 0) if (policy, review) == ("direct_to_trunk", "blocking_review") else None
    first = 100 if review == "blocking_review" and bypass is None else 0
    result = simulate(
        *(work(name, author=name) for name in "abc"),
        loops=loops(),
        reviewers=("rob", "sue", "tom"),
        rule=OneIncrementPerBatch(),
        workflow=queued(
            lambda rule: IntegrationWorkflow(policy, rule, "direct_verification", review, bypass),
            max_concurrent_builds=3,
        ),
    )
    done = first + 600
    # B is reworked for 100 seconds and, with blocking review, reviewed again.
    again = done + 100 + first
    assert builds(result) == [
        ("a", first, done, "new_group", "passed"),
        ("b", first, done, "new_group", "failed"),
        ("c", first, done, "new_group", "invalidated"),
        ("c", done, done + 600, "earlier_ejection", "passed"),
        ("b", again, again + 600, "new_group", "passed"),
    ]
    assert [ended for *_, ended in outcome(result)] == [done, again + 600, done + 600]


@pytest.mark.parametrize(
    "leaves,slots,expected",
    [
        # The build starts again without B, and so does the later group, which was built on it.
        *(
            pytest.param(
                {"b": at},
                2,
                [
                    ("a", 0, at, "new_group", "invalidated"),
                    ("c", 0, at, "new_group", "invalidated"),
                    ("a", at, at + 600, "member_left", "passed"),
                    ("c", at, at + 600, "earlier_ejection", "passed"),
                ],
                id=name,
            )
            for at, name in ((300, "during the build"), (600, "when the build ends"))
        ),
        pytest.param(
            {"d": 300},
            1,
            [("a", 0, 600, "new_group", "passed"), ("c", 600, 1200, "new_group", "passed")],
            id="while its batch waits",
        ),
        pytest.param(
            {"a": 200, "b": 300},
            1,
            [
                ("a", 0, 200, "new_group", "invalidated"),
                ("a", 200, 300, "member_left", "invalidated"),
                ("c", 300, 900, "new_group", "passed"),
            ],
            id="until none is left",
        ),
    ],
)
def test_an_increment_that_leaves_a_queued_batch(
    leaves: dict[str, float], slots: int, expected: list[Any], adverse: set[tuple[str | int, ...]]
) -> None:
    # What leaves would have failed its batch.
    adverse |= {(name, 1, VERIFICATION) for name in leaves}
    increments = [work(name, 0, leaves.get(name), author="ada" if name in "ab" else "cid") for name in "abcd"]
    result = simulate(*increments, loops=loops(), workflow=queued(direct, max_concurrent_builds=slots))
    assert builds(result) == expected
    # A batch keeps its entry as long as it has an increment.
    closed = len(leaves) == 2
    assert [visit[-1] for visit in visits(result)] == ["abandoned" if closed else "merged", "merged"]
    states = {batch.batch.batch_id: (batch.state.value, batch.verification_count) for batch in result.batches}
    assert states == {"a": ("closed", 0) if closed else ("integrated", 1), "c": ("integrated", 1)}


def test_a_batch_that_passed_keeps_its_build_and_a_changed_one_starts_its_retries_anew(
    adverse: set[tuple[str | int, ...]],
) -> None:
    # A flakes at 600 and passes at 1200. C and E passed at 600 and wait. When D leaves, only E builds again.
    adverse.add(("a", 1, 1, 1, QUEUE_FLAKE))
    increments = [work(name, author=author) for author, names in zip("ae", ("ab", "ef"), strict=True) for name in names]
    flakes = rubbing(Friction(flaky(attempts=2)), queued(direct, max_concurrent_builds=3))
    kept = simulate(*increments, work("c", author="c"), work("d", 0, 700, author="c"), loops=loops(), workflow=flakes)
    assert builds(kept) == [
        ("a", 0, 600, "new_group", "flaked"),
        ("c", 0, 600, "new_group", "passed"),
        ("e", 0, 600, "new_group", "passed"),
        ("a", 600, 1200, "flaky_retry", "passed"),
        ("e", 700, 1300, "earlier_ejection", "passed"),
    ]
    assert {b.batch.batch_id: b.ended_at for b in kept.batches} == {"a": 1200, "c": 1200, "e": 1300}

    # B leaves during the retry. The build at 700 is a first one again, so its flake at 1300 is not the last allowed.
    adverse.add(("a", 1, 1, 3, QUEUE_FLAKE))
    changed = simulate(work("a"), work("b", 0, 700), loops=loops(), workflow=flakes)
    assert [visit[3:] for visit in visits(changed)] == [(0, 1900, "merged")]


def test_an_increment_that_leaves_a_waiting_half_does_not_stop_the_build_of_the_other(
    adverse: set[tuple[str | int, ...]],
) -> None:
    # A fails with B until 600 and alone until 1200. D leaves the half of B, which waits.
    adverse.add(("a", 1, VERIFICATION))
    increments = (work("a"), work("b", author="bob"), work("c"), work("d", 0, 700, author="bob"))
    workflow = queued(direct, max_group_size=2, isolation="bisect")
    assert builds(simulate(*increments, loops=loops(), workflow=workflow)) == [
        ("a b", 0, 600, "new_group", "failed"),
        ("a", 600, 1200, "bisect", "failed"),
        ("b", 1200, 1800, "bisect", "passed"),
        ("a", 1800, 2400, "new_group", "passed"),
    ]


def test_batches_of_one_group_reach_trunk_in_queue_order_and_are_then_ordered_by_name(
    adverse: set[tuple[str | int, ...]],
) -> None:
    pipeline = PipelinePolicy("per_integration", (50,), 0, 0, 1, 0, PipelineBasis(*("assumed",) * 9))
    result = simulate(
        *(work("z", 0, author="zoe"), work("b", 10, author="bob"), work("a", 10, author="amy")),
        rule=OneIncrementPerBatch(),
        workflow=queued(
            lambda rule: replace(direct(rule), pipeline=pipeline),
            **{"max_group_size": 3, "min_group_size": 3, "max_wait_seconds": 1000},
        ),
    )
    assert builds(result) == [("z a b", 10, 610, "new_group", "passed")]
    assert {name: started for name, _, started, _ in items(result)} == {"a": 610, "b": 710, "z": 810}
    assert result.pipeline is not None
    assert [(run.started_at, run.batches) for run in result.pipeline.runs] == [(610, ("a", "b", "z"))]


@pytest.mark.parametrize("limit", ["max_builds", "max_queue_attempts"])
def test_the_limits_of_the_queue_apply_per_batch_across_its_reworks(
    limit: str, adverse: set[tuple[str | int, ...]]
) -> None:
    adverse |= {("x", 1, VERIFICATION), ("x", 2, VERIFICATION)}
    # Builds until 600 and from 700 to 1300. The third would start at 1400.
    for until, truncated in ((1400, False), (1401, True)):
        result = simulate(
            *(work("x"), work("y")),
            loops=loops(),
            until=until,
            workflow=queued(direct, **{limit: 2}),
            measurement=MetricWindow(0, until, 1, 0),
        )
        assert (result.engine_truncated, result.metrics is None) == (truncated, truncated)
        assert result.batches[0].state == ("in_merge_queue" if truncated else "censored")


def test_a_batch_whose_build_would_end_at_the_horizon_is_censored() -> None:
    result = simulate(work("x"), work("y"), until=600, workflow=queued(direct))
    assert outcome(result) == [("censored", "x y", "", 600)]
    assert builds(result) == [("x", 0, None, "new_group", None)]
    assert items(result) == []


def test_queue_curves_are_read_when_a_group_starts_and_when_its_build_ends() -> None:
    # Never for one increment and always for three, so the largest batch decides for the group.
    flakes = curve("batch_size", (1, 0), (3, 1))
    never = curve("branch_age_seconds", (0, 0), (9000, 0))
    result = simulate(
        *(work("a", author="amy"), *(work(name, 100, author="cid") for name in "cde")),
        rule=replace(pairs(4), cadence_seconds=500),
        workflow=rubbing(
            Friction(flaky(flakes, 1), conflicting(never)),
            queued(lambda rule: replace(direct(rule), policy=SHORT), max_group_size=2, max_queue_attempts=2),
        ),
    )
    assert result.friction is not None and result.engine_truncated
    assert result.friction.curve_values == (
        CurveValue("a", 500, "conflict_probability", 500, 0, False),
        CurveValue("c", 500, "conflict_probability", 400, 0, False),
        # Both return at 1100. Nothing is left to conflict in them, so that curve is not read again.
        *(
            CurveValue(name, at, "flake_probability", size, probability, False)
            for at in (1100, 1700)
            for name, size, probability in (("a", 1, 0), ("c", 3, 1))
        ),
    )


@pytest.mark.parametrize("takes", [600, 600.3, 600.7])
def test_times_saved_as_one_moment_are_one_moment_for_a_curve(
    takes: float, adverse: set[tuple[str | int, ...]]
) -> None:
    conflicts = Friction(flaky(), conflicting(curve("intervening_integrations", (0, 0), (1, 1))))
    start = 86_400
    # A flakes once, so its second attempt ends with the first of B. Neither integrates before the other.
    adverse.add(("a", 1, FLAKE))
    increments = (work("a", start), work("b", start + takes, author="bob"), work("c", start, author="cid"))
    settings: Any = {"rule": OneIncrementPerBatch(), "loops": loops(takes), "until": 100_000}
    result = simulate(*increments[:2], workflow=rubbing(conflicts, direct), **settings)
    assert result.batches[0].ended_at == result.batches[1].ended_at == start + 2 * takes
    # In the queue, B opens as A merges and is checked as C merges. What merged at its opening is part of its base.
    result = simulate(*increments, workflow=rubbing(conflicts, queued(direct, build_seconds=(takes,))), **settings)
    ended = {batch.batch.batch_id: batch.ended_at for batch in result.batches}
    assert ended == {"a": start + takes, "c": start + 2 * takes, "b": start + 3 * takes}


def test_queue_measures_count_batches_and_friction_leaves_out_what_the_queue_verifies(
    adverse: set[tuple[str | int, ...]],
) -> None:
    # A and B build together until 600. B fails, and A builds alone until 1200. B returns at 700, when C enters.
    # Their group starts at 1200 without C, which conflicts and returns at 1500. B flakes at 1800 and merges at 2400,
    # and C at 3000. D is building at the horizon.
    adverse |= {("b1", 1, VERIFICATION), ("c1", 1, CONFLICT), ("b1", 2, 1, 1, QUEUE_FLAKE)}
    increments = [
        work(f"{name}{index}", ready, author=name)
        for name, ready in (("a", 0), ("b", 0), ("c", 700), ("d", 8500))
        for index in (1, 2)
    ]
    window = MetricWindow(1000, 9000, 60, 0)
    workflow = queued(direct, max_group_size=2)
    result = simulate(
        *increments,
        loops=loops(),
        workflow=rubbing(Friction(flaky(), conflicting()), workflow),
        measurement=window,
    )
    assert result.metrics is not None
    assert result.metrics.integration.integrated_batches == 3
    measured = result.metrics.merge_queue
    assert measured == MergeQueueMetrics(
        enqueue_to_merge_median=Metric(1500),  # A 1200, B 1700, C 1500
        enqueue_to_merge_p95=Metric(1680),
        started_entries=4,  # B, C twice, D
        enqueue_to_start_median=Metric(500),  # 500, 500, 900, 0
        enqueue_to_start_p95=Metric(cast(Any, pytest.approx(840))),
        builds=4,
        builds_per_merge=Metric(4 / 3),
        new_group_builds=3,
        bisect_builds=0,
        flaky_retry_builds=1,
        member_left_builds=0,
        earlier_ejection_builds=0,
        group_size_p05=Metric(1),
        group_size_median=Metric(1),
        group_size_p95=Metric(1),
        member_failure_ejections=0,
        merge_conflict_ejections=1,
        retry_exhausted_ejections=0,
        abandoned_ejections=0,
        superseded_ejections=0,
        length_peak=3,
        length_time_average=(200 + 1400 + 200 + 1500 + 500) / 8000,
        build_concurrency_utilization=(200 + 1200 + 600 + 500) / 8000,
        censored_entries=1,
    )
    elsewhere = Metric(None, "verified_in_merge_queue")
    assert result.metrics.friction == FrictionMetrics(
        # A was in two builds with a result, B in three and C in one.
        attempts_per_integrated_increment=Metric(2),
        finished_attempts=elsewhere,
        failed_attempts=elsewhere,
        flaky_retries=elsewhere,
        exhausted_verifications=elsewhere,
        unfinished_attempts_end=elsewhere,
        conflicts=Metric(1),
        conflict_delay_seconds=Metric(300),
        conflict_delay_per_integrated_increment=Metric(100),
        conflict_delays_unfinished_end=Metric(0),
        curve_values=Metric(None, "no_response_curve"),
        extrapolated_values=Metric(None, "no_response_curve"),
    )
    plain = simulate(*increments, loops=loops(), workflow=workflow, measurement=window)
    assert plain.friction is None and plain.metrics is not None and plain.metrics.merge_queue is not None
    # What cannot happen without declared friction has a reason, not a zero.
    assert (plain.metrics.merge_queue.flaky_retry_builds, plain.metrics.merge_queue.retry_exhausted_ejections) == (
        (Metric(None, "no_flaky_verification"),) * 2
    )
    assert plain.metrics.merge_queue.merge_conflict_ejections == Metric(None, "no_declared_conflicts")


# A small time grid makes simultaneous events common.
arrivals = st.lists(st.tuples(st.sampled_from(["ada", "rob", "sue"]), st.integers(0, 40)), max_size=9).map(
    lambda items: tuple(
        PullRequest(f"p{index}", author, WorkOrigin.HUMAN, ready, bypass_eligible=index % 3 == 0)
        for index, (author, ready) in enumerate(items)
    )
)
rules = st.builds(
    lambda size, age: replace(pairs(size), batch_age_seconds=(age,)), st.integers(1, 4), st.integers(1, 30)
)
patience = st.none() | st.builds(
    lambda elapsed: Abandonment(0.6, tuple(elapsed)), st.lists(st.integers(1, 40), min_size=1, max_size=4)
)
BYPASSED: Any = ("direct_verification", "blocking_review", ReviewBypass(1, 0))
REVIEWERS = (Reviewer("rob", (span(0, 25), span(31, 50))), Reviewer("sue", (span(10, 60),)))


@pytest.mark.property
@settings(deadline=None)
@given(
    arrivals,
    patience,
    st.integers(0, 999),
    st.sampled_from([(0.5, 0.0, 0.0), (0.0, 0.6, 0.4)]),
    st.integers(0, 6),
    st.sampled_from([None, ReviewBypass(0.6, 0.4), ReviewBypass(None, 0.4), ReviewBypass(0.6, 0), ReviewBypass(1, 0)]),
)
def test_single_increments_behave_like_pull_requests(
    proposals: tuple[PullRequest, ...],
    abandonment: Abandonment | None,
    seed: int,
    probabilities: tuple[float, float, float],
    delay: int,
    bypass: ReviewBypass | None,
) -> None:
    """Failures and requested changes are not combined: only a pull request verifies its rework anew."""
    limits = RevisionLoops(delay, 3, *probabilities, max_review_visits=3, max_verification_attempts=3)
    window = MetricWindow(20, 60, 60, 0)
    service: dict[str, float] = {p.pr_id: 1 + index % 5 for index, p in enumerate(proposals)}
    expected = run_fifo(
        proposals,
        REVIEWERS,
        span=span(0, 60),
        service_seconds=service,
        loops=limits,
        abandonment=abandonment,
        bypass=bypass,
        root_seed=seed,
        replication=2,
        measurement=window,
    )
    result = run_integration(
        draw_increments(proposals, abandonment, root_seed=seed, replication=2),
        REVIEWERS,
        span=span(0, 60),
        workflow=replace(pull_requests(OneIncrementPerBatch()), bypass=bypass),
        service_seconds=service,
        loops=limits,
        root_seed=seed,
        replication=2,
        measurement=window,
    )
    assert (result.engine_truncated, result.reviewers) == (expected.engine_truncated, expected.reviewers)
    if result.engine_truncated:
        return
    assert result.limitations == expected.limitations
    assert result.metrics is not None and expected.metrics is not None
    assert result.metrics.review_service == expected.metrics.review_service
    measured, reference = result.metrics.integration, expected.metrics.all_work
    assert (
        measured.open_increments_start,
        measured.ready_increments,
        measured.integrated_increments,
        measured.abandoned_increments,
        measured.open_increments_end,
        measured.ready_to_integration_median.value,
        measured.branch_lifetime_p95.value,
    ) == (
        reference.wip_start,
        reference.arrivals,
        reference.merges,
        reference.abandonments,
        reference.wip_end,
        reference.ready_to_merge_median.value,
        reference.ready_to_merge_p95.value,
    )
    assert measured.bypassed_increments.value == (None if bypass is None else reference.unreviewed_merges)
    reviews = (
        measured.blocking_review_queue_peak,
        measured.blocking_review_queue_time_average,
        measured.blocking_reviews_requesting_changes,
    )
    if bypass == ReviewBypass(1, 0):
        assert reviews == (Metric(None, "every_review_bypassed"),) * 3
    else:
        assert reviews == (
            Metric(reference.queue_peak),
            Metric(reference.queue_time_average),
            Metric(reference.requested_changes),
        )
    ends = {
        PullRequestState.MERGED: "integrated",
        PullRequestState.CLOSED_WITHOUT_MERGE: "closed",
        PullRequestState.UNRESOLVED: "censored",
    }
    assert {
        b.batch.batch_id: (
            b.state,
            b.ended_at,
            b.verification_count,
            b.review_visit_count,
            b.active_review_seconds,
            b.review_bypassed,
        )
        for b in result.batches
    } == {
        p.pr_id: (
            ends[p.state],
            p.terminal_at,
            p.verification_count,
            p.review_visit_count,
            p.active_review_seconds,
            p.review_bypassed,
        )
        for p in expected.pull_requests
    }


@pytest.mark.property
@settings(deadline=None)
@given(
    arrivals,
    patience,
    st.integers(0, 999),
    st.sampled_from(["oracle_isolation", "bisect"]),
    st.integers(1, 3),
    st.integers(1, 3),
    st.integers(0, 9),
)
def test_single_increments_in_a_queue_that_never_ejects_one_behave_like_pull_requests(
    proposals: tuple[PullRequest, ...],
    abandonment: Abandonment | None,
    seed: int,
    isolation: Any,
    size: int,
    slots: int,
    wait: int,
) -> None:
    """Only flakes and deadlines disturb the queue: a pull request draws its failure and conflict from its entry."""
    policy = MergeQueuePolicy(
        (4, 9), size, size, wait, slots, isolation=isolation, flake_probability=0.4, max_build_attempts=2
    )
    window = MetricWindow(20, 60, 60, 0)
    expected = run_fifo(
        proposals,
        REVIEWERS,
        span=span(0, 60),
        service_seconds=2,
        abandonment=abandonment,
        bypass=ReviewBypass(1, 0),
        root_seed=seed,
        measurement=window,
        merge_queue=policy,
    )
    plain = replace(policy, flake_probability=0, max_build_attempts=3)
    result = run_integration(
        draw_increments(proposals, abandonment, root_seed=seed, replication=0),
        REVIEWERS,
        span=span(0, 60),
        workflow=replace(
            bypassed(OneIncrementPerBatch()), gate="merge_queue", merge_queue=plain, friction=Friction(flaky())
        ),
        service_seconds=2,
        root_seed=seed,
        measurement=window,
    )
    assert result.merge_queue is not None and expected.merge_queue is not None
    assert result.merge_queue.builds == expected.merge_queue.builds
    # Entries of one moment can be listed in another order.
    assert set(result.merge_queue.visits) == set(expected.merge_queue.visits)
    assert result.metrics is not None and expected.metrics is not None and expected.metrics.merge_queue is not None
    undeclared = Metric(None, "no_declared_conflicts")
    assert result.metrics.merge_queue == replace(expected.metrics.merge_queue, merge_conflict_ejections=undeclared)


@pytest.mark.property
@settings(deadline=None)
@given(arrivals, patience, st.integers(0, 999), rules, st.integers(0, 6))
def test_every_increment_ends_exactly_once(
    proposals: tuple[PullRequest, ...], abandonment: Abandonment | None, seed: int, rule: PackagingRule, delay: int
) -> None:
    increments = draw_increments(proposals, abandonment, root_seed=seed, replication=0)
    result = run_integration(
        increments,
        REVIEWERS,
        span=span(0, 60),
        workflow=pull_requests(rule),
        service_seconds=2,
        loops=RevisionLoops(delay, 3, 0.4, 0.4, 0.4),
        root_seed=seed,
    )
    ended = [i for b in result.batches for i in b.increments + b.abandoned]
    assert sorted(ended, key=lambda i: i.increment_id) == sorted(increments, key=lambda i: i.increment_id)
    for batch in result.batches:
        assert batch.state in ("integrated", "closed", "censored") and batch.ended_at is not None
        assert (batch.state == "closed") == (not batch.increments)
        for increment in batch.increments:
            deadline = increment.abandonment_deadline
            # A deadline at the horizon itself has no effect.
            assert deadline is None or batch.ended_at < deadline or batch.ended_at == 60
        for increment in batch.abandoned:
            assert increment.abandonment_deadline is not None and increment.abandonment_deadline <= batch.ended_at
    assert sum(b.active_review_seconds for b in result.batches) == sum(r.active_seconds for r in result.reviewers)
    assert all(r.active_seconds <= r.duty_seconds for r in result.reviewers)


@pytest.mark.property
@settings(deadline=None)
@given(arrivals, patience, st.integers(0, 999), rules, st.integers(0, 6), st.integers(0, 59))
def test_reviews_after_integration_balance_and_never_change_it(
    proposals: tuple[PullRequest, ...],
    abandonment: Abandonment | None,
    seed: int,
    rule: PackagingRule,
    delay: int,
    start: int,
) -> None:
    def run(reviewers: tuple[Reviewer, ...], workflow: IntegrationWorkflow) -> IntegrationResult:
        return run_integration(
            draw_increments(proposals, abandonment, root_seed=seed, replication=0),
            reviewers,
            span=span(0, 60),
            workflow=workflow,
            service_seconds=3,
            loops=RevisionLoops(delay, 3, 0.4, 0.4, 0.4),
            root_seed=seed,
            measurement=MetricWindow(start, 60, 60, 0),
        )

    result = run(REVIEWERS, direct(rule))
    # Reviewers, or a policy without any review, leave the same batches integrated at the same times.
    assert run((), direct(rule)).batches == result.batches
    unreviewed = run(REVIEWERS, IntegrationWorkflow("direct_to_trunk", rule, *BYPASSED))
    assert outcome(unreviewed) == outcome(result)
    assert all(b.review_bypassed == (b.state == "integrated") for b in unreviewed.batches)
    assert not any(r.active_seconds for r in unreviewed.reviewers)

    assert result.review_items is not None and result.metrics is not None
    integrated = {b.batch.batch_id: b for b in result.batches if b.state == "integrated"}
    assert [item.batch_id for item in result.review_items] == list(integrated)
    for item in result.review_items:
        batch = integrated[item.batch_id]
        effort = 3 * len(batch.increments)
        assert item.queued_at == batch.ended_at
        assert item.censored == (item.completed_at is None)
        assert item.reviewer_id != batch.batch.author_id
        assert (item.reviewer_id is None) == (item.started_at is None)
        assert item.active_review_seconds <= effort
        assert item.censored or item.active_review_seconds == effort
        assert item.censored <= (not item.findings)
    assert sum(i.active_review_seconds for i in result.review_items) == sum(r.active_seconds for r in result.reviewers)
    measured = result.metrics.post_integration_review
    assert measured is not None
    assert measured.review_debt_start + measured.created_items == measured.completed_items + measured.review_debt_end
    assert measured.created_items == result.metrics.integration.integrated_batches
    assert measured.review_debt_end == sum(item.censored for item in result.review_items)


@pytest.mark.property
@settings(deadline=None)
@given(arrivals, st.integers(0, 999), st.integers(1, 9), st.integers(1, 40))
def test_packaging_does_not_change_which_work_fails(
    proposals: tuple[PullRequest, ...], seed: int, count: int, age: int
) -> None:
    def run(rule: PackagingRule) -> IntegrationResult:
        return run_integration(
            draw_increments(proposals, None, root_seed=seed, replication=0),
            (Reviewer("eve", (span(0, 100_000),)),),
            span=span(0, 100_000),
            workflow=pull_requests(rule),
            service_seconds=2,
            loops=RevisionLoops(5, 3, 0.4, 0.4, 0.4),
            root_seed=seed,
        )

    alone = {b.batch.batch_id: b for b in run(OneIncrementPerBatch()).batches}
    batches = run(replace(pairs(count), batch_age_seconds=(age,))).batches
    assert {b.state for b in (*alone.values(), *batches)} <= {"integrated"}
    assert sum(len(b.increments) for b in batches) == len(alone) == len(proposals)
    for batch in batches:
        members = [alone[i.increment_id] for i in batch.increments]
        # A batch is reviewed as often as its most often reviewed increment, and fails verification as often
        # as its most often failing one. Every review follows a verification that passed.
        visits = max(m.review_visit_count for m in members)
        assert batch.review_visit_count == visits
        assert batch.verification_count == visits + max(m.verification_count - m.review_visit_count for m in members)


def test_no_queue_changes_which_work_fails() -> None:
    increments = [work(f"x{index:02}", index) for index in range(24)]
    settings: Any = {"loops": RevisionLoops(100, 50, 0.4, 0, 0), "until": 900_000}
    alone = simulate(*increments, rule=OneIncrementPerBatch(), workflow=direct, **settings)
    failures = {batch.batch.batch_id: batch.verification_count - 1 for batch in alone.batches}
    for isolation in ("bisect", "oracle_isolation"):
        # Flakes, exhausted retries and conflicts send batches around again without another failure.
        workflow = rubbing(Friction(flaky(), conflicting()), queued(direct, max_group_size=4, isolation=isolation))
        for rule in (OneIncrementPerBatch(), pairs(3)):
            result = simulate(*increments, rule=rule, workflow=workflow, **settings)
            ejections = Counter(visit[0] for visit in visits(result) if visit[-1] == "member_failure")
            for batch in result.batches:
                assert ejections[batch.batch.batch_id] == max(failures[i.increment_id] for i in batch.increments)
            assert sum(len(batch.increments) for batch in result.batches) == 24


@pytest.mark.parametrize("workflow", [pull_requests, direct])
@pytest.mark.parametrize("limit", [100, 1])
def test_a_pipeline_changes_nothing_about_the_integration(
    workflow: Callable[[PackagingRule], IntegrationWorkflow], limit: int
) -> None:
    policy = PipelinePolicy(
        "per_integration", (300, 900), 0.5, 0.5, 2, 700, PipelineBasis(*("assumed",) * 9), max_deployment_attempts=limit
    )

    def run(pipeline: PipelinePolicy | None) -> IntegrationResult:
        return simulate(
            *(work(f"i{index}", 100 * index, 100 * index + 3000, author=f"a{index % 3}") for index in range(20)),
            work("late", 89_999),
            loops=RevisionLoops(400, 100, 0.3, 0.3, 0.3),
            measurement=MetricWindow(1000, 90_000, 1, 0),
            until=90_000,
            workflow=lambda rule: replace(workflow(rule), pipeline=pipeline),
        )

    plain, deployed = run(None), run(policy)
    assert plain.pipeline is None and plain.metrics is not None and plain.metrics.pipeline is None
    assert deployed.pipeline is not None
    assert deployed.metrics is not None and deployed.pipeline.engine_truncated is (limit == 1)
    if limit == 1:  # Only the deployments have no usable outcome.
        assert deployed.metrics == replace(plain.metrics, deployment_limit_reached=True)
        assert replace(deployed, metrics=plain.metrics, pipeline=None) == plain
        return
    assert deployed.metrics.pipeline is not None
    assert replace(deployed, metrics=replace(deployed.metrics, pipeline=None), pipeline=None) == plain
    integrated = [i.increment_id for b in plain.batches if b.state is BatchState.INTEGRATED for i in b.increments]
    assert "late" not in integrated
    assert sorted(item.increment_id for item in deployed.pipeline.increments) == sorted(integrated) != []
    # The run is long enough to deploy everything that integrates.
    assert deployed.metrics.pipeline.undeployed_increments_end == 0

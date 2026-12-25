"""Batch workflow fixtures calculated by hand from the spec, its invariants, and agreement with run_fifo."""

import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.random import Generator

from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import PullRequest, PullRequestState, WorkOrigin
from merge_carlo.simulation.engine import Abandonment, ReviewBypass, Reviewer, RevisionLoops, run_fifo
from merge_carlo.simulation.integration import (
    IntegrationMetrics,
    IntegrationResult,
    IntegrationWorkflow,
    draw_increments,
    run_integration,
)
from merge_carlo.simulation.metrics import Metric, MetricWindow, ReviewService
from merge_carlo.simulation.packaging import (
    BoundedPackaging,
    OneIncrementPerBatch,
    PackagingBasis,
    PackagingRule,
    WorkIncrement,
    package_increments,
)

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)
VERIFICATION, CHANGE = "verification", "requested-change"


def span(start: float, end: float) -> UTCInterval:
    return UTCInterval(START + timedelta(seconds=start), START + timedelta(seconds=end))


def work(name: str, ready: float = 0, deadline: float | None = None, author: str = "ada") -> WorkIncrement:
    return WorkIncrement(name, author, WorkOrigin.HUMAN, ready, deadline)


def pull_requests(rule: PackagingRule, policy: Any = "short_lived_pull_request") -> IntegrationWorkflow:
    return IntegrationWorkflow(policy, rule, gate="direct_verification", review="blocking_review")


def pairs(count: int = 2) -> BoundedPackaging:
    assumed = PackagingBasis("assumed", "assumed", "assumed", "assumed", "assumed")
    return BoundedPackaging((count,), count, (9000,), 9000, None, assumed)


def simulate(
    *increments: WorkIncrement,
    effort: float | dict[str, float] = 100,
    loops: RevisionLoops | None = None,
    duty: tuple[tuple[float, float], ...] = ((0, 9000),),
    reviewers: tuple[str, ...] = ("rob",),
    until: float = 9000,
    rule: PackagingRule | None = None,
    measurement: MetricWindow | None = None,
) -> IntegrationResult:
    return run_integration(
        increments,
        tuple(Reviewer(name, tuple(span(*times) for times in duty)) for name in reviewers),
        span=span(0, until),
        workflow=pull_requests(rule or pairs()),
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
def adverse(monkeypatch: pytest.MonkeyPatch) -> set[tuple[str, int, str]]:
    """Draws by increment, attempt and purpose that fail or request changes; all others do not."""
    drawn: set[tuple[str, int, str]] = set()

    class Draw:
        def __init__(self, value: float) -> None:
            self.value = value

        def random(self) -> float:
            return self.value

    def stream(root_seed: int, replication: int, *key: str | int) -> Generator:
        assert (root_seed, replication) == (7, 3)
        return cast(Generator, Draw(0 if key in drawn else 0.5))

    monkeypatch.setattr("merge_carlo.simulation.integration.random_stream", stream)
    return drawn


def loops(verification: float = 600, rework: float = 100, **limits: int) -> RevisionLoops:
    return RevisionLoops(verification, rework, 0.5, 0.5, 0.5, **limits)


def test_only_failed_increments_draw_again(adverse: set[tuple[str, int, str]]) -> None:
    # Y passes with its first draw and would fail with a second one.
    adverse |= {("x", 1, VERIFICATION), ("y", 2, VERIFICATION)}
    result = simulate(work("x"), work("y"), loops=loops(rework=900))
    # Verified 0-600 and 1500-2100, then 200 seconds of review.
    assert outcome(result) == [("integrated", "x y", "", 2300)]
    assert (result.batches[0].verification_count, result.batches[0].review_visit_count) == (2, 1)


def test_requested_changes_verify_and_review_again_without_new_results(adverse: set[tuple[str, int, str]]) -> None:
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
def test_leaving_before_review(leaves: float, integrated: float, adverse: set[tuple[str, int, str]]) -> None:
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
    adverse: set[tuple[str, int, str]],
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
    leaves: float, active: float, adverse: set[tuple[str, int, str]]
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


def test_a_closed_batch_releases_its_reviewer(adverse: set[tuple[str, int, str]]) -> None:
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
    until: float, verifications: int, visits: int, adverse: set[tuple[str, int, str]]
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


def test_policies_batch_the_same_work_differently(adverse: set[tuple[str, int, str]]) -> None:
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


def test_an_attempt_limit_truncates_the_run(adverse: set[tuple[str, int, str]]) -> None:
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


def test_measures_count_work_that_crosses_either_edge_of_the_window(adverse: set[tuple[str, int, str]]) -> None:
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
        batch_size_median=Metric(2),
        batch_size_p95=Metric(2),
        # A 200, B 300, C 100 and E 0.
        batch_age_median=Metric(150),
        batch_age_p95=measured.batch_age_p95,
        # A 1000, B 1100, C 1100 from the readiness of C1, and E 1700.
        branch_lifetime_median=Metric(1100),
        branch_lifetime_p95=measured.branch_lifetime_p95,
        open_batches_end=2,
    )
    assert (measured.batch_age_p95.value, measured.branch_lifetime_p95.value) == pytest.approx((285, 1610))
    # Demanded: B 200, C 100, E 200 twice, F 200. F receives only 100 of it, and A's review ends as the window starts.
    assert result.metrics.review_service == ReviewService(8000, Metric(900), 800, 200)
    assert replace(result, metrics=None) == simulate(*increments, loops=loops())


def test_a_visit_queued_as_the_window_starts_demands_its_effort(adverse: set[tuple[str, int, str]]) -> None:
    # 999.9 + 0.1 is 1000 on paper and as a float, but the exact sum of the two floats is just below it.
    window = MetricWindow(1000, 9000, 60, 0)
    limits = loops(verification=0.1)
    metrics = simulate(work("x", 999.9), loops=limits, rule=OneIncrementPerBatch(), measurement=window).metrics
    assert metrics is not None
    assert metrics.review_service.demanded_seconds == Metric(100)
    assert metrics.review_service.consumed_seconds == pytest.approx(100)


def test_measures_without_a_sample_or_a_complete_run_are_undefined(adverse: set[tuple[str, int, str]]) -> None:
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
    "gate,policy,review,bypass,missing",
    [
        ("direct_verification", "direct_to_trunk", "blocking_review", ReviewBypass(1, 0), "review bypass"),
        ("direct_verification", "long_lived_pull_request", "blocking_review", ReviewBypass(None, 0.5), "review bypass"),
        ("direct_verification", "direct_to_trunk", "continuous_post_integration_review", None, "continuous"),
        ("direct_verification", "long_lived_pull_request", "continuous_post_integration_review", None, "continuous"),
        ("merge_queue", "short_lived_pull_request", "blocking_review", None, "merge_queue"),
        ("merge_queue", "direct_to_trunk", "blocking_review", ReviewBypass(1, 0), "merge_queue"),
        ("merge_queue", "long_lived_pull_request", "blocking_review", ReviewBypass(None, 0.5), "merge_queue"),
        ("merge_queue", "direct_to_trunk", "continuous_post_integration_review", None, "merge_queue"),
        ("merge_queue", "long_lived_pull_request", "continuous_post_integration_review", None, "merge_queue"),
    ],
)
def test_valid_combinations_of_later_features_are_not_yet_supported(
    gate: Any, policy: Any, review: Any, bypass: ReviewBypass | None, missing: str
) -> None:
    workflow = IntegrationWorkflow(policy, OneIncrementPerBatch(), gate, review, bypass)
    with pytest.raises(ValueError, match=f"^{missing}.* not yet supported"):
        run_integration((), (), span=span(0, 1), workflow=workflow, service_seconds=1)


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


# A small time grid makes simultaneous events common.
arrivals = st.lists(st.tuples(st.sampled_from(["ada", "rob", "sue"]), st.integers(0, 40)), max_size=9).map(
    lambda items: tuple(
        PullRequest(f"p{index}", author, WorkOrigin.HUMAN, ready) for index, (author, ready) in enumerate(items)
    )
)
rules = st.builds(
    lambda size, age: replace(pairs(size), batch_age_seconds=(age,)), st.integers(1, 4), st.integers(1, 30)
)
patience = st.none() | st.builds(
    lambda elapsed: Abandonment(0.6, tuple(elapsed)), st.lists(st.integers(1, 40), min_size=1, max_size=4)
)
REVIEWERS = (Reviewer("rob", (span(0, 25), span(31, 50))), Reviewer("sue", (span(10, 60),)))


@pytest.mark.property
@settings(deadline=None)
@given(arrivals, patience, st.integers(0, 999), st.sampled_from([(0.5, 0.0, 0.0), (0.0, 0.6, 0.4)]), st.integers(0, 6))
def test_single_increments_behave_like_pull_requests(
    proposals: tuple[PullRequest, ...],
    abandonment: Abandonment | None,
    seed: int,
    probabilities: tuple[float, float, float],
    delay: int,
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
        root_seed=seed,
        replication=2,
        measurement=window,
    )
    result = run_integration(
        draw_increments(proposals, abandonment, root_seed=seed, replication=2),
        REVIEWERS,
        span=span(0, 60),
        workflow=pull_requests(OneIncrementPerBatch()),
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
    ends = {
        PullRequestState.MERGED: "integrated",
        PullRequestState.CLOSED_WITHOUT_MERGE: "closed",
        PullRequestState.UNRESOLVED: "censored",
    }
    assert {
        b.batch.batch_id: (b.state, b.ended_at, b.verification_count, b.review_visit_count, b.active_review_seconds)
        for b in result.batches
    } == {
        p.pr_id: (
            ends[p.state],
            p.terminal_at,
            p.verification_count,
            p.review_visit_count,
            p.active_review_seconds,
        )
        for p in expected.pull_requests
    }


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

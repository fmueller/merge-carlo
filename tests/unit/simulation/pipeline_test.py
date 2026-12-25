"""Deployment pipeline fixtures calculated by hand from the spec, and its invariants."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.random import Generator

from merge_carlo.simulation.calendars import UTCInterval, WeeklySchedule, WeeklyTime
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.metrics import Metric, MetricWindow
from merge_carlo.simulation.packaging import WorkIncrement
from merge_carlo.simulation.pipeline import (
    IntegratedBatch,
    PipelineBasis,
    PipelineLog,
    PipelineMetrics,
    PipelinePolicy,
    measure_pipeline,
    run_pipeline,
)
from merge_carlo.simulation.randomness import random_stream

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)  # a Thursday
FAILURE, FLAKE, DURATION = "deployment-failure", "deployment-flake", "deployment-duration"
BASIS = PipelineBasis(*("assumed",) * 9)
SPEC = PipelinePolicy(
    trigger="per_integration",
    duration_seconds=(600,),
    increment_failure_probability=0.5,
    flake_probability=0.5,
    max_run_attempts=2,
    fix_forward_seconds=900,
    basis=BASIS,
)


def batch(at: float, names: str, ready: float = 0) -> IntegratedBatch:
    """A batch named after its first increment, as packaging names it."""
    members = tuple(WorkIncrement(name, "ada", WorkOrigin.HUMAN, ready) for name in names)
    return IntegratedBatch(names[0], at, members)


def deploy(*batches: IntegratedBatch, until: float = 9000, **changes: Any) -> PipelineLog:
    span = UTCInterval(START, START + timedelta(seconds=until))
    return run_pipeline(batches, replace(SPEC, **changes), span=span, root_seed=7, replication=3)


def runs(log: PipelineLog) -> list[tuple[float, str, int, str | None, float | None]]:
    """When each run started, what it carried, its attempts, its outcome and when it ended."""
    return [(r.started_at, "".join(r.batches), r.attempts, r.outcome, r.ended_at) for r in log.runs]


def deployed(log: PipelineLog) -> dict[str, float | None]:
    return {item.increment_id: item.deployed_at for item in log.increments}


@pytest.fixture
def adverse(monkeypatch: pytest.MonkeyPatch) -> set[tuple[str | int, ...]]:
    """Draws by increment, number and purpose that fail, flake or take the second duration; all others do not."""
    drawn: set[tuple[str | int, ...]] = set()

    class Draw:
        def __init__(self, fires: bool) -> None:
            self.fires = fires

        def random(self) -> float:
            return 0.0 if self.fires else 0.5

        def integers(self, count: int) -> int:
            return int(self.fires) % count

    def stream(root_seed: int, replication: int, *key: str | int) -> Generator:
        assert (root_seed, replication) == (7, 3)
        return cast(Generator, Draw(key in drawn))

    monkeypatch.setattr("merge_carlo.simulation.pipeline.random_stream", stream)
    return drawn


def test_a_batch_that_integrates_during_a_run_waits_for_the_next(adverse: set[tuple[str | int, ...]]) -> None:
    log = deploy(batch(0, "a"), batch(300, "b"))
    assert runs(log) == [(0, "a", 1, "deployed", 600), (600, "b", 1, "deployed", 1200)]
    assert deployed(log) == {"a": 600, "b": 1200}


@pytest.mark.parametrize("also", [set(), {("a", 1, FLAKE)}])
def test_a_failed_run_blocks_later_batches_until_fix_forward_ends(
    adverse: set[tuple[str | int, ...]], also: set[tuple[str | int, ...]]
) -> None:
    # An attempt that also flakes is an increment failure and does not retry.
    adverse |= {("a", 1, FAILURE)} | also
    log = deploy(batch(0, "a"), batch(300, "b"))
    assert runs(log) == [(0, "a", 1, "increment_failure", 600), (1500, "ab", 1, "deployed", 2100)]
    assert [run.failed_increments for run in log.runs] == [("a",), ()]
    assert [(i.increment_id, i.attempts, i.deployed_at) for i in log.increments] == [("a", 2, 2100), ("b", 1, 2100)]


def test_a_flaky_run_retries_the_same_batches_with_a_new_duration(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("a", 1, FLAKE), ("a", 2, DURATION)}
    log = deploy(batch(0, "a"), batch(300, "b"), duration_seconds=(600, 1000))
    # The first attempt takes 600 seconds and the second 1000. B is not adopted by the retry.
    assert runs(log) == [(0, "a", 2, "deployed", 1600), (1600, "b", 1, "deployed", 2200)]
    assert [item.attempts for item in log.increments] == [2, 1]


def test_exhausted_retries_wait_but_draw_no_failure_again(adverse: set[tuple[str | int, ...]]) -> None:
    # The next run is the third attempt that carries A, so it has a duration of its own.
    adverse |= {("a", 1, FLAKE), ("a", 2, FLAKE), ("a", 2, FAILURE), ("a", 3, FAILURE), ("a", 3, DURATION)}
    log = deploy(batch(0, "a"), batch(300, "b"), duration_seconds=(600, 1000))
    assert runs(log) == [(0, "a", 2, "retry_exhausted", 1200), (2100, "ab", 1, "deployed", 3100)]
    assert log.runs[0].failed_increments == ()


def test_only_failing_increments_draw_again(adverse: set[tuple[str | int, ...]]) -> None:
    # X fails twice. Y passes with its first draw and Z with its second; both would fail with a later one.
    adverse |= {("x", 1, FAILURE), ("x", 2, FAILURE), ("y", 2, FAILURE), ("z", 1, FAILURE), ("z", 3, FAILURE)}
    log = deploy(batch(0, "xy"), batch(0, "z"))
    assert [run.failed_increments for run in log.runs] == [("x", "z"), ("x",), ()]
    assert deployed(log) == {"x": 3600, "y": 3600, "z": 3600}


def test_simultaneous_integrations_share_a_run_in_identifier_order(adverse: set[tuple[str | int, ...]]) -> None:
    # Batch A leads with X, because the increment that named it has left. A batch that integrates as a run ends joins
    # the next run.
    adverse |= {("x", 1, FLAKE)}
    first = replace(batch(100, "x"), batch_id="a")
    log = deploy(batch(100, "c"), first, batch(1300, "b"))
    assert runs(log) == [(100, "ac", 2, "deployed", 1300), (1300, "b", 1, "deployed", 1900)]


@pytest.mark.parametrize(
    ("duration", "failing", "expected"),
    [
        (600, set(), [(1000, "abc", 1, "deployed", 1600), (2000, "d", 1, "deployed", 2600)]),
        # A tick at the end of a run starts one, and a tick inside a run is skipped.
        (1000, set(), [(1000, "abc", 1, "deployed", 2000), (2000, "d", 1, "deployed", 3000)]),
        (1001, set(), [(1000, "abc", 1, "deployed", 2001), (3000, "d", 1, "deployed", 4001)]),
        # Fix-forward lasts from 1600 to 2500 and from 1100 to 2000.
        (600, {("b", 1, FAILURE)}, [(1000, "abc", 1, "increment_failure", 1600), (3000, "abcd", 1, "deployed", 3600)]),
        (100, {("b", 1, FAILURE)}, [(1000, "abc", 1, "increment_failure", 1100), (2000, "abcd", 1, "deployed", 2100)]),
    ],
)
def test_scheduled_runs_start_only_at_free_ticks_with_waiting_work(
    adverse: set[tuple[str | int, ...]],
    duration: float,
    failing: set[tuple[str | int, ...]],
    expected: list[tuple[object, ...]],
) -> None:
    adverse |= failing
    # The run start is no tick, and later ticks find nothing to deploy.
    work = (batch(0, "a"), batch(300, "b"), batch(1000, "c"), batch(1500, "d"))
    log = deploy(*work, trigger="scheduled", cadence_seconds=1000, duration_seconds=(duration,))
    assert runs(log) == expected
    assert {run.trigger for run in log.runs} == {"scheduled"}


@pytest.mark.parametrize(
    ("schedule", "starts"),
    [
        ({"cadence_seconds": 3600}, [3600, 7200]),
        ({"calendar": WeeklySchedule("UTC", (WeeklyTime(3, time(0)), WeeklyTime(3, time(0, 20))))}, [0, 1200]),
    ],
)
def test_one_time_starts_one_run_even_if_a_failure_takes_no_time(
    adverse: set[tuple[str | int, ...]], schedule: dict[str, Any], starts: list[float]
) -> None:
    adverse |= {("a", 1, FAILURE)}
    log = deploy(batch(0, "a"), trigger="scheduled", duration_seconds=(0,), fix_forward_seconds=0, **schedule)
    assert [run.started_at for run in log.runs] == starts


def test_calendar_times_start_runs(adverse: set[tuple[str | int, ...]]) -> None:
    calendar = WeeklySchedule("Europe/Berlin", (WeeklyTime(4, time(9)), WeeklyTime(3, time(2)), WeeklyTime(3, time(1))))
    # Thursday 01:00 in Berlin is the start, 02:00 is 3600 seconds after it, and Friday 09:00 32 hours.
    work = (batch(0, "a"), batch(3600, "b"), batch(3601, "c"), batch(115_201, "d"))
    log = deploy(*work, until=5 * 86_400, trigger="scheduled", calendar=calendar)
    assert runs(log) == [
        (0, "a", 1, "deployed", 600),
        (3600, "b", 1, "deployed", 4200),
        (115_200, "c", 1, "deployed", 115_800),
    ]
    assert deployed(log)["d"] is None


@pytest.mark.parametrize(
    ("until", "expected"),
    [
        (1200, [(0, "a", 1, "increment_failure", 600)]),  # within fix-forward
        (1500, [(0, "a", 1, "increment_failure", 600)]),  # when fix-forward ends
        (2100, [(0, "a", 1, "increment_failure", 600), (1500, "ab", 1, None, None)]),  # when the run would end
        (600, [(0, "a", 1, None, None)]),
    ],
)
def test_nothing_happens_at_the_horizon(
    adverse: set[tuple[str | int, ...]], until: float, expected: list[tuple[object, ...]]
) -> None:
    adverse |= {("a", 1, FAILURE)}
    log = deploy(batch(0, "a"), batch(300, "b"), until=until)
    assert runs(log) == expected
    assert [run.censored for run in log.runs] == [outcome is None for _, _, _, outcome, _ in expected]
    assert not log.engine_truncated
    # An unfinished run has no result yet, not even for work that would fail.
    assert all(run.failed_increments == () for run in log.runs if run.censored)
    assert [(item.deployed_at, item.censored) for item in log.increments] == [(None, True)] * 2


@pytest.mark.parametrize(("changes", "started"), [({}, True), ({"trigger": "scheduled", "cadence_seconds": 1}, False)])
def test_huge_times_are_never_reached(changes: dict[str, Any], started: bool) -> None:
    integrated = 0 if started else 8999.5
    log = deploy(batch(integrated, "a"), duration_seconds=(1.7e308,), **changes)
    assert len(log.runs) == started and deployed(log) == {"a": None}
    # A time that rounds to the horizon belongs to it.
    certain = {"increment_failure_probability": 0, "flake_probability": 0}
    assert deployed(deploy(batch(8999.9, "a"), duration_seconds=(0.1 - 1e-13,), **certain)) == {"a": None}


def test_the_attempt_limit_truncates_when_the_next_attempt_would_start(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("a", 1, FLAKE), ("a", 1, FAILURE)} | {("a", number, FAILURE) for number in range(2, 9)}
    # Runs end at 600, 2100 and 3600, and the fourth would start at 4500.
    work = (batch(0, "a"), batch(2000, "b"))
    log = deploy(*work, max_deployment_attempts=3)
    assert log.engine_truncated and [run.attempts for run in log.runs] == [1, 1, 1]
    assert [(item.attempts, item.deployed_at, item.censored) for item in log.increments] == [
        (3, None, False),
        (1, None, False),
    ]
    assert not deploy(*work, max_deployment_attempts=3, until=4500).engine_truncated
    adverse.clear()
    # A flaky retry counts too, and truncates in the middle of a run.
    adverse |= {("a", 1, FLAKE)}
    truncated = deploy(*work, max_deployment_attempts=1)
    assert truncated.engine_truncated and runs(truncated) == [(0, "a", 1, None, None)]
    assert not truncated.runs[0].censored
    assert deployed(deploy(*work, max_deployment_attempts=2)) == {"a": 1200, "b": 2600}


def test_measures_cover_the_window(adverse: set[tuple[str | int, ...]]) -> None:
    # A: ready 0, integrates 0, fails at 600, delay to 1500, deploys at 2100 with B (ready 50, integrates 300).
    # C and D integrate at 2000 and deploy at 2700. C flakes once, so at 3300. E integrates at 3000, fails at 3900.
    adverse |= {("a", 1, FAILURE), ("c", 1, FLAKE), ("e", 1, FAILURE)}
    work = (batch(0, "a"), batch(300, "b", ready=50), batch(2000, "cd", ready=1900), batch(3000, "e", ready=2900))
    log = deploy(*work, until=4500)
    assert runs(log)[1:] == [
        (1500, "ab", 1, "deployed", 2100),
        (2100, "c", 2, "deployed", 3300),
        (3300, "e", 1, "increment_failure", 3900),
    ]

    def measured(start: float) -> PipelineMetrics:
        return measure_pipeline(log, SPEC, MetricWindow(start, 4500, 1, 0))

    assert measured(1000) == PipelineMetrics(
        undeployed_increments_start=2,
        deployed_increments=4,
        undeployed_increments_end=1,
        # 2100, 2050, 1400 and 1400 seconds from readiness.
        ready_to_deployment_median=Metric(1725),
        ready_to_deployment_p95=Metric(cast(float, pytest.approx(2092.5))),
        # 2100, 1800, 1300 and 1300 seconds from integration.
        integration_to_deployment_median=Metric(1550),
        integration_to_deployment_p95=Metric(cast(float, pytest.approx(2055))),
        # A took two attempts, B one, C and D two each.
        attempts_per_deployed_increment=Metric(1.75),
        finished_runs=3,
        increment_failure_runs=1,
        retry_exhausted_runs=0,
        run_failure_rate=Metric(1 / 3),
        increments_per_successful_run=Metric(2),
        # 1000-1500 of the first delay, and 3900-4500 of the second, which would last until 4800.
        blocked_seconds=1100,
    )
    # A deployment and a run that end exactly at the window start are inside it, and their work is open before it.
    at_edge = measured(3300)
    assert (at_edge.undeployed_increments_start, at_edge.deployed_increments, at_edge.finished_runs) == (3, 2, 2)
    # E integrates exactly at this start, so it counts as integrated in the window.
    assert measured(3000).undeployed_increments_start == 2
    # No run ends after 3900: nothing is measured from nothing.
    late = measured(4000)
    assert (late.undeployed_increments_start, late.undeployed_increments_end, late.finished_runs) == (1, 1, 0)
    assert (
        late.integration_to_deployment_median == late.ready_to_deployment_p95 == Metric(None, "no_deployed_increments")
    )
    assert late.attempts_per_deployed_increment == Metric(None, "no_deployed_increments")
    assert late.run_failure_rate == Metric(None, "no_finished_runs")
    assert late.increments_per_successful_run == Metric(None, "no_successful_runs")
    assert late.blocked_seconds == 500


def test_exhausted_retries_are_failed_runs(adverse: set[tuple[str | int, ...]]) -> None:
    adverse |= {("a", 1, FLAKE), ("a", 2, FLAKE)}
    metrics = measure_pipeline(deploy(batch(0, "a"), until=1300), SPEC, MetricWindow(0, 1300, 1, 0))
    assert (metrics.finished_runs, metrics.increment_failure_runs, metrics.retry_exhausted_runs) == (1, 0, 1)
    assert (metrics.run_failure_rate, metrics.blocked_seconds) == (Metric(1), 100)


times = st.integers(0, 40).map(lambda value: value * 100.0)


@settings(max_examples=60, deadline=None)
@given(
    first=st.lists(times, min_size=1, max_size=8),
    second=st.lists(times, min_size=8, max_size=8),
    changes=st.sampled_from([{}, {"trigger": "scheduled", "cadence_seconds": 700}]),
    until=st.sampled_from([3000, 10_000_000]),
)
def test_increments_are_conserved_and_share_failures_across_packaging(
    first: list[float], second: list[float], changes: dict[str, Any], until: float
) -> None:
    names = "abcdefgh"[: len(first)]
    singles = [batch(at, name) for name, at in zip(names, first, strict=True) if at < until]
    # The same increments in batches of up to three that integrate at other times.
    groups = [batch(second[index], names[index : index + 3]) for index in range(0, len(names), 3)]
    groups = [item for item in groups if item.integrated_at < until]
    for packaged in (singles, groups):
        log = deploy(*packaged, until=until, duration_seconds=(200, 900), **changes)
        assert not log.engine_truncated
        integrated = {i.increment_id: b.integrated_at for b in packaged for i in b.increments}
        assert sorted(item.increment_id for item in log.increments) == sorted(integrated)
        free_at = 0.0
        for run in log.runs:
            assert run.started_at >= free_at and run.batches
            if run.ended_at is None:
                assert run is log.runs[-1]
            else:
                free_at = run.ended_at + (0 if run.outcome == "deployed" else 900)
        for item in log.increments:
            assert item.censored == (item.deployed_at is None)
            failures = sum(item.increment_id in run.failed_increments for run in log.runs)
            # The spec's key gives the failures before the first pass, whatever carried the increment.
            number = 1
            while random_stream(7, 3, item.increment_id, number, FAILURE).random() < 0.5:
                number += 1
            if item.deployed_at is None:
                assert until == 3000 and failures <= number - 1
            else:
                assert failures == number - 1
                assert item.deployed_at >= integrated[item.increment_id] + 200


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"trigger": "daily"}, "trigger must be"),
        ({"cadence_seconds": 60}, "per_integration takes neither cadence_seconds nor calendar"),
        ({"trigger": "scheduled"}, "scheduled needs either cadence_seconds or calendar"),
        (
            {
                "trigger": "scheduled",
                "cadence_seconds": 60,
                "calendar": WeeklySchedule("UTC", (WeeklyTime(0, time(1)),)),
            },
            "scheduled needs either cadence_seconds or calendar",
        ),
        ({"trigger": "scheduled", "cadence_seconds": 0}, "cadence_seconds must be a positive whole number"),
        ({"duration_seconds": ()}, "duration_seconds must be"),
        ({"duration_seconds": (-1,)}, "duration_seconds must be"),
        ({"duration_seconds": (float("inf"),)}, "duration_seconds must be"),
        ({"increment_failure_probability": 1.1}, "increment_failure_probability must be between"),
        ({"flake_probability": -0.1}, "flake_probability must be between"),
        ({"flake_probability": float("nan")}, "flake_probability must be between"),
        ({"max_run_attempts": 0}, "max_run_attempts must be a positive integer"),
        ({"max_deployment_attempts": 1.0}, "max_deployment_attempts must be a positive integer"),
        ({"fix_forward_seconds": -1}, "fix_forward_seconds must be finite and nonnegative"),
        ({"fix_forward_seconds": float("inf")}, "fix_forward_seconds must be finite and nonnegative"),
    ],
)
def test_reject_invalid_policies(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        replace(SPEC, **changes)
    with pytest.raises(ValueError, match="basis must be one of"):
        replace(BASIS, trigger=cast(Any, "guessed"))

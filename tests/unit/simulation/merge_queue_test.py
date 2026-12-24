"""Merge queue fixtures calculated by hand from the spec, and its invariants."""

from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from fractions import Fraction
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.random import Generator

from merge_carlo.simulation.bypass import summarize_bypass
from merge_carlo.simulation.domain import PullRequestState
from merge_carlo.simulation.engine import (
    Abandonment,
    FIFOResult,
    ReviewBypass,
    Reviewer,
    RevisionLoops,
    run_fifo,
)
from merge_carlo.simulation.merge_queue import MergeQueue, MergeQueueLog, MergeQueuePolicy, QueueOutcome
from merge_carlo.simulation.metrics import Metric, MetricWindow, ReviewService
from merge_carlo.simulation.randomness import random_stream
from tests.unit.simulation.engine_test import pr, span

pytestmark = pytest.mark.unit


@pytest.fixture
def fire(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Make exactly the named keyed draws fire; every other draw is 0.5 and picks the first duration."""

    def install(*keys: tuple[str | int, ...], durations: dict[tuple[str | int, ...], int] | None = None) -> None:
        class Draw:
            def __init__(self, key: tuple[str | int, ...]) -> None:
                self.key = key

            def random(self) -> float:
                return 0.0 if self.key in keys else 0.5

            def integers(self, high: int) -> int:
                return (durations or {}).get(self.key, 0)

        def stream(seed: int, replication: int, *key: str | int) -> Generator:
            return cast(Generator, Draw(key))

        for module in ("merge_queue", "engine"):
            monkeypatch.setattr(f"merge_carlo.simulation.{module}.random_stream", stream)

    return install


def simulate(
    policy: MergeQueuePolicy,
    ready: dict[str, float],
    *,
    until: float = 5000,
    response: float = 0,
    abandonment: Abandonment | None = None,
    measured_from: float | None = None,
) -> Any:
    """Bypass review without delays, so each pull request enters the queue when it is ready."""
    return run_fifo(
        tuple(pr(name, ready=at) for name, at in ready.items()),
        (),
        span=span(0, until),
        service_seconds=1,
        loops=RevisionLoops(author_response_seconds=response),
        bypass=ReviewBypass(1, 0),
        abandonment=abandonment,
        measurement=None if measured_from is None else MetricWindow(measured_from, until, 1000, 0),
        merge_queue=policy,
    )


def departures(log: MergeQueueLog) -> dict[tuple[str, int], tuple[str | None, float | None]]:
    return {(v.item_id, v.revision): (v.outcome, v.left_at) for v in log.visits}


@pytest.mark.parametrize(
    "size,concurrency,merges", [(1, 1, [600, 1200, 1800]), (3, 1, [600, 600, 600]), (1, 3, [600, 600, 600])]
)
def test_three_simultaneous_entries(size: int, concurrency: int, merges: list[float]) -> None:
    policy = MergeQueuePolicy((600,), max_group_size=size, max_concurrent_builds=concurrency)
    result = simulate(policy, {"c": 0, "a": 0, "b": 0})
    assert [p.terminal_at for p in result.pull_requests] == merges
    assert result.boundaries[-1].merges == 3


def test_ejection_from_a_speculative_group_rebuilds_the_later_one(fire: Callable[..., None]) -> None:
    fire(("b", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_concurrent_builds=3, member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0, "c": 0}, response=9000)
    a, b, c = result.pull_requests
    assert (a.terminal_at, c.terminal_at) == (600, 1200)
    # The approval belongs to the ejected revision, so it stays recorded until a new one is pushed.
    assert (b.state, b.author_response_seconds, b.review_bypassed) == ("unresolved", 4400, True)
    assert departures(result.merge_queue) == {
        ("a", 1): ("merged", 600),
        ("b", 1): ("member_failure", 600),
        ("c", 1): ("merged", 1200),
    }
    assert [(build.members[0][0], build.started_at, build.outcome) for build in result.merge_queue.builds] == [
        ("a", 0, "passed"),
        ("b", 0, "failed"),
        ("c", 0, "invalidated"),
        ("c", 600, "passed"),
    ]


def test_failure_cuts_a_later_build_short(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_group_size=2, max_concurrent_builds=2, member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0, "c": 200}, response=9000)
    # C builds on A and B from 200, so it restarts at 600 with B's rebuild instead of passing at 800.
    assert [p.terminal_at for p in result.pull_requests[1:]] == [1200, 1200]
    assert [
        ([item for item, _, _ in build.members], build.started_at, build.ended_at, build.outcome)
        for build in result.merge_queue.builds
    ] == [
        (["a", "b"], 0, 600, "failed"),
        (["c"], 200, 600, "invalidated"),
        (["b"], 600, 1200, "passed"),
        (["c"], 600, 1200, "passed"),
    ]


@pytest.mark.parametrize(
    "purpose,ejected_at,reason,merged_at,builds",
    [("queue-failure", 600, "member_failure", 1200, 2), ("queue-conflict", 0, "merge_conflict", 600, 1)],
)
def test_survivors_of_a_group_continue_at_once_without_backfill(
    purpose: str, ejected_at: float, reason: str, merged_at: float, builds: int, fire: Callable[..., None]
) -> None:
    fire(("b", 1, 1, purpose))
    policy = MergeQueuePolicy(
        (600,),
        max_group_size=3,
        min_group_size=3,
        max_wait_seconds=2000,
        # Every other draw equals the probability, which must not fire.
        member_failure_probability=0.5,
        merge_conflict_probability=0.5,
    )
    # D stays behind the group and waits for the minimum size from its own entry at 0.
    result = simulate(policy, {"a": 0, "b": 0, "c": 0, "d": 0}, response=9000)
    assert departures(result.merge_queue) == {
        ("a", 1): ("merged", merged_at),
        ("b", 1): (reason, ejected_at),
        ("c", 1): ("merged", merged_at),
        ("d", 1): ("merged", 2600),
    }
    assert [build.members for build in result.merge_queue.builds][builds - 1 :] == [
        (("a", 1, 1), ("c", 1, 1)),
        (("d", 1, 1),),
    ]
    assert len(result.merge_queue.builds) == builds + 1


def test_all_failing_members_leave_together_and_a_new_revision_draws_again(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"), ("c", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_group_size=3, member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0, "c": 0, "d": 0}, response=50)
    # B builds again before D, which was already waiting. A and C return at 650 behind D.
    assert departures(result.merge_queue) == {
        ("a", 1): ("member_failure", 600),
        ("c", 1): ("member_failure", 600),
        ("b", 1): ("merged", 1200),
        ("d", 1): ("merged", 1800),
        ("a", 2): ("merged", 1800),
        ("c", 2): ("merged", 1800),
    }


def test_a_passed_group_frees_its_slot_but_rebuilds_after_an_earlier_ejection(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"), durations={("a", 1, 1, 1, "queue-build"): 1, ("b", 1, 1, 2, "queue-build"): 1})
    policy = MergeQueuePolicy((300, 900), max_concurrent_builds=2, member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0, "c": 400}, response=9000)
    # B passes at 300 and waits for A, so C can start at 400. Both build again when A leaves at 900,
    # B for 900 s this time.
    assert [(b.members[0][0], b.started_at, b.ended_at, b.outcome) for b in result.merge_queue.builds] == [
        ("a", 0, 900, "failed"),
        ("b", 0, 300, "passed"),
        ("c", 400, 700, "passed"),
        ("b", 900, 1800, "passed"),
        ("c", 900, 1200, "passed"),
    ]
    assert [p.terminal_at for p in result.pull_requests[1:]] == [1800, 1800]


@pytest.mark.parametrize("ready,merges", [({"a": 0, "b": 100}, [700, 700]), ({"a": 0}, [900])])
def test_minimum_size_wait(ready: dict[str, float], merges: list[float]) -> None:
    policy = MergeQueuePolicy((600,), max_group_size=3, min_group_size=2, max_wait_seconds=300)
    assert [p.terminal_at for p in simulate(policy, ready).pull_requests] == merges


@pytest.mark.parametrize("until,outcomes", [(600, [None, None]), (601, ["merged", None])])
def test_a_build_ending_at_the_horizon_is_censored(until: float, outcomes: list[str | None]) -> None:
    result = simulate(MergeQueuePolicy((600,)), {"a": 0, "b": 0}, until=until)
    assert [v.outcome for v in result.merge_queue.visits] == outcomes
    assert [p.censored for p in result.pull_requests] == [outcome is None for outcome in outcomes]
    assert result.merge_queue.builds[-1].ended_at is None
    assert result.merge_queue.builds[-1].outcome is None


def measures(result: Any) -> dict[str, float | None]:
    """Return the queue measures of a run, without their reasons."""
    return {
        name: value["value"] if isinstance(value, dict) else value
        for name, value in asdict(result.metrics.merge_queue).items()
    }


def test_measures_count_what_happens_in_the_window(fire: Callable[..., None]) -> None:
    """A and B build together, C behind them, and A fails. The window is [500, 3000).

    B and C build again from 600 and merge at 1200. D and F start then: F leaves for a conflict, and D
    merges at 1800. E and G start at 2700 and are still building at the end.
    """
    fire(("a", 1, 1, "queue-failure"), ("f", 1, 1, "queue-conflict"))
    policy = MergeQueuePolicy(
        (600,),
        max_group_size=2,
        max_concurrent_builds=2,
        member_failure_probability=0.1,
        merge_conflict_probability=0.1,
    )
    ready: dict[str, float] = {"a": 0, "b": 0, "c": 200, "d": 1000, "f": 1100, "e": 2700, "g": 2700}
    result = simulate(policy, ready, until=3000, response=9000, measured_from=500)
    assert result.metrics.all_work.merges == 3
    assert measures(result) == {
        # B 1200, C 1000 and D 800, although B and C entered before the window.
        "enqueue_to_merge_median": 1000,
        "enqueue_to_merge_p95": pytest.approx(1180),
        # D 200, F 100, E and G 0. A, B and C started before the window.
        "started_entries": 4,
        "enqueue_to_start_median": 50,
        "enqueue_to_start_p95": pytest.approx(185),
        "builds": 4,
        "builds_per_merge": pytest.approx(4 / 3),
        "new_group_builds": 2,
        "bisect_builds": 0,
        "flaky_retry_builds": 0,
        "member_left_builds": 1,
        "earlier_ejection_builds": 1,
        # D alone, then E with G.
        "group_size_p05": pytest.approx(1.05),
        "group_size_median": 1.5,
        "group_size_p95": pytest.approx(1.95),
        "member_failure_ejections": 1,
        "merge_conflict_ejections": 1,
        "retry_exhausted_ejections": 0,
        "abandoned_ejections": 0,
        "superseded_ejections": 0,
        # B, C, D and F from 1100 to 1200.
        "length_peak": 4,
        # A 100, B 700, C 700, D 800, F 100, E 300, G 300.
        "length_time_average": 3000 / 2500,
        # 100 each for the two builds from before the window, 600 for B, C and D, 300 for E with G.
        "build_concurrency_utilization": 2300 / (2 * 2500),
        "censored_entries": 2,
    }


def test_a_returning_pull_request_is_a_new_entry_with_its_own_clock(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0}, response=300, measured_from=0)
    # A fails at 600, returns at 900 and merges at 1800; B merges at 1200.
    found = measures(result)
    assert (found["enqueue_to_merge_median"], result.metrics.all_work.ready_to_merge_median.value) == (1050, 1500)
    assert (found["started_entries"], found["builds_per_merge"], found["length_peak"]) == (3, 1.5, 2)
    assert result.metrics.all_work.verification_attempts_per_merge == Metric(1.5)
    # From 1200 to 1800, A builds its second revision and is still queued at the end, so only B counts as merged.
    unfinished = simulate(policy, {"a": 0, "b": 0}, response=300, until=1800, measured_from=1200)
    found = measures(unfinished)
    assert (found["started_entries"], found["enqueue_to_start_median"]) == (1, 300)
    assert (found["length_peak"], found["censored_entries"]) == (1, 1)
    assert unfinished.metrics.all_work.verification_attempts_per_merge == Metric(1)
    assert unfinished.metrics.new_ready.verification_attempts_per_merge == Metric(None, "no_merges")


@pytest.mark.parametrize(
    "keys,change,expected",
    [
        # A with B fails, then A passes alone and B fails alone.
        (
            [("b", 1, 1, "queue-failure")],
            {"max_group_size": 2, "isolation": "bisect"},
            {"bisect_builds": 2, "new_group_builds": 1, "member_failure_ejections": 1, "builds": 3},
        ),
        # The first build of both flakes and the second passes.
        (
            [("a", 1, 1, 1, "queue-flake")],
            {"max_group_size": 2},
            {"flaky_retry_builds": 1, "new_group_builds": 1, "builds": 2, "length_peak": 2},
        ),
        # A returns at the moment it leaves, behind B, and is never in the queue twice.
        (
            [("a", 1, 1, 1, "queue-flake")],
            {"max_build_attempts": 1},
            {"retry_exhausted_ejections": 1, "new_group_builds": 3, "builds": 3, "length_peak": 2},
        ),
        # A would merge at its deadline and leaves instead; B restarts.
        (
            [("a", "abandonment-occurrence")],
            {"max_concurrent_builds": 2},
            {"abandoned_ejections": 1, "new_group_builds": 2, "earlier_ejection_builds": 1, "builds": 3},
        ),
    ],
)
def test_measures_tell_build_causes_and_ejection_reasons_apart(
    keys: list[tuple[str | int, ...]], change: dict[str, Any], expected: dict[str, float], fire: Callable[..., None]
) -> None:
    fire(*keys)
    policy = MergeQueuePolicy((600,), **{"member_failure_probability": 0.1, "flake_probability": 0.1, **change})
    result = simulate(policy, {"a": 0, "b": 0}, response=9000, abandonment=Abandonment(0.1, (600,)), measured_from=0)
    found = measures(result)
    counted = {name: value for name, value in found.items() if name.endswith(("builds", "ejections")) and value}
    assert {**counted, "length_peak": found["length_peak"]} == {"length_peak": 2, **expected}


def test_an_empty_queue_has_zero_counts_but_no_times() -> None:
    queue_metrics = simulate(MergeQueuePolicy((600,)), {}, measured_from=0).metrics.merge_queue
    undefined = {name: value["reason"] for name, value in asdict(queue_metrics).items() if isinstance(value, dict)}
    assert undefined == {
        "enqueue_to_merge_median": "no_merges",
        "enqueue_to_merge_p95": "no_merges",
        "enqueue_to_start_median": "no_started_entries",
        "enqueue_to_start_p95": "no_started_entries",
        "builds_per_merge": "no_merges",
        "group_size_p05": "no_started_groups",
        "group_size_median": "no_started_groups",
        "group_size_p95": "no_started_groups",
    }
    assert {value for name, value in asdict(queue_metrics).items() if name not in undefined} == {0}


def queue(policy: MergeQueuePolicy, **entries: int) -> MergeQueue:
    merge_queue = MergeQueue(policy, root_seed=0, replication=0)
    for item_id, at in entries.items():
        merge_queue.enqueue(item_id, 1, Fraction(at))
    return merge_queue


def test_simultaneous_entries_are_ordered_by_item_and_not_by_call() -> None:
    merge_queue = queue(MergeQueuePolicy((600,)), b=0, a=0)
    merge_queue.advance(Fraction(0))
    assert merge_queue.log().builds[0].members == (("a", 1, 1),)


def test_superseding_a_waiting_entry_moves_the_wait_to_the_next_oldest() -> None:
    policy = MergeQueuePolicy((600,), max_group_size=3, min_group_size=3, max_wait_seconds=300)
    merge_queue = queue(policy, a=0, b=100)
    assert merge_queue.advance(Fraction(100)) == ()
    assert merge_queue.next_event() == 300
    merge_queue.withdraw("a", QueueOutcome.SUPERSEDED, Fraction(200))
    assert merge_queue.next_event() == 400
    assert departures(merge_queue.log()) == {("a", 1): ("superseded", 200), ("b", 1): (None, None)}
    # The new revision is a new entry behind B, and its attempts start at one.
    merge_queue.enqueue("a", 2, Fraction(250))
    assert merge_queue.advance(Fraction(400)) == ()
    assert merge_queue.advance(Fraction(1000)) == (("b", "merged"), ("a", "merged"))
    assert merge_queue.log().builds[0].members == (("b", 1, 1), ("a", 2, 1))


def test_superseding_a_building_entry_restarts_the_rest_of_its_group() -> None:
    merge_queue = queue(MergeQueuePolicy((600,), max_group_size=2), a=0, b=0)
    merge_queue.advance(Fraction(0))
    with pytest.raises(ValueError, match="'a' is already queued"):
        merge_queue.enqueue("a", 2, Fraction(100))
    merge_queue.withdraw("a", QueueOutcome.SUPERSEDED, Fraction(100))
    merge_queue.enqueue("a", 2, Fraction(100))
    assert merge_queue.advance(Fraction(100)) == ()
    assert merge_queue.next_event() == 700
    assert merge_queue.advance(Fraction(700)) == (("b", "merged"),)
    assert merge_queue.advance(Fraction(700)) == ()
    assert merge_queue.advance(Fraction(1300)) == (("a", "merged"),)
    assert departures(merge_queue.log())["a", 1] == ("superseded", 100)


def test_withdrawing_an_item_that_is_not_queued_changes_nothing() -> None:
    merge_queue = queue(MergeQueuePolicy((600,)), a=0)
    merge_queue.advance(Fraction(0))
    before = merge_queue.log()
    merge_queue.withdraw("b", QueueOutcome.ABANDONED, Fraction(1))
    assert merge_queue.log() == before and merge_queue.next_event() == 600


@pytest.mark.parametrize(
    "change,message",
    [
        ({"isolation": "guess"}, "isolation must be 'oracle_isolation' or 'bisect'"),
        ({"build_seconds": 600}, "build_seconds must be a nonempty tuple of finite, nonnegative seconds"),
        ({"build_seconds": ()}, "build_seconds must be a nonempty tuple"),
        ({"build_seconds": (600, -1)}, "build_seconds must be a nonempty tuple"),
        ({"build_seconds": (float("inf"),)}, "build_seconds must be a nonempty tuple"),
        ({"max_wait_seconds": -1}, "max_wait_seconds must be finite and nonnegative"),
        ({"max_wait_seconds": float("nan")}, "max_wait_seconds must be finite"),
        ({"flake_probability": 1.1}, "flake_probability must be between zero and one"),
        ({"member_failure_probability": 1.1}, "member_failure_probability must be between"),
        ({"member_failure_probability": float("nan")}, "member_failure_probability must be between"),
        ({"merge_conflict_probability": 1.1}, "merge_conflict_probability must be between"),
        ({"max_group_size": 0}, "max_group_size must be a positive integer"),
        ({"min_group_size": 1.5}, "min_group_size must be a positive integer"),
        ({"max_concurrent_builds": True}, "max_concurrent_builds must be a positive integer"),
        ({"max_build_attempts": 0}, "max_build_attempts must be a positive integer"),
        ({"max_queue_attempts": 0}, "max_queue_attempts must be a positive integer"),
        ({"max_builds": 0}, "max_builds must be a positive integer"),
        ({"min_group_size": 2}, "min_group_size must not exceed max_group_size"),
    ],
)
def test_policy_rejects_invalid_settings(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        MergeQueuePolicy(**{"build_seconds": (600,), **change})


@pytest.mark.parametrize("limits", [{"max_queue_attempts": 2}, {"max_builds": 2}])
@pytest.mark.parametrize("build_seconds", [0, 600])
def test_safety_limits_are_inclusive_and_stop_the_run(limits: dict[str, int], build_seconds: float) -> None:
    policy = MergeQueuePolicy((build_seconds,), member_failure_probability=1, **cast(Any, limits))
    result = simulate(policy, {"a": 0})
    (a,) = result.pull_requests
    assert result.engine_truncated
    assert (a.state, a.revision, a.terminal_at) == ("approved_waiting_merge", 3, None)
    assert len(result.merge_queue.builds) == 2
    assert result.boundaries[-1].at == 2 * build_seconds


@pytest.mark.parametrize("limits,builds", [({"max_queue_attempts": 2}, 6), ({"max_builds": 2}, 2)])
@pytest.mark.parametrize("build_seconds", [0, 600])
def test_safety_limits_stop_builds_that_always_flake(limits: dict[str, int], builds: int, build_seconds: float) -> None:
    # An entry builds three times, the default number of attempts, unless max_builds stops it first.
    policy = MergeQueuePolicy((build_seconds,), flake_probability=1, **cast(Any, limits))
    result = simulate(policy, {"a": 0})
    (a,) = result.pull_requests
    assert result.engine_truncated
    assert (a.state, a.revision, a.terminal_at) == ("approved_waiting_merge", 1, None)
    assert [build.outcome for build in result.merge_queue.builds] == ["flaked"] * builds
    assert result.boundaries[-1].at == builds * build_seconds


def test_the_build_limit_counts_each_half(fire: Callable[..., None]) -> None:
    fire(("b", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy(
        (600,), max_group_size=2, isolation="bisect", member_failure_probability=0.1, max_builds=2
    )
    result = simulate(policy, {"a": 0, "b": 0})
    # B fails with A at 600 and alone at 1800. Its next revision would need a third build.
    assert result.engine_truncated and result.boundaries[-1].at == 1800
    assert [build.started_at for build in result.merge_queue.builds] == [0, 600, 1200]


def test_no_build_starts_after_the_limit_stops_the_run(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"), ("b", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_concurrent_builds=4, member_failure_probability=0.1, max_builds=2)
    result = simulate(policy, {"a": 0, "b": 0, "c": 0, "d": 700}, response=9000)
    # A leaves at 600 and B at 1200, when C would need a third build. D, with one build so far, must not start either.
    assert result.engine_truncated and result.boundaries[-1].at == 1200
    assert [build.started_at for build in result.merge_queue.builds] == [0, 0, 0, 600, 600, 700]


def test_an_entry_returning_at_once_joins_the_next_group_and_counts_its_own_builds(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"), ("a", 2, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_group_size=2, member_failure_probability=0.1, max_builds=2)
    result = simulate(policy, {"a": 0, "d": 700})
    # At 1200, A's third revision joins D's group, which cannot build because A has had two builds.
    assert result.engine_truncated and result.boundaries[-1].at == 1200
    assert [build.started_at for build in result.merge_queue.builds] == [0, 600]


def test_ejection_returns_work_for_another_revision_and_review(fire: Callable[..., None]) -> None:
    """10 s checks, 50 s fixes, 100 s visits, 5 s coordination, 600 s builds; A's first build fails.

    A ready 0:    review 10-110,    build 115-715, fixes to 765, checks to 775, review 775-875, build 880-1480.
    B ready 1000: review 1010-1110, queued 1115, build from 1480 is unfinished at 2000.
    C ready 1500: review 1510-1610, queued 1615, never builds.
    """
    fire(("a", 1, 1, "queue-failure"))
    result = run_fifo(
        (pr("a"), pr("b", ready=1000), pr("c", ready=1500)),
        (Reviewer("r", (span(0, 2000),)),),
        span=span(0, 2000),
        service_seconds=100,
        loops=RevisionLoops(verification_seconds=10, author_response_seconds=50),
        coordination_seconds=5,
        merge_queue=MergeQueuePolicy((600,), member_failure_probability=0.1),
        measurement=MetricWindow(500, 2000, 100, 0),
    )
    a, b, c = result.pull_requests
    assert (a.terminal_at, a.revision, a.review_visit_count, a.requested_change_count) == (1480, 2, 2, 0)
    assert a.approved_revision == a.verified_revision == 2
    assert b.censored and c.censored
    assert result.merge_queue is not None
    assert [(v.item_id, v.enqueued_at, v.left_at, v.outcome) for v in result.merge_queue.visits] == [
        ("a", 115, 715, "member_failure"),
        ("a", 880, 1480, "merged"),
        ("b", 1115, None, None),
        ("c", 1615, None, None),
    ]
    assert result.metrics is not None
    work = result.metrics.all_work
    assert (work.wip_start, work.arrivals, work.merges, work.abandonments, work.wip_end) == (1, 2, 1, 0, 2)
    # Open in the window: A 980 s, B 1000 s, C 500 s, including the time in the merge queue.
    assert work.wip_time_average == pytest.approx(2480 / 1500)
    assert work.arrival_wip_median == work.arrival_wip_p95 == Metric(1)
    assert work.queue_wait_seconds == work.requested_changes == 0
    assert work.first_review_to_merge_median == Metric(1470)
    assert work.initial_verification_median == Metric(10)
    assert work.author_response_median == Metric(50)
    assert work.active_review_median == Metric(200)
    assert work.review_visits_median == Metric(2)
    # Demanded: A's second visit at 775, B and C. Only A's is a repeat visit.
    assert result.metrics.review_service == ReviewService(1500, Metric(300), 300, 100)


def test_each_bypass_after_an_ejection_avoids_another_visit(fire: Callable[..., None]) -> None:
    fire(("a", 1, 1, "queue-failure"), ("b", 1, 1, "queue-failure"))
    policy = MergeQueuePolicy((600,), max_group_size=2, member_failure_probability=0.1)
    result = simulate(policy, {"a": 0, "b": 0}, response=700)
    # Both return at 1300 and merge at 1900. Two bypasses of one second each per pull request.
    assert [p.terminal_at for p in result.pull_requests] == [1900, 1900]
    summary = summarize_bypass(result)
    assert (summary.merges_without_human_review, summary.modeled_review_effort_avoided_seconds) == (2, 4)


@pytest.mark.parametrize(
    "options,ready,firing,abandoned_at,left,builds",
    [
        pytest.param(
            {"max_group_size": 4},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("d", 1, 1, "queue-failure")],
            None,
            {"a": ("merged", 1200), "b": ("merged", 1200), "c": ("merged", 2400), "d": ("member_failure", 3000)},
            [
                "abcd 0-600 failed new_group",
                "ab 600-1200 passed bisect",
                "cd 1200-1800 failed bisect",
                "c 1800-2400 passed bisect",
                "d 2400-3000 failed bisect",
            ],
            id="last member fails",
        ),
        pytest.param(
            {"max_group_size": 4},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("b", 1, 1, "queue-failure"), ("d", 1, 1, "queue-failure")],
            None,
            {
                "a": ("merged", 1800),
                "b": ("member_failure", 2400),
                "c": ("merged", 3600),
                "d": ("member_failure", 4200),
            },
            [
                "abcd 0-600 failed new_group",
                "ab 600-1200 failed bisect",
                "a 1200-1800 passed bisect",
                "b 1800-2400 failed bisect",
                "cd 2400-3000 failed bisect",
                "c 3000-3600 passed bisect",
                "d 3600-4200 failed bisect",
            ],
            id="a member of each half fails",
        ),
        pytest.param(
            {"max_group_size": 4},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("a", 1, 1, "queue-failure"), ("b", 1, 1, "queue-failure")],
            None,
            {
                "a": ("member_failure", 1800),
                "b": ("member_failure", 2400),
                "c": ("merged", 3000),
                "d": ("merged", 3000),
            },
            [
                "abcd 0-600 failed new_group",
                "ab 600-1200 failed bisect",
                "a 1200-1800 failed bisect",
                "b 1800-2400 failed bisect",
                "cd 2400-3000 passed bisect",
            ],
            id="every member of a half fails alone",
        ),
        pytest.param(
            {"max_group_size": 4},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("d", 1, 1, "queue-failure"), ("a", "abandonment-occurrence")],
            900,
            {
                "a": ("abandoned", 900),
                "b": ("merged", 1500),
                "c": ("merged", 2700),
                "d": ("member_failure", 3300),
            },
            [
                "abcd 0-600 failed new_group",
                "ab 600-900 invalidated bisect",
                "b 900-1500 passed member_left",
                "cd 1500-2100 failed bisect",
                "c 2100-2700 passed bisect",
                "d 2700-3300 failed bisect",
            ],
            id="abandoned in the half that builds",
        ),
        pytest.param(
            {"max_group_size": 3},
            {"a": 0, "b": 0, "c": 0},
            [("b", 1, 1, "queue-failure"), ("c", "abandonment-occurrence")],
            900,
            {"a": ("merged", 1800), "b": ("member_failure", 2400), "c": ("abandoned", 900)},
            [
                "abc 0-600 failed new_group",
                "ab 600-1200 failed bisect",
                "a 1200-1800 passed bisect",
                "b 1800-2400 failed bisect",
            ],
            id="the first half is larger and a waiting half loses its only member",
        ),
        pytest.param(
            {"max_group_size": 2},
            {"a": 0, "b": 0},
            [("b", 1, 1, "queue-failure"), ("a", "abandonment-occurrence")],
            900,
            {"a": ("abandoned", 900), "b": ("member_failure", 1500)},
            [
                "ab 0-600 failed new_group",
                "a 600-900 invalidated bisect",
                "b 900-1500 failed bisect",
            ],
            id="the half that builds loses its only member",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 2},
            {"a": 0, "b": 0, "c": 0, "d": 0, "e": 700},
            [("b", 1, 1, "queue-failure")],
            None,
            {
                "a": ("merged", 1200),
                "b": ("member_failure", 1800),
                "c": ("merged", 2400),
                "d": ("merged", 2400),
                "e": ("merged", 2400),
            },
            [
                "ab 0-600 failed new_group",
                "cd 0-600 passed new_group",
                "a 600-1200 passed bisect",
                "e 700-1300 passed new_group",
                "b 1200-1800 failed bisect",
                "cd 1800-2400 passed earlier_ejection",
                "e 1800-2400 passed earlier_ejection",
            ],
            id="later groups restart only when the bisected group ejects",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 2},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("b", 1, 1, "queue-failure"), ("d", 1, 1, "queue-failure")],
            None,
            {
                "a": ("merged", 1200),
                "b": ("member_failure", 1800),
                "c": ("merged", 3000),
                "d": ("member_failure", 3600),
            },
            [
                "ab 0-600 failed new_group",
                "cd 0-600 failed new_group",
                "a 600-1200 passed bisect",
                "c 600-1200 passed bisect",
                "b 1200-1800 failed bisect",
                "d 1200-1800 invalidated bisect",
                "cd 1800-2400 failed earlier_ejection",
                "c 2400-3000 passed bisect",
                "d 3000-3600 failed bisect",
            ],
            id="a later group in bisect restarts whole",
        ),
        pytest.param(
            {"max_group_size": 2, "max_build_attempts": 2},
            {"a": 0, "b": 0},
            # The first build fails and flakes at once: the failure counts, and the flake uses up no attempt.
            [("b", 1, 1, "queue-failure"), ("a", 1, 1, 1, "queue-flake"), ("a", 1, 1, 2, "queue-flake")],
            None,
            {"a": ("merged", 1800), "b": ("member_failure", 2400)},
            [
                "ab 0-600 failed new_group",
                "a 600-1200 flaked bisect",
                "a 1200-1800 passed flaky_retry",
                "b 1800-2400 failed bisect",
            ],
            id="a flake in a half is retried",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 2, "build_seconds": (400, 900, 300)},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("d", 1, 1, "queue-failure")],
            None,
            {"a": ("merged", 900), "b": ("merged", 900), "c": ("merged", 900), "d": ("member_failure", 1100)},
            [
                "ab 0-900 passed new_group",
                "cd 0-300 failed new_group",
                "c 300-700 passed bisect",
                "d 700-1100 failed bisect",
            ],
            id="a passed half merges while the other half builds",
        ),
        pytest.param(
            {"max_group_size": 3, "max_concurrent_builds": 2, "build_seconds": (600, 3200, 600)},
            {"a": 0, "b": 100, "c": 100, "d": 100},
            [("c", 1, 1, "queue-failure")],
            None,
            {"a": ("merged", 3200), "b": ("merged", 3200), "c": ("member_failure", 2500), "d": ("merged", 3200)},
            [
                "a 0-3200 passed new_group",
                "bcd 100-700 failed new_group",
                "bc 700-1300 failed bisect",
                "b 1300-1900 passed bisect",
                "c 1900-2500 failed bisect",
                "d 2500-3100 passed bisect",
            ],
            id="several passed halves wait for an earlier group",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 2, "build_seconds": (400, 900, 300)},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("d", 1, 1, "queue-failure"), ("c", "abandonment-occurrence")],
            800,
            {"a": ("merged", 900), "b": ("merged", 900), "c": ("abandoned", 800), "d": ("member_failure", 1100)},
            [
                "ab 0-900 passed new_group",
                "cd 0-300 failed new_group",
                "c 300-700 passed bisect",
                "d 700-1100 failed bisect",
            ],
            id="abandoned in a passed half while the other half builds",
        ),
        pytest.param(
            {"max_group_size": 2, "max_build_attempts": 2},
            {"a": 0, "b": 0},
            [("a", 1, 1, 1, "queue-flake"), ("b", 1, 1, 1, "queue-flake"), ("a", "abandonment-occurrence")],
            900,
            {"a": ("abandoned", 900), "b": ("merged", 2100)},
            [
                "ab 0-600 flaked new_group",
                "ab 600-900 invalidated flaky_retry",
                "b 900-1500 flaked member_left",
                "b 1500-2100 passed flaky_retry",
            ],
            id="flaky attempts start again after a member leaves",
        ),
        pytest.param(
            {"max_concurrent_builds": 2, "max_build_attempts": 2, "build_seconds": (600, 900, 300)},
            {"a": 0, "b": 0},
            [("a", 1, 1, "queue-failure"), ("b", 1, 1, 1, "queue-flake"), ("b", 1, 1, 3, "queue-flake")],
            None,
            {"a": ("member_failure", 900), "b": ("merged", 2100)},
            [
                "a 0-900 failed new_group",
                "b 0-600 flaked new_group",
                "b 600-900 invalidated flaky_retry",
                "b 900-1500 flaked earlier_ejection",
                "b 1500-2100 passed flaky_retry",
            ],
            id="flaky attempts start again after an earlier ejection",
        ),
        pytest.param(
            {"max_group_size": 3, "max_build_attempts": 2},
            {"a": 0, "b": 0, "c": 0},
            [("a", 1, 1, "queue-failure"), ("b", 1, 1, 1, "queue-flake"), ("c", 1, 1, 1, "queue-flake")],
            None,
            {"a": ("member_failure", 1800), "b": ("merged", 3000), "c": ("merged", 4200)},
            [
                "abc 0-600 failed new_group",
                "ab 600-1200 failed bisect",
                "a 1200-1800 failed bisect",
                "b 1800-2400 flaked bisect",
                "b 2400-3000 passed flaky_retry",
                "c 3000-3600 flaked bisect",
                "c 3600-4200 passed flaky_retry",
            ],
            id="flaky attempts start again for the next half",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 2},
            {"a": 0, "b": 0, "c": 0, "d": 0},
            [("a", "abandonment-occurrence"), ("c", "abandonment-occurrence")],
            200,
            {"a": ("abandoned", 200), "b": ("merged", 800), "c": ("abandoned", 200), "d": ("merged", 800)},
            [
                "ab 0-200 invalidated new_group",
                "cd 0-200 invalidated new_group",
                "b 200-800 passed member_left",
                "d 200-800 passed earlier_ejection",
            ],
            id="two groups lose a member at once",
        ),
        pytest.param(
            {"max_group_size": 2, "max_build_attempts": 1, "isolation": "oracle_isolation"},
            {"a": 0, "b": 0},
            [("a", 1, 1, 1, "queue-flake"), ("a", "abandonment-occurrence")],
            600,
            # The build ends without a result, so B has not used its only attempt.
            {"a": ("abandoned", 600), "b": ("merged", 1200)},
            ["ab 0-600 invalidated new_group", "b 600-1200 passed member_left"],
            id="abandoned as the build flakes",
        ),
        pytest.param(
            {"max_group_size": 2, "max_concurrent_builds": 3, "build_seconds": (600, 900, 300)},
            {"a": 0, "b": 0, "c": 0, "d": 0, "e": 0},
            [("c", "abandonment-occurrence")],
            500,
            {
                "a": ("merged", 900),
                "b": ("merged", 900),
                "c": ("abandoned", 500),
                "d": ("merged", 900),
                "e": ("merged", 1100),
            },
            [
                "ab 0-900 passed new_group",
                "cd 0-300 passed new_group",
                "e 0-500 invalidated new_group",
                "e 500-1100 passed earlier_ejection",
            ],
            id="abandoned after its group passed",
        ),
        pytest.param(
            {"max_concurrent_builds": 2},
            {"a": 0, "b": 0, "c": 0},
            [("a", "abandonment-occurrence")],
            200,
            {"a": ("abandoned", 200), "b": ("merged", 800), "c": ("merged", 800)},
            [
                "a 0-200 invalidated new_group",
                "b 0-200 invalidated new_group",
                "b 200-800 passed earlier_ejection",
                "c 200-800 passed new_group",
            ],
            id="the last member of a group is abandoned",
        ),
        pytest.param(
            {"max_group_size": 2},
            {"a": 0, "b": 100, "c": 100, "d": 100},
            [("b", "abandonment-occurrence")],
            200,
            {"a": ("merged", 600), "b": ("abandoned", 300), "c": ("merged", 1200), "d": ("merged", 1200)},
            ["a 0-600 passed new_group", "cd 600-1200 passed new_group"],
            id="abandoned while it waits for a group",
        ),
        pytest.param(
            {},
            {"a": 0},
            [("a", "abandonment-occurrence")],
            600,
            {"a": ("abandoned", 600)},
            ["a 0-600 invalidated new_group"],
            id="abandoned at the moment it would merge",
        ),
    ],
)
def test_bisect_flakes_and_abandonment(
    options: dict[str, Any],
    ready: dict[str, float],
    firing: list[tuple[str | int, ...]],
    abandoned_at: float | None,
    left: dict[str, tuple[str, float]],
    builds: list[str],
    fire: Callable[..., None],
) -> None:
    fire(*firing, durations={("a", 1, 1, 1, "queue-build"): 1, ("c", 1, 1, 1, "queue-build"): 2})
    policy = MergeQueuePolicy(
        **{
            "build_seconds": (600,) * 3,
            "isolation": "bisect",
            "member_failure_probability": 0.1,
            "flake_probability": 0.1,
            **options,
        }
    )
    abandonment = None if abandoned_at is None else Abandonment(0.1, (abandoned_at,))
    result = simulate(policy, ready, response=9000, abandonment=abandonment)
    assert {item: value for (item, _), value in departures(result.merge_queue).items()} == left
    assert [
        f"{''.join(item for item, _, _ in b.members)} {b.started_at:g}-{b.ended_at:g} {b.outcome} {b.cause}"
        for b in result.merge_queue.builds
    ] == builds
    assert {p.pr_id: p.terminal_at for p in result.pull_requests if p.terminal_reason in ("merged", "abandoned")} == {
        item: at for item, (outcome, at) in left.items() if outcome != "member_failure"
    }


def test_an_exhausted_retry_returns_to_the_tail_with_its_approval(fire: Callable[..., None]) -> None:
    """100 s review, 5 s coordination, 600 s builds, two attempts; both builds of A's first entry flake.

    A is reviewed 0-100, queued 105 and builds 105-705 and 705-1305. It returns behind C, which waits since 300,
    without another review, check or coordination delay. C builds 1305-1905 and A 1905-2505.
    """
    fire(("a", 1, 1, 1, "queue-flake"), ("a", 1, 1, 2, "queue-flake"))
    result = run_fifo(
        (pr("a"), pr("c", ready=195)),
        (Reviewer("r", (span(0, 4000),)),),
        span=span(0, 4000),
        service_seconds=100,
        coordination_seconds=5,
        merge_queue=MergeQueuePolicy((600,), flake_probability=0.1, max_build_attempts=2),
        measurement=MetricWindow(0, 4000, 100, 0),
    )
    a, c = result.pull_requests
    assert (a.terminal_at, a.revision, a.review_visit_count, a.verification_count) == (2505, 1, 1, 1)
    assert c.terminal_at == 1905
    assert result.merge_queue is not None and result.metrics is not None
    assert [
        (v.item_id, v.revision, v.attempt, v.enqueued_at, v.left_at, v.outcome) for v in result.merge_queue.visits
    ] == [
        ("a", 1, 1, 105, 1305, "retry_exhausted"),
        ("c", 1, 1, 300, 1905, "merged"),
        ("a", 1, 2, 1305, 2505, "merged"),
    ]
    assert result.metrics.review_service == ReviewService(4000, Metric(200), 200, 0)


def test_an_exhausted_half_returns_alone_and_restarts_later_groups(fire: Callable[..., None]) -> None:
    fire(("d", 1, 1, "queue-failure"), ("a", 1, 1, 2, "queue-flake"))
    policy = MergeQueuePolicy(
        (600,),
        max_group_size=4,
        max_concurrent_builds=2,
        isolation="bisect",
        member_failure_probability=0.1,
        flake_probability=0.1,
        max_build_attempts=1,
    )
    result = simulate(policy, {"a": 0, "b": 0, "c": 0, "d": 0, "e": 100}, response=9000)
    # A and B leave at 1200. C and D, not built yet, continue in their slot; E restarts at 1200 and again at 3000,
    # when D leaves. A and B form the next group once a slot is free at 1800.
    assert [(v.item_id, v.attempt, v.enqueued_at, v.left_at, v.outcome) for v in result.merge_queue.visits] == [
        ("a", 1, 0, 1200, "retry_exhausted"),
        ("b", 1, 0, 1200, "retry_exhausted"),
        ("c", 1, 0, 2400, "merged"),
        ("d", 1, 0, 3000, "member_failure"),
        ("e", 1, 100, 3600, "merged"),
        ("a", 2, 1200, 3600, "merged"),
        ("b", 2, 1200, 3600, "merged"),
    ]
    assert [(b.group, "".join(item for item, _, _ in b.members), b.started_at) for b in result.merge_queue.builds] == [
        (1, "abcd", 0),
        (2, "e", 100),
        (1, "ab", 600),
        (1, "cd", 1200),
        (2, "e", 1200),
        (1, "c", 1800),
        (3, "ab", 1800),
        (1, "d", 2400),
        (2, "e", 3000),
        (3, "ab", 3000),
    ]


ready_times = st.lists(st.integers(0, 3000), min_size=1, max_size=8)
policies = st.builds(
    lambda build_seconds, sizes, **options: MergeQueuePolicy(
        build_seconds, min_group_size=min(sizes), max_group_size=max(sizes), **options
    ),
    st.sampled_from([(600,), (0.5, 300, 900)]),
    st.tuples(st.integers(1, 3), st.integers(1, 5)),
    max_wait_seconds=st.sampled_from([0, 250.5]),
    max_concurrent_builds=st.integers(1, 4),
    member_failure_probability=st.sampled_from([0, 0.3]),
    merge_conflict_probability=st.sampled_from([0, 0.3]),
)

full_policies = st.builds(
    replace,
    policies,
    isolation=st.sampled_from(["oracle_isolation", "bisect"]),
    flake_probability=st.sampled_from([0, 0.4]),
    max_build_attempts=st.integers(1, 3),
)


def reviewed_run(
    ready: list[int],
    policy: MergeQueuePolicy | None,
    seed: int,
    *,
    until: float,
    abandonment: Abandonment | None = None,
) -> FIFOResult:
    return run_fifo(
        tuple(pr(str(index), ready=at) for index, at in enumerate(ready)),
        (Reviewer("r", (span(0, until),)), Reviewer("s", (span(100, until),))),
        span=span(0, until),
        service_seconds=40,
        loops=RevisionLoops(7, 30, 0.2, 0.3, 0.2),
        coordination_seconds=3,
        bypass=ReviewBypass(0.3, 0.2),
        abandonment=abandonment,
        root_seed=seed,
        replication=3,
        measurement=MetricWindow(500, until, 1000, 1),
        merge_queue=policy,
    )


# One example can take longer than the default deadline on a slow machine.
@settings(deadline=None)
@pytest.mark.property
@given(ready_times, full_policies, st.integers(0, 1000), st.sampled_from([2500, 4000, 100_000]), st.booleans())
def test_queue_invariants(
    ready: list[int], policy: MergeQueuePolicy, seed: int, until: float, abandoning: bool
) -> None:
    abandonment = Abandonment(0.5, (400, 900, 2000)) if abandoning else None
    result = reviewed_run(ready, policy, seed, until=until, abandonment=abandonment)
    log, metrics = result.merge_queue, result.metrics
    assert log is not None and metrics is not None
    work = metrics.all_work
    assert (
        work.wip_end
        == work.wip_start + work.arrivals - work.merges - work.abandonments
        == result.boundaries[-1].unresolved
    )
    visits = {(v.item_id, v.revision, v.attempt): v for v in log.visits}
    assert len(visits) == len(log.visits)
    # Every merged pull request left the queue once as merged, with its current revision and at that time.
    merged = {key: v.left_at for key, v in visits.items() if v.outcome == "merged" and v.left_at is not None}
    assert {(key[0], key[1]): at for key, at in merged.items()} == {
        (p.pr_id, p.revision): p.terminal_at for p in result.pull_requests if p.state is PullRequestState.MERGED
    }
    # A deadline ends the visit in the queue and wins against a merge.
    for p in result.pull_requests:
        if p.abandonment_deadline is not None and p.abandonment_deadline < until:
            assert p.terminal_at is not None and (
                p.terminal_at < p.abandonment_deadline or p.terminal_reason == "abandoned"
            )
        if p.terminal_reason == "abandoned":
            own = [v for key, v in visits.items() if key[0] == p.pr_id]
            assert all(v.outcome is not None and v.left_at is not None for v in own)
            assert all(v.outcome != "abandoned" or v.left_at == p.terminal_at for v in own)
    # A merge comes from the last build with the entry, which passed.
    last = {member: build for build in log.builds for member in build.members}
    group = {member: build.group for member, build in last.items()}
    assert all(last[key].outcome == "passed" for key in merged)
    # An entry merges as soon as its build has passed and every entry ahead of it has left, also within a group.
    ahead_left = 0.0
    for key in sorted(group, key=lambda key: (group[key], visits[key].enqueued_at, key)):
        left_at = visits[key].left_at
        assert key not in merged or merged[key] == max(ahead_left, last[key].ended_at or 0)
        ahead_left = max(ahead_left, until if left_at is None else left_at)
    for key, v in visits.items():
        if key not in group or v.outcome == "merged":
            continue
        # A later group merges only from a build that started when the entry left or later.
        for other in merged:
            if group[other] > group[key]:
                assert v.left_at is not None and last[other].started_at >= v.left_at
        # A failing member is confirmed by its own build under bisect. No half is inferred to fail.
        if v.outcome == "member_failure":
            assert (last[key].outcome, last[key].ended_at) == ("failed", v.left_at)
            assert policy.isolation == "oracle_isolation" or last[key].members == (key,)
        if v.outcome == "retry_exhausted":
            tries = [build for build in log.builds if key in build.members][-policy.max_build_attempts :]
            assert [(build.outcome, build.members) for build in tries] == [
                ("flaked", last[key].members)
            ] * policy.max_build_attempts
            assert last[key].ended_at == v.left_at

    def fires(probability: float, *key: str | int) -> bool:
        return random_stream(seed, 3, *key).random() < probability

    # Each build draws its own duration and flake, keyed by its first entry and how many builds that entry has headed.
    headed: Counter[tuple[str, int, int]] = Counter()
    for build in log.builds:
        head = build.members[0]
        headed[head] += 1
        if build.ended_at is not None and build.outcome != "invalidated":
            stream = random_stream(seed, 3, *head, headed[head], "queue-build")
            duration = policy.build_seconds[int(stream.integers(len(policy.build_seconds)))]
            assert build.ended_at - build.started_at == duration
            fails = any(fires(policy.member_failure_probability, *key, "queue-failure") for key in build.members)
            flakes = fires(policy.flake_probability, *head, headed[head], "queue-flake")
            assert build.outcome == ("failed" if fails else "flaked" if flakes else "passed")
    for at in {build.started_at for build in log.builds}:
        running = [b for b in log.builds if b.started_at <= at and (b.ended_at is None or b.ended_at > at)]
        assert len(running) <= policy.max_concurrent_builds
    assert all(1 <= len(build.members) <= policy.max_group_size for build in log.builds)
    # What was queued at the start or entered later has left or is still there.
    measured = measures(result)
    ejected = sum(value or 0 for name, value in measured.items() if name.endswith("_ejections"))
    seen = [v for v in log.visits if v.left_at is None or v.left_at >= 500]
    assert work.merges + ejected + (measured["censored_entries"] or 0) == len(seen)
    assert 0 <= (measured["build_concurrency_utilization"] or 0) <= 1


@pytest.mark.property
@given(ready_times, policies, policies, st.integers(0, 1000))
def test_failure_draws_do_not_depend_on_group_size_or_concurrency(
    ready: list[int], policy: MergeQueuePolicy, other: MergeQueuePolicy, seed: int
) -> None:
    other = replace(
        other,
        member_failure_probability=policy.member_failure_probability,
        merge_conflict_probability=policy.merge_conflict_probability,
    )

    def outcomes(chosen: MergeQueuePolicy) -> dict[tuple[str, int, int], str | None]:
        log = reviewed_run(ready, chosen, seed, until=1_000_000).merge_queue
        assert log is not None
        found: dict[tuple[str, int, int], str | None] = {
            (v.item_id, v.revision, v.attempt): v.outcome for v in log.visits
        }
        assert None not in found.values()
        return found

    first = outcomes(policy)
    assert first == outcomes(other)
    for (item, revision, attempt), outcome in first.items():
        conflicts, fails = (
            random_stream(seed, 3, item, revision, attempt, purpose).random() < probability
            for purpose, probability in (
                ("queue-conflict", policy.merge_conflict_probability),
                ("queue-failure", policy.member_failure_probability),
            )
        )
        assert outcome == ("merge_conflict" if conflicts else "member_failure" if fails else "merged")


@pytest.mark.property
@given(ready_times, st.integers(0, 1000))
def test_a_queue_that_costs_nothing_keeps_the_history_without_a_queue(ready: list[int], seed: int) -> None:
    plain = reviewed_run(ready, None, seed, until=4000)
    queued = reviewed_run(ready, MergeQueuePolicy((0,)), seed, until=4000)
    assert plain.merge_queue is None and queued.merge_queue is not None
    assert plain.metrics is not None and queued.metrics is not None
    assert plain.metrics.merge_queue is None
    assert replace(queued, merge_queue=None, metrics=replace(queued.metrics, merge_queue=None)) == plain

"""Merge queue fixtures calculated by hand from the spec, and its invariants."""

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction
from typing import Any, cast

import pytest
from hypothesis import given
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
from merge_carlo.simulation.merge_queue import MergeQueue, MergeQueueLog, MergeQueuePolicy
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

        monkeypatch.setattr("merge_carlo.simulation.merge_queue.random_stream", stream)

    return install


def simulate(policy: MergeQueuePolicy, ready: dict[str, float], *, until: float = 5000, response: float = 0) -> Any:
    """Bypass review without delays, so each pull request enters the queue when it is ready."""
    return run_fifo(
        tuple(pr(name, ready=at) for name, at in ready.items()),
        (),
        span=span(0, until),
        service_seconds=1,
        loops=RevisionLoops(author_response_seconds=response),
        bypass=ReviewBypass(1, 0),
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
    merge_queue.supersede("a", Fraction(200))
    assert merge_queue.next_event() == 400
    assert departures(merge_queue.log()) == {("a", 1): ("superseded", 200), ("b", 1): (None, None)}
    # The new revision is a new entry behind B, and its attempts start at one.
    merge_queue.enqueue("a", 2, Fraction(250))
    assert merge_queue.advance(Fraction(400)) == ()
    assert merge_queue.advance(Fraction(1000)) == (("b", "merged"), ("a", "merged"))
    assert merge_queue.log().builds[0].members == (("b", 1, 1), ("a", 2, 1))


def test_unsupported_replacement_and_duplicate_entries_are_rejected() -> None:
    merge_queue = queue(MergeQueuePolicy((600,)), a=0)
    merge_queue.advance(Fraction(0))
    with pytest.raises(ValueError, match=r"replacing 'a' after its group has started is not supported yet"):
        merge_queue.supersede("a", Fraction(1))
    with pytest.raises(ValueError, match="'b' is not queued"):
        merge_queue.supersede("b", Fraction(1))
    with pytest.raises(ValueError, match="'a' is already queued"):
        merge_queue.enqueue("a", 2, Fraction(1))


@pytest.mark.parametrize(
    "change,message",
    [
        ({"isolation": "bisect"}, "'bisect' is not supported yet; use 'oracle_isolation'"),
        ({"flake_probability": 0.1}, "flaky builds are not supported yet"),
        ({"build_seconds": ()}, "build durations"),
        ({"build_seconds": (600, -1)}, "build durations"),
        ({"build_seconds": (float("inf"),)}, "build durations"),
        ({"max_wait_seconds": -1}, "wait"),
        ({"max_wait_seconds": float("nan")}, "wait"),
        ({"member_failure_probability": 1.1}, "probabilities"),
        ({"member_failure_probability": float("nan")}, "probabilities"),
        ({"merge_conflict_probability": 1.1}, "probabilities"),
        ({"max_group_size": 0}, "positive integers"),
        ({"min_group_size": 1.5}, "positive integers"),
        ({"max_concurrent_builds": True}, "positive integers"),
        ({"max_queue_attempts": 0}, "positive integers"),
        ({"max_builds": 0}, "positive integers"),
        ({"min_group_size": 2}, "minimum group size"),
    ],
)
def test_policy_rejects_unsupported_and_invalid_settings(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        MergeQueuePolicy(**{"build_seconds": (600,), **change})


def test_abandonment_with_a_queue_is_rejected() -> None:
    with pytest.raises(ValueError, match="abandonment with a merge queue is not supported yet"):
        run_fifo(
            (),
            (),
            span=span(0, 10),
            service_seconds=1,
            abandonment=Abandonment(1, (5,)),
            merge_queue=MergeQueuePolicy((600,)),
        )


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


def reviewed_run(ready: list[int], policy: MergeQueuePolicy | None, seed: int, *, until: float) -> FIFOResult:
    return run_fifo(
        tuple(pr(str(index), ready=at) for index, at in enumerate(ready)),
        (Reviewer("r", (span(0, until),)), Reviewer("s", (span(100, until),))),
        span=span(0, until),
        service_seconds=40,
        loops=RevisionLoops(7, 30, 0.2, 0.3, 0.2),
        coordination_seconds=3,
        bypass=ReviewBypass(0.3, 0.2),
        root_seed=seed,
        replication=3,
        measurement=MetricWindow(500, until, 1000, 1),
        merge_queue=policy,
    )


@pytest.mark.property
@given(ready_times, policies, st.integers(0, 1000), st.sampled_from([2500, 4000, 100_000]))
def test_queue_invariants(ready: list[int], policy: MergeQueuePolicy, seed: int, until: float) -> None:
    result = reviewed_run(ready, policy, seed, until=until)
    log, metrics = result.merge_queue, result.metrics
    assert log is not None and metrics is not None
    work = metrics.all_work
    assert work.wip_end == work.wip_start + work.arrivals - work.merges == result.boundaries[-1].unresolved
    # Every merged pull request left the queue once as merged, with its current revision and at that time.
    merged = {(v.item_id, v.revision, v.attempt): v.left_at for v in log.visits if v.outcome == "merged"}
    assert {(key[0], key[1]): at for key, at in merged.items()} == {
        (p.pr_id, p.revision): p.terminal_at for p in result.pull_requests if p.state is PullRequestState.MERGED
    }
    keys = [(v.item_id, v.revision, v.attempt) for v in log.visits]
    assert len(set(keys)) == len(keys)
    outcomes = {key: v.outcome for key, v in zip(keys, log.visits, strict=True)}
    # A merge comes from the last build of its group, which passed no later than the merge.
    last = {build.group: build for build in log.builds}
    group_of = {member: build for build in last.values() for member in build.members}
    for key, at in merged.items():
        assert at is not None
        build = group_of[key]
        assert build.outcome == "passed" and build.ended_at is not None and build.ended_at <= at
    # Members merge together, and no group merges before an earlier one.
    order = sorted((group_of[key].group, at) for key, at in merged.items() if at is not None)
    assert [at for _, at in order] == sorted(at for _, at in order)
    assert len(set(order)) == len({group for group, _ in order})
    merged_groups = {group for group, _ in order}
    # The only earlier groups without a merge are those whose members all failed.
    assert all(
        group in merged_groups or all(outcomes[member] == "member_failure" for member in build.members)
        for group, build in last.items()
        if group < max(merged_groups, default=0)
    )
    # No later group merges from a build that started before an earlier group lost a member.
    formed = {member: build.group for build in log.builds for member in build.members}
    for v, key in zip(log.visits, keys, strict=True):
        if v.outcome == "member_failure" and v.left_at is not None:
            assert all(last[group].started_at >= v.left_at for group in merged_groups if group > formed[key])
    # Each build draws its own duration, keyed by its first entry and how many builds that entry has headed.
    headed: Counter[tuple[str, int, int]] = Counter()
    for build in log.builds:
        headed[build.members[0]] += 1
        if build.ended_at is not None and build.outcome != "invalidated":
            stream = random_stream(seed, 3, *build.members[0], headed[build.members[0]], "queue-build")
            duration = policy.build_seconds[int(stream.integers(len(policy.build_seconds)))]
            assert build.ended_at - build.started_at == duration
    for at in {build.started_at for build in log.builds}:
        running = [b for b in log.builds if b.started_at <= at and (b.ended_at is None or b.ended_at > at)]
        assert len(running) <= policy.max_concurrent_builds
    assert all(1 <= len(build.members) <= policy.max_group_size for build in log.builds)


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
    assert replace(queued, merge_queue=None) == plain

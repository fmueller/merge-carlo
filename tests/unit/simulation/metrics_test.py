"""Hand-computed measurement ledgers, including carry-in and censored work."""

import math
import statistics
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import PullRequest, WorkOrigin
from merge_carlo.simulation.engine import Abandonment, ReviewBypass, Reviewer, RevisionLoops, run_fifo
from merge_carlo.simulation.metrics import Metric, MetricWindow, ReviewService, summarize_metrics

pytestmark = pytest.mark.unit
START = datetime(2026, 1, 1, tzinfo=UTC)


def test_hand_computed_window() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        tuple(PullRequest(str(i), "a", WorkOrigin.HUMAN, t) for i, t in enumerate((0, 6, 7, 19, 20))),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=8,
        measurement=MetricWindow(5, 20, 10, 1),
    )
    assert result.metrics is not None
    all_work, cohort = result.metrics.all_work, result.metrics.new_ready
    assert (all_work.arrivals, all_work.merges, all_work.abandonments) == (3, 2, 0)
    assert (all_work.wip_start, all_work.wip_end) == (1, 2)
    assert (cohort.wip_start, cohort.wip_end, cohort.merges) == (0, 2, 1)
    assert all_work.queue_peak == 2
    assert all_work.queue_time_average == pytest.approx(12 / 15)
    assert all_work.backlog_exceeded == 1
    assert all_work.queue_wait_seconds == 12
    assert all_work.review_utilization == Metric(1)
    assert cohort.review_utilization == Metric(12 / 15)
    assert all_work.first_review_median == Metric(1)
    assert all_work.first_review_p95.value == pytest.approx(1.9)
    assert cohort.first_review_median == Metric(2)
    assert all_work.ready_to_merge_median == Metric(9)
    assert all_work.ready_to_merge_p95.value == pytest.approx(9.9)
    assert (cohort.reviewed.total, cohort.reviewed.eligible, cohort.reviewed.excluded) == (3, 2, 1)
    assert cohort.reviewed.share == Metric(0.5)
    assert cohort.merged.share == Metric(0.5)
    assert all_work.unresolved_share == Metric(0.5)
    assert cohort.unresolved_share == Metric(2 / 3)
    assert all_work.requested_changes == all_work.unreviewed_merges == 0


def test_review_clocks_split_the_same_reviewed_merges() -> None:
    """One reviewer off duty in [12, 14); 2 s checks, 4 s visits, 3 s fixes, 1 s merge gate, two visits each.

    A ready 0:  queue 2, visit 2-6,   queue 11, visit 16-20, merge 21.
    B ready 1:  queue 3, visit 6-10,  queue 15, visit 20-24, merge 25.
    C ready 5:  queue 7, visit 10-16, queue 21, visit 24-28, merge 29.
    D ready 5:  bypasses review at 7, merge 8.
    E ready 30: queue 32, visit from 32 is unfinished at the end, 33.
    """
    span = UTCInterval(START, START + timedelta(seconds=33))
    duty = (
        UTCInterval(START, START + timedelta(seconds=12)),
        UTCInterval(START + timedelta(seconds=14), span.end),
    )
    result = run_fifo(
        tuple(
            PullRequest(key, "a", WorkOrigin.HUMAN, at, bypass_eligible=key == "D")
            for key, at in (("A", 0), ("B", 1), ("C", 5), ("D", 5), ("E", 30))
        ),
        (Reviewer("r", duty),),
        span=span,
        service_seconds=4,
        loops=RevisionLoops(verification_seconds=2, author_response_seconds=3, first_change_probability=1),
        bypass=ReviewBypass(None, 0),
        coordination_seconds=1,
        measurement=MetricWindow(5, 33, 10, 1),
    )
    assert result.metrics is not None
    a, c = result.metrics.all_work, result.metrics.new_ready

    assert (a.first_decisions, a.merges, a.reviewed_merges, a.unreviewed_merges) == (3, 4, 3, 1)
    assert (c.first_decisions, c.merges, c.reviewed_merges, c.unreviewed_merges) == (1, 2, 1, 1)
    assert (a.abandonments, a.wip_end) == (c.abandonments, c.wip_end) == (0, 1)
    # Starts after 2, 5 and 5 s; decisions, all requested changes, after 6, 9 and 11 s.
    assert (a.first_review_median, c.first_review_median) == (Metric(5), Metric(5))
    assert (a.first_decision_median, c.first_decision_median) == (Metric(9), Metric(11))
    assert a.first_decision_p95.value == pytest.approx(10.8)
    # The bypassed merge D counts in the total over all merges, and in none of the clocks below.
    assert a.ready_to_merge_median == Metric(22.5)
    for metrics in (a, c):
        assert metrics.reviewed_merge_median == metrics.reviewed_merge_p95 == Metric(24)
        assert metrics.ready_to_first_review_median == metrics.ready_to_first_review_p95 == Metric(5)
        assert metrics.first_review_to_merge_median == metrics.first_review_to_merge_p95 == Metric(19)
        assert metrics.initial_verification_median == metrics.initial_verification_p95 == Metric(2)
        assert metrics.first_queue_wait_median == metrics.first_queue_wait_p95 == Metric(3)
        assert metrics.active_review_median == metrics.active_review_p95 == Metric(8)
        assert metrics.review_visits_median == metrics.review_visits_p95 == Metric(2)
        assert metrics.author_response_median == metrics.author_response_p95 == Metric(3)
    # A and B wait 5 s for their second visit, C waits 3 s.
    assert a.repeat_queue_wait_median == a.repeat_queue_wait_p95 == Metric(5)
    assert c.repeat_queue_wait_median == c.repeat_queue_wait_p95 == Metric(3)
    # Open in the window: A 16 s, B 20 s, C 24 s, D 3 s, E 3 s.
    assert a.wip_time_average == pytest.approx(66 / 28)
    assert c.wip_time_average == pytest.approx(30 / 28)
    # C and D arrive together and see A and B, not each other. E sees none.
    assert a.arrival_wip_median == a.arrival_wip_p95 == Metric(2)
    assert c.arrival_wip_median == c.arrival_wip_p95 == Metric(0)


def test_simultaneous_arrivals_see_the_open_work_before_any_event_at_that_time() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        tuple(
            PullRequest(key, "a", WorkOrigin.HUMAN, at) for key, at in zip("ABCXYZ", (0, 1, 1, 10, 10, 15), strict=True)
        ),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=10,
        measurement=MetricWindow(10, 20, 5, 1),
    )
    assert result.metrics is not None
    a, c = result.metrics.all_work, result.metrics.new_ready
    # A merges at 10, when X and Y arrive: both see A, B and C. Z sees B, C, X and Y.
    assert (a.wip_start, a.merges, a.wip_end) == (3, 1, 5)
    assert a.arrival_wip_median == Metric(3)
    assert a.arrival_wip_p95.value == pytest.approx(3.9)
    # Within the cohort, X and Y see none and Z sees X and Y.
    assert c.arrival_wip_median == Metric(0)
    assert c.arrival_wip_p95.value == pytest.approx(1.8)
    assert a.wip_time_average == 4.5
    assert c.wip_time_average == 2.5
    # A's only visit starts at once: no repeat wait and no author response, both measured as zero.
    assert a.review_visits_median == Metric(1)
    assert a.repeat_queue_wait_median == a.author_response_median == Metric(0)


def test_an_immediate_first_visit_has_no_first_wait_after_fractional_repeat_waits() -> None:
    span = UTCInterval(START, START + timedelta(seconds=100))
    first, *_ = run_fifo(
        tuple(PullRequest(key, "a", WorkOrigin.HUMAN, at) for key, at in (("A", 0), ("B", 2.4), ("C", 0.3))),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds={"A": 4, "B": 1, "C": 8},
        loops=RevisionLoops(0.1, 1.7, first_change_probability=1, repeat_change_probability=0.5),
        measurement=MetricWindow(0, 100, 5, 0),
    ).pull_requests
    assert first.review_visit_count == 3
    # Deriving this as the total minus the repeat waits would leave a rounding error below zero.
    assert first.first_queue_wait_seconds == 0


@pytest.mark.parametrize("end, merges, last_start", [(21, 1, None), (22, 2, 21)])
def test_saturated_fifo_cutoff(end: int, merges: int, last_start: int | None) -> None:
    span = UTCInterval(START, START + timedelta(seconds=end))
    result = run_fifo(
        tuple(PullRequest(key, "author", WorkOrigin.HUMAN, 0.3) for key in "ABC"),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=10,
        loops=RevisionLoops(verification_seconds=0.7),
        measurement=MetricWindow(0, end, 10, 1),
    )
    assert result.metrics is not None
    metrics = result.metrics.all_work
    final = result.boundaries[-1]
    assert final.merges == metrics.merges == merges
    assert final.unresolved == metrics.wip_end == 3 - merges
    assert [p.first_review_at for p in result.pull_requests] == [1, 11, last_start]
    assert [p.first_review_completed_at for p in result.pull_requests] == [11, last_start, None]
    assert [p.active_review_seconds for p in result.pull_requests] == [10, 10, end - 21]
    assert metrics.queue_wait_seconds == 0 + 10 + 20
    assert metrics.queue_time_average == 30 / end


def test_only_the_completion_rounding_to_the_cutoff_is_censored() -> None:
    span = UTCInterval(START, START + timedelta(seconds=10))
    result = run_fifo(
        (PullRequest("A", "a", WorkOrigin.HUMAN, math.nextafter(8.7, 0)), PullRequest("B", "a", WorkOrigin.HUMAN, 8.7)),
        (Reviewer("r1", (span,)), Reviewer("r2", (span,))),
        span=span,
        service_seconds=1,
        loops=RevisionLoops(verification_seconds=0.3),
        measurement=MetricWindow(0, 10, 1, 0),
    )
    earlier, tied = result.pull_requests
    assert earlier.first_review_completed_at == earlier.terminal_at == math.nextafter(10, 0)
    assert tied.censored and tied.first_review_completed_at is None
    assert result.metrics is not None
    assert result.boundaries[-1].merges == result.metrics.all_work.merges == 1
    assert tied.active_review_seconds == result.reviewers[1].active_seconds == 1


def test_demanded_service_counts_whole_visits_and_consumed_service_only_the_window() -> None:
    """A enters at 0 needing 100 s, B at 60 needing 120 s; one reviewer, window [50, 140)."""
    span = UTCInterval(START, START + timedelta(seconds=140))
    result = run_fifo(
        # B could skip review but is audited, so its visit counts like any other.
        (PullRequest("A", "a", WorkOrigin.HUMAN, 0), PullRequest("B", "a", WorkOrigin.HUMAN, 60, bypass_eligible=True)),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds={"A": 100, "B": 120},
        bypass=ReviewBypass(None, 1),
        measurement=MetricWindow(50, 140, 10, 0),
    )
    assert result.metrics is not None
    assert result.metrics.review_service == ReviewService(
        duty_seconds=90, demanded_seconds=Metric(120), consumed_seconds=90, repeat_visit_seconds=0
    )


def test_service_of_repeat_visits_follows_queue_entries_and_duty() -> None:
    """2 s checks, 3 s fixes, first visits request changes; reviewer r is off duty in [20, 25), window [8, 40).

    A needs 10 s: queue 2, visit 2-12, queue 17, visit 19-20 and 25-34, merge 34.
    B needs 7 s:  queue 8, visit 12-19, queue 24, visit from 34, unfinished at 40.
    C needs 5 s:  bypasses review at 10, so it never demands a visit.
    """
    span = UTCInterval(START, START + timedelta(seconds=40))

    def on_duty(start: int, end: int) -> UTCInterval:
        return UTCInterval(START + timedelta(seconds=start), START + timedelta(seconds=end))

    result = run_fifo(
        tuple(
            PullRequest(key, "a", WorkOrigin.HUMAN, at, bypass_eligible=key == "C")
            for key, at in (("A", 0), ("B", 6), ("C", 8))
        ),
        # The author is on duty too, which adds capacity but no service.
        (Reviewer("r", (on_duty(0, 20), on_duty(25, 40))), Reviewer("a", (on_duty(30, 40),))),
        span=span,
        service_seconds={"A": 10, "B": 7, "C": 5},
        loops=RevisionLoops(verification_seconds=2, author_response_seconds=3, first_change_probability=1),
        bypass=ReviewBypass(None, 0),
        measurement=MetricWindow(8, 40, 10, 0),
    )
    assert result.metrics is not None
    # Demanded: B at 8, the inclusive start, A again at 17 and B again at 24. A's entry at 2 came before the window.
    # Consumed: A 8-12, B 12-19, A 19-20 and 25-34, B 34-40.
    assert result.metrics.review_service == ReviewService(
        duty_seconds=37, demanded_seconds=Metric(24), consumed_seconds=27, repeat_visit_seconds=16
    )
    work = result.metrics.all_work
    assert (work.wip_start, work.arrivals, work.merges, work.abandonments, work.wip_end) == (2, 1, 2, 0, 1)


def test_empty_and_no_completed_review_are_not_zero_latency() -> None:
    span = UTCInterval(START, START + timedelta(seconds=10))
    for proposals in ((), (PullRequest("p", "a", WorkOrigin.UNKNOWN, 9),)):
        result = run_fifo(proposals, (), span=span, service_seconds=3, measurement=MetricWindow(0, 10, 2, 0))
        assert result.metrics is not None
        metrics = result.metrics.new_ready
        assert metrics.first_review_median == Metric(None, "no_completed_reviews")
        assert metrics.first_review_p95 == Metric(None, "no_completed_reviews")
        assert metrics.ready_to_merge_median == Metric(None, "no_merges")
        assert metrics.ready_to_merge_p95 == Metric(None, "no_merges")
        assert metrics.first_decision_median == Metric(None, "no_completed_reviews")
        assert metrics.arrival_wip_median == (Metric(0) if proposals else Metric(None, "no_arrivals"))
        assert metrics.review_utilization == Metric(None, "no_declared_review_capacity")
        assert metrics.reviewed.share == Metric(None, "no_eligible_cohort")
        assert metrics.queue_wait_seconds == len(proposals)
        # Without duty, work still demands service and waits.
        assert result.metrics.review_service == ReviewService(0, Metric(3 * len(proposals)), 0, 0)
        assert metrics.unresolved_share == (Metric(1) if proposals else Metric(None, "no_eligible_cohort"))


def test_summary_uses_run_statistics_not_pooled_prs() -> None:
    summary = summarize_metrics((Metric(1), Metric(11), Metric(None, "no_completed_reviews")))
    assert summary.median == Metric(6)
    assert summary.low.value == pytest.approx(1.5)
    assert summary.high.value == pytest.approx(10.5)
    assert (summary.total, summary.defined, summary.excluded) == (3, 2, 1)
    assert summarize_metrics(()).median == Metric(None, "no_defined_replications")


def test_boundary_outcomes_and_bypass_do_not_count_as_review() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        tuple(PullRequest(str(i), "a", WorkOrigin.AI, t) for i, t in enumerate((0, 3, 5, 17, 20))),
        (),
        span=span,
        service_seconds=2,
        bypass=ReviewBypass(1, 0),
        coordination_seconds=2,
        measurement=MetricWindow(5, 20, 3, 0),
    )
    assert result.metrics is not None
    a, c = result.metrics.all_work, result.metrics.new_ready
    assert (a.wip_start, a.arrivals, a.merges, a.wip_end) == (1, 2, 3, 0)
    assert (c.wip_start, c.arrivals, c.merges, c.wip_end) == (0, 2, 2, 0)
    assert (a.unreviewed_merges, c.unreviewed_merges) == (3, 2)
    assert a.first_review_p95 == Metric(None, "no_completed_reviews")
    assert a.reviewed_merges == 0
    for split in (a.reviewed_merge_median, a.first_review_to_merge_p95, a.active_review_median):
        assert split == Metric(None, "no_reviewed_merges")
    assert a.reviewed.share == Metric(0)
    assert a.merged.share == Metric(1)
    assert (c.merged.total, c.merged.eligible, c.merged.excluded) == (2, 1, 1)
    assert a.backlog_exceeded == a.queue_peak == a.queue_wait_seconds == 0


def test_abandonment_cancels_service_but_preserves_window_queue_wait() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        tuple(PullRequest(str(i), "a", WorkOrigin.HUMAN, t) for i, t in enumerate((0, 5, 7, 19))),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=10,
        abandonment=Abandonment(1, (5,)),
        measurement=MetricWindow(5, 20, 5, 1),
    )
    assert result.metrics is not None
    a, c = result.metrics.all_work, result.metrics.new_ready
    assert (a.wip_start, a.arrivals, a.abandonments, a.merges, a.wip_end) == (1, 3, 3, 0, 1)
    assert c.abandonments == 2
    assert a.first_review_median == Metric(None, "no_completed_reviews")
    assert a.review_utilization.value == pytest.approx(8 / 15)
    assert a.queue_wait_seconds == 3
    # The visits entering at 5, 7 and 19 demand 10 s each, although two are abandoned and one is unfinished.
    service = result.metrics.review_service
    assert (service.demanded_seconds, service.consumed_seconds) == (Metric(30), 8)
    assert a.queue_peak == 1
    assert a.backlog_exceeded == 0  # equality does not exceed
    assert c.reviewed.share == Metric(0)
    assert c.merged.share == Metric(0)
    assert c.unresolved_share == Metric(1 / 3)


def test_repeat_reviews_count_changes_not_duplicate_first_latencies() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        (PullRequest("carry", "a", WorkOrigin.HUMAN, 0), PullRequest("new", "a", WorkOrigin.HUMAN, 5)),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=2,
        loops=RevisionLoops(first_change_probability=1, repeat_change_probability=1),
        measurement=MetricWindow(4, 20, 3, 0),
    )
    assert result.metrics is not None
    a, c = result.metrics.all_work, result.metrics.new_ready
    assert (a.requested_changes, c.requested_changes) == (8, 3)
    # New work arrives at 5, starts at 6 and completes at its deadline 8.
    assert a.first_review_median == c.first_review_median == Metric(1)
    assert a.reviewed.share == Metric(1)
    assert c.reviewed.share == Metric(1)
    assert a.merged.share == Metric(0)
    assert a.unresolved_share == Metric(1)


def test_exact_start_arrival_contributes_queue_service_and_changes() -> None:
    span = UTCInterval(START, START + timedelta(seconds=15))
    duty = (UTCInterval(START + timedelta(seconds=7), span.end),)
    result = run_fifo(
        (PullRequest("p", "a", WorkOrigin.HUMAN, 5),),
        (Reviewer("r", duty),),
        span=span,
        service_seconds=3,
        loops=RevisionLoops(first_change_probability=1),
        measurement=MetricWindow(5, 15, 5, 0),
    )
    assert result.metrics is not None
    assert result.metrics.all_work == result.metrics.new_ready
    metrics = result.metrics.new_ready
    assert metrics.requested_changes == 1
    assert metrics.queue_wait_seconds == 2
    assert metrics.review_utilization == Metric(6 / 8)
    assert metrics.reviewed.share == Metric(1)
    assert metrics.merged.share == Metric(0)


def test_first_review_completed_exactly_at_window_start_is_measured() -> None:
    span = UTCInterval(START, START + timedelta(seconds=10))
    duty = (UTCInterval(START + timedelta(seconds=1), span.end),)
    result = run_fifo(
        (PullRequest("carry", "a", WorkOrigin.HUMAN, 0),),
        (Reviewer("r", duty),),
        span=span,
        service_seconds=5,
        measurement=MetricWindow(6, 10, 1, 0),
    )
    assert result.metrics is not None
    # Review starts at 1 and completes at 6, the inclusive start of the window.
    assert result.metrics.all_work.first_review_median == Metric(1)
    assert result.metrics.all_work.first_review_p95 == Metric(1)


def test_off_duty_service_and_fractional_window_are_clipped() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    duty = (
        UTCInterval(START, START + timedelta(seconds=4)),
        UTCInterval(START + timedelta(seconds=10), START + timedelta(seconds=14)),
    )
    result = run_fifo(
        (PullRequest("p", "a", WorkOrigin.HUMAN, 1),),
        (Reviewer("r", duty), Reviewer("idle", (span,))),
        span=span,
        service_seconds=30,
        measurement=MetricWindow(3.5, 20, 4, 0),
    )
    assert result.metrics is not None
    # 'idle' sorts first and handles the PR throughout; r contributes idle duty.
    assert result.metrics.all_work.review_utilization.value == pytest.approx(16.5 / 21)
    assert result.metrics.new_ready.review_utilization == Metric(0)
    assert result.metrics.all_work.first_review_median == Metric(None, "no_completed_reviews")
    paused = run_fifo(
        (PullRequest("p", "a", WorkOrigin.HUMAN, 1),),
        (Reviewer("r", duty),),
        span=span,
        service_seconds=30,
        measurement=MetricWindow(3.5, 20, 4, 0),
    )
    assert paused.metrics is not None
    assert paused.metrics.all_work.review_utilization == Metric(1)


@pytest.mark.parametrize(
    "window",
    [
        (-1, 20, 2, 0),
        (20, 20, 2, 0),
        (21, 20, 2, 0),
        (0, 20, 0, 0),
        (0, 20, -1, 0),
        (0, 20, 2, -1),
        (0, 20, 2, True),
        (float("nan"), 20, 2, 0),
        (0, float("inf"), 2, 0),
        (0, 20, float("nan"), 0),
    ],
)
def test_invalid_window(window: tuple[float, float, float, int]) -> None:
    with pytest.raises(ValueError):
        MetricWindow(*window)


def test_measurement_requires_run_end_and_truncated_metrics_are_unusable() -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    with pytest.raises(ValueError, match="measurement end"):
        run_fifo((), (), span=span, service_seconds=2, measurement=MetricWindow(0, 19, 2, 0))
    result = run_fifo(
        (PullRequest("p", "a", WorkOrigin.HUMAN, 0),),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=2,
        loops=RevisionLoops(first_change_probability=1, max_review_visits=1),
        measurement=MetricWindow(0, 20, 2, 0),
    )
    assert result.engine_truncated
    assert result.metrics is None


@pytest.mark.property
@given(st.lists(st.integers(0, 20), max_size=15), st.integers(0, 19), st.integers(1, 10), st.booleans())
def test_conservation(arrivals: list[int], start: int, service: int, abandon: bool) -> None:
    span = UTCInterval(START, START + timedelta(seconds=20))
    result = run_fifo(
        tuple(PullRequest(str(i), "a", WorkOrigin.HUMAN, t) for i, t in enumerate(arrivals)),
        (Reviewer("r", (span,)),),
        span=span,
        service_seconds=service,
        abandonment=Abandonment(0.5, (2, 7)) if abandon else None,
        measurement=MetricWindow(start, 20, 3, 2),
    )
    assert result.metrics is not None
    for metrics in (result.metrics.all_work, result.metrics.new_ready):
        assert metrics.wip_end == metrics.wip_start + metrics.arrivals - metrics.merges - metrics.abandonments
        assert metrics.reviewed_merges + metrics.unreviewed_merges == metrics.merges
    # The engine's boundary ledger counts open work independently of the per-PR times.
    ledger = [(b.at, b.work_in_progress) for b in result.boundaries]
    area = sum(wip * max(0, until - max(at, start)) for (at, wip), (until, _) in zip(ledger, ledger[1:], strict=False))
    assert result.metrics.all_work.wip_time_average == pytest.approx(area / (20 - start))
    assert result.metrics.all_work.wip_start == next((wip for at, wip in reversed(ledger) if at < start), 0)
    assert result.metrics.all_work.wip_end == result.boundaries[-1].unresolved
    seen = [next((wip for at, wip in reversed(ledger) if at < t), 0) for t in arrivals if start <= t < 20]
    assert result.metrics.all_work.arrival_wip_median.value == (statistics.median(seen) if seen else None)


@pytest.mark.property
@example([12716, 20672, 17346, 25817, 22165, 13543], 18748, 9)
@given(st.lists(st.integers(0, 40_000), min_size=1, max_size=15), st.integers(0, 30_000), st.integers(1, 10))
def test_service_never_exceeds_duty_at_fractional_times(arrivals: list[int], start: int, service: int) -> None:
    span = UTCInterval(START, START + timedelta(seconds=60))
    whole_run, window = (
        run_fifo(
            tuple(PullRequest(str(i), "a", WorkOrigin.HUMAN, t / 1000) for i, t in enumerate(arrivals)),
            (Reviewer("r", (span,)),),
            span=span,
            service_seconds=service,
            loops=RevisionLoops(author_response_seconds=1.3, first_change_probability=0.5),
            measurement=MetricWindow(since, 60, 3, 2),
        )
        for since in (0, start / 1000)
    )
    for result in (whole_run, window):
        assert result.metrics is not None
        measured = result.metrics.review_service
        assert 0 <= measured.repeat_visit_seconds <= measured.consumed_seconds <= measured.duty_seconds
        new, every = result.metrics.new_ready.review_utilization.value, result.metrics.all_work.review_utilization.value
        assert new is not None and every is not None and 0 <= new <= every <= 1
    # The reviewer's own account shows that the bound does not come from cutting off service.
    assert whole_run.metrics is not None
    assert whole_run.metrics.review_service.consumed_seconds == whole_run.reviewers[0].active_seconds

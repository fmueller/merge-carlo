"""Paired execution uses real arrivals and FIFO state, not mocked outcomes."""

import gc
import tracemalloc
from collections.abc import Iterator
from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, time, timedelta
from itertools import islice

import pytest

from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI, TemplateArrival, WeekTemplate
from merge_carlo.simulation.calendars import DutyCalendar, LocalAbsence, WeeklyWindow, materialize_run_bounds
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.engine import Abandonment, FIFOResult, OriginOverride, ReviewBypass, RevisionLoops
from merge_carlo.simulation.merge_queue import MergeQueuePolicy
from merge_carlo.simulation.runner import (
    AssumptionSet,
    Experiment,
    PairedRow,
    PairedRuns,
    RunName,
    Scenario,
    ServiceDistribution,
    active_service_seconds,
    run_experiment,
)

pytestmark = pytest.mark.unit


def experiment(replications: int = 2) -> Experiment:
    return Experiment(
        templates=(
            WeekTemplate(
                date(2026, 9, 7),
                (
                    TemplateArrival(timedelta(hours=23, minutes=59, seconds=50), "a", WorkOrigin.HUMAN),
                    TemplateArrival(timedelta(days=1, seconds=5), "a", WorkOrigin.HUMAN),
                ),
            ),
        ),
        timezone="UTC",
        bounds=materialize_run_bounds(datetime(2026, 9, 8), "UTC", horizon_days=1, warmup_days=1),
        calendars=(
            (
                "duty",
                DutyCalendar(
                    "UTC",
                    (
                        WeeklyWindow("mon", 0, time(0), time(0, 0, 1)),
                        WeeklyWindow("tue", 1, time(0), time(1)),
                    ),
                ),
            ),
        ),
        reviewer_calendars=(("r", "duty"),),
        assumptions=(AssumptionSet("fast", 10), AssumptionSet("slow", 10000)),
        scenarios=(Scenario("bypass", bypass=ReviewBypass(1, 0)), Scenario("load", demand=AdditiveAI(1))),
        root_seed=42,
        replications=replications,
    )


def test_pairs_warmup_and_separate_assumption_summaries() -> None:
    runner = run_experiment(experiment())
    rows = list(runner)
    assert len(rows) == 8
    assert {(r.assumption_id, r.replication, r.scenario_id) for r in rows} == {
        (a, n, s) for a in ("fast", "slow") for n in range(2) for s in ("bypass", "load")
    }
    fast = next(r for r in rows if r.assumption_id == "fast" and r.scenario_id == "bypass")
    assert fast.baseline.merges == 2  # includes carry-in, not a restart at measurement
    assert fast.scenario.merges == 1  # warm-up bypass merge is excluded
    assert fast.merge_delta == -1
    assert fast.trace is None
    assert fast.baseline.metrics is not None
    assert fast.baseline.metrics.all_work.merges == 2
    assert fast.baseline.metrics.new_ready.merges == 1
    assert "exploratory_only" in fast.limitations
    slow = next(r for r in rows if r.assumption_id == "slow" and r.scenario_id == "bypass")
    assert slow.baseline.merges == 0
    assert slow.merge_delta == 1
    assert runner.summaries[("fast", "baseline")].merges == 4
    assert runner.summaries[("slow", "baseline")].merges == 0


def test_reproducibility_and_scenario_order_independence() -> None:
    config = experiment()
    original = list(run_experiment(config))
    assert original == list(run_experiment(config))
    changed = replace(config, scenarios=(Scenario("extra"), *reversed(config.scenarios)))
    assert original == [r for r in run_experiment(changed) if r.scenario_id != "extra"]


def test_partial_stream_is_incomplete_and_baseline_only_runs_once() -> None:
    runner = run_experiment(replace(experiment(), scenarios=()))
    assert runner.comparison_incomplete
    first = next(runner)
    assert first.scenario_id == "baseline"
    assert first.scenario == first.baseline
    assert first.merge_delta == 0
    assert runner.comparison_incomplete
    assert len(list(runner)) == 3
    assert not runner.comparison_incomplete
    assert runner.summaries[("fast", "baseline")].valid_replications == 2
    assert list(runner) == []


def test_measurement_includes_start_but_excludes_end() -> None:
    config = replace(
        experiment(1),
        templates=(
            WeekTemplate(
                date(2026, 9, 7),
                (
                    TemplateArrival(timedelta(days=1), "a", WorkOrigin.HUMAN),
                    TemplateArrival(timedelta(days=1, seconds=5), "a", WorkOrigin.HUMAN),
                ),
            ),
        ),
        assumptions=(AssumptionSet("instant", 10), AssumptionSet("horizon", 10, coordination_seconds=86400)),
        scenarios=(Scenario("bypass", bypass=ReviewBypass(1, 0)),),
    )
    rows = {r.assumption_id: r for r in run_experiment(config)}
    assert rows["instant"].scenario.merges == 2
    assert rows["horizon"].scenario.merges == 0


def test_truncated_baseline_excludes_pair_but_keeps_valid_scenario() -> None:
    config = replace(
        experiment(),
        assumptions=(AssumptionSet("loop", 10, loops=RevisionLoops(first_change_probability=1, max_review_visits=1)),),
    )
    runner = run_experiment(config)
    rows = list(runner)
    bypass = next(r for r in rows if r.scenario_id == "bypass")
    assert bypass.baseline.merges is None
    assert bypass.baseline.engine_truncated
    assert bypass.baseline.metrics is None
    assert bypass.scenario.merges == 1
    assert bypass.merge_delta is None
    assert runner.comparison_incomplete
    assert runner.summaries[("loop", "baseline")].merges is None
    assert runner.summaries[("loop", "baseline")].engine_truncated_count == 2
    assert runner.summaries[("loop", "bypass")].valid_replications == 2


def test_capacity_replacement_and_sampled_diagnostics_preserve_baseline() -> None:
    config = replace(
        experiment(),
        trace_replications=(1,),
        scenarios=(
            Scenario("absent", absences=(("r", (LocalAbsence(datetime(2026, 9, 8), datetime(2026, 9, 9)),)),)),
            Scenario("closed", calendars=(("duty", DutyCalendar("UTC", ())),)),
            Scenario("replacement", demand=ReplacementAI(1)),
        ),
    )
    before = repr(config)
    rows = list(run_experiment(config))
    assert repr(config) == before
    for row in rows:
        assert (row.trace is not None) == (row.replication == 1)
        if row.trace is not None:
            baseline, scenario = row.trace
            assert isinstance(scenario, FIFOResult)
            assert all(p.origin is WorkOrigin.HUMAN for p in baseline.pull_requests)
            if row.scenario_id == "replacement":
                assert all(p.origin is WorkOrigin.AI for p in scenario.pull_requests)
                assert [(p.pr_id, p.ready_at) for p in baseline.pull_requests] == [
                    (p.pr_id, p.ready_at) for p in scenario.pull_requests
                ]
            else:
                assert row.scenario.merges == 0
                assert any("no_eligible_reviewer" in limit for limit in row.limitations)
    with pytest.raises(FrozenInstanceError):
        config.assumptions[0].service_seconds = 1  # type: ignore[misc]


def test_stochastic_forwarding_replays_engine_with_same_keys() -> None:
    from merge_carlo.simulation.arrivals import generate_proposals
    from merge_carlo.simulation.calendars import UTCInterval
    from merge_carlo.simulation.capacity import materialize_reviewers
    from merge_carlo.simulation.engine import run_fifo
    from merge_carlo.simulation.metrics import MetricWindow

    loops = RevisionLoops(3, 11, 0.2, 0.6, 0.3)
    assumption = AssumptionSet("random", 11.4, loops, Abandonment(0.4, (8, 90)), 7, effort_multiplier=1.4)
    config = replace(experiment(6), assumptions=(assumption,), trace_replications=tuple(range(6)))
    span = UTCInterval(config.bounds.warmup_start, config.bounds.observation.end)
    for row in run_experiment(config):
        assert row.trace is not None
        proposals = generate_proposals(
            config.templates, span=span, timezone=config.timezone, root_seed=42, replication=row.replication
        )
        expected = run_fifo(
            proposals.proposals,
            materialize_reviewers(dict(config.calendars), dict(config.reviewer_calendars), span=span),
            span=span,
            service_seconds=16,  # 11.4 x 1.4 = 15.96; rounding 11.4 first would give 17
            loops=assumption.loops,
            abandonment=assumption.abandonment,
            coordination_seconds=7,
            root_seed=42,
            replication=row.replication,
            measurement=MetricWindow(config.bounds.warmup_seconds, span.seconds, 86400, 0),
        )
        assert row.trace[0] == expected


def test_neutral_overrides_reproduce_a_set_without_overrides() -> None:
    loops = RevisionLoops(3, 11, 0.2, 0.6, 0.3)
    plain = AssumptionSet(
        "set", 1, loops, Abandonment(0.4, (8, 90)), service_distribution=ServiceDistribution("lognormal", (10, 0.8))
    )
    neutral = replace(plain, origin_overrides=tuple(OriginOverride(origin, 0.6, 0.3) for origin in WorkOrigin))
    without, with_neutral = (
        list(run_experiment(replace(experiment(6), assumptions=(item,), trace_replications=tuple(range(6)))))
        for item in (plain, neutral)
    )
    assert with_neutral == without


def test_each_origin_keeps_its_own_effort_and_requested_changes() -> None:
    arrivals = tuple(
        TemplateArrival(timedelta(days=1, minutes=10 * index), "a", origin) for index, origin in enumerate(WorkOrigin)
    )
    assumption = AssumptionSet(
        "cohorts",
        2.1,
        effort_multiplier=1.1,
        origin_overrides=(
            OriginOverride(WorkOrigin.UNKNOWN, 1, 0, 10),
            OriginOverride(WorkOrigin.AI, 1, 0, 1.2),
            OriginOverride(WorkOrigin.NON_AI_AUTOMATION, 0, 0, 3),
        ),
    )
    config = replace(
        experiment(1),
        templates=(WeekTemplate(date(2026, 9, 7), arrivals),),
        assumptions=(assumption,),
        scenarios=(),
        trace_replications=(0,),
    )
    (row,) = run_experiment(config)
    assert row.trace is not None
    # 2.1 x 1.1 = 2.31, times 1.2, 3 and 10, each rounded up once; requested changes add a visit.
    assert {p.origin: (p.review_visit_count, p.active_review_seconds) for p in row.trace[0].pull_requests} == {
        WorkOrigin.HUMAN: (1, 3),
        WorkOrigin.AI: (2, 2 * 3),
        WorkOrigin.NON_AI_AUTOMATION: (1, 7),
        WorkOrigin.UNKNOWN: (2, 2 * 24),
    }


def test_assumption_set_rejects_two_overrides_of_one_origin() -> None:
    twice = (OriginOverride(WorkOrigin.AI, 0, 0), OriginOverride(WorkOrigin.AI, 1, 0))
    with pytest.raises(ValueError, match="one override per origin"):
        AssumptionSet("bad", 1, origin_overrides=twice)


def test_stream_memory_is_bounded_by_pair_not_replication_count() -> None:
    def first_set() -> Iterator[PairedRow]:
        """Yield 60 replications of one assumption set, with two rows each."""
        return islice(run_experiment(experiment(60)), 120)

    list(islice(first_set(), 40))  # warm imports and caches before measuring
    live = {}
    gc.collect()
    tracemalloc.start()
    try:
        for index, row in enumerate(first_set(), start=1):
            assert row.trace is None
            if index in (40, 120):
                # Measure live state, not Python's delayed garbage collection.
                gc.collect()
                live[index] = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    # Without a leak, up to 23 kB were measured. Keeping only the proposals of each replication adds over 100 kB.
    assert live[120] < live[40] + 50_000


@pytest.mark.parametrize(
    "field,value",
    [
        ("replications", 0),
        ("replications", -1),
        ("replications", True),
        ("replications", 10_001),
        ("root_seed", -1),
        ("root_seed", True),
        ("fixed_horizon_seconds", True),
        ("assumptions", ()),
        ("assumptions", (AssumptionSet("a", 1), AssumptionSet("a", 2))),
        ("assumptions", tuple(AssumptionSet(str(index), 1) for index in range(1_001))),
        ("scenarios", (Scenario("baseline"),)),
        ("scenarios", (Scenario(""),)),
        ("trace_replications", (-1,)),
        ("trace_replications", (2,)),
        ("trace_replications", (True,)),
        ("trace_replications", (0,) * 1_001),
        ("calendars", (("x", DutyCalendar("UTC", ())), ("x", DutyCalendar("UTC", ())))),
        ("reviewer_calendars", (("r", "duty"), ("r", "duty"))),
        ("reviewer_calendars", tuple((str(index), "duty") for index in range(10_001))),
        ("scenarios", (Scenario("x", calendars=(("d", DutyCalendar("UTC", ())), ("d", DutyCalendar("UTC", ())))),)),
        ("scenarios", (Scenario("x", absences=(("r", ()), ("r", ()))),)),
    ],
)
def test_invalid_experiment(field: str, value: object) -> None:
    # Without arrivals, no value is rejected only because it would make too much work.
    with pytest.raises(ValueError):
        replace(replace(experiment(), templates=()), **{field: value})  # type: ignore[arg-type]


def test_experiment_accepts_a_zero_root_seed() -> None:
    assert replace(experiment(), root_seed=0).root_seed == 0


def test_experiment_bounds_direct_resource_inputs() -> None:
    base = experiment()
    with pytest.raises(ValueError, match="resource limit"):
        replace(base, templates=(WeekTemplate(date(2026, 9, 7), ()),) * 1_001)
    arrivals = (TemplateArrival(timedelta(0), "a", WorkOrigin.HUMAN),)
    week = replace(base, assumptions=base.assumptions[:1], scenarios=(), replications=1)
    replace(week, templates=(WeekTemplate(date(2026, 9, 7), arrivals * 1_000_000),))
    with pytest.raises(ValueError, match="experiment inputs exceed the resource limit"):
        replace(week, templates=(WeekTemplate(date(2026, 9, 7), arrivals * 1_000_001),))
    calendars = tuple((str(index), DutyCalendar("UTC", ())) for index in range(1_001))
    with pytest.raises(ValueError, match="scenario inputs exceed the resource limit"):
        replace(base, scenarios=(Scenario("many", calendars=calendars),))
    with pytest.raises(ValueError, match="resource limit"):
        replace(base, calendars=tuple((str(index), DutyCalendar("UTC", ())) for index in range(1_001)))
    with pytest.raises(ValueError, match="resource limit"):
        replace(base, scenarios=tuple(Scenario(str(index)) for index in range(1_001)))
    pair = PairedRuns(RunName("fast", "load"), RunName("fast", "baseline"))
    with pytest.raises(ValueError, match="resource limit"):
        replace(base, comparisons=(pair,) * 1_001)
    pairs = tuple(PairedRuns(RunName("fast", str(index)), RunName("fast", "baseline")) for index in range(101))
    many = replace(base, scenarios=tuple(Scenario(pair.run.scenario) for pair in pairs), templates=())
    replace(many, replications=10_000, comparisons=pairs[:100])
    with pytest.raises(ValueError, match="comparisons times replications"):
        replace(many, replications=10_000, comparisons=pairs)
    with pytest.raises(ValueError, match="fixed horizon"):
        replace(base, fixed_horizon_seconds=31_536_001)
    with pytest.raises(ValueError, match="estimated simulation work"):
        replace(
            base,
            replications=10_000,
            scenarios=(Scenario("huge", demand=AdditiveAI(1_000)),),
        )
    # (2 baseline + 2 + 2 x 123 scenario arrivals) x 2 weeks x 2 assumption sets x 10,000 is exactly the limit.
    limit = replace(base, replications=10_000, scenarios=(Scenario("load", demand=AdditiveAI(123)),))
    with pytest.raises(ValueError, match="estimated simulation work"):
        replace(limit, scenarios=(Scenario("load", demand=AdditiveAI(124)),))
    with pytest.raises(ValueError, match="experiment horizon"):
        replace(
            base,
            bounds=materialize_run_bounds(datetime(2026, 9, 8), "UTC", horizon_days=2_000, warmup_days=2_000),
        )


@pytest.mark.parametrize("duration", [0, -1, float("nan"), float("inf"), True, False])
def test_invalid_service(duration: float) -> None:
    with pytest.raises(ValueError):
        AssumptionSet("bad", duration)


@pytest.mark.parametrize("delay", [-1, float("nan"), float("inf"), True, False])
def test_invalid_coordination(delay: float) -> None:
    with pytest.raises(ValueError):
        AssumptionSet("bad", 1, coordination_seconds=delay)


@pytest.mark.parametrize(
    ("sample", "multiplier", "origin_factor", "expected"),
    [
        (0.01, 1.0, 1, 1),
        (0.01, 2.0, 1, 1),
        (1.01, 1.0, 1, 2),
        (2.4, 1.5, 1, 4),
        (900.0, 1.1, 1, 990),
        (1e23, 1, 1, 99999999999999991611392),
        (2.1, 1.1, 1.2, 3),  # 2.772; rounding the sample or either product first gives 4
        (700.0, 1.3, 1.1, 1001),  # binary floating point gives slightly more in either order
        (2.4, 1, 1.5, 4),
    ],
)
def test_active_service_composes_factors_then_rounds_up_once(
    sample: float, multiplier: float, origin_factor: float, expected: int
) -> None:
    assert active_service_seconds(sample, multiplier, origin_factor) == expected


@pytest.mark.parametrize(
    ("sample", "multiplier", "origin_factor"),
    [
        (0.0, 1.0, 1.0),
        (-1.0, 1.0, 1.0),
        (1.0, 0.0, 1.0),
        (1.0, -1.0, 1.0),
        (True, 1.0, 1.0),
        (1.0, True, 1.0),
        (float("inf"), 1.0, 1.0),
        (1.0, 1.0, 0.0),
        (1.0, 1.0, True),
        (1e200, 1e100, 1e100),
    ],
)
def test_active_service_rejects_nonpositive_nonfinite_and_boolean_values(
    sample: float, multiplier: float, origin_factor: float
) -> None:
    with pytest.raises(ValueError, match="active service and its factors must be finite and positive"):
        active_service_seconds(sample, multiplier, origin_factor)


@pytest.mark.parametrize("multiplier", [0, -1, float("nan"), float("inf"), True])
def test_invalid_effort_multiplier(multiplier: float) -> None:
    with pytest.raises(ValueError, match="effort multiplier"):
        AssumptionSet("bad", 1, effort_multiplier=multiplier)


@pytest.mark.parametrize(
    ("kind", "parameters"),
    [
        ("constant", ()),
        ("constant", (1.0, 2.0)),
        ("constant", (0.0,)),
        ("constant", (float("inf"),)),
        ("lognormal", (1.0,)),
        ("lognormal", (0.0, 1.0)),
        ("lognormal", (float("inf"), 1.0)),
        ("lognormal", (1.0, -1.0)),
        ("lognormal", (1.0, float("inf"))),
        ("empirical", ()),
        ("empirical", (1.0, 0.0)),
        ("empirical", (1.0, float("inf"))),
        ("other", (1.0,)),
    ],
)
def test_service_distribution_rejects_unusable_parameters(kind: str, parameters: tuple[float, ...]) -> None:
    with pytest.raises(ValueError, match="invalid active-service distribution"):
        ServiceDistribution(kind, parameters)  # type: ignore[arg-type]


def test_service_distribution_samples_the_declared_kind() -> None:
    def draws(distribution: ServiceDistribution) -> list[float]:
        return [distribution.sample(42, 0, f"pr-{index}") for index in range(400)]

    assert set(draws(ServiceDistribution("constant", (90.0,)))) == {90}
    assert set(draws(ServiceDistribution("lognormal", (0.5, 0.0)))) == {1}
    assert set(draws(ServiceDistribution("empirical", (60.0,)))) == {60}
    assert set(draws(ServiceDistribution("empirical", (60.0, 7200.0)))) == {60, 7200}
    # Both factors scale a drawn value: 60 x 1.5 x 1.1.
    drawn = ServiceDistribution("empirical", (60.0,))
    assert drawn.sample(42, 0, "pr", effort_multiplier=1.5, origin_factor=1.1) == 99
    spread = sorted(draws(ServiceDistribution("lognormal", (1000.0, 0.5))))
    # The central 68% of a lognormal lies within a factor exp(0.5) = 1.65 of its median.
    assert 900 < spread[200] < 1100
    assert 1.4 < spread[336] / spread[200] < 1.9


def test_a_queue_that_costs_nothing_shares_every_draw_with_the_run_without_it() -> None:
    config = replace(
        experiment(3),
        assumptions=(
            AssumptionSet(
                "random",
                10,
                RevisionLoops(1, 1, 0.3, 0.3, 0.2),
                service_distribution=ServiceDistribution("lognormal", (10, 0.5)),
            ),
        ),
        scenarios=(Scenario("queue", merge_queue=MergeQueuePolicy((0,))),),
    )
    for row in run_experiment(config):
        assert row.baseline.metrics is not None and row.scenario.metrics is not None
        assert row.scenario.metrics.merge_queue is not None
        assert replace(row.scenario.metrics, merge_queue=None) == row.baseline.metrics

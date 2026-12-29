"""Sequential paired runs; memory is bounded by one pair, not replication count.

These Python contracts carry assumed parameters. Artifact schemas are a separate
layer. No scenario or assumption name enters a
random key: shared proposals map common latent draws through their parameters.
"""

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fractions import Fraction
from types import MappingProxyType
from typing import Literal

from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI, WeekTemplate, generate_proposals
from merge_carlo.simulation.calendars import DutyCalendar, LocalAbsence, RunBounds, UTCInterval
from merge_carlo.simulation.capacity import materialize_reviewers
from merge_carlo.simulation.engine import (
    Abandonment,
    FIFOResult,
    OriginOverride,
    ReviewBypass,
    Reviewer,
    RevisionLoops,
    run_fifo,
)
from merge_carlo.simulation.integration import (
    BatchRunMetrics,
    IntegrationResult,
    IntegrationWorkflow,
    draw_increments,
    run_integration,
)
from merge_carlo.simulation.merge_queue import MergeQueuePolicy
from merge_carlo.simulation.messages import DeclarationError, quoted
from merge_carlo.simulation.metrics import MetricWindow, RunMetrics, WorkUnit
from merge_carlo.simulation.packaging import WorkIncrement
from merge_carlo.simulation.randomness import random_stream

# The model reader shares these three.
MAX_TEMPLATES = 1_000
MAX_ARRIVALS = 1_000_000
MAX_PARAMETER_VALUES = 100_000
_MAX_REPLICATIONS = 10_000
_MAX_TRACE_REPLICATIONS = 1_000
_MAX_CALENDARS = 1_000
_MAX_REVIEWERS = 10_000
_MAX_SCENARIOS = 1_000
_MAX_ASSUMPTIONS = 1_000
_MAX_COMPARISONS = 1_000
_MAX_COMPARED_REPLICATIONS = 1_000_000
_MAX_RUN_SECONDS = 3_650 * 86_400
_MAX_FIXED_HORIZON_SECONDS = 31_536_000
_MAX_SIMULATION_WORK = 10_000_000


def active_service_seconds(sampled_seconds: float, effort_multiplier: float, origin_factor: float) -> int:
    """Compose the shared and origin effort factors, then round active service up once.

    The product uses the decimal values of its inputs, so 900 seconds times 1.1 is 990.
    In binary floating point it is slightly more, which would round up to 991. Factors
    of one round the sample itself, as releases without multipliers did.
    """
    if (
        isinstance(sampled_seconds, bool)
        or isinstance(effort_multiplier, bool)
        or isinstance(origin_factor, bool)
        or not math.isfinite(sampled_seconds * effort_multiplier * origin_factor)
        or sampled_seconds <= 0
        or effort_multiplier <= 0
        or origin_factor <= 0
    ):
        raise ValueError("active service and its factors must be finite and positive")
    if effort_multiplier == origin_factor == 1:
        return max(1, math.ceil(sampled_seconds))
    product = Fraction(str(sampled_seconds)) * Fraction(str(effort_multiplier)) * Fraction(str(origin_factor))
    return max(1, math.ceil(product))


@dataclass(frozen=True, slots=True)
class ServiceDistribution:
    """Assumed active effort sampled once per proposal and replication."""

    kind: Literal["constant", "lognormal", "empirical"]
    parameters: tuple[float, ...]

    def __post_init__(self) -> None:
        if self.kind == "constant" and len(self.parameters) == 1:
            valid = math.isfinite(self.parameters[0]) and self.parameters[0] > 0
        elif self.kind == "lognormal" and len(self.parameters) == 2:
            valid = (
                math.isfinite(self.parameters[0])
                and self.parameters[0] > 0
                and math.isfinite(self.parameters[1])
                and self.parameters[1] >= 0
            )
        elif self.kind == "empirical" and 0 < len(self.parameters) <= MAX_PARAMETER_VALUES:
            valid = all(math.isfinite(value) and value > 0 for value in self.parameters)
        else:
            valid = False
        if not valid:
            raise ValueError(
                "invalid active-service distribution: use finite positive effort and at most 100000 samples"
            )

    @property
    def reference_seconds(self) -> float:
        return float(max(1, math.ceil(self.parameters[0])))

    def sample(
        self,
        root_seed: int,
        replication: int,
        proposal_id: str,
        *,
        effort_multiplier: float = 1,
        origin_factor: float = 1,
    ) -> float:
        if self.kind == "constant":
            return active_service_seconds(self.parameters[0], effort_multiplier, origin_factor)
        stream = random_stream(root_seed, replication, proposal_id, "review-effort")
        if self.kind == "lognormal":
            value = float(stream.lognormal(math.log(self.parameters[0]), self.parameters[1]))
        else:
            value = self.parameters[int(stream.integers(len(self.parameters)))]
        return active_service_seconds(value, effort_multiplier, origin_factor)


@dataclass(frozen=True, slots=True)
class AssumptionSet:
    """Named assumed service and behavior, never observed elapsed review effort.

    Service fields are unscaled; no declared effort multiplier means one.
    An origin without an override uses the shared loops and a factor of one.
    """

    name: str
    service_seconds: float
    loops: RevisionLoops = RevisionLoops()
    abandonment: Abandonment | None = None
    coordination_seconds: float = 0
    service_distribution: ServiceDistribution | None = None
    effort_multiplier: float | None = None
    origin_overrides: tuple[OriginOverride, ...] | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.service_seconds, bool)
            or not math.isfinite(self.service_seconds)
            or self.service_seconds < 1
        ):
            raise ValueError("constant service must be finite and at least one second")
        if (
            isinstance(self.coordination_seconds, bool)
            or not math.isfinite(self.coordination_seconds)
            or self.coordination_seconds < 0
        ):
            raise ValueError("coordination delay must be finite and nonnegative")
        if self.effort_multiplier is not None and (
            isinstance(self.effort_multiplier, bool)
            or not math.isfinite(self.effort_multiplier)
            or self.effort_multiplier <= 0
        ):
            raise ValueError("effort multiplier must be finite and positive")
        origins = [override.origin for override in self.origin_overrides or ()]
        if len(set(origins)) != len(origins):
            raise ValueError("an assumption set allows only one override per origin")


@dataclass(frozen=True, slots=True)
class Scenario:
    """Closed intervention fields; baseline is implicit and cannot be overridden.

    With an integration workflow, arrivals become increments that integrate in batches. The
    workflow then holds the gate and any review bypass, not the fields for pull requests.
    """

    name: str
    demand: AdditiveAI | ReplacementAI | None = None
    calendars: tuple[tuple[str, DutyCalendar], ...] = ()
    absences: tuple[tuple[str, tuple[LocalAbsence, ...]], ...] = ()
    bypass: ReviewBypass | None = None
    merge_queue: MergeQueuePolicy | None = None
    integration: IntegrationWorkflow | None = None


@dataclass(frozen=True, slots=True, order=True)
class RunName:
    """One simulated run: a scenario, or `baseline`, under one assumption set."""

    assumption: str
    scenario: str


@dataclass(frozen=True, slots=True, order=True)
class PairedRuns:
    """A comparison: `run` minus `compared_with`, replication by replication."""

    run: RunName
    compared_with: RunName


def _unique(names: tuple[str, ...]) -> None:
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError("names must be nonempty and unique")


@dataclass(frozen=True, slots=True)
class Experiment:
    templates: tuple[WeekTemplate, ...]
    timezone: str
    bounds: RunBounds
    calendars: tuple[tuple[str, DutyCalendar], ...]
    reviewer_calendars: tuple[tuple[str, str], ...]
    assumptions: tuple[AssumptionSet, ...]
    scenarios: tuple[Scenario, ...]
    root_seed: int
    replications: int
    trace_replications: tuple[int, ...] = ()
    fixed_horizon_seconds: float = 86400
    backlog_threshold: int = 0
    # Empty compares each scenario with the baseline of its own assumption set.
    comparisons: tuple[PairedRuns, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.fixed_horizon_seconds, bool)
            or not math.isfinite(self.fixed_horizon_seconds)
            or not 0 < self.fixed_horizon_seconds <= _MAX_FIXED_HORIZON_SECONDS
        ):
            raise ValueError("fixed horizon must be finite and between zero and one year")
        if self.bounds.warmup_seconds + self.bounds.observation.seconds > _MAX_RUN_SECONDS:
            raise DeclarationError("experiment horizon exceeds the resource limit", "scenarios")
        MetricWindow(0, self.bounds.observation.seconds, self.fixed_horizon_seconds, self.backlog_threshold)
        if type(self.root_seed) is not int or self.root_seed < 0:
            raise ValueError("root seed must be a nonnegative integer")
        if type(self.replications) is not int or not 1 <= self.replications <= _MAX_REPLICATIONS:
            raise ValueError("replications must be a positive integer between one and 10000")
        if (
            len(self.templates) > MAX_TEMPLATES
            or sum(len(template.arrivals) for template in self.templates) > MAX_ARRIVALS
        ):
            raise ValueError("experiment inputs exceed the resource limit")
        if not self.assumptions or len(self.assumptions) > _MAX_ASSUMPTIONS:
            raise ValueError("at least one assumption set is required")
        if self.bounds.warmup_start.utcoffset() != self.bounds.observation.start.utcoffset():
            raise ValueError("warm-up start must be UTC")
        if self.bounds.warmup_seconds < 0:
            raise ValueError("warm-up must precede measurement")
        _unique(tuple(a.name for a in self.assumptions))
        _unique(("baseline", *(s.name for s in self.scenarios)))
        self._check_comparisons()
        if (
            len(self.calendars) > _MAX_CALENDARS
            or len(self.reviewer_calendars) > _MAX_REVIEWERS
            or len(self.scenarios) > _MAX_SCENARIOS
        ):
            raise ValueError("experiment inputs exceed the resource limit")
        for entries in (self.calendars, self.reviewer_calendars):
            _unique(tuple(name for name, _ in entries))
        for scenario in self.scenarios:
            if len(scenario.calendars) > _MAX_CALENDARS or len(scenario.absences) > _MAX_REVIEWERS:
                raise ValueError("scenario inputs exceed the resource limit")
            _unique(tuple(name for name, _ in scenario.calendars))
            _unique(tuple(name for name, _ in scenario.absences))
            if scenario.integration is not None:
                self._check_integration(scenario, scenario.integration)
        if len(self.trace_replications) > _MAX_TRACE_REPLICATIONS or any(
            type(n) is not int or not 0 <= n < self.replications for n in self.trace_replications
        ):
            raise ValueError("trace replication indexes must be within the experiment")
        max_arrivals_per_week = max((len(template.arrivals) for template in self.templates), default=0)
        weeks = math.ceil((self.bounds.warmup_seconds + self.bounds.observation.seconds) / (7 * 86_400)) + 1
        scenario_arrivals = [float(max_arrivals_per_week)]
        for scenario in self.scenarios:
            arrivals = float(max_arrivals_per_week)
            if isinstance(scenario.demand, AdditiveAI):
                arrivals += math.ceil(scenario.demand.fraction * max_arrivals_per_week)
            scenario_arrivals.append(arrivals)
        estimated_work = sum(scenario_arrivals) * weeks * len(self.assumptions) * self.replications
        if estimated_work > _MAX_SIMULATION_WORK:
            raise ValueError("estimated simulation work exceeds the resource limit")

    def check_duty(self) -> None:
        """Reject a duty time that does not exist or is ambiguous before anything runs.

        It is not part of construction, because held-out validation reads only the duty outside this run.
        """
        span = UTCInterval(self.bounds.warmup_start, self.bounds.observation.end)
        self.reviewers(Scenario("baseline"), span)
        for scenario in self.scenarios:
            if scenario.calendars or scenario.absences:
                try:
                    self.reviewers(scenario, span)
                except ValueError as exc:
                    raise DeclarationError(f"scenario {quoted(scenario.name)}: {exc}", "scenarios") from None

    def reviewers(self, scenario: Scenario, span: UTCInterval) -> tuple[Reviewer, ...]:
        return materialize_reviewers(
            dict(self.calendars),
            dict(self.reviewer_calendars),
            span=span,
            overrides=dict(scenario.calendars),
            absences=dict(scenario.absences),
        )

    def _check_integration(self, scenario: Scenario, workflow: IntegrationWorkflow) -> None:
        """Reject what batches do not model, because ignoring it would change the question without notice."""
        if workflow.pipeline is not None and workflow.pipeline.calendar is not None:
            # A calendar time that does not exist or is ambiguous must fail before anything runs.
            try:
                workflow.pipeline.calendar.materialize(
                    UTCInterval(self.bounds.warmup_start, self.bounds.observation.end)
                )
            except (ValueError, OverflowError) as exc:
                raise DeclarationError(
                    f"pipeline calendar of scenario {quoted(scenario.name)}: {exc}", "scenarios"
                ) from None
        if scenario.bypass is not None or scenario.merge_queue is not None:
            raise DeclarationError(
                f"scenario {quoted(scenario.name)} declares a bypass or merge queue outside its integration workflow",
                "scenarios",
            )
        for item in self.assumptions:
            shared = (item.loops.first_change_probability, item.loops.repeat_change_probability)
            for unsupported, name in (
                (item.coordination_seconds != 0, "coordination_seconds"),
                (
                    any(
                        override != OriginOverride(override.origin, *shared) for override in item.origin_overrides or ()
                    ),
                    "origin_overrides",
                ),
            ):
                if unsupported:
                    raise DeclarationError(
                        f"assumption set {quoted(item.name)} uses {name}, which is not supported with the integration "
                        f"policy of scenario {quoted(scenario.name)}; "
                        "simulate that scenario with sets that leave it out",
                        "scenarios",
                        "assumptions",
                    )

    def _check_comparisons(self) -> None:
        if len(self.comparisons) > _MAX_COMPARISONS:
            raise ValueError("comparisons exceed the resource limit")
        if len(self.comparisons) * self.replications > _MAX_COMPARED_REPLICATIONS:
            raise DeclarationError(
                f"comparisons times replications exceed the resource limit of {_MAX_COMPARED_REPLICATIONS}",
                "scenarios",
            )
        sets = {assumption.name for assumption in self.assumptions}
        scenarios = {"baseline", *(scenario.name for scenario in self.scenarios)}
        seen: set[PairedRuns] = set()
        for pair in self.comparisons:
            for side in (pair.run, pair.compared_with):
                if side.assumption not in sets:
                    raise DeclarationError(
                        f"comparison names unknown assumption set {quoted(side.assumption)}", "scenarios"
                    )
                if side.scenario not in scenarios:
                    raise DeclarationError(f"comparison names unknown scenario {quoted(side.scenario)}", "scenarios")
            run, other = (
                f"({quoted(side.assumption)}, {quoted(side.scenario)})" for side in (pair.run, pair.compared_with)
            )
            if pair.run == pair.compared_with:
                raise DeclarationError(f"comparison compares {run} with itself", "scenarios")
            if pair in seen:
                raise DeclarationError(f"the comparison of {run} with {other} is declared more than once", "scenarios")
            seen.add(pair)


@dataclass(frozen=True, slots=True)
class RunCounts:
    """Measurement-window merge count; a truncated run has no usable outcome.

    A run with an integration policy merges no single pull requests: it has `batch_metrics` only. One that
    reached the deployment limit is usable, and lacks only the measures of its pipeline.
    """

    merges: int | None
    engine_truncated: bool
    metrics: RunMetrics | None = None
    batch_metrics: BatchRunMetrics | None = None


@dataclass(frozen=True, slots=True)
class CountSummary:
    """Streaming count diagnostic, not a pooled latency distribution or ranking."""

    valid_replications: int = 0
    engine_truncated_count: int = 0
    # Valid replications that reached the deployment limit.
    deployment_limit_count: int = 0
    merges: int | None = None
    unit: WorkUnit = "pull_request"


@dataclass(frozen=True, slots=True)
class PairedRow:
    assumption_id: str
    replication: int
    scenario_id: str
    baseline: RunCounts
    scenario: RunCounts
    merge_delta: int | None
    limitations: tuple[str, ...]
    trace: tuple[FIFOResult, FIFOResult | IntegrationResult] | None


class ExperimentRun(Iterator[PairedRow]):
    """One-shot stream. Summaries describe only consumed rows, keyed by assumption.

    Consume to exhaustion before interpreting completeness. A baseline-only
    experiment emits a baseline self-pair. Consumers may persist rows immediately;
    retaining them (especially sampled diagnostics) is the consumer's choice.
    """

    def __init__(self, experiment: Experiment) -> None:
        self._summaries: dict[tuple[str, str], CountSummary] = {}
        self._exhausted = False
        self._rows = self._iterate(experiment)

    @property
    def summaries(self) -> Mapping[tuple[str, str], CountSummary]:
        return MappingProxyType(self._summaries)

    @property
    def comparison_incomplete(self) -> bool:
        return not self._exhausted or any(
            s.engine_truncated_count or s.deployment_limit_count for s in self._summaries.values()
        )

    def __next__(self) -> PairedRow:
        return next(self._rows)

    def _record(self, key: tuple[str, str], counts: RunCounts, unit: WorkUnit) -> None:
        old = self._summaries.get(key, CountSummary())
        self._summaries[key] = CountSummary(
            old.valid_replications + (not counts.engine_truncated),
            old.engine_truncated_count + counts.engine_truncated,
            old.deployment_limit_count
            + (counts.batch_metrics is not None and counts.batch_metrics.deployment_limit_reached),
            old.merges if counts.merges is None else (old.merges or 0) + counts.merges,
            unit,
        )

    def _iterate(self, experiment: Experiment) -> Iterator[PairedRow]:
        span = UTCInterval(experiment.bounds.warmup_start, experiment.bounds.observation.end)
        scenarios = sorted(experiment.scenarios, key=lambda s: s.name)
        baseline = Scenario("baseline")

        # The increments of one replication by demand, so that every integration scenario packages the same ones.
        drawn: dict[AdditiveAI | ReplacementAI | None, tuple[WorkIncrement, ...]] = {}
        window = MetricWindow(
            experiment.bounds.warmup_seconds,
            span.seconds,
            experiment.fixed_horizon_seconds,
            experiment.backlog_threshold,
        )

        def simulate(
            scenario: Scenario, assumption: AssumptionSet, replication: int
        ) -> tuple[FIFOResult | IntegrationResult, RunCounts, tuple[str, ...]]:
            schedule = generate_proposals(
                experiment.templates,
                span=span,
                timezone=experiment.timezone,
                root_seed=experiment.root_seed,
                replication=replication,
                scenario=scenario.demand,
            )
            reviewers = experiment.reviewers(scenario, span)
            multiplier = 1 if assumption.effort_multiplier is None else assumption.effort_multiplier
            overrides = {override.origin: override for override in assumption.origin_overrides or ()}
            factors = {origin: override.effort_factor for origin, override in overrides.items()}
            distribution = assumption.service_distribution or ServiceDistribution(
                "constant", (assumption.service_seconds,)
            )
            try:
                service = {}
                for proposal in schedule.proposals:
                    draw = (experiment.root_seed, replication, proposal.pr_id)
                    try:
                        service[proposal.pr_id] = distribution.sample(
                            *draw, effort_multiplier=multiplier, origin_factor=factors.get(proposal.origin, 1)
                        )
                    except ValueError as exc:
                        # raises without the factor too, unless the factor is the cause
                        distribution.sample(*draw, effort_multiplier=multiplier)
                        raise ValueError(f"effort_factor of origin {proposal.origin}: {exc}") from None
                if scenario.integration is not None:
                    if scenario.demand not in drawn:
                        drawn[scenario.demand] = draw_increments(
                            schedule.proposals,
                            assumption.abandonment,
                            root_seed=experiment.root_seed,
                            replication=replication,
                        )
                    batches = run_integration(
                        drawn[scenario.demand],
                        reviewers,
                        span=span,
                        workflow=scenario.integration,
                        service_seconds=service,
                        loops=assumption.loops,
                        root_seed=experiment.root_seed,
                        replication=replication,
                        measurement=window,
                    )
                    return (
                        batches,
                        RunCounts(None, batches.engine_truncated, batch_metrics=batches.metrics),
                        schedule.limitations + batches.limitations,
                    )
                result = run_fifo(
                    schedule.proposals,
                    reviewers,
                    span=span,
                    service_seconds=service,
                    loops=assumption.loops,
                    origin_overrides=overrides,
                    abandonment=assumption.abandonment,
                    bypass=scenario.bypass,
                    coordination_seconds=assumption.coordination_seconds,
                    root_seed=experiment.root_seed,
                    replication=replication,
                    measurement=window,
                    merge_queue=scenario.merge_queue,
                )
            except (ValueError, OverflowError) as exc:
                raise DeclarationError(f"assumption set {quoted(assumption.name)}: {exc}", "assumptions") from None
            counts = RunCounts(
                result.metrics.all_work.merges if result.metrics is not None else None,
                result.engine_truncated,
                result.metrics,
            )
            return result, counts, schedule.limitations + result.limitations

        for assumption in sorted(experiment.assumptions, key=lambda a: a.name):
            for replication in range(experiment.replications):
                drawn.clear()
                baseline_result, baseline_counts, baseline_limits = simulate(baseline, assumption, replication)
                assert isinstance(baseline_result, FIFOResult)
                self._record((assumption.name, "baseline"), baseline_counts, "pull_request")
                for scenario in scenarios or [baseline]:
                    result: FIFOResult | IntegrationResult
                    if scenario is baseline:
                        result, counts, limits = baseline_result, baseline_counts, baseline_limits
                    else:
                        result, counts, limits = simulate(scenario, assumption, replication)
                        self._record(
                            (assumption.name, scenario.name),
                            counts,
                            "pull_request" if scenario.integration is None else "batch",
                        )
                    yield PairedRow(
                        assumption.name,
                        replication,
                        scenario.name,
                        baseline_counts,
                        counts,
                        None
                        if baseline_counts.merges is None or counts.merges is None
                        else counts.merges - baseline_counts.merges,
                        tuple(sorted(set(baseline_limits + limits))),
                        (baseline_result, result) if replication in experiment.trace_replications else None,
                    )
        self._exhausted = True


def run_experiment(experiment: Experiment) -> ExperimentRun:
    """Create a lazy stream; no file IO, network, global generator or workers."""
    return ExperimentRun(experiment)

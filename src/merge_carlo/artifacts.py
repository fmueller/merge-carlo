"""Stream experiment artifacts into a staged, versioned local directory."""

import csv
import hashlib
import json
import os
import platform
import shutil
import tempfile
from array import array
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, fields
from functools import cache
from importlib.metadata import version
from itertools import groupby
from pathlib import Path
from typing import Literal, TextIO

from pydantic import TypeAdapter

from merge_carlo import __version__
from merge_carlo.reporting import (
    COMPARED_MEASURES,
    DEPLOYMENT_LIMIT_REACHED,
    DEPLOYMENT_LIMITS_NOT_MODELED,
    FRICTION_CURVE_EXTRAPOLATED,
    MERGES_PER_ADDED_ARRIVAL,
    MODEL_EFFORT_REPLACED,
    ONLY_DECLARED_COMPARISONS,
    REMEDIATION_NOT_MODELED,
    TRUNK_BREAKAGE_NOT_MODELED,
    BoundedPackagingSettings,
    Comparison,
    CurveUse,
    FrictionSettings,
    FrictionValue,
    IntegrationSettings,
    MergeQueueSettings,
    OriginAssumptions,
    PipelineSettings,
    Probability,
    ReplicationCount,
    ReviewBypassSettings,
    RunIdentity,
    Summary,
    SummaryRow,
    check_summary_size,
    json_values,
    render_report,
    wilson,
    write_report,
)
from merge_carlo.reporting import Evidence as Evidence
from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI
from merge_carlo.simulation.engine import FIFOResult
from merge_carlo.simulation.friction import Conflicts, FlakyVerification, Friction, FrictionMetrics, ResponseCurve
from merge_carlo.simulation.integration import (
    QUEUE_OUTCOME_SOURCES,
    IntegrationMetrics,
    PostIntegrationReviewMetrics,
)
from merge_carlo.simulation.messages import quoted
from merge_carlo.simulation.metrics import (
    HorizonShare,
    MergeQueueMetrics,
    Metric,
    MetricDictionary,
    MetricSummary,
    ReviewService,
    WorkUnit,
    summarize_metrics,
)
from merge_carlo.simulation.packaging import BoundedPackaging
from merge_carlo.simulation.pipeline import PipelineMetrics, PipelinePolicy
from merge_carlo.simulation.runner import Experiment, PairedRuns, RunCounts, RunName, Scenario, run_experiment

# Reasons that hold for a whole run. They come before what the other run of a pair lacks, so a measure has at most
# one reason besides the two limits, as _summary_bound assumes.
_RUN_REASONS = (
    "engine_truncated",
    DEPLOYMENT_LIMIT_REACHED,
    "no_merge_queue",
    "not_a_pull_request_run",
    "no_integration_policy",
    "no_declared_conflicts",
    "no_pull_request_branch",
    "no_pipeline",
)
# "When the model version changes" in docs/artifacts.md says when to raise this.
MODEL_VERSION = "fifo-v0.1"
# Without tzdata: "Time-zone rules are not recorded" in docs/artifacts.md says why.
DEPENDENCY_NAMES = ("numpy", "simpy", "pydantic", "httpx", "pyyaml", "typer")
# Every release so far has published these nine files. If that changes, overwrite must still accept this set.
_BUNDLE = frozenset(
    (
        "manifest.json",
        "model-card.json",
        "paired-deltas.jsonl",
        "replications.jsonl",
        "report.md",
        "resolved-scenarios.json",
        "summary.csv",
        "summary.json",
        "traces.jsonl",
    )
)
# Built on first use, because building one costs far more than using it and slows down the import.
_adapter = cache(TypeAdapter)


@dataclass(frozen=True, slots=True)
class ArtifactLineage:
    """Upstream model and dataset identity carried into experiment artifacts."""

    dataset_content_hash: str
    model_content_hash: str
    model_version: str
    parameter_provenance: dict[str, str]
    readiness_policy: str
    evidence_status: str

    def __post_init__(self) -> None:
        for name, value in (("dataset", self.dataset_content_hash), ("model", self.model_content_hash)):
            if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
                raise ValueError(f"invalid {name} content hash")
        if not self.model_version or not self.readiness_policy or not self.evidence_status:
            raise ValueError("artifact lineage metadata must not be empty")

    def as_dict(self) -> dict[str, object]:
        return {
            "dataset_content_hash": self.dataset_content_hash,
            "model_content_hash": self.model_content_hash,
            "model_version": self.model_version,
            "parameter_provenance": dict(sorted(self.parameter_provenance.items())),
            "readiness_policy": self.readiness_policy,
            "evidence_status": self.evidence_status,
        }


class _Samples:
    """The measures of one run or comparison, by replication.

    A value takes 9 bytes here and 56 to 80 as a `Metric`, and the summary needs those of all replications.
    """

    def __init__(self) -> None:
        # The position of each measure within a replication.
        self.measures: dict[str, int] = {}
        # Doubles are exact for every measure: the integers are counts far below 2**53.
        self._numbers = array("d")
        # What each number is: 0 a float, 1 an integer, and 2 + n no value, for the reason at index n.
        self._kinds = bytearray()
        self._reasons: list[str | None] = []

    def add(self, replication: Mapping[str, Metric]) -> None:
        """Append the next replication, which has the same measures as the first."""
        if not self.measures:
            self.measures = {measure: position for position, measure in enumerate(replication)}
        for measure in self.measures:
            sample = replication[measure]
            if sample.value is None:
                if sample.reason not in self._reasons:
                    self._reasons.append(sample.reason)
                self._numbers.append(0)
                self._kinds.append(2 + self._reasons.index(sample.reason))
            else:
                self._numbers.append(sample.value)
                self._kinds.append(isinstance(sample.value, int))

    def at(self, measure: str, replication: int) -> Metric:
        index = replication * len(self.measures) + self.measures[measure]
        kind = self._kinds[index]
        if kind >= 2:
            return Metric(None, self._reasons[kind - 2])
        number = self._numbers[index]
        return Metric(int(number) if kind else number)

    def of(self, measure: str) -> list[Metric]:
        return [self.at(measure, replication) for replication in range(len(self._kinds) // len(self.measures))]


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n"


def _write(path: Path, value: object) -> None:
    path.write_text(_json(value), encoding="utf-8")


def _line(stream: TextIO, value: object) -> None:
    stream.write(_json(value))


def spreadsheet(value: str) -> str:
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value


def _metrics(dictionary: MetricDictionary | None, missing: str) -> dict[str, Metric]:
    values: dict[str, Metric] = {}
    for field in fields(MetricDictionary):
        value = getattr(dictionary, field.name) if dictionary is not None else None
        if isinstance(value, HorizonShare):
            values[field.name] = value.share
            for count in ("total", "eligible", "excluded"):
                values[f"{field.name}.{count}"] = Metric(getattr(value, count))
        elif isinstance(value, Metric):
            values[field.name] = value
        else:
            values[field.name] = Metric(value, missing if dictionary is None else None)
            if dictionary is None and field.name in ("reviewed", "merged"):
                for count in ("total", "eligible", "excluded"):
                    values[f"{field.name}.{count}"] = Metric(None, missing)
    return values


def _integrated(measure: Metric) -> Metric:
    """Name the sample of a measure of merged pull requests as increments."""
    return Metric(None, "no_integrated_increments") if measure.value is None else measure


def _as_increments(work: MetricDictionary) -> dict[str, Metric | float]:
    """Read pull requests as the work increments they are, so that they compare with batches of the same work."""
    return {
        "open_increments_start": work.wip_start,
        "ready_increments": work.arrivals,
        "integrated_increments": work.merges,
        "abandoned_increments": work.abandonments,
        "open_increments_end": work.wip_end,
        "ready_to_integration_median": _integrated(work.ready_to_merge_median),
        "ready_to_integration_p95": _integrated(work.ready_to_merge_p95),
    }


def _run_metrics(counts: RunCounts) -> dict[str, Metric]:
    """Name every saved measure of one run; a truncated run has none of them."""
    metrics, batches = counts.metrics, counts.batch_metrics
    truncated = "engine_truncated" if counts.engine_truncated else None
    undeployed = DEPLOYMENT_LIMIT_REACHED if batches is not None and batches.deployment_limit_reached else "no_pipeline"
    values = {
        f"{level}.{name}": sample
        for level in ("all_work", "new_ready")
        for name, sample in _metrics(
            None if metrics is None else getattr(metrics, level), truncated or "not_a_pull_request_run"
        ).items()
    }
    measured: dict[str, dict[str, Metric | float]] = {
        "review_service": {},
        "merge_queue": {},
        "integration": {},
        "friction": {},
        "post_integration_review": {},
        "pipeline": {},
    }
    if metrics is not None:
        measured["review_service"] = _fields(metrics.review_service)
        measured["integration"] = _as_increments(metrics.all_work)
        attempts = metrics.all_work.verification_attempts_per_merge
        measured["friction"] = {"attempts_per_integrated_increment": _integrated(attempts)}
        if metrics.merge_queue is not None:
            measured["merge_queue"] = _fields(metrics.merge_queue)
    if batches is not None:
        service = batches.review_service
        measured["review_service"] = _fields(service)
        measured["integration"] = _fields(batches.integration)
        measured["friction"] = _fields(batches.friction)
        if batches.post_integration_review is not None:
            measured["post_integration_review"] = _fields(batches.post_integration_review)
        if batches.pipeline is not None:
            measured["pipeline"] = _fields(batches.pipeline)
        if batches.merge_queue is not None:
            measured["merge_queue"] = _fields(batches.merge_queue)
        # Utilization describes the reviewers, not the pull requests, so it means the same for batches.
        values["all_work.review_utilization"] = (
            Metric(service.consumed_seconds / service.duty_seconds)
            if service.duty_seconds
            else Metric(None, "no_declared_review_capacity")
        )
    for group, contract, missing in (
        ("review_service", ReviewService, truncated),
        ("merge_queue", MergeQueueMetrics, truncated or "no_merge_queue"),
        ("integration", IntegrationMetrics, truncated or "no_integration_policy"),
        ("friction", FrictionMetrics, truncated or "no_integration_policy"),
        ("post_integration_review", PostIntegrationReviewMetrics, truncated or "no_post_integration_review"),
        ("pipeline", PipelineMetrics, truncated or undeployed),
    ):
        for field in fields(contract):
            value = measured[group].get(field.name, Metric(None, missing))
            values[f"{group}.{field.name}"] = value if isinstance(value, Metric) else Metric(value)
    return values


def _fields(
    measures: ReviewService
    | MergeQueueMetrics
    | IntegrationMetrics
    | FrictionMetrics
    | PostIntegrationReviewMetrics
    | PipelineMetrics,
) -> dict[str, Metric | float]:
    return {field.name: getattr(measures, field.name) for field in fields(measures)}


def _paired_runs(experiment: Experiment) -> list[PairedRuns]:
    if experiment.comparisons:
        return sorted(experiment.comparisons)
    # Without scenarios, the baseline is paired with itself, as in the runner.
    scenarios = sorted(scenario.name for scenario in experiment.scenarios) or ["baseline"]
    return [
        PairedRuns(RunName(assumption, scenario), RunName(assumption, "baseline"))
        for assumption in sorted(item.name for item in experiment.assumptions)
        for scenario in scenarios
    ]


def _same_unit(measure: str, units: tuple[WorkUnit, WorkUnit], *, queued: bool) -> bool:
    """Whether a measure means the same in both runs of a pair. `queued` says that both have a merge queue."""
    if COMPARED_MEASURES.get(measure, "count") == "count" and units[0] != units[1]:
        return False
    if queued and measure.startswith("merge_queue."):
        # An entry is a batch, and batches of different size are different units.
        return "batch" not in units
    if queued and measure == "friction.attempts_per_integrated_increment":
        # The queue's builds count for a batch, but not for a pull request.
        return units[0] == units[1]
    return True


def _differences(run: list[Metric], other: list[Metric], *, comparable: bool) -> list[Metric]:
    """Subtract matching replications, keeping the reason when either side has no value."""
    if not comparable:
        return [Metric(None, "different_units") for _ in run]
    deltas = []
    for first, second in zip(run, other, strict=True):
        if first.value is None or second.value is None:
            reasons = (first.reason, second.reason)
            common = next((reason for reason in _RUN_REASONS if reason in reasons), None)
            deltas.append(Metric(None, common or first.reason or second.reason))
        else:
            deltas.append(Metric(first.value - second.value))
    return deltas


def _reasons(samples: list[Metric]) -> dict[str, int]:
    return dict(Counter(sample.reason for sample in samples if sample.reason is not None))


def _relative(absolute: Metric, other: Metric) -> Metric:
    if absolute.value is None or other.value is None:
        return absolute
    return Metric(absolute.value / other.value) if other.value else Metric(None, "zero_baseline")


def _only_demand_added(experiment: Experiment, pair: PairedRuns) -> bool:
    """Whether the sides share every assumption and input except additive demand."""
    scenarios = {scenario.name: scenario for scenario in (Scenario("baseline"), *experiment.scenarios)}
    run, other = (scenarios[side.scenario] for side in (pair.run, pair.compared_with))

    def capacity(scenario: Scenario) -> tuple[object, ...]:
        # A scenario may repeat the calendar it would use anyway.
        return {**dict(experiment.calendars), **dict(scenario.calendars)}, dict(scenario.absences), scenario.bypass

    return (
        pair.run.assumption == pair.compared_with.assumption
        and not any(isinstance(scenario.demand, ReplacementAI) for scenario in (run, other))
        and capacity(run) == capacity(other)
        and run.merge_queue == other.merge_queue
    )


def _per_added_arrival(merges: Metric, arrivals: Metric, *, matched: bool) -> Metric:
    if merges.value is None or arrivals.value is None:
        return merges
    if arrivals.value <= 0:
        return Metric(None, "no_added_arrivals")
    return Metric(merges.value / arrivals.value) if matched else Metric(None, "unmatched_runs")


def _origin_assumptions(experiment: Experiment) -> list[OriginAssumptions]:
    """List the values that differ from the shared ones; a neutral override changes nothing."""
    found = []
    for item in sorted(experiment.assumptions, key=lambda item: item.name):
        shared = {
            "effort_factor": 1,
            "first_change_probability": item.loops.first_change_probability,
            "repeat_change_probability": item.loops.repeat_change_probability,
        }
        for override in item.origin_overrides or ():
            changed = {name: getattr(override, name) for name in shared if getattr(override, name) != shared[name]}
            if changed:
                found.append(OriginAssumptions(assumption=item.name, origin=override.origin, **changed))
    return found


def _merge_queues(experiment: Experiment) -> list[MergeQueueSettings]:
    return [
        MergeQueueSettings(
            scenario=scenario.name,
            isolation=policy.isolation,
            max_group_size=policy.max_group_size,
            max_concurrent_builds=policy.max_concurrent_builds,
            build_durations_vary=len(set(policy.build_seconds)) > 1,
        )
        for scenario in sorted(experiment.scenarios, key=lambda scenario: scenario.name)
        if (policy := scenario.integration.merge_queue if scenario.integration else scenario.merge_queue) is not None
    ]


def _pipeline(policy: PipelinePolicy) -> PipelineSettings:
    return PipelineSettings(
        trigger=policy.trigger,
        cadence_seconds=policy.cadence_seconds,
        weekly_times=None if policy.calendar is None else len(policy.calendar.times),
        timezone=None if policy.calendar is None else policy.calendar.timezone,
        shortest_attempt_seconds=min(policy.duration_seconds),
        longest_attempt_seconds=max(policy.duration_seconds),
        increment_failure_probability=policy.increment_failure_probability,
        flake_probability=policy.flake_probability,
        max_run_attempts=policy.max_run_attempts,
        fix_forward_seconds=policy.fix_forward_seconds,
    )


def _friction(friction: Friction) -> FrictionSettings:
    def value(declared: float | tuple[float, ...] | ResponseCurve) -> FrictionValue:
        if isinstance(declared, ResponseCurve):
            values = [point.value for point in declared.points]
            return FrictionValue(
                smallest=min(values),
                largest=max(values),
                curve_input=declared.input,
                curve_start=declared.points[0].at,
                curve_end=declared.points[-1].at,
                fitted=declared.fit is not None,
            )
        values = list(declared) if isinstance(declared, tuple) else [declared]
        return FrictionValue(smallest=min(values), largest=max(values))

    retries, conflicts = friction.retries, friction.conflicts
    return FrictionSettings(
        flake_probability=None if retries is None else value(retries.flake_probability),
        max_attempts=None if retries is None else retries.max_attempts,
        conflict_probability=None if conflicts is None else value(conflicts.probability),
        conflict_delay_seconds=None
        if conflicts is None or conflicts.delay_seconds is None
        else value(conflicts.delay_seconds),
    )


def _integration_policies(experiment: Experiment) -> list[IntegrationSettings]:
    """List the limits that packaging draws from, after the declared maximums."""
    found = []
    for scenario in sorted(experiment.scenarios, key=lambda scenario: scenario.name):
        if (workflow := scenario.integration) is None:
            continue
        rule = workflow.packaging
        packaging = None
        if isinstance(rule, BoundedPackaging):
            packaging = BoundedPackagingSettings(
                smallest_batch_size=min(*rule.batch_sizes, rule.max_batch_size),
                largest_batch_size=min(max(rule.batch_sizes), rule.max_batch_size),
                max_batch_size=rule.max_batch_size,
                smallest_batch_age_seconds=min(*rule.batch_age_seconds, rule.max_batch_age_seconds),
                largest_batch_age_seconds=min(max(rule.batch_age_seconds), rule.max_batch_age_seconds),
                max_batch_age_seconds=rule.max_batch_age_seconds,
                cadence_seconds=rule.cadence_seconds,
            )
        found.append(
            IntegrationSettings(
                scenario=scenario.name,
                policy=workflow.policy,
                gate=workflow.gate,
                review=workflow.review,
                packaging=packaging,
                bypass=None
                if workflow.bypass is None
                else ReviewBypassSettings(
                    eligible_fraction=workflow.bypass.eligible_fraction, audit_fraction=workflow.bypass.audit_fraction
                ),
                pipeline=None if workflow.pipeline is None else _pipeline(workflow.pipeline),
                friction=None if workflow.friction is None else _friction(workflow.friction),
            )
        )
    return found


def _curved(experiment: Experiment) -> list[str]:
    """Name the scenarios with a response curve."""
    return [
        scenario.name
        for scenario in experiment.scenarios
        if scenario.integration is not None
        and scenario.integration.friction is not None
        and scenario.integration.friction.curves()
    ]


def _curve_uses(experiment: Experiment, values: Mapping[tuple[str, str], _Samples]) -> list[CurveUse]:
    def counts(assumption: str, scenario: str, measure: str) -> list[int]:
        return [int(item.value or 0) for item in values[assumption, scenario].of(f"friction.{measure}")]

    found = []
    curved = sorted(_curved(experiment))
    for assumption in sorted(item.name for item in experiment.assumptions):
        for scenario in curved:
            extrapolated = counts(assumption, scenario, "extrapolated_values")
            found.append(
                CurveUse(
                    assumption=assumption,
                    scenario=scenario,
                    values=sum(counts(assumption, scenario, "curve_values")),
                    extrapolated=sum(extrapolated),
                    extrapolated_replications=sum(count > 0 for count in extrapolated),
                )
            )
    return found


def _summary_bound(experiment: Experiment, evidence: Evidence, measure: Callable[[bytes], int]) -> int:
    """Return a size in bytes or values that summary.json cannot exceed, whatever the runs measure."""

    def size(value: object) -> int:
        return measure(_json(value).encode())

    def names(values: list[str]) -> int:
        return sum(size(value) - size("") for value in values)

    count = experiment.replications
    # No finite number prints longer, and no metric has both a value and a reason.
    number = -2.2250738585072014e-308
    metric = Metric(None, "no_defined_replications")
    stats = MetricSummary(count, count, count, metric, metric, metric)
    probability = Probability.model_construct(
        successes=count, trials=count, estimate=Metric(number), low=number, high=number
    )

    def reasons(measure: str) -> dict[str, int]:
        # A measure is undefined for the limits that apply to it and at most one reason of its own.
        limits = ["engine_truncated", *([DEPLOYMENT_LIMIT_REACHED] if measure.startswith("pipeline.") else [])]
        return dict.fromkeys((*limits, "no_declared_review_capacity"), count)

    per_run = [
        SummaryRow.model_construct(
            assumption="",
            scenario="",
            metric=metric_name,
            summary=stats,
            event_probability=probability if metric_name.endswith(".backlog_exceeded") else None,
            undefined_reasons=reasons(metric_name),
        )
        for metric_name in _run_metrics(RunCounts(None, True))
    ] + [
        ReplicationCount.model_construct(
            assumption="",
            scenario="",
            requested=count,
            usable=count,
            engine_truncated=count,
            deployment_limit_reached=count,
        )
    ]
    comparison = Comparison.model_construct(
        assumption="",
        scenario="",
        compared_with=RunIdentity(assumption="", scenario=""),
        absolute=stats,
        relative=stats,
        more_merges=probability,
        other_measures=dict.fromkeys(COMPARED_MEASURES, stats),
        merges_per_added_arrival=stats,
        undefined_reasons={
            **{measure: reasons(measure) for measure in ("all_work.merges", *COMPARED_MEASURES)},
            MERGES_PER_ADDED_ARRIVAL: {"engine_truncated": count, "no_added_arrivals": count, "unmatched_runs": count},
        },
    )
    sets = [assumption.name for assumption in experiment.assumptions]
    scenarios = ["baseline", *(scenario.name for scenario in experiment.scenarios)]
    curved = _curved(experiment)
    # No replication reads this many values.
    values = 10**18 * count
    curve_use = CurveUse(
        assumption="", scenario="", values=values, extrapolated=values, extrapolated_replications=count
    )
    pairs = _paired_runs(experiment)
    sides = [side for pair in pairs for side in (pair.run, pair.compared_with)]
    return (
        len(sets) * len(scenarios) * sum(size(item.model_dump(mode="json")) for item in per_run)
        + len(per_run) * (len(scenarios) * names(sets) + len(sets) * names(scenarios))
        + len(pairs) * size(comparison.model_dump(mode="json"))
        + names([name for side in sides for name in (side.assumption, side.scenario)])
        + sum(
            size(item.model_dump(mode="json"))
            for item in (
                *_origin_assumptions(experiment),
                *_merge_queues(experiment),
                *_integration_policies(experiment),
            )
        )
        + len(sets) * len(curved) * size(curve_use.model_dump(mode="json"))
        + len(curved) * names(sets)
        + len(sets) * names(curved)
        + size(evidence.model_dump(mode="json"))
        + 10_000  # the remaining keys and the limitation codes
    )


def _basis(declared: BoundedPackaging | PipelinePolicy | FlakyVerification | Conflicts) -> dict[str, str]:
    return {name: basis for name, basis in asdict(declared.basis).items() if getattr(declared, name) is not None}


def _bundle(
    experiment: Experiment,
    evidence: Evidence,
    stage: Path,
    lineage: ArtifactLineage | None = None,
    assumption_provenance: dict[str, object] | None = None,
    merge_queue_provenance: Mapping[str, object] | None = None,
    calibrated_pipeline_values: Mapping[str, object] | None = None,
) -> None:
    resolved = _adapter(Experiment).dump_python(experiment, mode="json")
    for assumption in resolved["assumptions"]:
        # None means no declared input, so it is omitted; see "Reading older artifacts" in docs/artifacts.md.
        for name in ("service_distribution", "effort_multiplier", "origin_overrides"):
            if assumption[name] is None:
                del assumption[name]
    for scenario in resolved["scenarios"]:
        for name in ("merge_queue", "integration"):
            if scenario[name] is None:
                del scenario[name]
        if "integration" in scenario:
            # One increment per batch has no parameters, so its record would not name the rule.
            packaging = scenario["integration"]["packaging"]
            packaging["rule"] = "bounded" if packaging else "one_increment_per_batch"
            for name in ("bypass", "pipeline", "friction", "merge_queue"):
                if scenario["integration"][name] is None:
                    del scenario["integration"][name]
            if "merge_queue" in scenario["integration"]:
                # The assumptions and friction hold these values, so the unused defaults would mislead.
                for name in QUEUE_OUTCOME_SOURCES:
                    del scenario["integration"]["merge_queue"][name]
    if not experiment.comparisons:
        del resolved["comparisons"]
    configuration = {
        "schema_version": 1,
        "synthetic": evidence.synthetic,
        "experiment": resolved,
        "elapsed_seconds": {
            "warmup": experiment.bounds.warmup_seconds,
            "measurement": experiment.bounds.observation.seconds,
        },
        # Both intervention dataclasses have a fraction; preserve their distinct semantics.
        "demand_kinds": {
            scenario.name: "additive" if isinstance(scenario.demand, AdditiveAI) else "replacement"
            for scenario in experiment.scenarios
            if scenario.demand is not None
        },
    }
    if lineage is not None:
        configuration["source_lineage"] = lineage.as_dict()
    _write(stage / "resolved-scenarios.json", configuration)
    card = {
        "schema_version": 1,
        "model_version": MODEL_VERSION,
        "evidence": evidence.model_dump(mode="json"),
        "parameter_basis": {
            "templates": "synthetic" if evidence.synthetic else evidence.template_basis,
            "assumptions": "assumed",
            "scenarios": "assumed",
            "calendars": "assumed",
            "reviewer_calendars": "assumed",
            "bounds": "assumed",
            "fixed_horizon_seconds": "assumed",
            "backlog_threshold": "assumed",
            "root_seed": "assumed",
            "replications": "assumed",
        },
        "coverage": {"training_weeks": len({week.week_start for week in experiment.templates})},
        "unsupported": {
            name: {"value": None, "reason": "unsupported_in_v0_1"}
            for name in ("defect_escape_rate", "security_risk_change", "policy_safety")
        },
    }
    if lineage is not None:
        card["parameter_provenance"] = dict(sorted(lineage.parameter_provenance.items()))
        card["source_lineage"] = lineage.as_dict()
    if assumption_provenance is not None:
        card["assumption_provenance"] = assumption_provenance
    if merge_queue_provenance:
        card["merge_queue_provenance"] = merge_queue_provenance
    if packaging_provenance := {
        scenario.name: _basis(scenario.integration.packaging)
        for scenario in experiment.scenarios
        if scenario.integration is not None and isinstance(scenario.integration.packaging, BoundedPackaging)
    }:
        card["packaging_provenance"] = packaging_provenance
    if pipeline_provenance := {
        scenario.name: _basis(scenario.integration.pipeline)
        for scenario in experiment.scenarios
        if scenario.integration is not None and scenario.integration.pipeline is not None
    }:
        card["pipeline_provenance"] = pipeline_provenance
    if calibrated_pipeline_values:
        card["calibrated_pipeline_values"] = calibrated_pipeline_values
    if friction_provenance := {
        scenario.name: {
            name: _basis(part)
            for name, part in (("retries", friction.retries), ("conflicts", friction.conflicts))
            if part is not None
        }
        for scenario in experiment.scenarios
        if scenario.integration is not None and (friction := scenario.integration.friction) is not None
    }:
        card["friction_provenance"] = friction_provenance
    _write(stage / "model-card.json", card)
    values: dict[tuple[str, str], _Samples] = defaultdict(_Samples)
    limitations: set[str] = set() if assumption_provenance is None else {MODEL_EFFORT_REPLACED}
    if experiment.comparisons:
        limitations.add(ONLY_DECLARED_COMPARISONS)
    merge_queues = _merge_queues(experiment)
    integration_policies = _integration_policies(experiment)
    if merge_queues or integration_policies:
        limitations.add(TRUNK_BREAKAGE_NOT_MODELED)
    if any(item.review == "continuous_post_integration_review" for item in integration_policies):
        limitations.add(REMEDIATION_NOT_MODELED)
    if any(item.pipeline is not None for item in integration_policies):
        limitations.add(DEPLOYMENT_LIMITS_NOT_MODELED)
    run = run_experiment(experiment)
    previous_baseline: tuple[str, int] | None = None
    with (
        (stage / "replications.jsonl").open("w", encoding="utf-8") as replications,
        (stage / "traces.jsonl").open("w", encoding="utf-8") as traces,
    ):
        for row in run:
            identity = {
                "schema_version": 1,
                "synthetic": evidence.synthetic,
                "assumption": row.assumption_id,
                "scenario": row.scenario_id,
                "replication": row.replication,
            }
            # Serialize each pair directly, without copying or retaining sampled PR states.
            _line(
                replications,
                {
                    **identity,
                    "baseline": _adapter(RunCounts).dump_python(row.baseline),
                    "result": _adapter(RunCounts).dump_python(row.scenario),
                    "limitations": row.limitations,
                },
            )
            sides = [(row.scenario_id, row.scenario)] if row.scenario_id != "baseline" else []
            baseline_key = (row.assumption_id, row.replication)
            if baseline_key != previous_baseline:
                sides.append(("baseline", row.baseline))
                previous_baseline = baseline_key
            for scenario, counts in sides:
                if counts.engine_truncated:
                    limitations.add("engine_truncated")
                if counts.batch_metrics is not None and counts.batch_metrics.deployment_limit_reached:
                    limitations.add(DEPLOYMENT_LIMIT_REACHED)
                values[row.assumption_id, scenario].add(_run_metrics(counts))
            limitations.update(limit.split(":", 1)[0] for limit in row.limitations)
            if row.trace is not None:
                _line(
                    traces,
                    {
                        **identity,
                        "diagnostics": _adapter(tuple).dump_python(
                            row.trace,
                            mode="json",
                            # The v1 trace contract lacks the completion evidence for held-out replay. A run
                            # without a merge queue leaves out the queue's log, one without review after
                            # integration its items, one without a pipeline its deployments, and one without
                            # friction its attempts and conflicts.
                            exclude={
                                side: {
                                    "pull_requests": {"__all__": {"first_review_completed_at"}},
                                    **({"merge_queue": True} if result.merge_queue is None else {}),
                                }
                                if isinstance(result, FIFOResult)
                                else {
                                    name: True
                                    for name in ("review_items", "pipeline", "friction", "merge_queue")
                                    if getattr(result, name) is None
                                }
                                for side, result in enumerate(row.trace)
                            },
                        ),
                    },
                )
    rows = []
    for (assumption, scenario), run_samples in sorted(values.items()):
        for metric in sorted(run_samples.measures):
            samples = run_samples.of(metric)
            defined = [sample.value for sample in samples if sample.value is not None]
            rows.append(
                SummaryRow(
                    assumption=assumption,
                    scenario=scenario,
                    metric=metric,
                    summary=summarize_metrics(samples),
                    event_probability=wilson(int(sum(defined)), len(defined))
                    if metric.endswith(".backlog_exceeded")
                    else None,
                    undefined_reasons=_reasons(samples),
                )
            )
    comparisons = []
    queued = {item.scenario for item in merge_queues}
    with (stage / "paired-deltas.jsonl").open("w", encoding="utf-8") as output:
        for _, group in groupby(_paired_runs(experiment), key=lambda pair: pair.run.assumption):
            paired = []
            for pair in group:
                run_key = (pair.run.assumption, pair.run.scenario)
                other_key = (pair.compared_with.assumption, pair.compared_with.scenario)
                units = run.summaries[run_key].unit, run.summaries[other_key].unit
                both_queued = {pair.run.scenario, pair.compared_with.scenario} <= queued
                deltas = {
                    measure: _differences(
                        values[run_key].of(measure),
                        values[other_key].of(measure),
                        comparable=_same_unit(measure, units, queued=both_queued),
                    )
                    for measure in ("all_work.merges", *COMPARED_MEASURES)
                }
                absolute = deltas["all_work.merges"]
                relative = [
                    _relative(delta, other)
                    for delta, other in zip(absolute, values[other_key].of("all_work.merges"), strict=True)
                ]
                matched = _only_demand_added(experiment, pair)
                per_arrival = [
                    _per_added_arrival(merges, arrivals, matched=matched)
                    for merges, arrivals in zip(absolute, deltas["all_work.arrivals"], strict=True)
                ]
                measured = {**deltas, MERGES_PER_ADDED_ARRIVAL: per_arrival, "relative": relative}
                kept = _Samples()
                for replication in range(experiment.replications):
                    kept.add({measure: samples[replication] for measure, samples in measured.items()})
                paired.append((pair, kept))
                defined = [delta.value for delta in absolute if delta.value is not None]
                undefined = {
                    measure: _reasons(samples)
                    for measure, samples in {**deltas, MERGES_PER_ADDED_ARRIVAL: per_arrival}.items()
                }
                comparisons.append(
                    Comparison(
                        assumption=pair.run.assumption,
                        scenario=pair.run.scenario,
                        compared_with=RunIdentity(**asdict(pair.compared_with)),
                        absolute=summarize_metrics(absolute),
                        relative=summarize_metrics(relative),
                        more_merges=wilson(sum(value > 0 for value in defined), len(defined)),
                        other_measures={measure: summarize_metrics(deltas[measure]) for measure in COMPARED_MEASURES},
                        merges_per_added_arrival=summarize_metrics(per_arrival),
                        undefined_reasons={measure: reasons for measure, reasons in undefined.items() if reasons},
                    )
                )
            for replication in range(experiment.replications):
                for pair, kept in paired:
                    _line(
                        output,
                        {
                            "schema_version": 1,
                            "synthetic": evidence.synthetic,
                            **asdict(pair.run),
                            "compared_with": asdict(pair.compared_with),
                            "replication": replication,
                            "measure": "all_work.merges",
                            "absolute": asdict(kept.at("all_work.merges", replication)),
                            "relative": asdict(kept.at("relative", replication)),
                            "other_measures": {
                                measure: asdict(kept.at(measure, replication)) for measure in COMPARED_MEASURES
                            },
                            MERGES_PER_ADDED_ARRIVAL: asdict(kept.at(MERGES_PER_ADDED_ARRIVAL, replication)),
                        },
                    )
    curve_uses = _curve_uses(experiment, values)
    if any(item.extrapolated for item in curve_uses):
        limitations.add(FRICTION_CURVE_EXTRAPOLATED)
    summary = Summary(
        evidence=evidence,
        requested_replications=experiment.replications,
        comparison_incomplete=run.comparison_incomplete,
        limitations=sorted(limitations),
        replication_counts=[
            ReplicationCount(
                assumption=assumption,
                scenario=scenario,
                requested=experiment.replications,
                usable=counts.valid_replications,
                engine_truncated=counts.engine_truncated_count,
                deployment_limit_reached=counts.deployment_limit_count,
                unit=counts.unit,
            )
            for (assumption, scenario), counts in sorted(run.summaries.items())
        ],
        rows=rows,
        comparisons=comparisons,
        origin_assumptions=_origin_assumptions(experiment),
        merge_queues=merge_queues,
        integration_policies=integration_policies,
        curve_uses=curve_uses,
    )
    _write(stage / "summary.json", summary.model_dump(mode="json"))
    with (stage / "summary.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(
            (
                "synthetic",
                "assumption",
                "scenario",
                "metric",
                "total",
                "defined",
                "excluded",
                "median",
                "low",
                "high",
                "reason",
            )
        )
        for item in rows:
            stats = item.summary
            writer.writerow(
                (
                    evidence.synthetic,
                    spreadsheet(item.assumption),
                    spreadsheet(item.scenario),
                    item.metric,
                    stats.total,
                    stats.defined,
                    stats.excluded,
                    stats.median.value,
                    stats.low.value,
                    stats.high.value,
                    stats.median.reason,
                )
            )
    (stage / "report.md").write_text(render_report(stage), encoding="utf-8")
    content_hashes = {}
    for path in sorted(stage.iterdir()):
        with path.open("rb") as source:
            content_hashes[path.name] = hashlib.file_digest(source, "sha256").hexdigest()
    manifest: dict[str, object] = {
        **evidence.model_dump(mode="json"),
        "application_version": __version__,
        "model_version": MODEL_VERSION,
        "timezone": experiment.timezone,
        "root_seed": experiment.root_seed,
        "rng_scheme": (
            "SHA-256 canonical ASCII JSON string keys / SeedSequence / PCG64; scenario-independent latent keys"
        ),
        "dependency_versions": {name: version(name) for name in DEPENDENCY_NAMES},
        "python_version": platform.python_version(),
        "content_hashes": content_hashes,
        "dataset_content_hash": hashlib.sha256(_json(resolved["templates"]).encode("utf-8")).hexdigest(),
    }
    if lineage is not None:
        manifest.update(
            {
                "source_model_content_hash": lineage.model_content_hash,
                "source_model_version": lineage.model_version,
                "source_readiness_policy": lineage.readiness_policy,
                "source_evidence_status": lineage.evidence_status,
                "source_dataset_content_hash": lineage.dataset_content_hash,
                "template_content_hash": manifest["dataset_content_hash"],
                "dataset_content_hash": lineage.dataset_content_hash,
            }
        )
    _write(stage / "manifest.json", manifest)


def _some(names: list[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _check_replaceable(out: Path, files: frozenset[str], *, overwrite: bool) -> None:
    """Accept an absent or empty directory, or with overwrite one that holds exactly these regular files."""
    if out.is_symlink() or (out.exists() and not out.is_dir()):
        raise ValueError("output must be a directory, not a file or symlink")
    entries = sorted(out.iterdir()) if out.exists() else []
    if not entries:
        return
    foreign = [
        quoted(path.name) + (" (not a regular file)" if path.name in files else "")
        for path in entries
        if path.name not in files or path.is_symlink() or not path.is_file()
    ]
    if foreign:
        raise FileExistsError(
            f"output directory holds something that this command does not write: {_some(foreign)}; "
            "choose another directory, or move it elsewhere first"
        )
    present = [path.name for path in entries]
    missing = sorted(files.difference(present))
    if missing:
        raise FileExistsError(
            f"output directory holds only part of a bundle: {_some([*map(repr, present)])}, "
            f"but not {_some([*map(repr, missing)])}; choose another directory, or move these files elsewhere first"
        )
    if not overwrite:
        raise FileExistsError(
            "output directory already holds an experiment bundle; choose another directory. "
            "Only simulate --overwrite, or overwrite=True in Python, replaces a bundle"
        )


def publish_directory(stage: Path, out: Path, files: frozenset[str], *, overwrite: bool) -> None:
    """Give a complete stage its published name, and delete only these files of a bundle that it replaces.

    Replacing a directory leaves a brief gap in its name but never exposes partial
    files. A refused or failed replacement restores the previous directory.
    """
    # Backup must be outside the published directory.
    backup = stage.with_name(stage.name + "-previous")
    try:
        if out.exists():
            out.rename(backup)
        # Checked under the new name, where no other program that uses the published path can add a file.
        _check_replaceable(backup, files, overwrite=overwrite)
        stage.rename(out)
    except BaseException:
        # An interrupt can also arrive when the stage is already published.
        if backup.exists() and stage.exists():
            backup.rename(out)
        raise
    if backup.exists():
        for name in files:
            (backup / name).unlink(missing_ok=True)
        backup.rmdir()


def write_experiment(
    experiment: Experiment,
    evidence: Evidence,
    out: Path,
    *,
    overwrite: bool = False,
    lineage: ArtifactLineage | None = None,
    assumption_provenance: dict[str, object] | None = None,
    merge_queue_provenance: Mapping[str, object] | None = None,
    calibrated_pipeline_values: Mapping[str, object] | None = None,
) -> None:
    """Publish only a complete bundle; explicit overwrite stages before moving old data.

    An overwrite replaces only an existing bundle: its nine files and nothing else.
    Single-writer local API.
    """
    _check_replaceable(out, _BUNDLE, overwrite=overwrite)
    try:
        check_summary_size(*(_summary_bound(experiment, evidence, measure) for measure in (len, json_values)))
    except ValueError as exc:
        runs = len(experiment.assumptions) * (len(experiment.scenarios) + 1)
        raise ValueError(
            f"the summary of {runs} runs and {len(_paired_runs(experiment))} comparisons could become too large to "
            f"read ({exc}); use fewer or shorter-named assumption sets, scenarios or comparisons"
        ) from None
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        _bundle(
            experiment,
            evidence,
            stage,
            lineage,
            assumption_provenance,
            merge_queue_provenance,
            calibrated_pipeline_values,
        )
        publish_directory(stage, out, _BUNDLE, overwrite=overwrite)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def bundle_file(results: Path, target: Path) -> str | None:
    """Return the file of a bundle that this resolved path names, also if it is missing or a hard link to it."""
    # Before Python 3.14, Path.exists fails on a link to a place without access, which os.path.exists accepts.
    # Only a file system that ignores case finds the manifest under this name too.
    manifest, upper = results / "manifest.json", results / "MANIFEST.JSON"
    ignores_case = os.path.exists(upper) and upper.samefile(manifest)
    name = target.name.casefold() if ignores_case else target.name
    inside = target.parent.exists() and target.parent.samefile(results)
    for file in sorted(_BUNDLE):
        saved = results / file
        if (inside and name == file) or Path(os.path.realpath(saved)) == target:
            return file
        # Another hard link to report.md is a report of its own, which the manifest does not describe.
        if file != "report.md" and target.exists() and os.path.exists(saved) and saved.samefile(target):
            return file
    return None


def rewrite_report_in_bundle(
    results: Path,
    text: str,
    *,
    overwrite: bool = False,
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] | None = None,
) -> None:
    """Replace only report.md and manifest.json of a bundle, and never touch its other entries.

    The manifest is replaced last. Until then, a failure or an interrupt restores the old report.
    A process killed between the renames, or a failed restore, leaves a report that is missing or does
    not match the manifest hash, and the old report in the sibling staging directory. Running it again
    repairs both.
    """
    if results.is_symlink() or not results.is_dir():
        raise ValueError("results must be a directory, not a symlink or file")
    # The parent of "." is "." too, which would put the staging directory inside the bundle.
    results = results.resolve()
    report, manifest_path = results / "report.md", results / "manifest.json"
    for path in (report, manifest_path):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"{path.name} in the results directory is not a regular file; put a regular file there")
    if report.exists() and not overwrite:
        raise FileExistsError("nonempty report output; explicitly request overwrite")
    stage = Path(tempfile.mkdtemp(prefix=f".{results.name}-report-", dir=results.parent))
    new_report, new_manifest, previous = stage / "report.md", stage / "manifest.json", stage / "previous-report.md"
    try:
        write_report(text, new_report, overwrite=True)
        shutil.copy2(manifest_path, new_manifest)
        manifest = json.loads(new_manifest.read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1
            or not isinstance(manifest.get("content_hashes"), dict)
        ):
            raise ValueError("invalid results manifest contract")
        manifest["content_hashes"]["report.md"] = hashlib.sha256(new_report.read_bytes()).hexdigest()
        if validation_status is not None:
            manifest["validation_status"] = validation_status
        _write(new_manifest, manifest)
        if overwrite:
            if report.exists():
                report.rename(previous)
            new_report.rename(report)
        else:
            # Unlike a rename, a link never replaces a report that appeared after the first check.
            try:
                os.link(new_report, report)
            except FileExistsError:
                raise FileExistsError("nonempty report output; explicitly request overwrite") from None
        new_manifest.replace(manifest_path)
    except BaseException:
        # The staged manifest is gone only when both new files are in place.
        if new_manifest.exists():
            if previous.exists():
                previous.replace(report)
            elif not new_report.exists() or (report.exists() and report.samefile(new_report)):
                report.unlink()
        # Not in a finally block: a failed restore must leave the old report in the stage.
        shutil.rmtree(stage)
        raise
    shutil.rmtree(stage)

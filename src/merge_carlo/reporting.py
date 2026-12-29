"""Versioned aggregate contracts and deterministic, artifact-only reporting."""

import math
import os
import tempfile
from collections.abc import Callable, Collection, Iterable, Mapping
from itertools import pairwise
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator

from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.metrics import Metric, MetricSummary, WorkUnit

MAX_SUMMARY_BYTES = 96 * 1024 * 1024
# The cost of reading JSON grows with its values more than with its bytes. A real summary has about one in 17 bytes.
MAX_SUMMARY_VALUES = 6_000_000
# Released versions wrote summaries up to this size without counting their values, so any number is accepted.
_UNCOUNTED_SUMMARY_BYTES = 16 * 1024 * 1024
_MAX_RESOLVED_BYTES = 16 * 1024 * 1024
MODEL_EFFORT_REPLACED = "model_review_effort_replaced"
ONLY_DECLARED_COMPARISONS = "only_declared_comparisons"
TRUNK_BREAKAGE_NOT_MODELED = "trunk_breakage_not_modeled"
REMEDIATION_NOT_MODELED = "post_integration_remediation_not_modeled"
DEPLOYMENT_LIMITS_NOT_MODELED = "rollback_runner_capacity_and_activation_not_modeled"
FRICTION_CURVE_EXTRAPOLATED = "friction_curve_extrapolated"
# A limitation code, and why a usable run has no pipeline measures.
DEPLOYMENT_LIMIT_REACHED = "deployment_limit_reached"
MERGES_PER_ADDED_ARRIVAL = "merges_per_added_arrival"
# Measures compared besides merges, and what a difference is in. Counts need the same work unit on both sides.
# Increments do not: they are the same unit in every run, because a pull request is one increment.
# The two means per increment have such a unit too: attempts and seconds that one increment goes through.
COMPARED_MEASURES: dict[str, Literal["count", "increments", "seconds", "share", "attempts"]] = {
    "all_work.arrivals": "count",
    "all_work.wip_end": "count",
    "all_work.queue_time_average": "count",
    "all_work.first_review_median": "seconds",
    "all_work.ready_to_merge_median": "seconds",
    "all_work.review_utilization": "share",
    "review_service.demanded_seconds": "seconds",
    "review_service.consumed_seconds": "seconds",
    "all_work.verification_attempts_per_merge": "count",
    "merge_queue.enqueue_to_merge_median": "seconds",
    "merge_queue.builds_per_merge": "count",
    "integration.integrated_increments": "increments",
    "integration.open_increments_end": "increments",
    "integration.ready_to_integration_median": "seconds",
    "integration.branch_lifetime_median": "seconds",
    "friction.attempts_per_integrated_increment": "attempts",
    "friction.conflict_delay_per_integrated_increment": "seconds",
    "pipeline.deployed_increments": "increments",
    "pipeline.undeployed_increments_end": "increments",
    "pipeline.ready_to_deployment_median": "seconds",
    "pipeline.integration_to_deployment_median": "seconds",
    "pipeline.blocked_seconds": "seconds",
}
# Compared measures that have a value for a run with an integration policy.
BATCH_MEASURES = (
    "integration.integrated_increments",
    "integration.open_increments_end",
    "integration.ready_to_integration_median",
    "integration.branch_lifetime_median",
    "all_work.review_utilization",
    "review_service.demanded_seconds",
    "review_service.consumed_seconds",
)
# Compared measures that the report shows when one of the runs declares friction.
FRICTION_MEASURES = tuple(name for name in COMPARED_MEASURES if name.startswith("friction."))
# Compared measures that have a value for a run with a pipeline.
PIPELINE_MEASURES = tuple(name for name in COMPARED_MEASURES if name.startswith("pipeline."))

# Compared measures of batches whose direction the report follows across assumption sets: one for each part of the
# trade-off that has a paired delta. The others repeat one of these, are a part of it, or describe the reviewers.
DIRECTION_MEASURES = (
    "integration.integrated_increments",
    "integration.ready_to_integration_median",
    "friction.attempts_per_integrated_increment",
    "friction.conflict_delay_per_integrated_increment",
    "pipeline.deployed_increments",
    "pipeline.ready_to_deployment_median",
    "pipeline.blocked_seconds",
)
# Compared measures of pull requests whose direction the report follows, and what higher and lower mean. Arrivals are an
# input, and utilization and review service describe reviewer effort and duty, not the progress of work. The others
# repeat one of these or have no value for pull requests.
PULL_REQUEST_DIRECTIONS = {
    "all_work.merges": ("more merges", "fewer merges"),
    "all_work.wip_end": ("more open work", "less open work"),
    "all_work.queue_time_average": ("longer review queue", "shorter review queue"),
    "all_work.first_review_median": ("longer wait", "shorter wait"),
    "all_work.ready_to_merge_median": ("longer time to merge", "shorter time to merge"),
    "all_work.verification_attempts_per_merge": ("more checks", "fewer checks"),
    "merge_queue.enqueue_to_merge_median": ("longer time in the merge queue", "shorter time in the merge queue"),
    "merge_queue.builds_per_merge": ("more builds", "fewer builds"),
}
# Part of the trade-off, label and saved measure, in the order in which work passes through.
TRADE_OFFS = (
    ("Integration speed", "Ready to integration, median (s)", "integration.ready_to_integration_median"),
    ("Integration speed", "Increments open at the end", "integration.open_increments_end"),
    ("Deployment speed", "Ready to deployment, median (s)", "pipeline.ready_to_deployment_median"),
    ("Deployment speed", "Integrated increments not in production at the end", "pipeline.undeployed_increments_end"),
    ("Deployment failure and fix-forward", "Run failure rate", "pipeline.run_failure_rate"),
    ("Deployment failure and fix-forward", "Time blocked by fix-forward (s)", "pipeline.blocked_seconds"),
    ("Review debt", "Unfinished reviews at the end", "post_integration_review.review_debt_end"),
    ("Review debt", "Unreviewed increments at the end", "post_integration_review.unreviewed_increments_end"),
    ("Review debt", "Debt age, median (s)", "post_integration_review.review_debt_age_median"),
    ("Review bypass", "Increments that bypassed review", "integration.bypassed_increments"),
    ("Verification rework", "Attempts per integrated increment, mean", "friction.attempts_per_integrated_increment"),
    ("Queue builds", "Builds started", "merge_queue.builds"),
    (
        "Conflicts",
        "Conflict delay per integrated increment, mean (s)",
        "friction.conflict_delay_per_integrated_increment",
    ),
)

# Label, saved name without its `_median` or `_p95` ending, and the saved count of its sample.
CLOCKS = (
    ("First reviews: ready to review start", "first_review", "first_decisions"),
    ("First reviews: ready to decision", "first_decision", "first_decisions"),
    ("All merges: ready to merge", "ready_to_merge", "merges"),
    ("Reviewed merges: ready to merge", "reviewed_merge", "reviewed_merges"),
    ("Reviewed merges: ready to first review start", "ready_to_first_review", "reviewed_merges"),
    ("Reviewed merges: first review start to merge", "first_review_to_merge", "reviewed_merges"),
    ("Reviewed merges: initial verification", "initial_verification", "reviewed_merges"),
    ("Reviewed merges: first queue wait", "first_queue_wait", "reviewed_merges"),
    ("Reviewed merges: repeat queue waits", "repeat_queue_wait", "reviewed_merges"),
    ("Reviewed merges: active review", "active_review", "reviewed_merges"),
    ("Reviewed merges: completed visits (count)", "review_visits", "reviewed_merges"),
    ("Reviewed merges: author response", "author_response", "reviewed_merges"),
    ("Open work seen by arrivals (count)", "arrival_wip", "arrivals"),
)


class Contract(BaseModel):
    """Saved contract; "Reading older artifacts" in docs/artifacts.md says how it may change."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1


class Evidence(Contract):
    """Caller-declared evidence, never a claim of fitted or validated behavior."""

    synthetic: bool
    training_cutoff: str | None
    template_basis: Literal["observed", "derived", "proxy", "assumed"] = "assumed"
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] = "not_performed"


class Probability(Contract):
    successes: int = Field(ge=0, strict=True)
    trials: int = Field(ge=0, strict=True)
    estimate: Metric
    low: float | None
    high: float | None

    @model_validator(mode="after")
    def check_probability(self) -> Self:
        if self.successes > self.trials:
            raise ValueError("successes exceed trials")
        if not self.trials:
            if (
                self.estimate != Metric(None, "no_defined_replications")
                or self.low is not None
                or self.high is not None
            ):
                raise ValueError("zero trials require undefined probability and bounds")
        elif (
            self.estimate.value is None
            or not math.isclose(self.estimate.value, self.successes / self.trials)
            or self.estimate.reason is not None
            or self.low is None
            or self.high is None
            or not 0 <= self.low <= self.estimate.value <= self.high <= 1
        ):
            raise ValueError("invalid probability estimate or bounds")
        return self


def wilson(successes: int, trials: int) -> Probability:
    """Two-sided 95% Wilson interval, including zero-event finite samples."""
    if not 0 <= successes <= trials:
        raise ValueError("successes must be between zero and trials")
    if not trials:
        return Probability(successes=0, trials=0, estimate=Metric(None, "no_defined_replications"), low=None, high=None)
    z = 1.959963984540054
    p = successes / trials
    denominator = 1 + z * z / trials
    center = (p + z * z / (2 * trials)) / denominator
    radius = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return Probability(
        successes=successes,
        trials=trials,
        estimate=Metric(p),
        low=0.0 if successes == 0 else center - radius,
        high=1.0 if successes == trials else center + radius,
    )


def _accounts(reasons: dict[str, int], stats: MetricSummary) -> bool:
    return min(reasons.values(), default=0) >= 1 and sum(reasons.values()) == stats.excluded


class SummaryRow(Contract):
    assumption: str
    scenario: str
    metric: str
    summary: MetricSummary
    event_probability: Probability | None = None
    # Older files give no reasons; the report then says `not_recorded`.
    undefined_reasons: dict[str, int] = {}

    @model_validator(mode="after")
    def check_reasons(self) -> Self:
        if self.undefined_reasons and not _accounts(self.undefined_reasons, self.summary):
            raise ValueError("undefined reasons must account for every undefined run")
        return self


class RunIdentity(Contract):
    assumption: str
    scenario: str


class Comparison(Contract):
    """`assumption` and `scenario` name the first run; every delta is that run minus `compared_with`."""

    assumption: str
    scenario: str
    # Older files name neither; they compared merges with the baseline of the same set.
    compared_with: RunIdentity | None = None
    measure: Literal["all_work.merges"] = "all_work.merges"
    absolute: MetricSummary
    relative: MetricSummary
    more_merges: Probability
    other_measures: dict[str, MetricSummary] = {}
    # Merge difference over arrival difference. Older files lack it; the report then says `not_recorded`.
    merges_per_added_arrival: MetricSummary | None = None
    undefined_reasons: dict[str, dict[str, int]] = {}

    @property
    def sides(self) -> tuple[tuple[str, str], tuple[str, str]]:
        other = self.compared_with
        return (
            (self.assumption, self.scenario),
            (self.assumption, "baseline") if other is None else (other.assumption, other.scenario),
        )

    @model_validator(mode="after")
    def check_measures(self) -> Self:
        if self.other_measures.keys() - COMPARED_MEASURES.keys():
            raise ValueError("unknown compared measure")
        measures = {self.measure: self.absolute, **self.other_measures}
        if self.merges_per_added_arrival is not None:
            if self.merges_per_added_arrival.defined > self.absolute.defined:
                raise ValueError("merges per added arrival need a defined merge difference")
            arrivals = self.other_measures.get("all_work.arrivals")
            if self.merges_per_added_arrival.defined > (arrivals.defined if arrivals else 0):
                raise ValueError("merges per added arrival need a defined arrival difference")
            measures[MERGES_PER_ADDED_ARRIVAL] = self.merges_per_added_arrival
        for measure, reasons in self.undefined_reasons.items():
            if measure not in measures or not _accounts(reasons, measures[measure]):
                raise ValueError("undefined reasons must account for every excluded pair")
        return self


class ReplicationCount(Contract):
    """Runs per assumption/scenario; an engine-truncated run contributes no outcome values.

    `deployment_limit_reached` counts the usable runs whose pipeline reached its limit.
    """

    assumption: str
    scenario: str
    requested: int = Field(gt=0, strict=True)
    usable: int = Field(ge=0, strict=True)
    engine_truncated: int = Field(ge=0, strict=True)
    # None in older files, which count such runs as engine-truncated.
    deployment_limit_reached: int | None = Field(default=None, ge=0, strict=True)
    unit: WorkUnit = "pull_request"

    @model_validator(mode="after")
    def check_total(self) -> Self:
        if self.usable + self.engine_truncated != self.requested:
            raise ValueError("usable and engine-truncated counts must sum to requested")
        if (self.deployment_limit_reached or 0) > self.usable:
            raise ValueError("runs at the deployment limit must be usable")
        return self


class OriginAssumptions(Contract):
    """Values one set gives pull requests of one origin; None keeps the value all origins share."""

    assumption: str
    origin: WorkOrigin
    effort_factor: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    first_change_probability: float | None = Field(default=None, ge=0, le=1)
    repeat_change_probability: float | None = Field(default=None, ge=0, le=1)

    @property
    def overridden(self) -> list[str]:
        values = (
            ("active effort per visit x", self.effort_factor),
            ("first requested-change probability", self.first_change_probability),
            ("repeat requested-change probability", self.repeat_change_probability),
        )
        return [f"{label} {_number(value)}" for label, value in values if value is not None]

    @model_validator(mode="after")
    def check_overridden(self) -> Self:
        if not self.overridden:
            raise ValueError("an override must change a value")
        return self


class MergeQueueSettings(Contract):
    """What the report says about one scenario's queue; resolved-scenarios.json holds the whole policy."""

    scenario: str
    isolation: Literal["oracle_isolation", "bisect"]
    max_group_size: int = Field(ge=1, strict=True)
    max_concurrent_builds: int = Field(ge=1, strict=True)
    build_durations_vary: bool


class BoundedPackagingSettings(Contract):
    """The limits that batches can draw, after the declared maximums."""

    smallest_batch_size: int = Field(ge=1, strict=True)
    largest_batch_size: int = Field(ge=1, strict=True)
    max_batch_size: int = Field(ge=1, strict=True)
    smallest_batch_age_seconds: float = Field(gt=0, allow_inf_nan=False)
    largest_batch_age_seconds: float = Field(gt=0, allow_inf_nan=False)
    max_batch_age_seconds: float = Field(gt=0, allow_inf_nan=False)
    cadence_seconds: int | None = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        if (
            not self.smallest_batch_size <= self.largest_batch_size <= self.max_batch_size
            or not self.smallest_batch_age_seconds <= self.largest_batch_age_seconds <= self.max_batch_age_seconds
        ):
            raise ValueError("resolved packaging limits must be ordered and within their maximum")
        return self


class ReviewBypassSettings(Contract):
    # None means that the operator labels eligible work.
    eligible_fraction: float | None = Field(ge=0, le=1)
    audit_fraction: float = Field(ge=0, le=1)


class PipelineSettings(Contract):
    trigger: Literal["per_integration", "scheduled"]
    # At most one kind of schedule: a cadence, or a number of weekly times in one timezone.
    cadence_seconds: int | None = Field(ge=1, strict=True)
    weekly_times: int | None = Field(ge=1, strict=True)
    timezone: str | None
    shortest_attempt_seconds: float = Field(ge=0, allow_inf_nan=False)
    longest_attempt_seconds: float = Field(ge=0, allow_inf_nan=False)
    increment_failure_probability: float = Field(ge=0, le=1)
    flake_probability: float = Field(ge=0, le=1)
    max_run_attempts: int = Field(ge=1, strict=True)
    fix_forward_seconds: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_schedule(self) -> Self:
        schedules = (self.cadence_seconds is not None) + (self.weekly_times is not None)
        if schedules != (self.trigger == "scheduled") or (self.weekly_times is None) != (self.timezone is None):
            raise ValueError("a scheduled pipeline needs one schedule, and another pipeline none")
        if self.shortest_attempt_seconds > self.longest_attempt_seconds:
            raise ValueError("attempt durations must be ordered")
        return self


class FrictionValue(Contract):
    """The smallest and largest declared value; a curve also has its input and the range of its points."""

    smallest: float = Field(ge=0, allow_inf_nan=False)
    largest: float = Field(ge=0, allow_inf_nan=False)
    curve_input: Literal["branch_age_seconds", "batch_size", "intervening_integrations"] | None = None
    curve_start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    curve_end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    # Fitted elsewhere, with evidence and a holdout that merge-carlo did not check.
    fitted: bool = False

    @model_validator(mode="after")
    def check_curve(self) -> Self:
        if self.smallest > self.largest:
            raise ValueError("friction values must be ordered")
        if self.curve_input is None:
            if self.curve_start is not None or self.curve_end is not None or self.fitted:
                raise ValueError("only a curve has a range or a fit")
        elif self.curve_start is None or self.curve_end is None or self.curve_start >= self.curve_end:
            raise ValueError("a curve needs an increasing range")
        return self


class FrictionSettings(Contract):
    # None means that flaky verification is not modeled.
    flake_probability: FrictionValue | None
    max_attempts: int | None = Field(ge=1, strict=True)
    # None means that conflicts are not modeled.
    conflict_probability: FrictionValue | None
    # None beside a conflict probability means the rework delay.
    conflict_delay_seconds: FrictionValue | None

    @property
    def values(self) -> list[FrictionValue]:
        declared = (self.flake_probability, self.conflict_probability, self.conflict_delay_seconds)
        return [value for value in declared if value is not None]

    @model_validator(mode="after")
    def check_parts(self) -> Self:
        if (self.flake_probability is None) != (self.max_attempts is None):
            raise ValueError("flaky verification needs a probability and a limit")
        if self.conflict_probability is None and (
            self.flake_probability is None or self.conflict_delay_seconds is not None
        ):
            raise ValueError("friction needs flaky verification or conflicts, and a conflict delay needs conflicts")
        return self


class CurveUse(Contract):
    """Values that all usable replications of one run read from its response curves, warm-up included."""

    assumption: str
    scenario: str
    values: int = Field(ge=0, strict=True)
    # Those with an input outside the range of their curve.
    extrapolated: int = Field(ge=0, strict=True)
    # Replications with at least one extrapolated value.
    extrapolated_replications: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        if not self.extrapolated_replications <= self.extrapolated <= self.values:
            raise ValueError("extrapolated values must be part of all values")
        if self.extrapolated and not self.extrapolated_replications:
            raise ValueError("extrapolated values need a replication")
        return self


class IntegrationSettings(Contract):
    """What the report says about one scenario's integration; resolved-scenarios.json holds the whole workflow."""

    scenario: str
    policy: Literal["direct_to_trunk", "short_lived_pull_request", "long_lived_pull_request"]
    gate: Literal["direct_verification", "merge_queue"]
    review: Literal["blocking_review", "continuous_post_integration_review"]
    # None means one increment per batch.
    packaging: BoundedPackagingSettings | None = None
    # None means no bypass, also in older files, whose batches could not have one.
    bypass: ReviewBypassSettings | None = None
    # None means no pipeline, also in older files, whose runs could not have one.
    pipeline: PipelineSettings | None = None
    # None means no friction, also in older files, whose runs could not have any.
    friction: FrictionSettings | None = None


class Summary(Contract):
    evidence: Evidence
    requested_replications: int = Field(gt=0, strict=True)
    comparison_incomplete: bool
    limitations: list[str]
    replication_counts: list[ReplicationCount]
    rows: list[SummaryRow]
    comparisons: list[Comparison]
    # None in older files, which did not save whether a set overrides anything.
    origin_assumptions: list[OriginAssumptions] | None = None
    # Empty in older files, whose runs had no queue.
    merge_queues: list[MergeQueueSettings] = []
    # Empty in older files, whose runs had no integration policy.
    integration_policies: list[IntegrationSettings] = []
    # Empty in older files, whose runs had no response curves.
    curve_uses: list[CurveUse] = []

    @model_validator(mode="after")
    def check_replication_counts(self) -> Self:
        usable: dict[tuple[str, str], int] = {}
        limited: dict[tuple[str, str], int] = {}
        for count in self.replication_counts:
            key = (count.assumption, count.scenario)
            if key in usable:
                raise ValueError("duplicate replication counts")
            if count.requested != self.requested_replications:
                raise ValueError("replication counts must match requested replications")
            usable[key] = count.usable
            limited[key] = count.deployment_limit_reached or 0
        if any(count.engine_truncated for count in self.replication_counts) and not self.comparison_incomplete:
            raise ValueError("engine truncation requires an incomplete comparison")
        if any(limited.values()) and not self.comparison_incomplete:
            raise ValueError("the deployment limit requires an incomplete comparison")

        def at_limit(key: tuple[str, str], measure: str) -> int:
            # Only pipeline measures leave out the runs at the deployment limit.
            return limited[key] if measure.startswith("pipeline.") else 0

        defined = [((row.assumption, row.scenario), row.metric, row.summary.defined) for row in self.rows]
        defined.extend(
            (side, measure, stats.defined)
            for pair in self.comparisons
            for side in pair.sides
            for measure, stats in (
                (pair.measure, pair.absolute),
                (pair.measure, pair.relative),
                *pair.other_measures.items(),
            )
        )
        for key, measure, outcomes in defined:
            if key not in usable:
                raise ValueError("missing replication counts")
            if outcomes > usable[key] - at_limit(key, measure):
                raise ValueError("defined outcomes exceed usable replications")
        for row in self.rows:
            expected = at_limit((row.assumption, row.scenario), row.metric)
            if row.undefined_reasons.get(DEPLOYMENT_LIMIT_REACHED, 0) != expected:
                raise ValueError("pipeline rows must leave out exactly the runs at the deployment limit")
        for pair in self.comparisons:
            for measure, reasons in pair.undefined_reasons.items():
                if reasons.get(DEPLOYMENT_LIMIT_REACHED, 0) > sum(at_limit(side, measure) for side in pair.sides):
                    raise ValueError("pairs at the deployment limit need a run that reached it")
        overridden = [(item.assumption, item.origin) for item in self.origin_assumptions or ()]
        if len(set(overridden)) != len(overridden) or {name for name, _ in overridden} - {name for name, _ in usable}:
            raise ValueError("overrides need one entry per simulated set and origin")
        queued = [item.scenario for item in self.merge_queues]
        if len(set(queued)) != len(queued) or set(queued) - {scenario for _, scenario in usable}:
            raise ValueError("queue settings need one entry per simulated scenario")
        units = {(count.assumption, count.scenario): count.unit for count in self.replication_counts}
        batched = {item.scenario for item in self.integration_policies}
        if (
            len(batched) != len(self.integration_policies)
            or any((unit == "batch") != (scenario in batched) for (_, scenario), unit in units.items())
            or batched - {scenario for _, scenario in units}
        ):
            raise ValueError("integration settings need one entry per scenario that counts batches")
        deploying = _deploying(self)
        if any(
            row.metric.startswith("pipeline.") and row.summary.defined and row.scenario not in deploying
            for row in self.rows
        ):
            raise ValueError("pipeline values need the settings of a pipeline")
        if any(count and scenario not in deploying for (_, scenario), count in limited.items()):
            raise ValueError("the deployment limit needs the settings of a pipeline")
        if {item.scenario for item in self.integration_policies if item.gate == "merge_queue"} != batched & set(queued):
            raise ValueError("the gate merge_queue and the settings of its queue need each other")
        curved = {
            item.scenario
            for item in self.integration_policies
            if item.friction is not None and any(value.curve_input is not None for value in item.friction.values)
        }
        used = [(item.assumption, item.scenario) for item in self.curve_uses]
        if len(set(used)) != len(used) or set(used) != {key for key in usable if key[1] in curved}:
            raise ValueError("curve uses need one entry per run with a response curve")
        if any(item.extrapolated_replications > usable[item.assumption, item.scenario] for item in self.curve_uses):
            raise ValueError("extrapolated replications exceed usable replications")
        for pair in self.comparisons:
            first, second = pair.sides
            counted = [stats for name, stats in pair.other_measures.items() if COMPARED_MEASURES[name] == "count"]
            if units[first] != units[second] and any(
                stats.defined for stats in (pair.absolute, pair.relative, *counted)
            ):
                raise ValueError("runs that count different units cannot be compared by count")
            if "batch" in (units[first], units[second]) and any(
                stats.defined for name, stats in pair.other_measures.items() if name.startswith("merge_queue.")
            ):
                raise ValueError("queue entries that are batches cannot be compared")
            attempts = pair.other_measures.get("friction.attempts_per_integrated_increment")
            if units[first] != units[second] and {first[1], second[1]} <= set(queued) and attempts and attempts.defined:
                raise ValueError("attempts of queued batches and of queued pull requests cannot be compared")
        return self

    @model_validator(mode="after")
    def check_summaries(self) -> Self:
        for row in self.rows:
            if row.event_probability is not None and row.event_probability.trials != row.summary.defined:
                raise ValueError("event probability trials must equal defined replications")
        for pair in self.comparisons:
            if pair.more_merges.trials != pair.absolute.defined:
                raise ValueError("paired probability trials must equal defined pairs")
        summaries = [row.summary for row in self.rows]
        summaries.extend(
            stats
            for pair in self.comparisons
            for stats in (pair.absolute, pair.relative, pair.merges_per_added_arrival, *pair.other_measures.values())
            if stats is not None
        )
        for stats in summaries:
            if (
                stats.total != self.requested_replications
                or min(stats.defined, stats.excluded) < 0
                or stats.defined + stats.excluded != stats.total
            ):
                raise ValueError("inconsistent replication counts")
            metrics = (stats.low, stats.median, stats.high)
            if not stats.defined:
                if any(metric != Metric(None, "no_defined_replications") for metric in metrics):
                    raise ValueError("undefined summary requires null values and reasons")
            else:
                values = [metric.value for metric in metrics if metric.value is not None]
                if (
                    len(values) != 3
                    or not all(math.isfinite(value) for value in values)
                    or values != sorted(values)
                    or any(metric.reason is not None for metric in metrics)
                ):
                    raise ValueError("invalid summary quantiles")
        return self


class _ResolvedPoint(BaseModel):
    value: float


class _ResolvedCurve(BaseModel):
    points: list[_ResolvedPoint]

    @property
    def direction(self) -> str:
        values = [point.value for point in self.points]
        steps = list(pairwise(values))
        directions = (("rising", any(a < b for a, b in steps)), ("falling", any(a > b for a, b in steps)))
        return " and ".join(name for name, found in directions if found)


class _ResolvedRetries(BaseModel):
    flake_probability: float | _ResolvedCurve


class _ResolvedConflicts(BaseModel):
    probability: float | _ResolvedCurve
    delay_seconds: list[float] | _ResolvedCurve | None = None


class _ResolvedFriction(BaseModel):
    retries: _ResolvedRetries | None = None
    conflicts: _ResolvedConflicts | None = None


class _ResolvedPipeline(BaseModel):
    max_deployment_attempts: int


class _ResolvedIntegration(BaseModel):
    pipeline: _ResolvedPipeline | None = None
    friction: _ResolvedFriction | None = None


class _ResolvedScenario(BaseModel):
    name: str
    # The bypass of a pull-request run. A batch run has it in its integration policy, also in summary.json.
    bypass: ReviewBypassSettings | None = None
    integration: _ResolvedIntegration | None = None


class _ResolvedOverride(BaseModel):
    origin: str
    first_change_probability: JsonValue = None
    repeat_change_probability: JsonValue = None
    effort_factor: JsonValue = 1


class _ResolvedAssumptions(BaseModel):
    name: str
    service_distribution: JsonValue = None
    service_seconds: JsonValue = None
    effort_multiplier: JsonValue = None
    abandonment: JsonValue = None
    loops: dict[str, JsonValue] = {}
    coordination_seconds: JsonValue = 0
    origin_overrides: list[_ResolvedOverride] = []

    @property
    def inputs(self) -> dict[str, JsonValue]:
        """Name the shared inputs that could be measured as the assumptions file does, so without the safety limits."""
        return {
            "active_service": [self.service_distribution, self.service_seconds],
            "effort_multiplier": self.effort_multiplier,
            "abandonment": self.abandonment,
            "coordination_seconds": self.coordination_seconds,
            **{f"loops.{name}": value for name, value in self.loops.items() if not name.startswith("max_")},
        }

    @property
    def shared(self) -> dict[str, JsonValue]:
        """Return the values of an origin without an override."""
        probabilities = ("first_change_probability", "repeat_change_probability")
        return {"effort_factor": 1, **{name: self.loops.get(name) for name in probabilities}}

    def differences(self, other: Self) -> set[str]:
        """Name the inputs that differ between two sets.

        A set saves the values of every origin, so a difference that both sides take over from their shared values
        is not one of the overrides.
        """
        names = {name for name, value in self.inputs.items() if value != other.inputs.get(name)}
        sides = [{item.origin: item.model_dump() for item in side.origin_overrides} for side in (self, other)]
        for origin in sides[0].keys() | sides[1].keys():
            mine, theirs = sides[0].get(origin, self.shared), sides[1].get(origin, other.shared)
            names |= {
                f"origin_overrides.{origin}.{name}"
                for name in self.shared
                if mine[name] != theirs[name]
                and (mine[name] != self.shared[name] or theirs[name] != other.shared[name])
            }
        return names


class _ResolvedExperiment(BaseModel):
    scenarios: list[_ResolvedScenario]
    assumptions: list[_ResolvedAssumptions] = []

    @property
    def integrations(self) -> dict[str, _ResolvedIntegration]:
        return {item.name: item.integration for item in self.scenarios if item.integration is not None}


class _Resolved(BaseModel):
    """The settings that the report shows and only resolved-scenarios.json has. Every other field is ignored."""

    schema_version: Literal[1]
    experiment: _ResolvedExperiment


def _resolved_experiment(results: Path) -> _ResolvedExperiment:
    """Read the declared settings that summary.json lacks; empty if the file is missing or large."""
    try:
        with (results / "resolved-scenarios.json").open("rb") as source:
            payload = source.read(_MAX_RESOLVED_BYTES + 1)
    except FileNotFoundError:
        return _ResolvedExperiment(scenarios=[])
    if len(payload) > _MAX_RESOLVED_BYTES:
        return _ResolvedExperiment(scenarios=[])
    try:
        return _Resolved.model_validate_json(payload).experiment
    except ValidationError:
        raise ValueError("invalid resolved-scenarios.json") from None


def json_values(payload: bytes) -> int:
    """Return a number that the values in a JSON text cannot exceed, without parsing it."""
    return sum(map(payload.count, (b",", b"[", b"{"))) + 1


def check_summary_size(size: int, values: int) -> None:
    """Refuse a summary that takes too much time and memory to read."""
    if size > MAX_SUMMARY_BYTES:
        raise ValueError(f"summary exceeds {MAX_SUMMARY_BYTES // 2**20} MiB")
    if size > _UNCOUNTED_SUMMARY_BYTES and values > MAX_SUMMARY_VALUES:
        raise ValueError(f"summary exceeds {MAX_SUMMARY_VALUES} values")


def _read_summary(results: Path) -> Summary:
    """Read the saved measures. No message repeats a value or an unknown key of the file."""
    with (results / "summary.json").open("rb") as source:
        payload = source.read(MAX_SUMMARY_BYTES + 1)
    check_summary_size(len(payload), json_values(payload))
    try:
        return Summary.model_validate_json(payload)
    except ValidationError as error:
        errors = error.errors(include_url=False, include_input=False)
    # Not only the first error: Pydantic before 2.14.2 lists unknown keys before the version.
    if any(item["loc"] == ("schema_version",) for item in errors):
        raise ValueError("unsupported summary.json schema version")
    first = errors[0]
    # The JSON parser and the checks in this module use fixed texts. The others mean little without their location,
    # which can hold an unknown key.
    if first["type"] in ("json_invalid", "value_error"):
        raise ValueError(f"invalid summary.json: {first['msg'].removeprefix('Value error, ')}")
    raise ValueError("invalid summary.json")


def markdown(value: str) -> str:
    """Escape metadata as literal text, including HTML, pipes and newlines."""
    return "".join(
        f"&#{ord(c)};" if c in "\\`*_{}[]<>()#+-.!|&\"'" or ord(c) < 32 or ord(c) == 127 else c for c in value
    )


def _number(value: float | None) -> str:
    return "null" if value is None else f"{value:.6g}"


def _interval(summary: MetricSummary) -> str:
    return f"{_number(summary.median.value)} [{_number(summary.low.value)}, {_number(summary.high.value)}]"


def _range(summary: MetricSummary) -> str:
    return f"{_interval(summary)}; {summary.defined}/{summary.total} defined"


def _probability(probability: Probability) -> str:
    return (
        f"{probability.successes}/{probability.trials}; {_number(probability.estimate.value)} "
        f"[95% Wilson: {_number(probability.low)}, {_number(probability.high)}]"
    )


def _at_limit(count: ReplicationCount) -> str:
    reached = count.deployment_limit_reached
    return _cell(None) if reached is None else f"{reached} of {count.usable}"


def _replication_counts(summary: Summary) -> str:
    truncated = sum(count.engine_truncated for count in summary.replication_counts)
    limited = sum(count.deployment_limit_reached or 0 for count in summary.replication_counts)
    runs = sum(count.requested for count in summary.replication_counts)
    causes = [
        f"{number} of {runs} runs {cause}"
        for number, cause in ((truncated, "engine-truncated"), (limited, "at the deployment limit"))
        if number
    ]
    ranking = (
        f"Policy ranking disabled: {' and '.join(causes)}, which marks the whole comparison incomplete."
        if causes
        else "No policy ranking is produced."
    )
    return (
        f"{ranking}\n\n"
        "Replication counts per assumption/scenario. An engine-truncated run contributes no outcome values, "
        "including merges before truncation; zero usable runs leave outcomes undefined, never zero."
        + (
            " A run at the deployment limit is usable, but has no deployment measures: one of its increments needed "
            "more deployment attempts than max&#95;deployment&#95;attempts allows. Its integration, review and "
            "friction measures are complete."
            if limited
            else ""
        )
        + "\n\n"
        "| Assumption | Scenario | Requested | Usable | Engine-truncated |"
        + (" At the deployment limit |" if limited else "")
        + "\n| --- | --- | --- | --- | --- |"
        + (" --- |" if limited else "")
        + "\n"
        + "\n".join(
            f"| {markdown(count.assumption)} | {markdown(count.scenario)} | "
            f"{count.requested} | {count.usable} | {count.engine_truncated} |"
            + (f" {_at_limit(count)} |" if limited else "")
            for count in summary.replication_counts
        )
    )


def _causes(reasons: dict[str, int], excluded: int) -> list[str]:
    if excluded and not reasons:
        reasons = {"not_recorded": excluded}
    return [f"{markdown(reason)}: {count}" for reason, count in sorted(reasons.items())]


def _cell(stats: MetricSummary | None) -> str:
    return f"null ({markdown('not_recorded')})" if stats is None else _interval(stats)


def _in_words(summary: Summary, stats: MetricSummary, causes: Collection[str]) -> bool:
    """Tell whether a cell says "no value" instead of null; reports without an integration policy keep null."""
    return bool(summary.integration_policies) and not stats.defined and len(causes) == 1


def _row_cell(summary: Summary, row: SummaryRow | None) -> str:
    if row is not None and _in_words(summary, row.summary, row.undefined_reasons):
        return f"no value ({markdown(*row.undefined_reasons)})"
    return _cell(None if row is None else row.summary)


# Goes before the first mention in a report.
_TRUNK_BREAKAGE = (
    "Trunk breakage means that changes pass their checks separately but break trunk, the main branch, once combined. "
)


def _trunk_breakage(summary: Summary) -> str:
    """Return the limitation that belongs beside every comparison of runs with and without a queue."""
    if not summary.merge_queues:
        return ""
    return (
        "Trunk breakage is not modeled, with or without a merge queue. A queue exists to prevent it, so these numbers "
        "leave out its main benefit and are not a net result.\n\n"
    )


def _batched(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies}


def _queued_batches(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies if item.gate == "merge_queue"}


def _queued_pull_requests(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.merge_queues} - _queued_batches(summary)


def _pull_request_runs(summary: Summary) -> list[tuple[str, str]]:
    batched = _batched(summary)
    return list(dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario not in batched))


def _pull_request_pairs(summary: Summary) -> list[Comparison]:
    """Return the comparisons in which both runs merge pull requests, so that merges can be compared."""
    batched = _batched(summary)
    return [pair for pair in summary.comparisons if not batched & {scenario for _, scenario in pair.sides}]


def _batch_pairs(summary: Summary) -> list[Comparison]:
    batched = _batched(summary)
    return [pair for pair in summary.comparisons if batched & {scenario for _, scenario in pair.sides}]


def _left_out(summary: Summary) -> str:
    """Say where the comparisons are that a table of pull requests lacks."""
    if not _batch_pairs(summary):
        return ""
    return (
        "Comparisons with a run that has an integration policy are left out; they are under Comparisons with an "
        "integration policy. "
    )


def _review_queue(summary: Summary, measures: str) -> str:
    """Tell the older queue measures apart from the merge queue, in reports that have both."""
    return f"{measures} cover the review queue, not the merge queue. " if summary.merge_queues else ""


def _clocks(summary: Summary) -> str:
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    populations = [(run, level) for run in _pull_request_runs(summary) for level in ("all_work", "new_ready")]
    if not populations:
        return ""

    def cells(run: tuple[str, str], level: str, names: tuple[str, ...]) -> str:
        found = [rows.get((*run, f"{level}.{name}")) for name in names]
        return " | ".join(_row_cell(summary, row) for row in found)

    def undefined(run: tuple[str, str], metric: str) -> str:
        total = summary.requested_replications
        row = rows.get((*run, metric))
        excluded, reasons = (total, {}) if row is None else (row.summary.excluded, row.undefined_reasons)
        return f"{excluded} of {total} ({', '.join(_causes(reasons, excluded))})" if excluded else "-"

    def label(run: tuple[str, str], level: str) -> str:
        return " | ".join(markdown(value) for value in (*run, level))

    return (
        "\n\n### Review clocks and open work\n\n"
        + _trunk_breakage(summary)
        + "Each run has its own median and p95 over pull requests. The cells give the median [5%, 95%] over the runs "
        "with a value. The sample size covers every run that was not truncated, so it can be zero beside a median. "
        "Clocks are in seconds unless marked (count).\n\n"
        "- First reviews: decided in the measurement window, by an approval or requested changes.\n"
        "- Reviewed merges: merged in the window after human review. For each, the times before and after the "
        "first review start add up to ready to merge, but medians and p95s need not.\n"
        "- All merges: reviewed merges plus bypassed ones, which had no human review.\n"
        "- First review start to merge: not review effort. It also includes repeat queue waits, author response, "
        "off-duty time, repeated checks and the declared coordination delay after approval.\n"
        "- Queue waits: time until a reviewer starts, including reviewers' off-duty time. A repeat wait of zero means "
        "no repeat visit, or that each one started at once.\n"
        "- Active review: simulated work, based on assumed effort. The other times are elapsed time.\n"
        "- Initial verification: all checks before the first review.\n"
        "- Author response: fixes after requested changes and failed checks, also before the first review. "
        "Zero means no fix was needed, or fixes take no time.\n"
        "- Open work: every ready pull request until merge or closure. An arrival sees the count just before any "
        "event at its time.\n"
        "- new&#95;ready: only pull requests that became ready in the window, so its arrivals do not see older ones. "
        "all&#95;work: also those already open when it starts."
        + (
            "\n- With a merge queue, the coordination delay comes before a pull request enters that queue. First "
            "review start to merge includes the time in it, and author response includes fixes after an ejection for "
            "a failure or conflict."
            if _queued_pull_requests(summary)
            else ""
        )
        + "\n\n| Assumption | Scenario | Population | Clock | Median | p95 | Sample size per run | Undefined runs |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {label(run, level)} | {clock} | {cells(run, level, (f'{name}_median', f'{name}_p95', sample))} | "
            f"{undefined(run, f'{level}.{name}_median')} |"
            for run, level in populations
            for clock, name, sample in CLOCKS
        )
        + "\n\n| Assumption | Scenario | Population | Reviewed merges | Bypassed merges | Closed without merge | "
        "Open at the end | Open work, time average |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {label(run, level)} | "
            + cells(run, level, ("reviewed_merges", "unreviewed_merges", "abandonments", "wip_end", "wip_time_average"))
            + " |"
            for run, level in populations
        )
    )


def _run_table(
    runs: Iterable[tuple[str, str]], columns: tuple[tuple[str, str], ...], cell: Callable[[tuple[str, str, str]], str]
) -> str:
    return (
        f"| Assumption | Scenario | {' | '.join(label for label, _ in columns)} |\n"
        f"| --- | --- |{' --- |' * len(columns)}\n"
        + "\n".join(
            f"| {markdown(assumption)} | {markdown(scenario)} | "
            + " | ".join(cell((assumption, scenario, metric)) for _, metric in columns)
            + " |"
            for assumption, scenario in runs
        )
    )


def _workload(summary: Summary) -> str:
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    usable = {(count.assumption, count.scenario): count.usable for count in summary.replication_counts}
    runs = _pull_request_runs(summary)
    if not runs:
        return ""

    def cell(key: tuple[str, str, str]) -> str:
        row = rows.get(key)
        if row is None or row.summary.defined == usable[key[:2]]:
            return _row_cell(summary, row)
        return _reasoned_cell(rows, key, in_words=bool(summary.integration_policies))

    def table(columns: tuple[tuple[str, str], ...]) -> str:
        return _run_table(runs, columns, cell)

    return (
        "\n\n### Work balance and reviewer service\n\n"
        + _trunk_breakage(summary)
        + "Both tables cover all&#95;work, as defined above. In every run, open at the start plus arrivals, less "
        "merges and closures without merge, gives open at the end. The cells give the median [5%, 95%] over the "
        "usable runs with a value, which need not add up. Work left open describes this window only, not what happens "
        "later or what limits the flow.\n\n"
        + table(
            (
                ("Open at the start", "all_work.wip_start"),
                ("Arrivals", "all_work.arrivals"),
                ("Merges", "all_work.merges"),
                ("Closed without merge", "all_work.abandonments"),
                ("Open at the end", "all_work.wip_end"),
            )
        )
        + "\n\nAll columns except utilization are in seconds. Queue wait adds up the time in the review queue during "
        "the window. Demanded service is the full assumed effort of every visit that enters the review queue in the "
        "window, finished or not. Consumed service is the review done in the window, also for earlier visits, so "
        "either can be larger. Service on repeat visits is the part of consumed service after a pull request's first "
        "visit. Utilization is consumed service divided by duty. Without duty it is undefined, but work still "
        "waits.\n\n"
        + table(
            (
                ("Queue wait", "all_work.queue_wait_seconds"),
                ("Duty", "review_service.duty_seconds"),
                ("Utilization", "all_work.review_utilization"),
                ("Demanded service", "review_service.demanded_seconds"),
                ("Consumed service", "review_service.consumed_seconds"),
                ("Service on repeat visits", "review_service.repeat_visit_seconds"),
            )
        )
    )


def _reasoned_cell(
    rows: dict[tuple[str, str, str], SummaryRow], key: tuple[str, str, str], *, in_words: bool = True
) -> str:
    row = rows.get(key)
    if row is None:
        return _cell(None)
    if not row.summary.excluded:
        return _interval(row.summary)
    if in_words and not row.summary.defined and len(row.undefined_reasons) == 1:
        return f"no value ({markdown(*row.undefined_reasons)})"
    causes = ", ".join(_causes(row.undefined_reasons, row.summary.excluded))
    return f"{_interval(row.summary)}; undefined in {row.summary.excluded} of {row.summary.total} ({causes})"


def _merge_queue(summary: Summary) -> str:
    """Show the queue measures of the runs that have a queue; empty when none has one."""
    if not summary.merge_queues:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    queued = {item.scenario for item in summary.merge_queues}
    batches = _queued_batches(summary)
    runs = dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario in queued)

    def cell(key: tuple[str, str, str]) -> str:
        assumption, scenario, metric = key
        if scenario in batches and metric == "all_work.merges":
            metric = "integration.integrated_batches"
        # A report without an integration policy keeps the form it had before there were any.
        return _reasoned_cell(rows, (assumption, scenario, metric), in_words=bool(summary.integration_policies))

    def table(*columns: tuple[str, str]) -> str:
        return _run_table(runs, columns, cell)

    return (
        "\n\n### Merge queue\n\n"
        + _trunk_breakage(summary)
        + (
            "**In a run with an integration policy, an entry is a batch.** The builds of the queue are its only "
            "verification. A batch can hold several increments, so do not compare counts or times per entry with a "
            "queue of pull requests, or of batches that are packaged differently. Compare the time from ready to "
            "integration instead. A build repeated because an increment left its batch counts under member left, and "
            "a batch counts as abandoned when its last increment leaves. Checks per merge have no value, because a "
            "batch has no checks outside the queue. Its failures come from the assumption set, and its conflicts and "
            "flakes from friction. What the scenario does not declare there has no value, which is not a zero.\n\n"
            if batches
            else ""
        )
        + "Only runs with a merge queue have these measures. "
        "An entry is one stay in the queue, so a pull request that returns after an ejection counts again. The cells "
        "give the median [5%, 95%] over the runs where a value is defined, and say how many runs have none"
        + (", or give only the reason if it is the same for all runs" if summary.integration_policies else "")
        + ".\n\n"
        "| Scenario | Isolation | Maximum group size | Maximum concurrent builds | Build durations |"
        f"{' Entries |' if batches else ''}\n"
        f"| --- | --- | --- | --- | --- |{' --- |' if batches else ''}\n"
        + "\n".join(
            f"| {markdown(item.scenario)} | {_isolation(item.isolation)} | {item.max_group_size} | "
            f"{item.max_concurrent_builds} | {'vary' if item.build_durations_vary else 'constant'} |"
            + (f" {'batches' if item.scenario in batches else 'pull requests'} |" if batches else "")
            for item in summary.merge_queues
        )
        + "\n\nTimes are in seconds. Enqueue to merge covers entries that merge in the window; "
        + ("the time from ready to merge or integration" if batches else "ready-to-merge time above")
        + " also includes everything before the last enqueue. Enqueue to group start covers entries whose group "
        "starts in the window, whatever happens to them later. An entry ejected for a conflict counts, because it "
        "leaves when its group starts. Entries left at the end have no time to merge, and "
        "those still waiting no time to start, so a growing queue can show short times.\n\n"
        + table(
            ("Enqueue to merge, median", "merge_queue.enqueue_to_merge_median"),
            ("Enqueue to merge, p95", "merge_queue.enqueue_to_merge_p95"),
            ("Merged entries", "all_work.merges"),
            ("Enqueue to group start, median", "merge_queue.enqueue_to_start_median"),
            ("Enqueue to group start, p95", "merge_queue.enqueue_to_start_p95"),
            ("Entries whose group started", "merge_queue.started_entries"),
        )
        + "\n\nQueue length counts all entries: waiting, building, or passed behind an earlier group. "
        "Build-concurrency utilization is the share of the declared build slots in use. It is not runner utilization, "
        "because runner capacity is not modeled.\n\n"
        + table(
            ("Queue length, time average", "merge_queue.length_time_average"),
            ("Queue length, peak", "merge_queue.length_peak"),
            ("Build-concurrency utilization", "merge_queue.build_concurrency_utilization"),
            ("Entries left at the end", "merge_queue.censored_entries"),
        )
        + "\n\nBuilds count if they start in the window. In every run, the five causes add up to all builds. An "
        "earlier ejection is any departure without a merge from an earlier group"
        + (", or an increment that left a batch in it" if batches else "")
        + "; if the restarted group then "
        "bisects, its halves count under bisect. Builds per merge divides all builds, also those for entries that "
        "never merge, by the merges in the window; builds for entries left at the end raise it too. Checks per merge "
        "is the mean number of verification attempts of the pull requests merged in the window; group builds are not "
        "included.\n\n"
        + table(
            ("Builds", "merge_queue.builds"),
            ("New group", "merge_queue.new_group_builds"),
            ("Bisect", "merge_queue.bisect_builds"),
            ("Flaky retry", "merge_queue.flaky_retry_builds"),
            ("Member left", "merge_queue.member_left_builds"),
            ("Earlier ejection", "merge_queue.earlier_ejection_builds"),
            ("Builds per merge", "merge_queue.builds_per_merge"),
            ("Checks per merge", "all_work.verification_attempts_per_merge"),
        )
        + "\n\nGroup size counts the members of a group's first build, without those that left for a conflict. "
        "A group whose entries all left for a conflict has no build and does not count. "
        "Each run has its own 5%, median and 95% over the groups that start in the window.\n\n"
        + table(
            ("Groups started", "merge_queue.new_group_builds"),
            ("Group size, 5%", "merge_queue.group_size_p05"),
            ("Group size, median", "merge_queue.group_size_median"),
            ("Group size, 95%", "merge_queue.group_size_p95"),
        )
        + "\n\nEvery entry that leaves in the window either merges or is ejected for one of these reasons. "
        "Superseded is always zero, because no queued pull request gets a new revision in this model. "
        + ("For pull requests, failures, " if batches else "Failures, ")
        + "conflicts and exhausted retries are also always zero in a scenario that leaves their probability at zero, "
        "the default; resolved-scenarios.json has the values.\n\n"
        + table(
            ("Merged", "all_work.merges"),
            ("Member failure", "merge_queue.member_failure_ejections"),
            ("Merge conflict", "merge_queue.merge_conflict_ejections"),
            ("Retries exhausted", "merge_queue.retry_exhausted_ejections"),
            ("Abandoned", "merge_queue.abandoned_ejections"),
            ("Superseded", "merge_queue.superseded_ejections"),
        )
    )


def _batch_trunk_breakage(summary: Summary) -> str:
    """Return the limitation that belongs beside every measure of an integration policy."""
    conflicts = any(item.friction and item.friction.conflict_probability for item in summary.integration_policies)
    return (
        "Trunk breakage is not modeled: a batch verified against an older trunk always integrates cleanly"
        + (", unless a declared conflict stops it before it integrates" if conflicts else "")
        + ". These results do not show that risk, and do not mean that it is absent.\n\n"
    )


_ACROSS_ASSUMPTION_SETS = (
    "A comparison between assumption sets shows how much the result depends on the assumptions, not the effect of a "
    "change. If the scenarios differ too, it mixes both."
)


def _exact(value: float) -> str:
    """Show a declared value in full, unlike a measured one."""
    return str(value).removesuffix(".0")


def _packaging(item: IntegrationSettings) -> str:
    def span(smallest: float, largest: float, maximum: float) -> str:
        drawn = _exact(smallest) if smallest == largest else f"{_exact(smallest)} to {_exact(largest)}"
        return f"{drawn} (maximum {_exact(maximum)})"

    rule = item.packaging
    if rule is None:
        return "one increment per batch | 1 | none | none"
    size = span(rule.smallest_batch_size, rule.largest_batch_size, rule.max_batch_size)
    age = span(rule.smallest_batch_age_seconds, rule.largest_batch_age_seconds, rule.max_batch_age_seconds)
    return f"bounded | {size} | {age} | {'none' if rule.cadence_seconds is None else _exact(rule.cadence_seconds)}"


def _review(item: IntegrationSettings) -> str:
    if item.bypass is None:
        return markdown(item.review)
    eligible = item.bypass.eligible_fraction
    return (
        f"{markdown(item.review)}, bypass: eligible {'as labeled' if eligible is None else _exact(eligible)}, "
        f"audited {_exact(item.bypass.audit_fraction)}"
    )


def _reviewed_after(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies if item.review != "blocking_review"}


def _reviewed_before(summary: Summary) -> set[str]:
    """Return the scenarios in which a batch can get a blocking review."""
    return {
        item.scenario
        for item in summary.integration_policies
        if item.review == "blocking_review"
        and item.bypass != ReviewBypassSettings(eligible_fraction=1, audit_fraction=0)
    }


def describe_unset_eligibility(names: Collection[str]) -> str:
    """Say that these scenarios bypass nothing, because no arrival of an experiment has a label of its own."""
    return (
        f"No review is bypassed in {', '.join(names)}, because bypass is set without eligible_fraction. No work is "
        "then eligible, and every review takes place as without a bypass. Results that match a run without the bypass "
        "say nothing about bypassing review. To simulate a bypass, set eligible_fraction under bypass to the assumed "
        "probability, from 0 to 1, that a pull request, or each increment of a batch, may skip review. Then simulate "
        "again."
    )


def _unset_eligibility(summary: Summary, declared: _ResolvedExperiment) -> str:
    bypasses = [
        *((item.scenario, item.bypass) for item in summary.integration_policies),
        *((item.name, item.bypass) for item in declared.scenarios),
    ]
    names = sorted(name for name, bypass in bypasses if bypass is not None and bypass.eligible_fraction is None)
    return f"\n\n**Incomplete review bypass.** {describe_unset_eligibility([*map(markdown, names)])}" if names else ""


def _bypassing(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies if item.bypass is not None}


def _deploying(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies if item.pipeline is not None}


def _frictional(summary: Summary) -> set[str]:
    return {item.scenario for item in summary.integration_policies if item.friction is not None}


def _integration(summary: Summary) -> str:
    """Show the measures of runs with an integration policy; empty when none has one."""
    if not summary.integration_policies:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    runs = list(dict.fromkeys((row.assumption, row.scenario) for row in summary.rows))
    batch_runs = [run for run in runs if run[1] in _batched(summary)]
    reviewed_before = _reviewed_before(summary)
    gate = "gate, merge queue, " if _queued_batches(summary) else ""
    friction = ", friction" if any(item.friction for item in summary.integration_policies) else ""
    sized = [
        item.scenario
        for item in summary.integration_policies
        if item.friction and any(value.curve_input == "batch_size" for value in item.friction.values)
    ]

    def table(shown: list[tuple[str, str]], *columns: tuple[str, str]) -> str:
        return _run_table(shown, columns, lambda key: _reasoned_cell(rows, key))

    return (
        "\n\n### Integration policies\n\n"
        + (_trunk_breakage(summary) or _TRUNK_BREAKAGE)
        + _batch_trunk_breakage(summary)
        + "These runs package the arriving work into batches. A work increment is one arrival, which is one pull "
        "request in a run without an integration policy. Integration is the moment a batch reaches trunk in the "
        "model. It is neither a deployment nor a release.\n\n"
        "short&#95;lived&#95;pull&#95;request and long&#95;lived&#95;pull&#95;request are names for the packaging "
        f"declared here, and differ in nothing else. With the same packaging, {gate}review{friction} and bypass they "
        "give the same "
        + ("integration results. " if _deploying(summary) else "results. ")
        + (
            "direct&#95;to&#95;trunk has no pull-request branch, and so no branch lifetime. With the same packaging, "
            f"{gate}review{friction} and bypass it integrates work at the same times as they do. "
            if any(item.policy == "direct_to_trunk" for item in summary.integration_policies)
            else ""
        )
        + "The size and "
        "age limits are the smallest and largest a batch can draw, already lowered to the declared maximum; "
        "resolved-scenarios&#46;json lists every value. A batch closes at its size, its age or the next cadence "
        "boundary, whichever comes first. Ages and cadence are in seconds.\n\n"
        "| Scenario | Integration policy | Gate | Review | Packaging | Batch size limit | Batch age limit | Cadence |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(item.scenario)} | {markdown(item.policy)} | {markdown(item.gate)} | "
            f"{_review(item)} | {_packaging(item)} |"
            for item in summary.integration_policies
        )
        + "\n\n**Two rules of the model can favor batches.** First, one verification attempt"
        + (", or one build of a merge queue," if _queued_batches(summary) else "")
        + " takes the same time for a batch of any size, which can favor large batches. "
        + (
            f"In {', '.join(map(markdown, sized))}, friction also follows a declared curve over batch&#95;size. "
            if sized
            else ""
        )
        + "Second, an increment that has passed verification in a batch keeps that result, also after requested "
        "changes. A pull request then draws it again and can fail. If the batch is verified again, that takes the "
        "full time, but such an increment cannot make it fail."
        + (
            "\n\nWith the gate merge&#95;queue, a batch enters the merge queue above instead of being verified on its "
            "own. A blocking review comes before the queue, also again after a failure or conflict in it. The "
            "verification time of an assumption set and its limit of verification attempts have no effect on such a "
            "batch; the build times and limits of the queue apply."
            if _queued_batches(summary)
            else ""
        )
        + (
            "\n\nA review bypass means that no human review is scheduled for a batch, before or after it integrates, "
            "if every increment in it is eligible and none is audited. Every other batch of the scenario gets blocking "
            "review. Bypassed work is unreviewed, and the results say nothing about its safety. Removing reviews "
            "also removes the changes they would have requested."
            if _bypassing(summary)
            else ""
        )
        + "\n\nThe next table accounts for every increment seen in the measurement window, also in runs without an "
        "integration policy. In every run, open at the start plus ready in the window equals integrated plus abandoned "
        "plus open at the end. The cells give the median [5%, 95%] over the runs where a value is defined, which need "
        "not add up; replications&#46;jsonl has each run. Time from ready to integration has one sample per integrated "
        "increment and includes the wait for its batch to close. Increments still open at the end have no such time, "
        "so a growing backlog can show short times. Times are in seconds."
        + (
            " Integrated work can still wait for its review: read this table beside Review after integration."
            if _reviewed_after(summary)
            else ""
        )
        + "\n\n"
        + table(
            runs,
            ("Open at the start", "integration.open_increments_start"),
            ("Ready in the window", "integration.ready_increments"),
            ("Integrated", "integration.integrated_increments"),
            ("Abandoned", "integration.abandoned_increments"),
            ("Open at the end", "integration.open_increments_end"),
            ("Ready to integration, median", "integration.ready_to_integration_median"),
            ("Ready to integration, p95", "integration.ready_to_integration_p95"),
        )
        + "\n\nBatch size, batch age and branch lifetime cover the batches that integrate in the window, with their "
        "whole history, also before it. Batch size counts the increments that integrate. Batch age runs from the "
        "readiness of the first increment until packaging closes the batch. Branch lifetime starts at the same moment "
        "and ends when the batch integrates; it is a result, not an input. Batches open at the end, including those "
        "that packaging still holds open, have none of the three. Ages and lifetimes are in seconds.\n\n"
        + table(
            batch_runs,
            ("Integrated batches", "integration.integrated_batches"),
            *([("Increments that bypassed review", "integration.bypassed_increments")] if _bypassing(summary) else []),
            ("Batch size, median", "integration.batch_size_median"),
            ("Batch size, p95", "integration.batch_size_p95"),
            ("Batch age, median", "integration.batch_age_median"),
            ("Batch age, p95", "integration.batch_age_p95"),
            ("Branch lifetime, median", "integration.branch_lifetime_median"),
            ("Branch lifetime, p95", "integration.branch_lifetime_p95"),
            ("Batches open at the end", "integration.open_batches_end"),
        )
        + (
            "\n\nThe next table counts batches and their blocking reviews. A batch waits from the moment it needs a "
            "blocking review until a reviewer starts it, all its increments leave or the window ends, and again before "
            "each repeat review. A batch in verification, rework, a conflict delay or a merge queue does not wait "
            "here, nor does one whose review pauses while its reviewer is off duty. Waiting batches have not "
            "integrated, unlike items that wait for a review after integration. The time average covers the whole "
            "window, and the peak leaves out waits that take no time. Completed reviews end in the window with an "
            "approval or requested changes, and each counts once, however many increments it covers. Batches of "
            "another size are another unit, so do not subtract these counts from those of a run that packages "
            "differently, or from the review queue of pull requests. Scenarios that review only after integration, or "
            "whose bypass has eligible 1 and audited 0, have no such queue and are left out.\n\n"
            + table(
                [run for run in batch_runs if run[1] in reviewed_before],
                ("Batches waiting, time average", "integration.blocking_review_queue_time_average"),
                ("Batches waiting, peak", "integration.blocking_review_queue_peak"),
                ("Blocking reviews completed", "integration.completed_blocking_reviews"),
                ("Reviews requesting changes", "integration.blocking_reviews_requesting_changes"),
            )
            if reviewed_before
            else ""
        )
        + "\n\nReviewer service has the same meaning as for pull requests. The effort of a batch is the sum over its "
        "increments at every visit. All columns except utilization are in seconds.\n\n"
        + table(
            batch_runs,
            ("Duty", "review_service.duty_seconds"),
            ("Utilization", "all_work.review_utilization"),
            ("Demanded service", "review_service.demanded_seconds"),
            ("Consumed service", "review_service.consumed_seconds"),
            ("Service on repeat visits", "review_service.repeat_visit_seconds"),
        )
    )


def _post_integration_review(summary: Summary) -> str:
    """Show the review items of runs that review after integration; empty when none does."""
    scenarios = _reviewed_after(summary)
    if not scenarios:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    runs = list(dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario in scenarios))
    queued = scenarios & _queued_batches(summary)

    def table(*columns: tuple[str, str]) -> str:
        return _run_table(runs, columns, lambda key: _reasoned_cell(rows, key))

    return (
        "\n\n### Review after integration\n\n"
        + _batch_trunk_breakage(summary)
        + "These runs integrate a batch as soon as its verification passes"
        + (", or when it merges from its merge queue" if queued else "")
        + ". The batch then creates one review item, "
        "which waits for a reviewer other than its author. Integration here does not mean that anyone reviewed the "
        "work. The same batch in the same packaging can integrate earlier than with blocking review, because it does "
        "not wait for its review. That one review is still due.\n\n"
        "Remediation after a post-integration finding is not modeled. A finding is counted, but it causes no rework, "
        "no second review and no change to the integration, so its cost and time are missing from every result of "
        "these runs. A finding is an assumed review outcome, not a defect.\n\n"
        "The first table accounts for every review item seen in the window. In every run, debt at the start plus items "
        "created equals reviews completed plus debt at the end. The cells give the median [5%, 95%] over the runs "
        "where a value is defined, which need not add up. Review debt is every item whose review is unfinished, "
        "whether it waits or is in review. It is neither a completed review nor a failed integration. Unreviewed "
        "increments are the integrated work in the debt at the end. Debt age runs from integration to the end of the "
        "window, in seconds.\n\n"
        + table(
            ("Review debt at the start", "post_integration_review.review_debt_start"),
            ("Items created", "post_integration_review.created_items"),
            ("Reviews completed", "post_integration_review.completed_items"),
            ("Review debt at the end", "post_integration_review.review_debt_end"),
            ("Unreviewed increments at the end", "post_integration_review.unreviewed_increments_end"),
            ("Debt age, median", "post_integration_review.review_debt_age_median"),
            ("Debt age, p95", "post_integration_review.review_debt_age_p95"),
        )
        + "\n\nTimes are in seconds. The time to review start has one sample per review that starts in the window, and "
        "the time to completion one per review that completes in it. Work that still waits has neither, so these times "
        "can stay short, or have no value, while review debt grows. Read them beside the debt above. Reviews with "
        "findings are part of the completed reviews.\n\n"
        + table(
            ("Reviews started", "post_integration_review.started_reviews"),
            ("Integration to review start, median", "post_integration_review.integration_to_review_start_median"),
            ("Integration to review start, p95", "post_integration_review.integration_to_review_start_p95"),
            ("Reviews completed", "post_integration_review.completed_items"),
            ("Integration to completion, median", "post_integration_review.integration_to_review_completion_median"),
            ("Integration to completion, p95", "post_integration_review.integration_to_review_completion_p95"),
            ("Reviews with findings", "post_integration_review.reviews_with_findings"),
        )
        + "\n\nItems waiting are integrated batches whose review has not started. They are not the queue of work that "
        "waits for a review before it integrates. Duty is in seconds, and utilization is the share of it that "
        "reviewers spend on reviews.\n\n"
        + table(
            ("Items waiting, time average", "post_integration_review.waiting_items_time_average"),
            ("Items waiting, peak", "post_integration_review.waiting_items_peak"),
            ("Duty", "review_service.duty_seconds"),
            ("Utilization", "all_work.review_utilization"),
        )
    )


def _schedule(item: PipelineSettings) -> str:
    if item.cadence_seconds is not None:
        return f"every {_exact(item.cadence_seconds)} s"
    if item.timezone is not None:
        return f"weekly times: {item.weekly_times}, {markdown(item.timezone)}"
    return "none"


def _limited(summary: Summary, runs: Iterable[tuple[str, str]]) -> list[ReplicationCount]:
    """Return the counts of those runs in which a replication reached the deployment limit."""
    chosen = set(runs)
    return [
        count
        for count in summary.replication_counts
        if count.deployment_limit_reached and (count.assumption, count.scenario) in chosen
    ]


def _named(counts: Iterable[ReplicationCount]) -> str:
    return ", ".join(
        f"{markdown(count.assumption)} / {markdown(count.scenario)} ({_at_limit(count)})" for count in counts
    )


def _left_out_deployments(summary: Summary, runs: Iterable[tuple[str, str]]) -> str:
    """Say that the deployment values lack the replications with the most failures."""
    limited = _limited(summary, runs)
    if not limited:
        return ""
    partly = [count for count in limited if count.deployment_limit_reached != count.usable]
    wholly = [count for count in limited if count.deployment_limit_reached == count.usable]
    return (
        (
            "**Some deployment values below can look better than they are.** They leave out the replications that "
            "reached the deployment limit, which are those with the most failed or flaky attempts for one increment: "
            f"{_named(partly)}. If these replications also had more work, counts of deployed increments can look lower "
            "than they are, and times to deployment can err either way. "
            if partly
            else ""
        )
        + (
            "**Some runs have no deployment values, because every usable replication reached the deployment limit**: "
            f"{_named(wholly)}. That is neither a zero nor a good result. "
            if wholly
            else ""
        )
        + "The deployment limit also marks the whole comparison incomplete.\n\n"
    )


def _pipeline(summary: Summary, resolved: Mapping[str, _ResolvedIntegration]) -> str:
    """Show the deployments of runs with a pipeline; empty when none has one."""
    scenarios = _deploying(summary)
    if not scenarios:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    runs = list(dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario in scenarios))
    counts = {(count.assumption, count.scenario): count for count in summary.replication_counts}
    recorded = all(counts[run].deployment_limit_reached is not None for run in runs)

    def cell(key: tuple[str, str, str]) -> str:
        assumption, scenario, metric = key
        if metric == DEPLOYMENT_LIMIT_REACHED:
            return _at_limit(counts[assumption, scenario])
        return _reasoned_cell(rows, key)

    def table(*columns: tuple[str, str]) -> str:
        return _run_table(runs, (("Replications at the deployment limit", DEPLOYMENT_LIMIT_REACHED), *columns), cell)

    def settings(scenario: str, item: PipelineSettings) -> str:
        shortest, longest = _exact(item.shortest_attempt_seconds), _exact(item.longest_attempt_seconds)
        declared = resolved.get(scenario, _ResolvedIntegration()).pipeline
        limit = "see resolved-scenarios&#46;json" if declared is None else declared.max_deployment_attempts
        return (
            f"| {markdown(scenario)} | {markdown(item.trigger)} | {_schedule(item)} | "
            f"{shortest if shortest == longest else f'{shortest} to {longest}'} | "
            f"{_exact(item.increment_failure_probability)} | {_exact(item.flake_probability)} | "
            f"{item.max_run_attempts} | {_exact(item.fix_forward_seconds)} | {limit} |"
        )

    return (
        "\n\n### Deployment pipeline\n\n"
        + (_trunk_breakage(summary) or _batch_trunk_breakage(summary))
        + "After a batch integrates, a deployment run takes it to production. Integration and deployment are separate "
        "events, and no deployment changes an integration. One run is in progress at a time, and it carries every "
        "integrated batch that is not yet deployed when it starts. Deployed work has reached production. That does "
        "not mean that users received it.\n\n"
        "A failed run deploys nothing and blocks every later run for the fix-forward delay. **Fix-forward is not "
        "modeled as coding effort.** It is a declared elapsed delay and takes no reviewer time. A failed run is a "
        "workflow event, not evidence of a defect. Rollback, runner capacity and feature activation are not modeled. "
        "All values in this table are declared or calibrated inputs, with their source in model-card&#46;json. "
        "Durations are elapsed seconds.\n\n"
        "| Scenario | Trigger | Schedule | Duration of one attempt | Failure probability per increment | "
        "Flake probability per attempt | Attempts per run, at most | Fix-forward delay | "
        "Attempts per increment, at most |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            settings(item.scenario, item.pipeline) for item in summary.integration_policies if item.pipeline is not None
        )
        + "\n\nThe next table accounts for every integrated increment seen in the measurement window. In every run"
        + (" that has these values" if _limited(summary, runs) else "")
        + ", undeployed at the start plus integrated equals deployed plus undeployed at the end. The cells give the "
        "median [5%, 95%] over the runs where a value is defined, which need not add up. Work that is undeployed at "
        "the end is neither deployed nor failed. It has no time to deployment, so a slow or blocked pipeline can show "
        "short times. Times have one sample per deployed increment and are in seconds."
        + (
            " The column Replications at the deployment limit counts the usable replications in which an increment "
            "would need more attempts than the limit per increment above. They have no deployment values. The "
            "integrated increments still include them, because the pipeline cannot change an integration."
            if recorded
            else ""
        )
        + "\n\n"
        + _left_out_deployments(summary, runs)
        + table(
            ("Undeployed at the start", "pipeline.undeployed_increments_start"),
            ("Integrated", "integration.integrated_increments"),
            ("Deployed", "pipeline.deployed_increments"),
            ("Undeployed at the end", "pipeline.undeployed_increments_end"),
            ("Ready to deployment, median", "pipeline.ready_to_deployment_median"),
            ("Ready to deployment, p95", "pipeline.ready_to_deployment_p95"),
            ("Integration to deployment, median", "pipeline.integration_to_deployment_median"),
            ("Integration to deployment, p95", "pipeline.integration_to_deployment_p95"),
        )
        + "\n\nRuns finished are those that end in the window, successful or failed. They are the denominator of the "
        "run failure rate. A run that is unfinished at the end has no result and does not count. A run fails for a "
        "failing increment, or when every allowed attempt flakes. A run with more increments fails more often at the "
        "same probability per increment, so the rate also depends on packaging and trigger. Increments per successful "
        "run divides the deployed increments by the runs that did not fail. Attempts per deployed increment is a mean "
        "and counts failed runs and flaky retries, also those before the window. Blocked time is the part of the "
        "window that falls in a fix-forward delay, in seconds. Work also waits for runs in progress and, with a "
        "schedule, for the next time."
        + (
            ""
            if recorded
            else " A replication in which an increment would need more attempts than the limit per increment above is "
            "engine-truncated. It has no result at all, not even for its integration."
        )
        + "\n\n"
        + table(
            ("Runs finished", "pipeline.finished_runs"),
            ("Failed for an increment", "pipeline.increment_failure_runs"),
            ("Failed with retries exhausted", "pipeline.retry_exhausted_runs"),
            ("Run failure rate", "pipeline.run_failure_rate"),
            ("Increments per successful run", "pipeline.increments_per_successful_run"),
            ("Attempts per deployed increment", "pipeline.attempts_per_deployed_increment"),
            ("Blocked time", "pipeline.blocked_seconds"),
        )
    )


def _friction_settings(item: FrictionSettings, resolved: _ResolvedFriction) -> str:
    retries, conflicts = resolved.retries, resolved.conflicts

    def shown(value: FrictionValue | None, missing: str, source: float | list[float] | _ResolvedCurve | None) -> str:
        if value is None:
            return missing
        smallest, largest = _exact(value.smallest), _exact(value.largest)
        declared = smallest if smallest == largest else f"{smallest} to {largest}"
        if value.curve_input is None or value.curve_start is None or value.curve_end is None:
            return declared
        fitted = "; fitted, as declared" if value.fitted else ""
        direction = source.direction if isinstance(source, _ResolvedCurve) else ""
        if direction == "falling":
            declared = f"{largest} to {smallest}"
        curve = f"{direction} curve" if direction else "curve"
        return (
            f"{declared}, {curve} over {markdown(value.curve_input)} from {_exact(value.curve_start)} to "
            f"{_exact(value.curve_end)}{fitted}"
        )

    modeled = item.conflict_probability is not None
    return " | ".join(
        (
            shown(item.flake_probability, "not modeled", retries.flake_probability if retries else None),
            "not modeled" if item.max_attempts is None else str(item.max_attempts),
            shown(item.conflict_probability, "not modeled", conflicts.probability if conflicts else None),
            shown(
                item.conflict_delay_seconds,
                "the rework delay" if modeled else "not modeled",
                conflicts.delay_seconds if conflicts else None,
            ),
        )
    )


def _friction(summary: Summary, resolved: Mapping[str, _ResolvedIntegration]) -> str:
    """Show the verification attempts and conflicts of batches; empty when no scenario declares friction."""
    scenarios = _frictional(summary)
    if not scenarios:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    batched = _batched(summary)
    runs = list(dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario in batched))

    def table(*columns: tuple[str, str]) -> str:
        return _run_table(runs, columns, lambda key: _reasoned_cell(rows, key))

    declared = [(item.scenario, item.friction) for item in summary.integration_policies if item.friction is not None]
    fitted = any(value.fitted for _, item in declared for value in item.values)
    queued = _queued_batches(summary)

    def settings(scenario: str, item: FrictionSettings) -> str:
        source = resolved.get(scenario, _ResolvedIntegration()).friction or _ResolvedFriction()
        return f"| {markdown(scenario)} | {_friction_settings(item, source)} |"

    return (
        "\n\n### Verification retries and conflicts\n\n"
        + _batch_trunk_breakage(summary)
        + "**A verification failure, a flake or a conflict is a workflow event, not evidence of a defect or a measure "
        "of developer productivity.** "
        + ("With the gate direct&#95;verification, an" if queued else "An")
        + " attempt without a failing increment can flake. It is then repeated at once, up to the declared number of "
        "attempts. If the last one flakes, the batch returns after the rework delay. A conflict is checked when "
        f"{'such a' if queued else 'a'} batch would integrate. The batch then waits for the conflict delay, which "
        "replaces the rework delay, and is verified again. If it had a blocking review, it is also reviewed again.\n\n"
        + (
            "With the gate merge&#95;queue, the builds of the queue take the place of attempts. One build can verify "
            "several batches, so attempts are not counted here; see the builds under Merge queue. A build without a "
            "failing batch can flake, with the highest probability of its batches. If the retries run out, its "
            "batches return to the end of the queue at once. A conflict is checked when the group of a batch "
            "starts, before the build. The batch then waits for the same delay and, if it had a blocking review, is "
            "reviewed again before it returns to the queue. No verification is repeated, because none has run.\n\n"
            if queued
            else ""
        )
        + "All values in this table are declared inputs, with their source in model-card&#46;json. merge-carlo assumes "
        "no values and no relationship of its own. Delays are elapsed seconds. They are not active effort for "
        "verification or for solving a conflict, and use no reviewer time. A curve is a straight line between its "
        "points and keeps the nearest value outside them.\n\n"
        "| Scenario | Flake probability per attempt | Attempts per verification, at most | "
        "Conflict probability per increment | Conflict delay |\n"
        "| --- | --- | --- | --- | --- |\n"
        + "\n".join(settings(scenario, item) for scenario, item in declared)
        + (
            "\n\nA fitted curve comes with evidence and a passed temporal holdout, as the operator declared them. "
            "merge-carlo did not check either; resolved-scenarios&#46;json has them."
            if fitted
            else ""
        )
        + _curve_uses(summary)
        + "\n\nAttempts finished are those that end in the window with a result. Those with a failing increment, those "
        "that flaked and were retried, and those that flaked as the last allowed attempt are part of them; the others "
        "passed. Attempts in progress at the end have no result, neither passed nor failed. Attempts per integrated "
        "increment is the mean number of attempts that an increment went through until it integrated, also before "
        "the window. An attempt covers a whole batch, so this is not the number of attempts that ran. The cells give "
        "the median [5%, 95%] over the runs where a value is defined."
        + (
            " With the gate merge&#95;queue, attempts per integrated increment is the mean number of builds with a "
            "result that included the batch of an increment. Such a build can repeat because of another batch."
            if queued
            else ""
        )
        + "\n\n"
        + table(
            ("Attempts finished", "friction.finished_attempts"),
            ("With a failing increment", "friction.failed_attempts"),
            ("Flaked and retried", "friction.flaky_retries"),
            ("Flaked with retries exhausted", "friction.exhausted_verifications"),
            ("Attempts in progress at the end", "friction.unfinished_attempts_end"),
            ("Attempts per integrated increment, mean", "friction.attempts_per_integrated_increment"),
        )
        + (
            "\n\nWith the gate direct&#95;verification, every conflict check in the window ends in a conflict or in an "
            "integrated batch. With the gate merge&#95;queue, a batch that passes the check can still be "
            "abandoned or open at the end, and is not checked again if it returns. Conflicts and integrated batches "
            "then do not add up to the checks"
            if queued
            else "\n\nEvery conflict check in the window ends in a conflict or in an integrated batch"
        )
        + ". Conflict delay adds up "
        "the seconds of the window that batches spend in a delay, also batches that never integrate. The mean per "
        "integrated increment covers the whole delay of its batch, also before the window. Work that is still open is "
        "missing from both means, so high friction can show low ones.\n\n"
        + table(
            ("Conflicts", "friction.conflicts"),
            ("Integrated batches", "integration.integrated_batches"),
            ("Conflict delay, all batches", "friction.conflict_delay_seconds"),
            ("Conflict delay per integrated increment, mean", "friction.conflict_delay_per_integrated_increment"),
            ("Batches in a conflict delay at the end", "friction.conflict_delays_unfinished_end"),
        )
    )


def _curve_uses(summary: Summary) -> str:
    if not summary.curve_uses:
        return ""
    return (
        "\n\nThe next table adds up the values that all usable replications read from curves, warm-up included. **An "
        "extrapolated value has an input outside the range of its curve**, where the declared points say nothing.\n\n"
        "| Assumption | Scenario | Values read | Extrapolated | Replications with an extrapolated value |\n"
        "| --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(item.assumption)} | {markdown(item.scenario)} | {item.values} | "
            f"{f'**{item.extrapolated}**' if item.extrapolated else 0} | {item.extrapolated_replications} |"
            for item in summary.curve_uses
        )
    )


def _extrapolated(summary: Summary, compared: Iterable[tuple[str, str]]) -> str:
    """Name the compared runs that used values outside the range of a curve."""
    runs = set(compared)
    named = [
        f"{markdown(item.assumption)} / {markdown(item.scenario)} ({item.extrapolated} of {item.values} values)"
        for item in summary.curve_uses
        if item.extrapolated and (item.assumption, item.scenario) in runs
    ]
    if not named:
        return ""
    return (
        " **Some of these results are extrapolated.** These runs read values outside the declared range of a "
        f"friction curve: {', '.join(named)}."
    )


def _undeployed_pairs(summary: Summary, pairs: list[Comparison]) -> str:
    """Name the compared runs whose deployment deltas lack the replications with the most failures."""
    limited = _limited(summary, (side for pair in pairs for side in pair.sides))
    if not limited:
        return ""
    left = any(
        stats.defined
        for pair in pairs
        if _limited(summary, pair.sides)
        for measure, stats in pair.other_measures.items()
        if measure in PIPELINE_MEASURES
    )
    return (
        " **Deployment deltas leave out every pair in which a run reached the deployment limit**: "
        f"{_named(limited)}. "
        + (
            "What is left of such a run had fewer failures, and can have had less work, so these deltas can favor "
            "either run. "
            if left
            else ""
        )
        + "The deployment limit removes no pair from the other deltas."
    )


def _trade_offs(summary: Summary) -> str:
    """Show every part of the trade-off of a scenario in one column; empty when none has an integration policy."""
    if not summary.integration_policies:
        return ""
    batched = _batched(summary)
    bypassed, unreviewed = "integration.bypassed_increments", "all_work.unreviewed_merges"
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    scenarios = sorted({row.scenario for row in summary.rows})

    def table(assumption: str) -> str:
        lines, missing = [], []
        for part, label, metric in TRADE_OFFS:
            # A pull request is one increment, so its merge without a review is an increment that bypassed it.
            keys = [
                (assumption, scenario, unreviewed if metric == bypassed and scenario not in batched else metric)
                for scenario in scenarios
            ]
            found = [rows.get(key) for key in keys]
            if metric == bypassed and not (_bypassing(summary) or any(row and row.summary.high.value for row in found)):
                continue
            if any(row and row.summary.defined for row in found):
                lines.append(f"| {part} | {label} | {' | '.join(_reasoned_cell(rows, key) for key in keys)} |")
            else:
                reasons = {reason for row in found for reason in (row and row.undefined_reasons) or ("not_recorded",)}
                missing.append(f"{label}: {', '.join(map(markdown, sorted(reasons)))}")
        return (
            f"Assumption set {markdown(assumption)}:\n\n"
            f"| Trade-off | Measure | {' | '.join(map(markdown, scenarios))} |\n"
            f"| --- | --- |{' --- |' * len(scenarios)}\n"
            + "\n".join(lines)
            + ("\n\nNo scenario has a value for these measures:\n\n- " + "\n- ".join(missing) if missing else "")
        )

    return (
        "\n\n### Trade-offs of each scenario\n\n"
        + (_trunk_breakage(summary) or _batch_trunk_breakage(summary))
        + "Read down a column to see every part of the trade-off of one scenario. A scenario that is lower in one row "
        "can be higher in another, so no row decides on its own, and nothing here adds them up. Every value depends on "
        "the declared workflow, review capacity, gate and other assumptions. Scenarios are in alphabetical order. The "
        "cells give the median [5%, 95%] over the runs where a value is defined, or the reason why there is none, "
        "which is not a zero.\n\n"
        "A time covers only the work that got that far, so read it beside the work that did not. Review debt is "
        "integrated work whose review is unfinished. With blocking review, the wait for a review and its "
        "rework are part of the time to integration instead. "
        + (
            "Rework after a post-integration finding is not modeled, so it is missing from the attempts of runs with "
            "review after integration. "
            if _reviewed_after(summary)
            else ""
        )
        + "Attempts per integrated increment say how often work was verified until it integrated; one means once. "
        + (
            "With the gate merge&#95;queue, they are the builds with a result that included its batch. For "
            "pull requests with a merge queue, they are only the checks outside it. Builds started count every build "
            "of the queue in the window. "
            if summary.merge_queues
            else ""
        )
        + "The sections above define each measure."
        + _extrapolated(summary, ((row.assumption, row.scenario) for row in summary.rows))
        + "\n\n"
        + "\n\n".join(table(assumption) for assumption in dict.fromkeys(row.assumption for row in summary.rows))
    )


def _unreviewed_work(summary: Summary, runs: Iterable[tuple[str, str]]) -> str:
    """Show the integrated work without a completed review beside the comparisons that involve such runs."""
    compared = set(runs)
    names = {scenario for _, scenario in compared}
    reviewed_after, bypassing = _reviewed_after(summary) & names, _bypassing(summary) & names
    shown = sorted(run for run in compared if run[1] in reviewed_after | bypassing)
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    if not shown:
        unreviewed = [
            f"{markdown(assumption)} / {markdown(scenario)}"
            for assumption, scenario in sorted(compared)
            if (row := rows.get((assumption, scenario, "all_work.unreviewed_merges"))) and row.summary.high.value
        ]
        if not unreviewed:
            return ""
        return (
            f"\n\nIn {', '.join(unreviewed)}, pull requests also merge without a review. Shorter times or fewer open "
            "increments there do not mean that less work is left. Bypassed merges under Review clocks and open work "
            "counts them."
        )
    return (
        "\n\nSome of these runs declare review after integration or a review bypass. Shorter times to integration and "
        "fewer open increments then do not mean that less work is left, so read those deltas beside the integrated "
        "work that has no completed review. "
        + (
            "Remediation after a post-integration finding is not modeled, so the runs with review after integration "
            "also leave out rework and repeat reviews that blocking review includes. "
            if reviewed_after
            else ""
        )
        + ("A bypass can leave out whole reviews. " if bypassing else "")
        + (
            "The table lists only runs with an integration policy. For pull-request runs, see Bypassed merges under "
            "Review clocks and open work."
            if names - _batched(summary)
            else ""
        )
        + "\n\n"
        + _run_table(
            shown,
            (
                ("Review debt at the end", "post_integration_review.review_debt_end"),
                ("Unreviewed increments at the end", "post_integration_review.unreviewed_increments_end"),
                ("Increments that bypassed review in the window", "integration.bypassed_increments"),
            ),
            lambda key: _reasoned_cell(rows, key),
        )
    )


def _compared_measures(summary: Summary, pair: Comparison) -> list[str]:
    """List the measures that the report compares for a pair with an integration policy."""
    names = {scenario for _, scenario in pair.sides}
    measures = (
        *BATCH_MEASURES,
        *(FRICTION_MEASURES if _frictional(summary) & names else ()),
        *(PIPELINE_MEASURES if _deploying(summary) & names else ()),
    )
    return [measure for measure in measures if measure in pair.other_measures]


def _integration_comparisons(summary: Summary) -> str:
    batched, deploying, frictional = _batched(summary), _deploying(summary), _frictional(summary)
    pairs = _batch_pairs(summary)
    if not pairs:
        return ""
    sides = [{scenario for _, scenario in pair.sides} for pair in pairs]
    compared = set[str]().union(*sides)
    queued = _queued_batches(summary)
    # Runs without a queue in which a requested change or a conflict can cause another verification.
    conflicting = {
        item.scenario
        for item in summary.integration_policies
        if item.friction and item.friction.conflict_probability and item.friction.conflict_probability.largest
    }
    pull_requests = compared - batched - _queued_pull_requests(summary)
    verified_again = ((_reviewed_before(summary) | conflicting) - queued) | pull_requests

    def row(pair: Comparison, measure: str, stats: MetricSummary) -> str:
        (assumption, scenario), (other_assumption, other) = pair.sides
        return (
            f"| {markdown(assumption)} | {markdown(scenario)} | {markdown(other_assumption)} / {markdown(other)} | "
            f"{markdown(measure)} ({COMPARED_MEASURES[measure]}) | {_delta(summary, pair, measure, stats)} | "
            f"{_undefined(pair, measure, stats.excluded)} |"
        )

    return (
        "\n\n### Comparisons with an integration policy\n\n"
        + _trunk_breakage(summary)
        + _batch_trunk_breakage(summary)
        + "Each delta is the named run minus the run it is compared with, in the same replication and with shared "
        "random draws. Merges are not compared here, because a batch is not a pull request and batches of another "
        "size are another unit. Increments and the time to integrate them do compare, also with a run of pull "
        "requests, because each pull request is one increment and its merge is its integration. Reviewer time "
        "compares because it describes the reviewers. A difference between two medians is not the change for any one "
        "increment. More integrated increments or shorter times are results of the declared assumptions, not a "
        "ranking of policies."
        + (
            " A batch keeps a passed verification, while a pull request draws it again after requested changes and can "
            "fail. This favors the batches if failures and requested changes both occur."
            if compared - batched
            else ""
        )
        + (
            " Deployed and undeployed increments, the times to deployment and the blocked time of the one pipeline "
            "compare if both runs have a pipeline. Counts of runs, the run failure rate and the averages per run or "
            "attempt do not, because runs carry different numbers of increments. Runs that package or start "
            "differently can draw other durations and flakes. How many depends on the load, so compare them over many "
            "replications."
            if deploying & compared
            else ""
        )
        + (
            " Attempts per integrated increment compare because an increment is the same unit in every run. Conflict "
            "delay per integrated increment compares only if both runs declare conflicts. Counts of attempts and "
            "conflicts do not, because each belongs to a batch and batches differ in size. A verification failure or "
            "conflict is a workflow event, not evidence of a defect or a measure of developer productivity."
            + (
                " In a pull-request run with a merge queue, attempts are the checks outside the queue, including "
                "those after an ejection. Group builds and their flaky retries are not among them."
                if compared & _queued_pull_requests(summary)
                else ""
            )
            if frictional & compared
            else ""
        )
        + (
            " Queue times and builds are not compared if an entry is a batch, because batches differ in size. In a run "
            "with the gate merge&#95;queue, attempts per integrated increment are the builds with a result that "
            "included its batch. They do not compare with a run of pull requests that has a queue, whose builds are "
            "not counted."
            if compared & queued
            else ""
        )
        + (
            " Without a queue, work is verified again after every requested change, and a batch also after every "
            "conflict. With this gate, both come before the next build, so neither adds one. Fewer attempts with a "
            "queue therefore do not mean fewer failures."
            if any(names & queued and names & verified_again and names & frictional for names in sides)
            else ""
        )
        + _extrapolated(summary, (side for pair in pairs for side in pair.sides))
        + _undeployed_pairs(summary, pairs)
        + (f" {_ACROSS_ASSUMPTION_SETS}" if any(pair.sides[0][0] != pair.sides[1][0] for pair in pairs) else "")
        + "\n\n"
        "| Assumption | Scenario | Compared with | Measure | Paired delta | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            row(pair, measure, pair.other_measures[measure])
            for pair in pairs
            for measure in _compared_measures(summary, pair)
        )
        + _unreviewed_work(summary, (side for pair in pairs for side in pair.sides))
    )


def _isolation(rule: str) -> str:
    return markdown(rule) + (" (optimistic bound)" if rule == "oracle_isolation" else "")


def _queue_comparisons(summary: Summary) -> str:
    """Say what a reader of the paired deltas must know about the queues."""
    if not summary.merge_queues:
        return ""

    def named(items: list[MergeQueueSettings]) -> str:
        return ", ".join(markdown(item.scenario) for item in items)

    rules = {
        rule: [item for item in summary.merge_queues if item.isolation == rule]
        for rule in ("oracle_isolation", "bisect")
    }
    varying = [item for item in summary.merge_queues if item.build_durations_vary]
    return (
        _trunk_breakage(summary)
        + "Isolation of failing members: "
        + "; ".join(f"{_isolation(rule)} in {named(items)}" for rule, items in rules.items() if items)
        + ". Both rules know whether a build failed by chance (a flake) or because of a failing member. A real "
        "queue cannot tell, so both can understate time and builds."
        + (
            " With flaky builds, runs that group entries differently can also see different failures."
            if _queued_pull_requests(summary)
            else ""
        )
        + (
            " Batches share the random draws for the failures and conflicts of their increments, whatever the "
            "grouping, packaging or gate. The same increments fail or conflict only where the probabilities are also "
            "the same. A curve can give each run another one."
            if _queued_batches(summary)
            else ""
        )
        + "\n\n"
        + (
            f"Build durations vary in {named(varying)}. Runs with different group sizes mostly draw different "
            "durations, so one paired run can favor either size by chance. Compare them over many replications.\n\n"
            if varying
            else ""
        )
    )


def _pair_causes(pair: Comparison, measure: str, excluded: int) -> list[str]:
    causes = _causes(pair.undefined_reasons.get(measure, {}), excluded)
    # A relative delta fails with its merge delta, or because the other run merged nothing.
    if measure == pair.measure and pair.relative.excluded > excluded:
        causes.append(f"relative delta: {markdown('zero_baseline')}: {pair.relative.excluded - excluded}")
    return causes


def _undefined(pair: Comparison, measure: str, excluded: int) -> str:
    return ", ".join(_pair_causes(pair, measure, excluded)) or "-"


def _delta(summary: Summary, pair: Comparison, measure: str, stats: MetricSummary) -> str:
    excluded = pair.absolute.excluded if measure == pair.measure else stats.excluded
    if _in_words(summary, stats, _pair_causes(pair, measure, excluded)):
        return f"no value; 0/{stats.total} defined"
    return _range(stats)


def _comparisons(summary: Summary) -> str:
    pairs, left_out = _pull_request_pairs(summary), _left_out(summary)
    if summary.integration_policies and not pairs:
        return f"No comparison has pull requests on both sides. {left_out.rstrip()}"
    if ONLY_DECLARED_COMPARISONS not in summary.limitations:
        reasoned = bool(summary.integration_policies)
        return (
            (f"{left_out.rstrip()}\n\n" if left_out else "")
            + "| Assumption | Scenario | Paired merge delta | Relative delta | Runs with more merges |"
            f"{' Undefined pairs |' if reasoned else ''}\n"
            f"| --- | --- | --- | --- | --- |{' --- |' if reasoned else ''}\n"
            + "\n".join(
                f"| {markdown(row.assumption)} | {markdown(row.scenario)} | "
                f"{_delta(summary, row, row.measure, row.absolute)} | "
                f"{_delta(summary, row, row.measure, row.relative)} | {_probability(row.more_merges)} |"
                + (f" {_undefined(row, row.measure, row.absolute.excluded)} |" if reasoned else "")
                for row in pairs
            )
        )

    def runs(pair: Comparison) -> str:
        (assumption, scenario), (other_assumption, other) = pair.sides
        return f"| {markdown(assumption)} | {markdown(scenario)} | {markdown(other_assumption)} / {markdown(other)} |"

    return (
        (
            f"This table and the next show only declared comparisons. {left_out}"
            if left_out
            else "Only the declared comparisons are shown. "
        )
        + "Each delta is the named run minus the run it is compared with, "
        f"in the same replication and with shared random draws. {_ACROSS_ASSUMPTION_SETS}\n\n"
        "| Assumption | Scenario | Compared with | Paired merge delta | Relative delta | Runs with more merges | "
        "Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"{runs(pair)} {_delta(summary, pair, pair.measure, pair.absolute)} | "
            f"{_delta(summary, pair, pair.measure, pair.relative)} | {_probability(pair.more_merges)} | "
            f"{_undefined(pair, pair.measure, pair.absolute.excluded)} |"
            for pair in pairs
        )
        + "\n\nPaired deltas of other measures. "
        + _review_queue(summary, "The all&#95;work queue measures")
        + "A difference between two medians is not the change for any one "
        "pull request, because each run completes its own set of them.\n\n"
        "| Assumption | Scenario | Compared with | Measure | Paired delta | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"{runs(pair)} {markdown(measure)} ({COMPARED_MEASURES[measure]}) | "
            f"{_delta(summary, pair, measure, stats)} | {_undefined(pair, measure, stats.excluded)} |"
            for pair in pairs
            for measure, stats in pair.other_measures.items()
            if not measure.startswith(("integration.", "friction.", "pipeline."))
            and (_queued_pull_requests(summary) or not measure.startswith("merge_queue."))
        )
    )


def _added_arrivals(summary: Summary) -> str:
    pairs = _pull_request_pairs(summary)
    if not pairs:
        return ""

    def row(pair: Comparison) -> str:
        (assumption, scenario), (other_assumption, other) = pair.sides
        arrivals = pair.other_measures.get("all_work.arrivals")
        ratio = pair.merges_per_added_arrival
        excluded = pair.absolute.total if ratio is None else ratio.excluded
        return (
            f"| {markdown(assumption)} | {markdown(scenario)} | {markdown(other_assumption)} / {markdown(other)} | "
            + " | ".join(
                _cell(None) if stats is None else _delta(summary, pair, measure, stats)
                for measure, stats in (
                    (pair.measure, pair.absolute),
                    ("all_work.arrivals", arrivals),
                    (MERGES_PER_ADDED_ARRIVAL, ratio),
                )
            )
            + f" | {_undefined(pair, MERGES_PER_ADDED_ARRIVAL, excluded)} |"
        )

    return (
        "\n\n### Merge difference per added arrival\n\n"
        + _trunk_breakage(summary)
        + _left_out(summary)
        + "Each difference is the named run minus the run it is compared with. In each replication, the "
        "all&#95;work merge difference is divided by the arrival difference. The named run needs more arrivals, "
        "and only additive demand (added pull requests) may differ. Another assumption set, duty, absence, review "
        "bypass or merge queue leaves the pair undefined, even an absence or bypass that changes nothing. So does "
        "replacement demand (AI instead of human pull requests) in either run. The value can be negative or above "
        "one, for example when work crosses an edge of the window. It is not a probability and does not count "
        "resolved issues. Each cell covers the pairs defined for its column, so dividing the two differences need "
        "not give the last value.\n\n"
        "| Assumption | Scenario | Compared with | Merge difference | Arrival difference | "
        "Merge difference per added arrival | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n" + "\n".join(row(pair) for pair in pairs)
    )


def _overrides(summary: Summary) -> str:
    if summary.origin_assumptions is None and MODEL_EFFORT_REPLACED in summary.limitations:
        return f"\n\nOverrides by origin: {markdown('not_recorded')}. See resolved-scenarios.json."
    if not summary.origin_assumptions:
        return ""
    return (
        "\n\nThese assumption sets change review effort or requested changes for pull requests of a declared origin. "
        "The values are assumed, and have no effect in a run without pull requests of that origin:\n\n"
        + "\n".join(
            f"- {markdown(item.assumption)}, {markdown(item.origin)}: {', '.join(item.overridden)}"
            for item in summary.origin_assumptions
        )
    )


_Directions = dict[tuple[str, str], dict[str, dict[str, str]]]


def _by_direction(
    pairs: Iterable[Comparison], measure: str, label: Callable[[Comparison, str], str]
) -> tuple[_Directions, bool]:
    """Group the assumption sets of each pair of scenarios by the sign of the median delta, if several ran one.

    Each set comes with its label. The flag says that a comparison was declared the other way round.
    """
    found: _Directions = {}
    mirrored: set[tuple[str, str]] = set()
    for pair in pairs:
        (assumption, scenario), (other_assumption, other) = pair.sides
        if assumption != other_assumption or scenario == other:
            continue
        stats = pair.absolute if measure == pair.measure else pair.other_measures[measure]
        key, median = (scenario, other), stats.median.value
        if (other, scenario) in found:
            key, median = (other, scenario), None if median is None else -median
            mirrored.add(key)
        if median is None:
            direction = "undefined"
        elif median > 0:
            direction = "more"
        elif median < 0:
            direction = "fewer"
        else:
            direction = "unchanged"
        found.setdefault(key, {}).setdefault(direction, {})[assumption] = label(pair, measure)
    directions = {key: sets for key, sets in found.items() if sum(map(len, sets.values())) > 1}
    return directions, bool(mirrored & directions.keys())


def _direction_rows(
    pairs: list[Comparison],
    measures: Iterable[str],
    applies: Callable[[Comparison, str], bool],
    assumptions: list[_ResolvedAssumptions],
) -> tuple[str, str, bool]:
    """Return the table and the reversals, measure by measure; both empty unless several sets ran one of the pairs.

    The flag says that a comparison was declared the other way round.
    """
    known = {item.name: item for item in assumptions}

    def label(pair: Comparison, measure: str) -> str:
        stats = pair.absolute if measure == pair.measure else pair.other_measures[measure]
        reasons = pair.undefined_reasons.get(measure, {})
        lost = reasons.get("engine_truncated", 0) + reasons.get(DEPLOYMENT_LIMIT_REACHED, 0)
        if measure in PULL_REQUEST_DIRECTIONS and not stats.excluded:
            return markdown(pair.assumption)
        return (
            f"{markdown(pair.assumption)} ({stats.defined} of {stats.total} pairs"
            + (f", {lost} lost to a limit" if lost else "")
            + ")"
        )

    found: dict[tuple[str, str], dict[str, dict[str, dict[str, str]]]] = {}
    mirrored = False
    for measure in measures:
        directions, flipped = _by_direction((pair for pair in pairs if applies(pair, measure)), measure, label)
        mirrored |= flipped
        for key, sets in directions.items():
            found.setdefault(key, {})[measure] = sets
    if not found:
        return "", "", False

    def advice(sets: dict[str, dict[str, str]]) -> str:
        both = [(known[a], known[b]) for a in sets["more"] for b in sets["fewer"] if a in known and b in known]
        names = sorted({name for a, b in both for name in a.differences(b)})
        if names:
            verb = "differs" if len(names) == 1 else "differ"
            what = f"{', '.join(map(markdown, names))}, which {verb} between these sets"
        elif both:
            return "These sets differ only in safety limits. Raise them until no run reaches one, then compare again."
        else:
            what = "the inputs that differ between these sets, such as active review effort or failure rates"
        return f"Measure {what}, before relying on either direction."

    lines, reversals = [], []
    for (scenario, other), by_measure in found.items():
        compared = f"{markdown(scenario)} vs. {markdown(other)}"
        for measure, sets in by_measure.items():
            unit = COMPARED_MEASURES.get(measure, "count")  # merges are not among the other measures
            named = f"{markdown(measure)} ({unit})"
            words = PULL_REQUEST_DIRECTIONS.get(measure)
            cells = {direction: ", ".join(labels.values()) for direction, labels in sets.items()}
            if "more" in sets and "fewer" in sets:
                higher, lower = words or ("higher", "lower")
                reversals.append(
                    f"- Reversal: {compared}, {named}: {higher} under {cells['more']} and {lower} under "
                    f"{cells['fewer']}. {advice(sets)}"
                )
            if words:
                named_directions = zip(("more", "fewer"), words, strict=True)
                cells |= {key: f"{word}: {cells[key]}" for key, word in named_directions if key in cells}
            shown = (cells.get(direction, "-") for direction in ("more", "fewer", "unchanged", "undefined"))
            lines.append(f"| {compared} | {named} | {' | '.join(shown)} |")
    return (
        "| Scenarios | Measure | Higher | Lower | Median unchanged | Undefined |\n"
        "| --- | --- | --- | --- | --- | --- |\n" + "\n".join(lines),
        (
            "A reversal is a reason to measure, not a ranking of policies.\n\n" + "\n".join(reversals)
            if reversals
            else "No measure in this table is higher under one set and lower under another."
        ),
        mirrored,
    )


_MIRRORED = " A comparison declared the other way round counts with its sign reversed."


def _directions(summary: Summary, assumptions: list[_ResolvedAssumptions]) -> str:
    """Compare each pair of pull-request runs between sets; empty unless several sets ran one."""
    pairs, queued = _pull_request_pairs(summary), _queued_pull_requests(summary)
    declared = ONLY_DECLARED_COMPARISONS in summary.limitations

    def possible(pair: Comparison, measure: str) -> bool:
        return not measure.startswith("merge_queue.") or {scenario for _, scenario in pair.sides} <= queued

    def saved(pair: Comparison, measure: str) -> bool:
        return measure == pair.measure or measure in pair.other_measures

    table, reversals, mirrored = _direction_rows(
        pairs,
        PULL_REQUEST_DIRECTIONS,
        lambda pair, measure: possible(pair, measure) and saved(pair, measure),
        assumptions,
    )
    if not table:
        return ""
    missing = [
        measure
        for measure in PULL_REQUEST_DIRECTIONS
        if any(possible(pair, measure) and not saved(pair, measure) for pair in pairs)
    ]
    return (
        "\n\n### Direction across assumption sets\n\n"
        + _trunk_breakage(summary)
        + "Direction is the sign of the median paired delta, for each measure on its own. **Higher does not mean "
        "better**, and nothing here adds the measures up. A set shows how many pairs its direction rests on unless it "
        "has all of them. With few pairs or a small median, the sign can change by chance. If the runs have different "
        "arrivals, more merges or more open work can come from the arrivals alone. Times cover only work that got that "
        "far, so read them beside open work. Arrivals are not in this table because they are an input. Demanded "
        "review service, which is the review effort that work asks for, and consumed service and utilization, which "
        "describe the use of the declared duty, are not in it either, because none of them shows the progress of work. "
        "They can reverse too."
        + (
            f" {'The comparisons above have' if declared else 'summary.json has'} the paired deltas and the reasons "
            "for undefined pairs."
            if any(pair.other_measures for pair in pairs)
            else ""
        )
        + (" Checks leave out the group builds of a merge queue." if queued else "")
        + (
            f" This bundle has no paired deltas of {', '.join(map(markdown, missing))} ({markdown('not_recorded')})."
            if missing
            else ""
        )
        + (_MIRRORED if mirrored else "")
        + (
            " Truncated runs are missing, so a direction can rest on few pairs."
            if any(count.engine_truncated for count in summary.replication_counts)
            else ""
        )
        + (" Comparisons with an integration policy are not in this table." if summary.integration_policies else "")
        + f"\n\n{reversals}\n\n{table}"
    )


def _batch_directions(summary: Summary, assumptions: list[_ResolvedAssumptions]) -> str:
    """Do the same for pairs with an integration policy."""
    conflicting = {
        item.scenario for item in summary.integration_policies if item.friction and item.friction.conflict_probability
    }

    def applies(pair: Comparison, measure: str) -> bool:
        """Tell whether both runs declare what the measure needs; if not, no higher limit would give it a value."""
        names = {scenario for _, scenario in pair.sides}
        if measure in PIPELINE_MEASURES and not names <= _deploying(summary):
            return False
        if measure == "friction.conflict_delay_per_integrated_increment" and not names <= conflicting:
            return False
        return measure in _compared_measures(summary, pair)

    table, reversals, mirrored = _direction_rows(_batch_pairs(summary), DIRECTION_MEASURES, applies, assumptions)
    if not table:
        return ""
    return (
        "\n\n### Direction of comparisons with an integration policy\n\n"
        + (_trunk_breakage(summary) or _batch_trunk_breakage(summary))
        + "Direction is the sign of the median paired delta above, for each measure on its own. **Higher does not mean "
        "better.** Higher times, attempts, conflict delay and blocked time mean more waiting or repeated work. More "
        "integrated or deployed increments say nothing about review debt, bypassed reviews or queue builds, which "
        "have no paired delta; see Trade-offs of each scenario. Each set shows how many pairs its direction rests on. "
        "With few pairs or a small median, the sign can change by chance. Conflict delay is here only if both "
        "runs declare conflicts, and measures of deployments only if both have a pipeline. The comparisons above "
        "give the reasons for undefined pairs."
        + (
            " Pairs lost to a limit had a run that was engine-truncated or, for deployment measures, reached the "
            "deployment limit. Such runs tend to have the most repeated work, so the pairs that are left can point "
            "another way than all of them would."
            if " lost to a limit)" in table
            else ""
        )
        + (_MIRRORED if mirrored else "")
        + f"\n\n{table}\n\n{reversals}"
    )


def render_report(
    results: Path,
    *,
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] | None = None,
    validation_diagnostics: str | None = None,
) -> str:
    """Read only saved artifacts. Never import a runner, fetch data or simulate."""
    summary = _read_summary(results)
    if validation_status is not None:
        summary = summary.model_copy(
            update={"evidence": summary.evidence.model_copy(update={"validation_status": validation_status})}
        )
    batched = _batched(summary)
    declared = _resolved_experiment(results)
    resolved = declared.integrations
    clocked = {f"{name}_{quantile}" for _, name, _ in CLOCKS for quantile in ("median", "p95")}
    label = "SYNTHETIC" if summary.evidence.synthetic else "CONDITIONAL MODEL OUTPUT"
    sections = [
        f"# Experiment report — {label}",
        f"## Question and evidence status — {label}\n\n"
        "How do declared workload and review-capacity scenarios change conditional review-system outcomes?\n\n"
        f"Validation: {summary.evidence.validation_status}. "
        f"Requested replications per assumption/scenario: {summary.requested_replications}. "
        f"Comparison incomplete: {str(summary.comparison_incomplete).lower()}. {_replication_counts(summary)}"
        + (
            "\n\nThe assumption sets replace the review effort of the calibrated model. "
            "The validation status describes that model with its own effort, not these sets."
            if MODEL_EFFORT_REPLACED in summary.limitations
            else ""
        )
        + _unset_eligibility(summary, declared),
        f"## Scenario comparison — {label}\n\n"
        + (_TRUNK_BREAKAGE if summary.merge_queues else "")
        + _trunk_breakage(summary)
        + "Load-response metrics: run-level median [central 90% range], not pooled PR observations. "
        "Undefined runs are excluded explicitly; null is not zero. "
        + (
            "If no run, or no pair of runs, has a value and all lack it for the same reason, the cell says no value, "
            "which is not a zero, and the reason is in the cell or its row. A probability over no runs shows 0/0 and "
            "null instead. "
            "The first tables cover pull requests; runs with an integration policy follow under Integration policies. "
            if summary.integration_policies
            else ""
        )
        + _review_queue(summary, "Here, queue and backlog measures")
        + "Review clocks, open work and reviewer service follow in their own tables.\n\n"
        "| Assumption | Scenario | Population.metric | Median [5%, 95%]; defined/requested |\n"
        "| --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(row.assumption)} | {markdown(row.scenario)} | "
            f"{markdown(row.metric)} | {_row_cell(summary, row)}; {row.summary.defined}/{row.summary.total} defined |"
            for row in summary.rows
            if row.metric.split(".", 1)[-1] not in clocked
            and not row.metric.startswith(
                ("review_service.", "merge_queue.", "integration.", "friction.", "post_integration_", "pipeline.")
            )
            and row.scenario not in batched
        )
        + _clocks(summary)
        + _workload(summary)
        + _merge_queue(summary)
        + _integration(summary)
        + _friction(summary, resolved)
        + _post_integration_review(summary)
        + _pipeline(summary, resolved)
        + _trade_offs(summary),
        f"## Uncertainty and robustness — {label}\n\n"
        "Monte Carlo estimation error is separate from run-to-run variation and assumption uncertainty. "
        "Named assumption sets are not a probability distribution. All probabilities below are conditional "
        "on the model and the named assumption set. More merges is a direction, not a policy recommendation.\n\n"
        + _queue_comparisons(summary)
        + _comparisons(summary)
        + _integration_comparisons(summary)
        + "\n\n"
        + _review_queue(summary, "The backlog thresholds below")
        + (
            "The next list leaves out runs with an integration policy; their open increments are under Integration "
            "policies. "
            if batched
            else ""
        )
        + "Backlog threshold exceedance (strictly above the declared threshold):\n\n"
        + "\n".join(
            f"- {markdown(row.assumption)} / {markdown(row.scenario)} / {markdown(row.metric)}: "
            f"{_probability(row.event_probability)}"
            for row in summary.rows
            if row.event_probability is not None and row.scenario not in batched
        )
        + _added_arrivals(summary)
        + _directions(summary, declared.assumptions)
        + _batch_directions(summary, declared.assumptions),
        f"## Assumptions and data coverage — {label}\n\n"
        f"Training cutoff: {markdown(summary.evidence.training_cutoff or 'not supplied')}. "
        "See model-card.json for provenance and resolved-scenarios.json for exact parameters, calendars, "
        "local timezone and UTC bounds. Effort is assumed active service, never observed elapsed delay.\n\n"
        + "\n".join(f"- {markdown(limit)}" for limit in summary.limitations)
        + _overrides(summary),
        f"## Interpretation — {label}\n\n"
        "The model covers CI-before-review, one-required-review, a central FIFO queue and declared duty. "
        "It does not emulate branch protection. "
        + (
            "The FIFO queue is the review queue; some scenarios add a merge queue. Validation replays never use one. "
            if summary.merge_queues
            else ""
        )
        + (
            "Scenarios with an integration policy verify and review batches by the rules under Integration policies. "
            "Every batch that is reviewed uses the same review queue and duty. "
            if summary.integration_policies
            else ""
        )
        + (
            "With the gate merge&#95;queue, the builds of the queue are the only automated verification of a batch, "
            "and a blocking review comes before them. "
            if _queued_batches(summary)
            else ""
        )
        + (
            "With review after integration, a batch reaches trunk before its one review. "
            if _reviewed_after(summary)
            else ""
        )
        + (
            "With a review bypass, a batch gets no human review if every increment in it is eligible and none is "
            "audited. "
            if _bypassing(summary)
            else ""
        )
        + (
            "Declared friction adds flaky attempts, conflicts or both. Neither is evidence of a defect or a measure of "
            "developer productivity, and their delays are not active effort. "
            if _frictional(summary)
            else ""
        )
        + (
            "A pipeline then deploys integrated batches, one run at a time. It has no rollback, no runner capacity and "
            "no feature activation, and its fix-forward delay is not coding effort. "
            if _deploying(summary)
            else ""
        )
        + (
            "The results do not establish defect escape, security risk, policy safety, business value or the "
            "performance of any person. "
            if summary.integration_policies
            else ""
        )
        + "Latencies are completion-conditioned; read them alongside "
        "unresolved work and fixed-horizon shares. Warm-up from empty does not guarantee steady state. "
        "Truncated runs are excluded, never converted to favorable zero outcomes. "
        "Assumption-sensitive differences call for measuring active effort and availability, not selecting a winner. "
        "Historical fit is not causal validation. Removing review also removes modeled requested changes; "
        "flow differences are not net engineering benefit. No real GitHub action is taken.\n\n"
        "defect_escape_rate: null; security_risk_change: null; policy_safety: null "
        "(reason for each: unsupported_in_v0_1).",
        f"## Reproduction — {label}\n\n"
        "manifest.json records versions, SHA-256 content hashes, seed, RNG scheme and evidence status. "
        "replications.jsonl and paired-deltas.jsonl preserve run-level values and undefined reasons. "
        "traces.jsonl contains only requested sampled engine diagnostics, not a full transition log. "
        "Re-render with merge_carlo.reporting.render_report(Path(results_directory)); this only reads artifacts. "
        "Reconstruct an Experiment manually from resolved-scenarios.json, including demand_kinds, "
        "then call merge_carlo.artifacts.write_experiment; there is no automatic replay loader. "
        "Reproducibility is limited to the locked reference environment, not arbitrary library versions or hardware. "
        "Metadata may remain identifiable; share only authorized data.",
    ]
    if validation_diagnostics is not None:
        sections.insert(2, validation_diagnostics)
    ran = {row.assumption for row in summary.rows}
    if ran == {"base"} or (len(ran) == 1 and MODEL_EFFORT_REPLACED in summary.limitations):
        notice = f"Only the {markdown(*ran)} assumption set was run. Full sensitivity has not been run."
        sections = [f"{section}\n\n{notice}" for section in sections]
    return "\n\n".join(sections) + "\n"


def write_report(text: str, out: Path, *, overwrite: bool = False) -> None:
    """Atomically write one rendered report with explicit file overwrite."""
    if out.is_symlink() or (out.exists() and out.is_dir()):
        raise ValueError("report output must be a file, not a directory or symlink")
    if out.exists() and not overwrite:
        raise FileExistsError("nonempty report output; explicitly request overwrite")
    out.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{out.name}-", dir=out.parent)
    stage = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
        if overwrite:
            stage.replace(out)
        else:
            os.link(stage, out)
            stage.unlink()
    finally:
        if stage.exists():
            stage.unlink()

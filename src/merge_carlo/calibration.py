"""Build a provenance-tagged model without inferring active effort from latency."""

import hashlib
import json
import platform
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from statistics import median
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from merge_carlo import __version__
from merge_carlo.artifacts import MODEL_VERSION, publish_directory
from merge_carlo.completeness import describe_access
from merge_carlo.features import LIFECYCLE_EXCLUSIONS, AttributionCounts, FeatureSet, PipelineHistory
from merge_carlo.simulation.arrivals import WeekTemplate
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.runner import MAX_PARAMETER_VALUES, MAX_TEMPLATES, ServiceDistribution
from merge_carlo.store import DatedTime

type Basis = Literal["observed", "derived", "proxy", "assumed", "synthetic"]
type EvidenceStatus = Literal["empirically_informed", "exploratory_only", "synthetic_demonstration"]
type CollectionStatus = Literal["complete", "partial", "unavailable", "not_requested"]
type ReadinessPolicy = Literal["strict", "created_at_proxy"]

# The readers of a model and of validation evidence have the same limit.
MAX_JSON_BYTES = 16 * 1024 * 1024
_BUNDLE = frozenset(("model.json", "calibration.json", "model-card.md"))
_REBUILT_REFERENCE = "docs/feature-builder.md#datasets-collected-after-the-cutoff"
PIPELINE_DURATION = "pipeline.duration_seconds"
_TRUNK_CHECKS = "trunk_check_elapsed"
_PIPELINE_REFERENCE = "docs/calibration.md#deployment-pipeline"
# Pipeline inputs that no delivery history establishes, however long it is; the reference above explains each reason.
_NOT_ESTABLISHED = {
    "trigger": "start_cause_not_stated",
    "cadence_seconds": "start_cause_not_stated",
    "calendar": "start_cause_not_stated",
    "increment_failure_probability": "failures_reported_per_deployment",
    "flake_probability": "flakes_not_identified",
    "max_run_attempts": "retry_limit_not_stated",
    "fix_forward_seconds": "delay_includes_other_waiting",
    "max_deployment_attempts": "safety_limit_of_the_model",
}
# Follows the name of the affected history in a reason. `not_returned` can also mean that there is no deployment.
_REFUSALS = {"authentication": "token_rejected", "permission": "access_denied", "unavailable": "not_returned"}


class _InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ConstantDuration(_InputModel):
    kind: Literal["constant"]
    seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)


class LognormalDuration(_InputModel):
    """Median parameterization; sigma is the log-space standard deviation."""

    kind: Literal["lognormal"]
    median_seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)
    sigma: float = Field(strict=True, ge=0, allow_inf_nan=False)


class EmpiricalDuration(_InputModel):
    kind: Literal["empirical"]
    seconds: tuple[Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)], ...] = Field(
        fail_fast=True, min_length=1, max_length=MAX_PARAMETER_VALUES
    )


type DurationDistribution = Annotated[
    ConstantDuration | LognormalDuration | EmpiricalDuration,
    Field(discriminator="kind"),
]


def service_distribution(effort: DurationDistribution) -> ServiceDistribution:
    """Resolve declared active effort for the simulator's keyed sampling."""
    if isinstance(effort, ConstantDuration):
        return ServiceDistribution("constant", (effort.seconds,))
    if isinstance(effort, LognormalDuration):
        return ServiceDistribution("lognormal", (effort.median_seconds, effort.sigma))
    return ServiceDistribution("empirical", effort.seconds)


class ReviewEffort(_InputModel):
    """Required active-service assumptions pooled by declared work origin."""

    human: DurationDistribution
    ai: DurationDistribution
    non_ai_automation: DurationDistribution
    unknown: DurationDistribution


class CalibrationAssumptions(_InputModel):
    review_effort: ReviewEffort


class CalibrationCoverage(_InputModel):
    """De-identified dataset coverage supplied by the ingestion/report boundary."""

    dataset_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Copied into the model card, so no email address or control character may pass.
    repository: str = Field(min_length=1, pattern=r"^[^@\x00-\x1f\x7f-\x9f]+$")
    analysis_start: DatedTime
    analysis_end: DatedTime
    retrieved_at: DatedTime
    collection_status: dict[str, CollectionStatus]
    readiness_policy: ReadinessPolicy
    readiness_basis_counts: dict[str, int]
    origin_counts: dict[str, int]
    lifecycle_exclusion_counts: dict[str, int]
    synthetic_data: bool = False

    @model_validator(mode="after")
    def valid_coverage(self) -> Self:
        if self.analysis_start >= self.analysis_end or self.retrieved_at < self.analysis_start:
            raise ValueError("invalid calibration coverage interval")
        count_groups = (self.readiness_basis_counts, self.origin_counts, self.lifecycle_exclusion_counts)
        if any(type(count) is not int or count < 0 for group in count_groups for count in group.values()):
            raise ValueError("coverage counts must be nonnegative integers")
        required_readiness = {"observed_event", "supported_reconstruction", "created_at_proxy", "unknown"}
        required_origins = {origin.value for origin in WorkOrigin}
        required_collections = {"pull_requests", "reviews", "lifecycle_events", "ci_observations"}
        if set(self.readiness_basis_counts) != required_readiness or set(self.origin_counts) != required_origins:
            raise ValueError("coverage must include every readiness basis and work origin")
        if set(self.collection_status) != required_collections:
            raise ValueError("coverage must include every required collection status")
        if not set(self.lifecycle_exclusion_counts) <= set(LIFECYCLE_EXCLUSIONS):
            raise ValueError("coverage names an unknown lifecycle exclusion")
        if sum(self.readiness_basis_counts.values()) != sum(self.origin_counts.values()):
            raise ValueError("readiness and origin coverage totals must match")
        return self


class CalibrationThresholds(_InputModel):
    min_usable_pull_requests: int = Field(default=30, ge=1)
    min_substantive_decisions: int = Field(default=20, ge=1)
    min_complete_weeks: int = Field(default=8, ge=1)
    max_unknown_readiness_fraction: float = Field(default=0.2, ge=0, le=1, allow_inf_nan=False)
    # Like decisions, single observed events. With fewer, one attempt is more than 5% of all simulated ones.
    # The same minimum decides which trunk checks are described.
    min_pipeline_attempts: int = Field(default=20, ge=1)


@dataclass(frozen=True, slots=True)
class Unavailable:
    value: None
    reason: str


@dataclass(frozen=True, slots=True)
class Parameter:
    name: str
    value_specification: dict[str, object]
    unit: str
    basis: Basis
    sample_count: int
    missingness_treatment: str
    grouping_rule: str
    fallback_rule: str
    evidence_references: tuple[str, ...]
    confidence_interval: Unavailable


@dataclass(frozen=True, slots=True)
class PipelineCalibration:
    """Coverage of the delivery history before the cutoff, and why each other pipeline value has no estimate."""

    deployment_status: CollectionStatus
    trunk_check_status: CollectionStatus
    attempts: dict[str, int]
    unavailable: dict[str, Unavailable]


@dataclass(frozen=True, slots=True)
class CalibratedModel:
    schema_version: int
    model_version: str
    feature_version: str
    training_cutoff: datetime
    timezone: str
    dataset_content_hash: str
    assumptions_content_hash: str
    application_version: str
    python_version: str
    dependency_versions: dict[str, str]
    seed: Unavailable
    rng_scheme: Unavailable
    reviewer_roster: Unavailable
    initialization_scheme: Unavailable
    readiness_policy: ReadinessPolicy
    evidence_status: EvidenceStatus
    evidence_flags: tuple[str, ...]
    arrival_templates: tuple[WeekTemplate, ...]
    parameters: tuple[Parameter, ...]
    # None only in a model written before delivery history was calibrated.
    pipeline: PipelineCalibration | None = None


@dataclass(frozen=True, slots=True)
class CalibrationRecord:
    schema_version: int
    training_cutoff: datetime
    readiness_policy: ReadinessPolicy
    usable_pull_requests: int
    substantive_decisions: int
    complete_weeks: int
    unknown_readiness_fraction: float | None
    thresholds: CalibrationThresholds
    evidence_flags: tuple[str, ...]
    history_rebuilt_at_cutoff: bool = False


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    model: CalibratedModel
    calibration: CalibrationRecord
    coverage: CalibrationCoverage
    unsupported: dict[str, Unavailable]


def load_assumptions(data: object) -> CalibrationAssumptions:
    """Validate explicit active-effort assumptions with a stable diagnostic."""
    if not isinstance(data, dict) or "review_effort" not in data:
        raise ValueError("required calibration assumptions missing: review_effort")
    try:
        return CalibrationAssumptions.model_validate(data)
    except ValidationError as error:
        text = str(error)
        if "mean_seconds" in text:
            raise ValueError(
                "lognormal requires median_seconds and log-space sigma; mean-and-sigma is ambiguous"
            ) from None
        missing = [".".join(str(part) for part in item["loc"]) for item in error.errors() if item["type"] == "missing"]
        if missing:
            raise ValueError(f"required calibration assumptions missing: {', '.join(missing)}") from None
        raise ValueError("invalid calibration assumptions") from None


def _unavailable(reason: str) -> Unavailable:
    return Unavailable(None, reason)


def _parameter(
    name: str,
    specification: dict[str, object],
    *,
    unit: str,
    basis: Basis,
    sample_count: int,
    missingness: str,
    grouping: str,
    fallback: str,
    references: tuple[str, ...],
    confidence_reason: str = "not_estimated",
) -> Parameter:
    return Parameter(
        name,
        specification,
        unit,
        basis,
        sample_count,
        missingness,
        grouping,
        fallback,
        references,
        _unavailable(confidence_reason),
    )


def _parameters(features: FeatureSet, assumptions: CalibrationAssumptions) -> tuple[Parameter, ...]:
    rebuilt = () if features.rebuilt_history is None else (_REBUILT_REFERENCE,)
    first_review = tuple(
        row.first_substantive_review_elapsed.total_seconds()
        for row in features.pull_requests
        if row.first_substantive_review_elapsed is not None
    )
    ready_to_merge = tuple(value.total_seconds() for value in features.ready_to_merge.observations)
    prevalence = features.requested_change_prevalence
    parameters = [
        _parameter(
            "arrival_week_templates",
            {"kind": "empirical_week_templates", "weeks": len(features.week_templates)},
            unit="local_week",
            basis="derived",
            sample_count=len(features.week_templates),
            missingness="only complete local calendar weeks retained",
            grouping=f"whole weeks in {features.timezone}",
            fallback="none; no complete weeks is rejected",
            references=("feature_set.week_templates", "specs/v0.1.0.md#empirical-model-and-validation", *rebuilt),
        ),
        _parameter(
            "first_substantive_review_elapsed",
            {"kind": "empirical", "seconds": first_review},
            unit="seconds",
            basis="derived",
            sample_count=len(first_review),
            missingness="missing when no complete qualifying non-author declared-human decision exists",
            grouping="pooled descriptive latency; never active service effort",
            fallback="none",
            references=("feature_set.pull_requests", "docs/feature-builder.md", *rebuilt),
        ),
        _parameter(
            "requested_change_prevalence",
            {
                "kind": "proportion",
                "numerator": prevalence.numerator,
                "denominator": prevalence.denominator,
                "observation_horizon_seconds": prevalence.observation_horizon.total_seconds(),
                "value": prevalence.numerator / prevalence.denominator if prevalence.denominator else None,
            },
            unit="probability",
            basis="derived",
            sample_count=prevalence.denominator,
            missingness="only mature PRs whose first substantive decision is known and inside the declared horizon",
            grouping="first observed decision; not a defect rate",
            fallback="null when denominator is zero",
            references=("feature_set.requested_change_prevalence", "docs/feature-builder.md", *rebuilt),
        ),
        _parameter(
            "ready_to_merge_elapsed",
            {"kind": "empirical", "seconds": ready_to_merge},
            unit="seconds",
            basis="derived",
            sample_count=len(ready_to_merge),
            missingness="completion_conditioned",
            grouping="observed merges only; not an uncensored population distribution",
            fallback="none",
            references=("feature_set.ready_to_merge", "docs/feature-builder.md", *rebuilt),
        ),
    ]
    effort = assumptions.review_effort
    for origin in WorkOrigin:
        distribution = getattr(effort, origin.value)
        parameters.append(
            _parameter(
                f"review_effort.{origin.value}",
                distribution.model_dump(mode="json"),
                unit="active_service_seconds",
                basis="assumed",
                sample_count=len(distribution.seconds) if isinstance(distribution, EmpiricalDuration) else 0,
                missingness="operator supplied; not inferred from elapsed review latency",
                grouping=f"pooled by declared {origin.value} work-origin cohort",
                fallback="none; every cohort assumption is required",
                references=("calibration_assumptions.review_effort", "docs/limitations.md#identifiability"),
                confidence_reason="not_declared",
            )
        )
    return tuple(parameters)


def _missing_duration(history: PipelineHistory, minimum: int) -> str | None:
    refusal = history.deployment_refusal
    if history.deployment_status == "not_requested":
        return "delivery_history_not_requested"
    if history.deployment_status == "unavailable":
        return f"deployment_history_{_REFUSALS[refusal]}" if refusal else "no_production_deployment"
    # Each can have its own speed, and the model has one pipeline.
    if history.environments > 1:
        return "several_production_environments"
    if history.tasks > 1:
        return "several_deployment_tasks"
    measured = len(history.elapsed)
    if measured >= minimum:
        return None
    # Refused statuses are the cause only if they could have been enough.
    if measured + history.attempts["incomplete_statuses"] >= minimum:
        refusal = refusal or history.status_refusal
    return f"deployment_history_{_REFUSALS[refusal]}" if refusal else "too_few_measured_attempts"


def _calibrate_pipeline(history: PipelineHistory, minimum: int) -> tuple[tuple[Parameter, ...], PipelineCalibration]:
    """Derive what the delivery history establishes, and give a reason for every other pipeline value."""
    parameters = []
    unavailable = dict(_NOT_ESTABLISHED)
    if reason := _missing_duration(history, minimum):
        unavailable["duration_seconds"] = reason
    else:
        parameters.append(
            _parameter(
                PIPELINE_DURATION,
                {
                    "kind": "empirical_elapsed",
                    "seconds": tuple(value.total_seconds() for value in history.elapsed),
                    "collection_status": history.deployment_status,
                },
                unit="elapsed_seconds",
                basis="derived",
                sample_count=len(history.elapsed),
                missingness="successful attempts only; the others are counted under Deployment pipeline, and leaving "
                "out unfinished ones can make durations too short; simulated attempts that fail or flake use these "
                "times too",
                grouping="deployments with one task to one declared production environment, from in_progress to "
                "success, including repeats; several services deployed with one task are not told apart; elapsed "
                "time, never active effort",
                fallback="none; used only by a scenario that asks for it",
                references=("feature_set.pipeline", _PIPELINE_REFERENCE),
            )
        )
    checks = [check for check in history.checks if len(check.elapsed) >= minimum]
    if checks:
        parameters.append(
            _parameter(
                _TRUNK_CHECKS,
                {
                    "kind": "median_elapsed_by_check",
                    "checks": tuple(
                        {
                            "check": check.code,
                            "median_seconds": median(value.total_seconds() for value in check.elapsed),
                            "successful_runs": len(check.elapsed),
                            "failed_runs": check.failed,
                            "commits_with_repeats": check.repeated,
                        }
                        for check in checks
                    ),
                    "checks_with_too_few_runs": len(history.checks) - len(checks),
                    "unfinished_runs": history.unfinished_checks,
                    "unmeasured_runs": history.unmeasured_checks,
                    "collection_status": history.check_status,
                },
                unit="elapsed_seconds",
                basis="derived",
                sample_count=sum(len(check.elapsed) for check in checks),
                missingness="successful runs only; a rerun is not reliably recognized, so failed runs give no rate",
                grouping="each check code on its own; descriptive, and never used as a deployment duration",
                fallback="none",
                references=("feature_set.pipeline", _PIPELINE_REFERENCE),
            )
        )
    elif history.check_status == "not_requested":
        unavailable[_TRUNK_CHECKS] = "delivery_history_not_requested"
    elif history.check_refusal:
        unavailable[_TRUNK_CHECKS] = f"trunk_checks_{_REFUSALS[history.check_refusal]}"
    else:
        unavailable[_TRUNK_CHECKS] = "too_few_measured_runs" if history.checks else "no_measured_trunk_check"
    return tuple(parameters), PipelineCalibration(
        history.deployment_status,
        history.check_status,
        history.attempts,
        {name: _unavailable(reason) for name, reason in unavailable.items()},
    )


def _missing_weeks(features: FeatureSet) -> str:
    """Say why no training week is complete, and what to do about it."""
    if not features.unobserved_weeks:
        return (
            f"no whole week from Monday to Monday in {features.timezone} lies between the analysis start and the "
            "training cutoff or the analysis end; choose a later cutoff or collect a longer interval"
        )
    if features.pull_requests_observed_at is None:
        return (
            "the dataset holds no pull request, so nothing shows when its list was observed; collect an interval "
            "that contains pull requests"
        )
    return (
        "the pull requests are known to be observed only up to "
        f"{features.pull_requests_observed_at.isoformat()}, before the first whole week in the training interval ended"
        "; collect the dataset again after it ends"
    )


def describe_no_usable(features: FeatureSet, counts: AttributionCounts) -> str:
    """Say what a rebuilt history lacks, with the counts of the view that was fitted."""
    excluded = ", ".join(f"{reason} {count}" for reason, count in counts.lifecycle_exclusion.items() if count)
    return (
        "no usable pull request with known readiness and author under the "
        f"{features.readiness_policy} readiness policy ({sum(counts.origin.values())} in the rebuilt history; "
        f"lifecycle exclusions: {excluded or 'none'})"
    )


def calibrate_model(
    features: FeatureSet,
    assumptions: CalibrationAssumptions,
    coverage: CalibrationCoverage,
    *,
    thresholds: CalibrationThresholds | None = None,
) -> CalibrationResult:
    """Construct descriptive and assumed parameters at one frozen cutoff.

    When the features come from rebuilt history, their own counts replace the
    supplied ones, which describe the final dataset and so carry later history.
    """
    thresholds = thresholds or CalibrationThresholds()
    rebuilt = features.rebuilt_history
    if rebuilt is not None:
        if not features.pull_requests:
            raise ValueError(
                "the dataset was collected at least partly after the training cutoff, and its dated history from "
                f"before the cutoff holds {describe_no_usable(features, rebuilt)}"
            )
        coverage = coverage.model_copy(
            update={
                "readiness_basis_counts": rebuilt.readiness_basis,
                "origin_counts": rebuilt.origin,
                "lifecycle_exclusion_counts": rebuilt.lifecycle_exclusion,
            }
        )
    elif features.observed_after_cutoff and not features.pull_requests:
        raise ValueError(
            "the dataset holds no usable pull request, meaning one with known readiness and author from before the "
            f"training cutoff (created at or after it: {features.observed_after_cutoff})"
        )
    if not features.week_templates:
        raise ValueError(f"at least one complete training week is required, but {_missing_weeks(features)}")
    if (
        features.dataset_content_hash != coverage.dataset_content_hash
        or features.readiness_policy != coverage.readiness_policy
    ):
        raise ValueError("coverage does not match frozen feature source")
    usable = len(features.pull_requests)
    decisions = features.requested_change_prevalence.denominator
    weeks = len(features.week_templates)
    readiness_total = sum(coverage.readiness_basis_counts.values())
    unknown_fraction = coverage.readiness_basis_counts["unknown"] / readiness_total if readiness_total else None
    flags = []
    if usable < thresholds.min_usable_pull_requests:
        flags.append("too_few_usable_pull_requests")
    if decisions < thresholds.min_substantive_decisions:
        flags.append("too_few_substantive_decisions")
    if weeks < thresholds.min_complete_weeks:
        flags.append("insufficient_complete_weeks")
    if unknown_fraction is None or unknown_fraction > thresholds.max_unknown_readiness_fraction:
        flags.append("excessive_unknown_readiness")
    if any(
        coverage.collection_status[name] in {"partial", "unavailable"}
        for name in ("pull_requests", "reviews", "lifecycle_events")
    ):
        flags.append("incomplete_source_collections")
    assumptions_json = json.dumps(assumptions.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    pipeline_parameters, pipeline = _calibrate_pipeline(features.pipeline, thresholds.min_pipeline_attempts)
    model = CalibratedModel(
        schema_version=1,
        model_version=MODEL_VERSION,
        feature_version="features-v2",
        training_cutoff=features.training_cutoff,
        timezone=features.timezone,
        dataset_content_hash=coverage.dataset_content_hash,
        assumptions_content_hash=hashlib.sha256(assumptions_json.encode()).hexdigest(),
        application_version=__version__,
        python_version=platform.python_version(),
        dependency_versions={
            name: version(name) for name in ("numpy", "simpy", "pydantic", "httpx", "pyyaml", "typer")
        },
        seed=_unavailable("not_applicable_to_calibration"),
        rng_scheme=_unavailable("not_applicable_to_calibration"),
        reviewer_roster=_unavailable("downstream_simulation_input"),
        initialization_scheme=_unavailable("downstream_simulation_input"),
        readiness_policy=coverage.readiness_policy,
        evidence_status=(
            "synthetic_demonstration"
            if coverage.synthetic_data
            else "exploratory_only"
            if flags
            else "empirically_informed"
        ),
        evidence_flags=tuple(flags),
        arrival_templates=features.week_templates,
        parameters=(*_parameters(features, assumptions), *pipeline_parameters),
        pipeline=pipeline,
    )
    record = CalibrationRecord(
        schema_version=1,
        training_cutoff=features.training_cutoff,
        readiness_policy=coverage.readiness_policy,
        usable_pull_requests=usable,
        substantive_decisions=decisions,
        complete_weeks=weeks,
        unknown_readiness_fraction=unknown_fraction,
        thresholds=thresholds,
        evidence_flags=tuple(flags),
        history_rebuilt_at_cutoff=rebuilt is not None,
    )
    unsupported = {
        name: _unavailable("unsupported_in_v0_1")
        for name in ("defect_escape_rate", "security_risk_change", "policy_safety")
    }
    return CalibrationResult(model, record, coverage, unsupported)


def describe_pipeline_access(pipeline: PipelineCalibration | None) -> list[str]:
    """Name the access that a missing value may need, or nothing if no refusal explains it."""
    found = {value.reason for value in pipeline.unavailable.values()} if pipeline else set()
    return describe_access(
        {
            reason: [
                *(("deployments", "deployment statuses") if f"deployment_history_{refusal}" in found else ()),
                *(("trunk updates", "trunk checks") if f"trunk_checks_{refusal}" in found else ()),
            ]
            for reason, refusal in _REFUSALS.items()
        }
    )


def describe_pipeline(model: CalibratedModel) -> list[str]:
    """Say whether the model has pipeline durations, or nothing if no delivery history was requested."""
    pipeline = model.pipeline
    if pipeline is None or pipeline.deployment_status == "not_requested":
        return []
    missing = pipeline.unavailable.get("duration_seconds")
    measured = pipeline.attempts["measured"]
    result = f"from {measured} successful attempts" if missing is None else f"unavailable ({missing.reason})"
    return [
        f"Pipeline duration: {result}. Deployment history before the cutoff: {pipeline.deployment_status}. Attempts "
        f"without a result, left out: {pipeline.attempts['unfinished']}. Other pipeline values must be declared.",
        *describe_pipeline_access(pipeline),
    ]


def _code(value: object) -> str:
    return str(value).replace("`", "\\`")


def render_model_card(result: CalibrationResult) -> str:
    """Render deterministic evidence claims; unavailable values are explicit."""
    model = result.model
    coverage = result.coverage
    limitation = (
        "This synthetic demonstration is not empirical evidence and does not establish causal or intervention validity."
        if model.evidence_status == "synthetic_demonstration"
        else "This calibration is empirically informed but does not infer active effort from elapsed latency and does "
        "not establish causal or intervention validity."
    )
    lines = [
        "# Model card",
        "",
        "## Identity",
        "",
        f"- Model version: `{model.model_version}`",
        f"- Application version: `{model.application_version}`; schema version: `{model.schema_version}`; "
        f"feature version: `{model.feature_version}`",
        f"- Dataset content hash: `{model.dataset_content_hash}`",
        f"- Assumptions content hash: `{model.assumptions_content_hash}`",
        f"- Training cutoff: `{model.training_cutoff.isoformat()}`; timezone: `{_code(model.timezone)}`",
        f"- Seed: `null` (reason: `{model.seed.reason}`)",
        f"- RNG scheme: `null` (reason: `{model.rng_scheme.reason}`)",
        f"- Python version: `{model.python_version}`",
        f"- Dependency versions: `{json.dumps(model.dependency_versions, sort_keys=True)}`",
        f"- Synthetic data: `{str(coverage.synthetic_data).lower()}`",
        "",
        "## Evidence status",
        "",
        f"`{model.evidence_status}` at the frozen training cutoff; intervention validation is not established.",
        "",
        "## Data coverage",
        "",
        f"- Repository: `{_code(coverage.repository)}`",
        f"- Analysis window: `{coverage.analysis_start.isoformat()}` to `{coverage.analysis_end.isoformat()}`",
        f"- Retrieved at: `{coverage.retrieved_at.isoformat()}`",
        f"- Readiness policy: `{coverage.readiness_policy}`",
        f"- Readiness basis counts: `{json.dumps(coverage.readiness_basis_counts, sort_keys=True)}`",
        f"- Origin counts: `{json.dumps(coverage.origin_counts, sort_keys=True)}`",
        f"- Collection status: `{json.dumps(coverage.collection_status, sort_keys=True)}`",
        f"- Lifecycle exclusions: `{json.dumps(coverage.lifecycle_exclusion_counts, sort_keys=True)}`",
        f"- Complete training weeks: `{result.calibration.complete_weeks}`",
        *(
            (
                "- History: rebuilt from events dated before the training cutoff, because the dataset was collected "
                "at least partly after it; the readiness, origin and exclusion counts above describe that view, and "
                "size, head commit and draft state are unavailable",
            )
            if result.calibration.history_rebuilt_at_cutoff
            else ()
        ),
        "",
        "## Parameters",
        "",
    ]
    for parameter in model.parameters:
        interval = parameter.confidence_interval
        lines.extend(
            (
                f"### `{parameter.name}`",
                "",
                f"- Value specification: `{json.dumps(parameter.value_specification, sort_keys=True)}`",
                f"- Unit: `{parameter.unit}`; basis: `{parameter.basis}`; sample count: `{parameter.sample_count}`",
                f"- Missingness: {parameter.missingness_treatment}",
                f"- Grouping: {parameter.grouping_rule}",
                f"- Fallback: {parameter.fallback_rule}",
                f"- Evidence: {', '.join(parameter.evidence_references)}",
                f"- confidence interval: `null` (reason: `{interval.reason}`)",
                "",
            )
        )
    if (pipeline := model.pipeline) is not None:
        lines.extend(
            (
                "## Deployment pipeline",
                "",
                f"- Production deployments known before the cutoff: `{pipeline.deployment_status}`",
                f"- Trunk checks known before the cutoff: `{pipeline.trunk_check_status}`",
                f"- Deployment attempts by result, and repeats: `{json.dumps(pipeline.attempts, sort_keys=True)}`",
                *(f"- `{name}`: `null` (reason: `{value.reason}`)" for name, value in pipeline.unavailable.items()),
                *(f"- {line}" for line in describe_pipeline_access(pipeline)),
                "",
                "Observed pipeline duration is elapsed time, never active effort. A failed deployment status is an "
                "observation of the pipeline, not a defect, and can also mean that the deployment was rejected or "
                "cancelled. This history does not show what caused faster or slower delivery.",
                "",
            )
        )
    lines.extend(
        (
            "## Workflow assumptions",
            "",
            "CI-before-review, one-required-review, central FIFO scheduling, with active review effort pooled by "
            "declared work-origin cohort.",
            f"- Reviewer roster: `null` (reason: `{model.reviewer_roster.reason}`)",
            f"- Initialization scheme: `null` (reason: `{model.initialization_scheme.reason}`)",
            "Reviewer calendars and downstream scenario choices remain explicit simulation inputs.",
            "",
            "## Evidence flags",
            "",
            *(f"- `{flag}`" for flag in model.evidence_flags),
            *(("- None",) if not model.evidence_flags else ()),
            "",
            "## Unsupported quantities",
            "",
            *(f"- `{name}`: `null` (reason: `{value.reason}`)" for name, value in sorted(result.unsupported.items())),
            "",
            "## Limitations",
            "",
            f"See `docs/limitations.md`. {limitation}",
            "",
        )
    )
    return "\n".join(lines)


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def _check_readable(model: CalibratedModel, payload: bytes) -> None:
    """Refuse a model that `load_model` would refuse for its size.

    Its limits on parameters and arrivals need no check: calibration writes a few parameters, and
    `model.json` exceeds MAX_JSON_BYTES long before it holds MAX_ARRIVALS arrivals.
    """
    sizes = [(len(model.arrival_templates), MAX_TEMPLATES, "training weeks")]
    for parameter in model.parameters:
        seconds = parameter.value_specification.get("seconds")
        if isinstance(seconds, (list, tuple)):
            sizes.append((len(seconds), MAX_PARAMETER_VALUES, f"values in {parameter.name}"))
    sizes.append((len(payload), MAX_JSON_BYTES, "bytes"))
    for count, limit, what in sizes:
        if count > limit:
            raise ValueError(
                f"the model would hold {count:,} {what}, but simulate reads at most {limit:,}; choose an earlier "
                "training cutoff or collect a shorter interval"
            )


def write_calibration(result: CalibrationResult, out: Path, *, overwrite: bool = False) -> None:
    """Publish a model, its calibration record, and model card together, never partially.

    An overwrite replaces only an existing bundle: these three files and nothing else.
    A model too large for `load_model` raises a ValueError. Single-writer local API.
    """
    entries = list(out.iterdir()) if out.is_dir() else []
    if out.is_symlink() or (out.exists() and not out.is_dir()) or (entries and not overwrite):
        raise ValueError("output directory must be empty or absent, or an existing bundle explicitly overwritten")
    if entries and (
        {path.name for path in entries} != _BUNDLE or any(path.is_symlink() or not path.is_file() for path in entries)
    ):
        raise ValueError("output directory holds something other than a calibration bundle")
    payload = _json(TypeAdapter(CalibratedModel).dump_python(result.model, mode="json")).encode()
    _check_readable(result.model, payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        calibration = {
            **TypeAdapter(CalibrationRecord).dump_python(result.calibration, mode="json"),
            "coverage": result.coverage.model_dump(mode="json"),
            "unsupported": TypeAdapter(dict[str, Unavailable]).dump_python(result.unsupported, mode="json"),
        }
        if not result.calibration.history_rebuilt_at_cutoff:
            # Stated only when it applies, so other bundles keep their published bytes.
            del calibration["history_rebuilt_at_cutoff"]
        (stage / "model.json").write_bytes(payload)
        (stage / "calibration.json").write_text(_json(calibration), encoding="utf-8")
        (stage / "model-card.md").write_text(render_model_card(result), encoding="utf-8")
        if entries:
            publish_directory(stage, out, _BUNDLE, overwrite=True)
        else:
            # Fails instead of deleting what another writer has put there meanwhile.
            if out.exists():
                out.rmdir()
            stage.rename(out)
    finally:
        if stage.exists():
            shutil.rmtree(stage)

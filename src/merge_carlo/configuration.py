"""Strict, versioned assumption and scenario configuration contracts."""

import json
import math
import shutil
import tempfile
from dataclasses import fields
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationError,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from merge_carlo.calibration import Basis, DurationDistribution, LognormalDuration, service_distribution
from merge_carlo.simulation.calendars import WeeklySchedule, WeeklyTime
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.engine import ReviewBypass
from merge_carlo.simulation.friction import (
    Conflicts,
    ConflictsBasis,
    CurveFit,
    CurveInput,
    CurvePoint,
    FlakyVerification,
    Friction,
    ResponseCurve,
    RetriesBasis,
)
from merge_carlo.simulation.integration import (
    IntegrationGate,
    IntegrationPolicy,
    IntegrationWorkflow,
    ReviewPolicy,
    reject_queue_outcomes,
)
from merge_carlo.simulation.merge_queue import MergeQueuePolicy
from merge_carlo.simulation.packaging import BoundedPackaging, OneIncrementPerBatch, PackagingBasis
from merge_carlo.simulation.pipeline import PipelineBasis, PipelinePolicy, PipelineTrigger
from merge_carlo.simulation.runner import active_service_seconds

_MAX_CONFIG_BYTES = 1_000_000
_MAX_REPLICATIONS = 10_000
_MAX_HORIZON_DAYS = 3_650
_MAX_TRACE_REPLICATIONS = 1_000
_MAX_CALENDARS = 1_000
_MAX_REVIEWERS = 10_000
_MAX_SCENARIOS = 1_000
_MAX_COMPARISONS = 1_000
_MAX_ADDITIVE_FRACTION = 1_000
_EFFORT_COMPOSITION = (
    "Effective service is ceil(sampled active-service seconds × effort_multiplier × effort_factor of the origin), "
    "with a minimum of one second. "
    "Both factors are explicit sensitivity assumptions, not observed productivity effects."
)


class _ConfigModel(BaseModel):
    """Input contract; "When a file version changes" in docs/configuration.md says how it may change."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class RevisionLoopsConfig(_ConfigModel):
    verification_seconds: float = Field(default=0, strict=True, ge=0, allow_inf_nan=False)
    author_response_seconds: float = Field(default=0, strict=True, ge=0, allow_inf_nan=False)
    verification_failure_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    first_change_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    repeat_change_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    max_review_visits: int = Field(default=100, strict=True, ge=1)
    max_verification_attempts: int = Field(default=100, strict=True, ge=1)


class AbandonmentConfig(_ConfigModel):
    probability: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    elapsed_seconds: tuple[Annotated[float, Field(strict=True)], ...] = Field(min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def finite_positive_durations(self) -> Self:
        if any(not math.isfinite(value) or value <= 0 for value in self.elapsed_seconds):
            raise ValueError("abandonment durations must be finite and positive")
        return self


def _written(value: object) -> object:
    if value is None:
        raise ValueError("leave the field out to use the shared value")
    return value


# None only means that the field was left out, so the file and its schema reject null.
_OwnProbability = Annotated[
    float | None,
    Field(strict=True, ge=0, le=1, allow_inf_nan=False),
    BeforeValidator(_written),
    WithJsonSchema({"type": "number", "minimum": 0, "maximum": 1}),
]


class OriginOverrideConfig(_ConfigModel):
    """Assumptions for single pull requests of one declared origin; the origin is never inferred."""

    origin: WorkOrigin
    first_change_probability: _OwnProbability = Field(
        default_factory=lambda: None,  # unlike `default`, not exported
        description="Replaces loops.first_change_probability. Leave out to use the shared value.",
    )
    repeat_change_probability: _OwnProbability = Field(
        default_factory=lambda: None,
        description="Replaces loops.repeat_change_probability. Leave out to use the shared value.",
    )
    effort_factor: float = Field(
        default=1,
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="Multiplies active effort per visit on top of effort_multiplier.",
    )


class AssumptionSetConfig(_ConfigModel):
    name: str = Field(min_length=1)
    active_service: DurationDistribution = Field(description="Active human-review effort before sensitivity scaling.")
    effort_multiplier: float = Field(default=1, strict=True, gt=0, allow_inf_nan=False, description=_EFFORT_COMPOSITION)
    loops: RevisionLoopsConfig = RevisionLoopsConfig()
    abandonment: AbandonmentConfig | None = None
    coordination_seconds: float = Field(
        default=0,
        strict=True,
        ge=0,
        allow_inf_nan=False,
        description="Elapsed coordination delay; zero is permitted because this is not active review service.",
    )
    origin_overrides: tuple[OriginOverrideConfig, ...] = Field(
        default=(),
        max_length=len(WorkOrigin),
        description="At most one entry per origin. Other origins use the shared values.",
    )

    @model_validator(mode="after")
    def unambiguous_origins(self) -> Self:
        origins = tuple(item.origin for item in self.origin_overrides)
        if len(set(origins)) != len(origins):
            raise ValueError("origin overrides must name each origin at most once")
        return self

    @model_validator(mode="after")
    def usable_effort(self) -> Self:
        """Reject declared effort that no run could use, before anything is written."""
        parameters = service_distribution(self.active_service).parameters
        largest = parameters[0] if isinstance(self.active_service, LognormalDuration) else max(parameters)
        for factor in (1, *(item.effort_factor for item in self.origin_overrides)):
            active_service_seconds(largest, self.effort_multiplier, factor)
        return self


class AssumptionConfig(_ConfigModel):
    schema_version: Literal[1]
    assumptions: tuple[AssumptionSetConfig, ...] = Field(min_length=1, max_length=1_000)

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        names = tuple(item.name for item in self.assumptions)
        if len(set(names)) != len(names):
            raise ValueError("assumption names must be unique")
        return self


class AdditiveDemandConfig(_ConfigModel):
    kind: Literal["additive_ai"]
    fraction: float = Field(strict=True, ge=0, le=_MAX_ADDITIVE_FRACTION, allow_inf_nan=False)


class ReplacementDemandConfig(_ConfigModel):
    kind: Literal["replacement_ai"]
    fraction: float = Field(ge=0, le=1, allow_inf_nan=False)


type DemandConfig = Annotated[AdditiveDemandConfig | ReplacementDemandConfig, Field(discriminator="kind")]


class WeeklyWindowConfig(_ConfigModel):
    name: str = Field(min_length=1)
    weekday: int = Field(strict=True, ge=0, le=6, description="Monday is 0 and Sunday is 6.")
    start: time = Field(json_schema_extra={"pattern": r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?$"})
    end: time = Field(json_schema_extra={"pattern": r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?$"})

    @model_validator(mode="after")
    def distinct_boundaries(self) -> Self:
        if self.start.tzinfo is not None or self.end.tzinfo is not None or self.start == self.end:
            raise ValueError("weekly window boundaries must be naive and distinct")
        return self


class AbsenceConfig(_ConfigModel):
    start: datetime
    end: datetime

    @field_validator("start", "end")
    @classmethod
    def normalize_fixed_offset(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        return value if offset is None else value.replace(tzinfo=timezone(offset))

    @model_validator(mode="after")
    def ordered_boundaries(self) -> Self:
        if (self.start.tzinfo is None) != (self.end.tzinfo is None) or self.end <= self.start:
            raise ValueError("absence boundaries must have matching timezone form and increasing order")
        return self


class CalendarConfig(_ConfigModel):
    name: str = Field(min_length=1)
    timezone: str = Field(min_length=1)
    windows: tuple[WeeklyWindowConfig, ...] = Field(max_length=1_000)
    absences: tuple[AbsenceConfig, ...] = Field(default=(), max_length=100_000)

    @model_validator(mode="after")
    def valid_calendar(self) -> Self:
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone") from None
        names = tuple(window.name for window in self.windows)
        if len(set(names)) != len(names):
            raise ValueError("weekly window names must be unique")
        return self


class ReviewerAbsencesConfig(_ConfigModel):
    reviewer: str = Field(min_length=1)
    absences: tuple[AbsenceConfig, ...] = Field(min_length=1)


class ReviewerConfig(_ConfigModel):
    name: str = Field(min_length=1)
    calendar: str = Field(min_length=1)


class ExecutionConfig(_ConfigModel):
    """Persisted run inputs needed to reproduce a calibrated experiment."""

    observation_start: datetime | None = None
    horizon_days: int = Field(default=7, strict=True, ge=1, le=_MAX_HORIZON_DAYS)
    warmup_days: int = Field(default=7, strict=True, ge=0, le=_MAX_HORIZON_DAYS)
    root_seed: int = Field(default=42, strict=True, ge=0)
    replications: int = Field(default=200, strict=True, ge=1, le=_MAX_REPLICATIONS)
    trace_replications: tuple[int, ...] = Field(default=(), max_length=_MAX_TRACE_REPLICATIONS)
    fixed_horizon_seconds: float = Field(default=86_400, gt=0, le=31_536_000, allow_inf_nan=False)
    backlog_threshold: int = Field(default=0, strict=True, ge=0, le=1_000_000_000)
    calendars: tuple[CalendarConfig, ...] = Field(default=(), max_length=_MAX_CALENDARS)
    reviewers: tuple[ReviewerConfig, ...] = Field(default=(), max_length=_MAX_REVIEWERS)

    @model_validator(mode="after")
    def valid_execution(self) -> Self:
        if self.observation_start is not None and self.observation_start.tzinfo is not None:
            raise ValueError("observation_start must be a naive local datetime")
        calendar_names = tuple(calendar.name for calendar in self.calendars)
        reviewer_names = tuple(reviewer.name for reviewer in self.reviewers)
        if len(set(calendar_names)) != len(calendar_names):
            raise ValueError("execution calendar names must be unique")
        if len(set(reviewer_names)) != len(reviewer_names):
            raise ValueError("execution reviewer names must be unique")
        if self.reviewers and any(reviewer.calendar not in calendar_names for reviewer in self.reviewers):
            raise ValueError("execution reviewers must reference declared calendars")
        if any(type(index) is not int or not 0 <= index < self.replications for index in self.trace_replications):
            raise ValueError("trace replication indexes must be within the execution")
        return self


class ReviewBypassConfig(_ConfigModel):
    eligible_fraction: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    audit_fraction: float = Field(ge=0, le=1, allow_inf_nan=False)


def _listed(value: object) -> object:
    if not isinstance(value, (list, tuple)):
        raise ValueError("must be a list, such as [600]")
    return value


type QueueParameter = Literal[
    "build_seconds",
    "max_group_size",
    "min_group_size",
    "max_wait_seconds",
    "max_concurrent_builds",
    "member_failure_probability",
    "merge_conflict_probability",
    "isolation",
    "flake_probability",
    "max_build_attempts",
    "max_queue_attempts",
    "max_builds",
]


_ONLY_PULL_REQUESTS = "Rejected with integration, whose batches use verification_failure_probability and friction."


class MergeQueueConfig(_ConfigModel):
    """Queue before trunk. It declares the whole policy; nothing is inherited from another scenario.

    With an integration policy, an entry is a batch, and its failures, flakes and conflicts are declared elsewhere.
    """

    build_seconds: tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...] = Field(
        min_length=1,
        max_length=100_000,
        description="Equally likely elapsed build times. One value is constant. Never use enqueue-to-merge delays.",
    )
    max_group_size: int = Field(default=1, strict=True, ge=1)
    min_group_size: int = Field(
        default=1,
        strict=True,
        ge=1,
        description="At most max_group_size. It has no effect while max_wait_seconds is zero, the default.",
    )
    max_wait_seconds: float = Field(
        default=0,
        strict=True,
        ge=0,
        allow_inf_nan=False,
        description="A smaller group starts once its oldest entry has waited this long.",
    )
    max_concurrent_builds: int = Field(default=1, strict=True, ge=1)
    member_failure_probability: float = Field(
        default=0, strict=True, ge=0, le=1, allow_inf_nan=False, description=_ONLY_PULL_REQUESTS
    )
    merge_conflict_probability: float = Field(
        default=0, strict=True, ge=0, le=1, allow_inf_nan=False, description=_ONLY_PULL_REQUESTS
    )
    isolation: Literal["oracle_isolation", "bisect"] = Field(
        default="oracle_isolation",
        description="oracle_isolation finds every failing member at once, which is an optimistic bound.",
    )
    flake_probability: float = Field(
        default=0, strict=True, ge=0, le=1, allow_inf_nan=False, description=_ONLY_PULL_REQUESTS
    )
    max_build_attempts: int = Field(
        default=3, strict=True, ge=1, description=f"First build and its flaky retries. {_ONLY_PULL_REQUESTS}"
    )
    max_queue_attempts: int = Field(
        default=100, strict=True, ge=1, description="Safety limit per pull request or batch."
    )
    max_builds: int = Field(default=100, strict=True, ge=1, description="Safety limit per pull request or batch.")
    basis: dict[QueueParameter, Basis] = Field(
        default={}, description="Where the declared values come from. A parameter left out is assumed."
    )

    @field_validator("build_seconds", mode="before")
    @classmethod
    def listed_durations(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            raise ValueError("must be a list of seconds, such as [600]")
        return value

    @model_validator(mode="after")
    def ordered_group_sizes(self) -> Self:
        if self.min_group_size > self.max_group_size:
            raise ValueError(f"min_group_size must not exceed max_group_size, which is {self.max_group_size}")
        return self

    @model_validator(mode="after")
    def basis_of_declared_values(self) -> Self:
        for name in self.basis:
            if name not in self.model_fields_set:
                raise ValueError(f"basis names {name}, which this merge_queue does not set; its default is assumed")
        return self

    def policy(self) -> MergeQueuePolicy:
        return MergeQueuePolicy(**self.model_dump(exclude={"basis"}))


type PackagingParameter = Literal[
    "batch_sizes", "max_batch_size", "batch_age_seconds", "max_batch_age_seconds", "cadence_seconds"
]


class OneIncrementConfig(_ConfigModel):
    rule: Literal["one_increment_per_batch"]


class BoundedPackagingConfig(_ConfigModel):
    """Close a batch at its increment count, age or cadence boundary, whichever comes first."""

    rule: Literal["bounded"]
    batch_sizes: Annotated[
        tuple[Annotated[int, Field(strict=True, ge=1)], ...],
        Field(min_length=1, max_length=100_000, description="Equally likely increment counts, drawn once per batch."),
        BeforeValidator(_listed),
    ]
    max_batch_size: int = Field(strict=True, ge=1, description="A larger drawn size is lowered to this maximum.")
    batch_age_seconds: Annotated[
        tuple[Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)], ...],
        Field(
            min_length=1,
            max_length=100_000,
            description="Equally likely times that a batch may stay open, drawn once per batch. "
            "Never use observed branch lifetimes.",
        ),
        BeforeValidator(_listed),
    ]
    max_batch_age_seconds: float = Field(
        strict=True, gt=0, allow_inf_nan=False, description="A larger drawn age is lowered to this maximum."
    )
    cadence_seconds: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        description="Close every open batch at whole multiples of this time after the run start. "
        "Leave out for no cadence.",
    )
    basis: dict[PackagingParameter, Basis] = Field(
        default={}, description="Where the declared values come from. A parameter left out is assumed."
    )

    @model_validator(mode="after")
    def basis_of_declared_values(self) -> Self:
        if "cadence_seconds" in self.basis and self.cadence_seconds is None:
            raise ValueError("basis names cadence_seconds, which this packaging does not set")
        return self


class IntegrationConfig(_ConfigModel):
    """How shared work is packaged, verified, reviewed and integrated; each part is chosen separately."""

    policy: IntegrationPolicy
    packaging: Annotated[OneIncrementConfig | BoundedPackagingConfig, Field(discriminator="rule")]
    gate: IntegrationGate
    review: ReviewPolicy


class WeeklyTimeConfig(_ConfigModel):
    weekday: int = Field(strict=True, ge=0, le=6, description="Monday is 0 and Sunday is 6.")
    at: time = Field(json_schema_extra={"pattern": r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?$"})

    @field_validator("at")
    @classmethod
    def local_time(cls, value: time) -> time:
        # YAML reads 15:00 without quotes as a number, which pydantic takes for a time in UTC.
        if value.tzinfo is not None:
            raise ValueError('write a local time in quotes and without an offset, such as "15:00:00"')
        return value


class PipelineCalendarConfig(_ConfigModel):
    timezone: str = Field(min_length=1)
    times: tuple[WeeklyTimeConfig, ...] = Field(min_length=1, max_length=1_000)


type PipelineParameter = Literal[
    "trigger",
    "cadence_seconds",
    "calendar",
    "duration_seconds",
    "increment_failure_probability",
    "flake_probability",
    "max_run_attempts",
    "fix_forward_seconds",
    "max_deployment_attempts",
]


class PipelineConfig(_ConfigModel):
    """Deployment of integrated batches to production. Speed and reliability have no default."""

    trigger: PipelineTrigger = Field(description="scheduled needs either cadence_seconds or calendar.")
    cadence_seconds: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        description="Runs can start at whole multiples of this time after the run start.",
    )
    calendar: PipelineCalendarConfig | None = Field(
        default=None, description="Runs can start at these local times of every week."
    )
    duration_seconds: Annotated[
        tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...],
        Field(
            min_length=1,
            max_length=100_000,
            description="Equally likely elapsed times of one attempt. One value is constant. "
            "Never use the time from integration to deployment, which includes waiting.",
        ),
        BeforeValidator(_listed),
    ]
    increment_failure_probability: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    flake_probability: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    max_run_attempts: int = Field(strict=True, ge=1, description="First attempt of a run and its flaky retries.")
    fix_forward_seconds: float = Field(
        strict=True,
        ge=0,
        allow_inf_nan=False,
        description="Elapsed time after a failed run in which nothing deploys. It is not coding effort.",
    )
    max_deployment_attempts: int = Field(
        default=100, strict=True, ge=1, description="Safety limit on the attempts that carry one increment."
    )
    basis: dict[PipelineParameter, Basis] = Field(
        default={},
        description="Where the declared values come from. A parameter left out is assumed.",
    )

    @model_validator(mode="after")
    def basis_of_declared_values(self) -> Self:
        for name in self.basis:
            if name not in self.model_fields_set or getattr(self, name) is None:
                raise ValueError(f"basis names {name}, which this pipeline does not set")
        return self

    def policy(self) -> PipelinePolicy:
        """Resolve the policy; a schedule that does not fit the trigger raises ValueError."""
        bases = {str(name): basis for name, basis in self.basis.items()}
        return PipelinePolicy(
            **self.model_dump(exclude={"basis", "calendar"}),
            calendar=None
            if self.calendar is None
            else WeeklySchedule(
                self.calendar.timezone, tuple(WeeklyTime(item.weekday, item.at) for item in self.calendar.times)
            ),
            basis=PipelineBasis(**{field.name: bases.get(field.name, "assumed") for field in fields(PipelineBasis)}),
        )


def _dated(value: object) -> object:
    """Reject numbers, also quoted ones, which would be read as seconds since 1970."""
    if isinstance(value, (int, float)) or (isinstance(value, str) and ":" not in value):
        raise ValueError("must be a date and time with an offset, such as 2026-01-31T00:00:00Z")
    return value


_DateTime = Annotated[datetime, BeforeValidator(_dated)]


class CurveFitConfig(_ConfigModel):
    """Evidence for a curve that was fitted from history. It is saved and shown, but not checked against data."""

    evidence: str = Field(min_length=1, max_length=1_000, description="Where the curve comes from.")
    training_cutoff: _DateTime = Field(description="End of the history that the curve was fitted to, with an offset.")
    holdout_end: _DateTime = Field(description="End of the later history that it was tested on, with an offset.")
    holdout_status: Literal["pass", "fail", "insufficient_evidence"] = Field(description="Only pass is accepted.")


class CurvePointConfig(_ConfigModel):
    at: float = Field(strict=True, ge=0, allow_inf_nan=False)
    value: float = Field(strict=True, ge=0, allow_inf_nan=False)


class ResponseCurveConfig(_ConfigModel):
    """Straight lines between the points. Outside them, the nearest point applies and counts as extrapolated."""

    input: CurveInput
    points: tuple[CurvePointConfig, ...] = Field(
        min_length=2, max_length=1_000, description="In increasing order of at. The first and last bound the range."
    )
    fit: CurveFitConfig | None = Field(
        default=None, description="Required if the basis is observed, derived or proxy, and only then."
    )

    @model_validator(mode="after")
    def usable(self) -> Self:
        self.curve()  # here, so that the error names the parameter
        return self

    def curve(self) -> ResponseCurve:
        return ResponseCurve(
            self.input,
            tuple(CurvePoint(point.at, point.value) for point in self.points),
            None if self.fit is None else CurveFit(**self.fit.model_dump()),
        )


def _curve_or_value(value: object) -> str:
    return "curve" if isinstance(value, (dict, ResponseCurveConfig)) else "value"


type _Curve = Annotated[ResponseCurveConfig, Tag("curve")]
type _ProbabilityOrCurve = Annotated[
    Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False), Tag("value")] | _Curve,
    Discriminator(_curve_or_value),
]
type _DurationsOrCurve = Annotated[
    Annotated[
        tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...],
        Field(min_length=1, max_length=100_000),
        BeforeValidator(_listed),
        Tag("value"),
    ]
    | _Curve,
    Discriminator(_curve_or_value),
]


def _declared[T](value: T | ResponseCurveConfig) -> T | ResponseCurve:
    return value.curve() if isinstance(value, ResponseCurveConfig) else value


class RetriesConfig(_ConfigModel):
    """Flaky verification. A flaky attempt is repeated at once for the full verification time."""

    flake_probability: _ProbabilityOrCurve = Field(
        description="For each attempt of a batch in which no increment fails."
    )
    max_attempts: int = Field(strict=True, ge=1, description="First attempt of a verification and its flaky retries.")
    basis: dict[Literal["flake_probability", "max_attempts"], Basis] = Field(
        default={}, description="Where the declared values come from. A parameter left out is assumed."
    )


class ConflictsConfig(_ConfigModel):
    """Conflicts with trunk, checked when a batch would integrate."""

    probability: _ProbabilityOrCurve = Field(description="For each increment of the batch.")
    delay_seconds: _DurationsOrCurve | None = Field(
        default=None,
        description="Elapsed time from a conflict until the rebased batch can be verified, as equally likely values or "
        "a curve. It replaces author_response_seconds. Leave out to use that. It is not active effort.",
    )
    basis: dict[Literal["probability", "delay_seconds"], Basis] = Field(
        default={}, description="Where the declared values come from. A parameter left out is assumed."
    )

    @model_validator(mode="after")
    def basis_of_declared_values(self) -> Self:
        if "delay_seconds" in self.basis and self.delay_seconds is None:
            raise ValueError("basis names delay_seconds, which these conflicts do not set")
        return self


class FrictionConfig(_ConfigModel):
    """Verification retries and conflicts of batches. Neither has a default, and one left out is not modeled."""

    retries: RetriesConfig | None = None
    conflicts: ConflictsConfig | None = None

    def friction(self) -> Friction:
        """Resolve the assumptions; an unsupported curve raises ValueError."""
        retries, conflicts = self.retries, self.conflicts
        return Friction(
            None
            if retries is None
            else FlakyVerification(
                _declared(retries.flake_probability),
                retries.max_attempts,
                RetriesBasis(
                    retries.basis.get("flake_probability", "assumed"), retries.basis.get("max_attempts", "assumed")
                ),
            ),
            None
            if conflicts is None
            else Conflicts(
                _declared(conflicts.probability),
                _declared(conflicts.delay_seconds),
                ConflictsBasis(
                    conflicts.basis.get("probability", "assumed"), conflicts.basis.get("delay_seconds", "assumed")
                ),
            ),
        )


class ScenarioEntryConfig(_ConfigModel):
    name: str = Field(min_length=1)
    demand: DemandConfig | None = None
    calendars: tuple[CalendarConfig, ...] = Field(default=(), max_length=_MAX_CALENDARS)
    absences: tuple[ReviewerAbsencesConfig, ...] = Field(default=(), max_length=_MAX_REVIEWERS)
    bypass: ReviewBypassConfig | None = None
    merge_queue: MergeQueueConfig | None = Field(
        default=None, description="Leave out to merge without a queue. With integration, it needs gate: merge_queue."
    )
    integration: IntegrationConfig | None = Field(
        default=None, description="Leave out to simulate every arrival as its own pull request."
    )
    pipeline: PipelineConfig | None = Field(
        default=None, description="Needs integration. Leave out to model no deployment."
    )
    friction: FrictionConfig | None = Field(
        default=None, description="Needs integration. Leave out to model neither flaky verification nor conflicts."
    )

    @model_validator(mode="after")
    def unique_overrides(self) -> Self:
        for names in (
            tuple(calendar.name for calendar in self.calendars),
            tuple(entry.reviewer for entry in self.absences),
        ):
            if len(set(names)) != len(names):
                raise ValueError("scenario override names must be unique")
        return self

    @model_validator(mode="after")
    def supported_integration(self) -> Self:
        workflow = self.integration_workflow()
        if workflow is None and self.pipeline is not None:
            raise ValueError(
                "pipeline deploys what an integration policy integrates, so this scenario also needs integration; "
                "one_increment_per_batch packages every pull request on its own"
            )
        if workflow is None and self.friction is not None:
            raise ValueError(
                "friction acts on the batches of an integration policy, so this scenario also needs integration; "
                "one_increment_per_batch packages every pull request on its own"
            )
        return self

    def review_bypass(self) -> ReviewBypass | None:
        return None if self.bypass is None else ReviewBypass(self.bypass.eligible_fraction, self.bypass.audit_fraction)

    def integration_workflow(self) -> IntegrationWorkflow | None:
        """Resolve the workflow with this scenario's bypass, pipeline, friction and merge queue.

        An invalid combination raises ValueError.
        """
        if self.integration is None:
            return None
        declared = self.integration.packaging
        packaging: OneIncrementPerBatch | BoundedPackaging = OneIncrementPerBatch()
        if isinstance(declared, BoundedPackagingConfig):
            values = declared.model_dump(exclude={"rule", "basis"})
            bases = {str(name): basis for name, basis in declared.basis.items()}
            basis = PackagingBasis(**{name: bases.get(name, "assumed") for name in values})
            packaging = BoundedPackaging(**values, basis=basis)
        if self.merge_queue is not None and self.integration.gate == "merge_queue":
            # Also a value that repeats the default, which would otherwise be ignored without notice.
            reject_queue_outcomes(sorted(self.merge_queue.model_fields_set))
        return IntegrationWorkflow(
            self.integration.policy,
            packaging,
            self.integration.gate,
            self.integration.review,
            self.review_bypass(),
            None if self.pipeline is None else self.pipeline.policy(),
            None if self.friction is None else self.friction.friction(),
            None if self.merge_queue is None else self.merge_queue.policy(),
        )


class RunNameConfig(_ConfigModel):
    assumption: str = Field(min_length=1, description="Assumption set name; `base` without an assumptions file.")
    scenario: str = Field(min_length=1, description="Scenario name or `baseline`.")


class ComparisonConfig(_ConfigModel):
    run: RunNameConfig
    compared_with: RunNameConfig


class ScenarioConfig(_ConfigModel):
    schema_version: Literal[1]
    execution: ExecutionConfig | None = None
    scenarios: tuple[ScenarioEntryConfig, ...] = Field(max_length=_MAX_SCENARIOS)
    comparisons: tuple[ComparisonConfig, ...] = Field(
        default_factory=tuple,  # unlike `default`, not exported: the schema rejects an empty list
        min_length=1,
        max_length=_MAX_COMPARISONS,
        description="Leave out to compare each scenario with the baseline of its own assumption set.",
    )

    @model_validator(mode="after")
    def unique_nonbaseline_names(self) -> Self:
        names = tuple(item.name for item in self.scenarios)
        if "baseline" in names or len(set(names)) != len(names):
            raise ValueError("scenario names must be unique and cannot be baseline")
        return self


def _load_config[ConfigT: BaseModel](path: Path, model: type[ConfigT]) -> ConfigT:
    def invalid(cause: str) -> ValueError:
        message = f"invalid configuration {path.name}: {cause}"
        # Keys and tags come from the file, so they may hold terminal controls or be very long.
        return ValueError("".join(char if char.isprintable() else ascii(char)[1:-1] for char in message[:500]))

    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_CONFIG_BYTES + 1)
    except OSError:
        raise invalid("cannot read the file") from None
    if len(raw) > _MAX_CONFIG_BYTES:
        raise invalid("exceeds one megabyte")
    try:
        value = yaml.safe_load(raw.decode("utf-8"))
    except RecursionError:
        raise invalid("nested too deeply") from None
    # PyYAML leaks lookup, attribute and arithmetic errors for a tag whose value does not fit.
    except (yaml.YAMLError, ValueError, LookupError, AttributeError, ArithmeticError):
        raise invalid("not valid YAML") from None
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise invalid("schema_version must be 1")
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        location = ".".join(str(part) for part in first["loc"])
        raise invalid(f"{location}: {first['msg']}" if location else first["msg"]) from None
    except RecursionError:
        raise invalid("nested too deeply") from None


def load_assumption_config(path: Path) -> AssumptionConfig:
    """Load bounded, data-only assumption YAML."""
    return _load_config(path, AssumptionConfig)


def load_scenario_config(path: Path) -> ScenarioConfig:
    """Load bounded, data-only scenario YAML."""
    return _load_config(path, ScenarioConfig)


def _schema(model: type[BaseModel], identity: str) -> str:
    schema = model.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"https://merge-carlo.dev/schemas/v1/{identity}.schema.json"
    return json.dumps(schema, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def export_schemas(out: Path) -> None:
    """Atomically write deterministic version-1 configuration schemas."""
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise ValueError("output directory must be empty or absent")
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        (stage / "assumptions.schema.json").write_text(_schema(AssumptionConfig, "assumptions"), encoding="utf-8")
        (stage / "scenarios.schema.json").write_text(_schema(ScenarioConfig, "scenarios"), encoding="utf-8")
        if out.exists():
            out.rmdir()
        stage.rename(out)
    finally:
        if stage.exists():
            shutil.rmtree(stage)

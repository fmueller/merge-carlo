"""Strict, versioned assumption and scenario configuration contracts."""

import json
import re
import shutil
import tempfile
from dataclasses import fields
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, Self, TypeVar

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticKnownError

from merge_carlo.calibration import Basis, DurationDistribution, LognormalDuration, service_distribution
from merge_carlo.quality import QualitySignals
from merge_carlo.simulation.calendars import WeeklySchedule, WeeklyTime, time_zone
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
from merge_carlo.store import dated
from merge_carlo.yaml_files import invalid, read_yaml, validated

_MAX_REPLICATIONS = 10_000
MAX_HORIZON_DAYS = 3_650
_MAX_TRACE_REPLICATIONS = 1_000
_MAX_CALENDARS = 1_000
_MAX_REVIEWERS = 10_000
_MAX_SCENARIOS = 1_000
_MAX_COMPARISONS = 1_000
_MAX_ADDITIVE_FRACTION = 1_000
# Measured in docs/configuration.md, "Limits on attempts and aliases".
_MAX_ATTEMPTS = 10_000
_EFFORT_COMPOSITION = (
    "Effective service is ceil(sampled active-service seconds × effort_multiplier × effort_factor of the origin), "
    "with a minimum of one second. "
    "Both factors are explicit sensitivity assumptions, not observed productivity effects."
)


class _ConfigModel(BaseModel):
    """Input contract; "When a file version changes" in docs/configuration.md says how it may change.

    Lists stop at their first invalid entry: only the first error is reported, and one list that many
    aliases repeat would otherwise hold a record per entry and alias.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


# Every replication saves names again, so aliases alone do not bound what a long one adds.
_Name = Annotated[str, Field(min_length=1, max_length=1_000)]


class RevisionLoopsConfig(_ConfigModel):
    verification_seconds: float = Field(default=0, strict=True, ge=0, allow_inf_nan=False)
    author_response_seconds: float = Field(default=0, strict=True, ge=0, allow_inf_nan=False)
    verification_failure_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    first_change_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    repeat_change_probability: float = Field(default=0, strict=True, ge=0, le=1, allow_inf_nan=False)
    max_review_visits: int = Field(default=100, strict=True, ge=1, le=_MAX_ATTEMPTS)
    max_verification_attempts: int = Field(default=100, strict=True, ge=1, le=_MAX_ATTEMPTS)


class AbandonmentConfig(_ConfigModel):
    probability: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    elapsed_seconds: tuple[Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)], ...] = Field(
        fail_fast=True, min_length=1, max_length=100_000
    )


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
    name: _Name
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
        fail_fast=True,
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
        active_service_seconds(largest, self.effort_multiplier, 1)
        for item in self.origin_overrides:
            try:
                active_service_seconds(largest, self.effort_multiplier, item.effort_factor)
            except ValueError as exc:
                raise ValueError(f"effort_factor of origin {item.origin}: {exc}") from None
        return self


class AssumptionConfig(_ConfigModel):
    schema_version: Literal[1]
    assumptions: tuple[AssumptionSetConfig, ...] = Field(fail_fast=True, min_length=1, max_length=1_000)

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
    fraction: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)


type DemandConfig = Annotated[AdditiveDemandConfig | ReplacementDemandConfig, Field(discriminator="kind")]


def _local_time(decimals: str, limit: str = "") -> tuple[object, ...]:
    """Accept only text that the exported pattern allows; pydantic alone also reads numbers and other forms."""
    pattern = rf"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{decimals})?)?$"

    def check(value: object) -> object:
        # YAML reads 15:00 without quotes as a number, which pydantic takes for a time in UTC.
        if not isinstance(value, time) and not (isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII)):
            raise ValueError(f'write a local time in quotes and without an offset, such as "15:00:00"{limit}')
        return value

    # No `format: time`, which needs an offset.
    return WithJsonSchema({"type": "string", "pattern": pattern}), BeforeValidator(check)


class WeeklyWindowConfig(_ConfigModel):
    name: _Name
    weekday: int = Field(strict=True, ge=0, le=6, description="Monday is 0 and Sunday is 6.")
    # Version 1 has always accepted, and dropped, digits beyond microseconds here.
    start: Annotated[time, *_local_time("+")]
    end: Annotated[time, *_local_time("+")]

    @model_validator(mode="after")
    def distinct_boundaries(self) -> Self:
        if self.start.tzinfo is not None or self.end.tzinfo is not None or self.start == self.end:
            raise ValueError("weekly window boundaries must be naive and distinct")
        return self


def not_a_number(value: object) -> object:
    """Reject numbers, also quoted ones, which would be read as seconds since 1970."""
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return value
    elif not isinstance(value, (int, float)):
        return value
    raise ValueError("must be a date and time, such as 2026-01-31T09:00:00")


# `format: date-time` needs an offset, so the schema only checks for a date at the start. What may follow has many
# forms, and PyYAML also reads 2026-9-7 9:00:00 without quotes.
_STARTS_WITH_DATE = r"^\d{4}-\d\d?-\d\d?"
_AbsenceTime = Annotated[
    datetime, WithJsonSchema({"type": "string", "pattern": _STARTS_WITH_DATE}), BeforeValidator(not_a_number)
]


class AbsenceConfig(_ConfigModel):
    start: _AbsenceTime
    end: _AbsenceTime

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
    name: _Name
    timezone: _Name
    windows: tuple[WeeklyWindowConfig, ...] = Field(fail_fast=True, max_length=1_000)
    absences: tuple[AbsenceConfig, ...] = Field(fail_fast=True, default=(), max_length=100_000)

    @model_validator(mode="after")
    def valid_calendar(self) -> Self:
        time_zone(self.timezone)
        names = tuple(window.name for window in self.windows)
        if len(set(names)) != len(names):
            raise ValueError("weekly window names must be unique")
        return self


class ReviewerAbsencesConfig(_ConfigModel):
    reviewer: _Name
    absences: tuple[AbsenceConfig, ...] = Field(fail_fast=True, min_length=1)


class ReviewerConfig(_ConfigModel):
    name: _Name
    calendar: _Name


def _plain_number(value: object) -> object:
    """Unlike a strict whole number, let 1.0 pass, which the exported schema accepts."""
    if type(value) not in (int, float):
        raise PydanticKnownError("int_type")
    return value


class ExecutionConfig(_ConfigModel):
    """Persisted run inputs needed to reproduce a calibrated experiment."""

    observation_start: (
        Annotated[datetime, WithJsonSchema({"type": "string", "pattern": _STARTS_WITH_DATE + "[^Zz+-]*$"})] | None
    ) = None
    horizon_days: int = Field(default=7, strict=True, ge=1, le=MAX_HORIZON_DAYS)
    warmup_days: int = Field(default=7, strict=True, ge=0, le=MAX_HORIZON_DAYS)
    root_seed: int = Field(default=42, strict=True, ge=0)
    replications: int = Field(default=200, strict=True, ge=1, le=_MAX_REPLICATIONS)
    trace_replications: tuple[Annotated[int, Field(ge=0), BeforeValidator(_plain_number)], ...] = Field(
        fail_fast=True, default=(), max_length=_MAX_TRACE_REPLICATIONS
    )
    fixed_horizon_seconds: float = Field(default=86_400, strict=True, gt=0, le=31_536_000, allow_inf_nan=False)
    backlog_threshold: int = Field(default=0, strict=True, ge=0, le=1_000_000_000)
    calendars: tuple[CalendarConfig, ...] = Field(fail_fast=True, default=(), max_length=_MAX_CALENDARS)
    reviewers: tuple[ReviewerConfig, ...] = Field(fail_fast=True, default=(), max_length=_MAX_REVIEWERS)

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
    eligible_fraction: float | None = Field(default=None, strict=True, ge=0, le=1, allow_inf_nan=False)
    audit_fraction: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)


def _listed(value: object, info: ValidationInfo) -> object:
    if not isinstance(value, (list, tuple)):
        kind = "whole numbers, such as [3]" if info.field_name == "batch_sizes" else "seconds, such as [600]"
        raise ValueError(f"must be a list of {kind}")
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

    build_seconds: Annotated[
        tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...],
        Field(
            fail_fast=True,
            min_length=1,
            max_length=100_000,
            description="Equally likely elapsed build times. One value is constant. Never use enqueue-to-merge delays.",
        ),
        BeforeValidator(_listed),
    ]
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
        default=3,
        strict=True,
        ge=1,
        le=_MAX_ATTEMPTS,
        description=f"First build and its flaky retries. {_ONLY_PULL_REQUESTS}",
    )
    max_queue_attempts: int = Field(
        default=100, strict=True, ge=1, le=_MAX_ATTEMPTS, description="Safety limit per pull request or batch."
    )
    max_builds: int = Field(
        default=100, strict=True, ge=1, le=_MAX_ATTEMPTS, description="Safety limit per pull request or batch."
    )
    basis: dict[QueueParameter, Basis] = Field(
        default={}, description="Where the declared values come from. A parameter left out is assumed."
    )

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
        Field(
            fail_fast=True,
            min_length=1,
            max_length=100_000,
            description="Equally likely increment counts, drawn once per batch.",
        ),
        BeforeValidator(_listed),
    ]
    max_batch_size: int = Field(strict=True, ge=1, description="A larger drawn size is lowered to this maximum.")
    batch_age_seconds: Annotated[
        tuple[Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)], ...],
        Field(
            fail_fast=True,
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


def _with_rule(value: object) -> object:
    if not isinstance(value, _ConfigModel) and (not isinstance(value, dict) or "rule" not in value):
        raise ValueError("needs rule: one_increment_per_batch, or rule: bounded with its limits")
    return value


class IntegrationConfig(_ConfigModel):
    """How shared work is packaged, verified, reviewed and integrated; each part is chosen separately."""

    policy: IntegrationPolicy
    packaging: Annotated[
        OneIncrementConfig | BoundedPackagingConfig, Field(discriminator="rule"), BeforeValidator(_with_rule)
    ]
    gate: IntegrationGate
    review: ReviewPolicy


class WeeklyTimeConfig(_ConfigModel):
    weekday: int = Field(strict=True, ge=0, le=6, description="Monday is 0 and Sunday is 6.")
    at: Annotated[time, *_local_time("{1,6}", ", with at most six decimals")]


class PipelineCalendarConfig(_ConfigModel):
    timezone: _Name
    times: tuple[WeeklyTimeConfig, ...] = Field(fail_fast=True, min_length=1, max_length=1_000)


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


def _calibrated_or_listed(value: object) -> str:
    return "calibrated" if value == "calibrated" else "seconds"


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
        Annotated[
            tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...],
            Field(fail_fast=True, min_length=1, max_length=100_000),
            BeforeValidator(_listed),
            Tag("seconds"),
        ]
        | Annotated[Literal["calibrated"], Tag("calibrated")],
        Discriminator(_calibrated_or_listed),
    ] = Field(
        description="Equally likely elapsed times of one attempt. One value is constant. "
        "Never use the time from integration to deployment, which includes waiting. "
        "The word calibrated takes the observed times from the model, and fails if it has none."
    )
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
        default=100,
        strict=True,
        ge=1,
        le=_MAX_ATTEMPTS,
        description="Safety limit on the attempts that carry one increment.",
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
        if self.duration_seconds == "calibrated" and "duration_seconds" in self.basis:
            raise ValueError("basis names duration_seconds, but the model states the basis of a calibrated value")
        return self

    def with_durations(self, seconds: tuple[float, ...], basis: Basis) -> Self:
        """Fill in the calibrated durations of a model, with the basis it states."""
        return self.model_copy(update={"duration_seconds": seconds, "basis": {**self.basis, "duration_seconds": basis}})

    def policy(self) -> PipelinePolicy:
        """Resolve the policy; a schedule that does not fit the trigger raises ValueError.

        Calibrated durations must be filled in first.
        """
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


_DateTime = Annotated[datetime, BeforeValidator(dated)]


class CurveFitConfig(_ConfigModel):
    """Evidence for a curve that was fitted from history. It is saved and shown, but not checked against data."""

    evidence: str = Field(min_length=1, max_length=1_000, description="Where the curve comes from.")
    training_cutoff: _DateTime = Field(description="End of the history that the curve was fitted to, with an offset.")
    holdout_end: _DateTime = Field(description="End of the later history that it was tested on, with an offset.")
    # The other values have their own message, so only the schema leaves them out here.
    holdout_status: Literal["pass", "fail", "insufficient_evidence"] = Field(
        description="Only pass is accepted.", json_schema_extra={"const": "pass"}
    )


class CurvePointConfig(_ConfigModel):
    at: float = Field(strict=True, ge=0, allow_inf_nan=False)
    value: float = Field(strict=True, ge=0, allow_inf_nan=False)


class ResponseCurveConfig(_ConfigModel):
    """Straight lines between the points. Outside them, the nearest point applies and counts as extrapolated."""

    input: CurveInput
    points: tuple[CurvePointConfig, ...] = Field(
        fail_fast=True,
        min_length=2,
        max_length=1_000,
        description="In increasing order of at. The first and last bound the range.",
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
# One curve type also serves durations, so `FlakyVerification` and `Conflicts` check this limit. In the schema it is in
# `allOf`, because some editors mix `properties` beside `$ref` with the referenced ones and then refuse `input`.
_PROBABILITY_POINTS: dict[str, Any] = {
    "allOf": [{"properties": {"points": {"items": {"properties": {"value": {"maximum": 1}}}}}}]
}
type _ProbabilityOrCurve = Annotated[
    Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False), Tag("value")]
    | Annotated[ResponseCurveConfig, Tag("curve"), Field(json_schema_extra=_PROBABILITY_POINTS)],
    Discriminator(_curve_or_value),
]
type _DurationsOrCurve = Annotated[
    Annotated[
        tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...],
        Field(fail_fast=True, min_length=1, max_length=100_000),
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


def _filled(value: object, info: ValidationInfo) -> object:
    if value is None:
        name = str(info.field_name)
        raise ValueError(f"is empty; declare the {name.replace('_', ' ')}, or leave the key {name} out")
    return value


def _without_null(schema: dict[str, Any]) -> None:
    schema.update(schema.pop("anyOf")[0])


# None only means that the key was left out, so the file and its schema reject null.
# A `type` statement would add a definition to the schema for each use.
_T = TypeVar("_T")
_Section = Annotated[_T | None, BeforeValidator(_filled), Field(json_schema_extra=_without_null)]


class FrictionConfig(_ConfigModel):
    """Verification retries and conflicts of batches. Neither has a default, and one left out is not modeled."""

    model_config = ConfigDict(json_schema_extra={"minProperties": 1})  # `Friction` checks it

    retries: _Section[RetriesConfig] = Field(default_factory=lambda: None)  # unlike `default`, not exported
    conflicts: _Section[ConflictsConfig] = Field(default_factory=lambda: None)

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
    name: _Name = Field(json_schema_extra={"not": {"const": "baseline"}})  # ScenarioConfig checks it
    demand: DemandConfig | None = None
    calendars: tuple[CalendarConfig, ...] = Field(fail_fast=True, default=(), max_length=_MAX_CALENDARS)
    absences: tuple[ReviewerAbsencesConfig, ...] = Field(fail_fast=True, default=(), max_length=_MAX_REVIEWERS)
    bypass: ReviewBypassConfig | None = None
    merge_queue: _Section[MergeQueueConfig] = Field(
        default_factory=lambda: None,
        description="Leave out to merge without a queue. With integration, it needs gate: merge_queue.",
    )
    integration: _Section[IntegrationConfig] = Field(
        default_factory=lambda: None, description="Leave out to simulate every arrival as its own pull request."
    )
    pipeline: _Section[PipelineConfig] = Field(
        default_factory=lambda: None, description="Needs integration. Leave out to model no deployment."
    )
    friction: _Section[FrictionConfig] = Field(
        default_factory=lambda: None,
        description="Needs integration. Leave out to model neither flaky verification nor conflicts.",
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
        checked = self
        if self.pipeline is not None and self.pipeline.duration_seconds == "calibrated":
            # The model is not known yet, and the durations decide nothing that is checked here.
            checked = self.model_copy(update={"pipeline": self.pipeline.with_durations((0.0,), "assumed")})
        workflow = checked.integration_workflow()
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
    assumption: _Name = Field(description="Assumption set name; `base` without an assumptions file.")
    scenario: _Name = Field(description="Scenario name or `baseline`.")


class ComparisonConfig(_ConfigModel):
    run: RunNameConfig
    compared_with: RunNameConfig


class ScenarioConfig(_ConfigModel):
    schema_version: Literal[1]
    execution: ExecutionConfig | None = None
    scenarios: tuple[ScenarioEntryConfig, ...] = Field(fail_fast=True, max_length=_MAX_SCENARIOS)
    comparisons: tuple[ComparisonConfig, ...] = Field(
        fail_fast=True,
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


def _load_config[ConfigT: BaseModel](
    path: Path, model: type[ConfigT], *, names: frozenset[str] | None = None
) -> ConfigT:
    try:
        value = read_yaml(path, names=names)
    except OSError:
        raise invalid(path, "cannot read the file") from None
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise invalid(path, "schema_version must be 1")
    return validated(path, value, model, names=names)


def load_assumption_config(path: Path) -> AssumptionConfig:
    """Load bounded, data-only assumption YAML."""
    return _load_config(path, AssumptionConfig)


def load_scenario_config(path: Path) -> ScenarioConfig:
    """Load bounded, data-only scenario YAML."""
    return _load_config(path, ScenarioConfig)


def load_quality_signals(path: Path) -> QualitySignals:
    """Load bounded, data-only quality signals. Unlike the other files, they come from records about real work."""
    return _load_config(path, QualitySignals, names=frozenset())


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
        (stage / "quality-signals.schema.json").write_text(_schema(QualitySignals, "quality-signals"), encoding="utf-8")
        if out.exists():
            out.rmdir()
        stage.rename(out)
    finally:
        if stage.exists():
            shutil.rmtree(stage)

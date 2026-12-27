"""Strict, versioned assumption and scenario configuration contracts."""

import json
import math
import re
import shutil
import tempfile
from collections.abc import Hashable
from contextlib import suppress
from dataclasses import fields
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, Self, TypeVar, cast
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
    ValidationInfo,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from merge_carlo.calibration import Basis, DurationDistribution, LognormalDuration, service_distribution
from merge_carlo.quality import QualitySignals, dated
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
from merge_carlo.simulation.messages import printable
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
# The next two are measured in docs/configuration.md, "Limits on attempts and aliases".
_MAX_ATTEMPTS = 10_000
_MAX_EXPANDED_VALUES = 3_000_000
# Far more than any block can use, so that unknown keys, which are errors, stay few however often aliases repeat them.
_MAX_BLOCK_KEYS = 100
# A text counts as one value up to the first length, and as one more for each step beyond it. So what is beyond the
# first length stays below 12 MB in all texts of a file, with aliases written out.
_FREE_CHARACTERS = 100
_CHARACTERS_PER_VALUE = 4
_MAX_DIGITS = 4_300  # Python writes no longer whole number, so a run could not be saved.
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
    elapsed_seconds: tuple[Annotated[float, Field(strict=True)], ...] = Field(
        fail_fast=True, min_length=1, max_length=100_000
    )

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
    fraction: float = Field(ge=0, le=1, allow_inf_nan=False)


type DemandConfig = Annotated[AdditiveDemandConfig | ReplacementDemandConfig, Field(discriminator="kind")]


def _local_time(decimals: str, limit: str = "") -> tuple[object, ...]:
    """Accept only text that the exported pattern allows; pydantic alone also reads numbers and other forms."""
    pattern = rf"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{decimals})?)?$"

    def check(value: object) -> object:
        # YAML reads 15:00 without quotes as a number, which pydantic takes for a time in UTC.
        if not isinstance(value, time) and not (isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII)):
            raise ValueError(f'write a local time in quotes and without an offset, such as "15:00:00"{limit}')
        return value

    return Field(json_schema_extra={"pattern": pattern}), BeforeValidator(check)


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


def _not_a_number(value: object) -> object:
    """Reject numbers, also quoted ones, which would be read as seconds since 1970."""
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return value
    elif not isinstance(value, (int, float)):
        return value
    raise ValueError("must be a date and time, such as 2026-01-31T09:00:00")


class AbsenceConfig(_ConfigModel):
    start: Annotated[datetime, BeforeValidator(_not_a_number)]
    end: Annotated[datetime, BeforeValidator(_not_a_number)]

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
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone") from None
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


class ExecutionConfig(_ConfigModel):
    """Persisted run inputs needed to reproduce a calibrated experiment."""

    observation_start: datetime | None = None
    horizon_days: int = Field(default=7, strict=True, ge=1, le=_MAX_HORIZON_DAYS)
    warmup_days: int = Field(default=7, strict=True, ge=0, le=_MAX_HORIZON_DAYS)
    root_seed: int = Field(default=42, strict=True, ge=0)
    replications: int = Field(default=200, strict=True, ge=1, le=_MAX_REPLICATIONS)
    trace_replications: tuple[int, ...] = Field(fail_fast=True, default=(), max_length=_MAX_TRACE_REPLICATIONS)
    fixed_horizon_seconds: float = Field(default=86_400, gt=0, le=31_536_000, allow_inf_nan=False)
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
    eligible_fraction: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    audit_fraction: float = Field(ge=0, le=1, allow_inf_nan=False)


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
    holdout_status: Literal["pass", "fail", "insufficient_evidence"] = Field(description="Only pass is accepted.")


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
type _ProbabilityOrCurve = Annotated[
    Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False), Tag("value")] | _Curve,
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
    name: _Name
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


_NUMBER_TAGS = ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")
_EMPTY_KEY = "a key is empty; write its name or remove it"
_MERGE = object()  # equal to no key in a file, not even to a quoted "<<"


type _Pair = tuple[yaml.Node, yaml.Node]
# Blocks whose `<<` is being resolved, with the keys beside it.
type _Merging = dict[yaml.Node, dict[Hashable, _Pair]]


class _FileError(yaml.YAMLError):
    """A problem whose message tells the author what to change; `unquoted` says it without text from the file."""

    def __init__(self, cause: str, unquoted: str | None = None) -> None:
        super().__init__(cause)
        self.unquoted = unquoted or cause


class _Loader(yaml.SafeLoader):
    """Safe loader that refuses what PyYAML silently drops, and files that aliases make too large.

    It resolves `<<` itself, because PyYAML 6.0.4 lets the last of several merged mappings win.
    """

    _sizes: dict[yaml.Node, int]
    _merged: int
    _partial: set[yaml.Node]  # blocks that merge a block around them, which was not complete then

    def construct_document(self, node: yaml.Node) -> Any:
        self._sizes = {}
        self._merged = 0
        self._partial = set()
        self._expand(node)
        return super().construct_document(node)

    def _expand(self, node: yaml.Node, owner: yaml.Node | None = None, merging: _Merging | None = None) -> int:
        """Resolve merges and return how many keys, values and entries the node has with every alias written out.

        A long text counts as several. `owner` is the key that the node belongs to, for messages.
        """
        if node in self._sizes:
            if not self._sizes[node]:
                raise _FileError(f"the block on line {_line(node)} contains an alias of itself")
            if node in self._partial:
                # What it holds would depend on the order in which PyYAML builds the blocks.
                raise _FileError(
                    f"the block on line {_line(node)} merges a block around it, so no alias can repeat it; "
                    "write its keys out"
                )
            return self._sizes[node]
        self._sizes[node] = 0
        size = 1
        if isinstance(node, yaml.ScalarNode) and len(node.value) > _FREE_CHARACTERS // 12:
            # The saved run repeats the text as JSON, where a character can take 12.
            length = len(json.dumps(node.value)) - 2
            if node.tag == "tag:yaml.org,2002:binary":
                length *= 5  # four characters can stand for three control characters, each of which takes six
            size += max(0, length - _FREE_CHARACTERS) // _CHARACTERS_PER_VALUE
        elif isinstance(node, yaml.SequenceNode):
            size += sum(self._expand(item, owner) for item in node.value)
        elif isinstance(node, yaml.MappingNode):
            self._merge(node, owner, merging or {})
            size += sum(self._expand(pair[0], owner) + self._expand(pair[1], pair[0]) for pair in node.value)
        if node.tag in _NUMBER_TAGS:
            self._check_number(node, owner)
        self._limit(size)
        self._sizes[node] = size
        return size

    def _check_number(self, node: yaml.Node, owner: yaml.Node | None) -> None:
        text = str(self.construct_scalar(cast(yaml.ScalarNode, node)))
        if len(text) <= _MAX_DIGITS // 2:  # also in base 16, no character stands for two digits
            return
        if ":" in text and len(text) > 10_000:
            # PyYAML reads 1:30 as base 60, in time that grows with the square of the length.
            problem = "is too long; write it without colons"
        else:
            try:
                number = self.construct_object(node)
                if not isinstance(number, int) or abs(number) < 10**_MAX_DIGITS:
                    return
            except ValueError:
                if sum(char.isdigit() for char in text) <= _MAX_DIGITS:
                    raise
            problem = f"has more than {_MAX_DIGITS} digits; write a shorter one"
        name = "" if owner is None else f" for {_name(owner)}"
        raise _FileError(f"line {_line(node)}: the number{name} {problem}", f"line {_line(node)}: the number {problem}")

    def _merge(self, node: yaml.MappingNode, owner: yaml.Node | None, merging: _Merging) -> None:
        is_set = node.tag == "tag:yaml.org,2002:set"
        own: dict[Hashable, _Pair] = {}
        for pair in node.value:
            is_merge = pair[0].tag == "tag:yaml.org,2002:merge"
            self._expand(pair[0], owner)
            if not is_merge and _MERGE not in own:
                # In document order, so that a long chain of aliases does not nest. Later values follow the merge.
                self._expand(pair[1], pair[0])
            key = _MERGE if is_merge else self._key(pair[0])
            if key in own:
                lines = f"line {_line(own[key][0])} and again on line {_line(pair[0])}"
                fix = "write one list, as in <<: [*first, *second]" if is_merge else "join them or delete one"
                raise _FileError(
                    f"the key {_name(pair[0])} is set on {lines}; {fix}", f"a key is set on {lines}; {fix}"
                )
            if key is None and not pair[0].value and not is_set:
                raise _FileError(f"line {_line(pair[0])}: {_EMPTY_KEY}")
            if not is_merge and not is_set and not isinstance(key, str):
                raise _FileError(
                    f"line {_line(pair[0])}: the key {_name(pair[0])} is not text, and every known key is; remove it",
                    f"line {_line(pair[0])}: a key is not text, and every known key is; remove it",
                )
            own[key] = pair
        merge = own.pop(_MERGE, None)
        if merge is not None:
            node.value = list((self._copied(merge, {**merging, node: own}) | own).values())
        if len(node.value) > _MAX_BLOCK_KEYS and not is_set:
            raise _FileError(f"the block on line {_line(node)} has more than {_MAX_BLOCK_KEYS} keys")

    def _copied(self, merge: _Pair, merging: _Merging) -> dict[Hashable, _Pair]:
        """Return what `<<` copies, in the order of PyYAML 6.0.3, also what a key beside it then replaces.

        A block that merges itself, also through other merges, adds only the keys beside its own `<<`.
        """
        blocks: list[list[_Pair]] = []
        around: set[yaml.Node] = set()
        for source in merge[1].value if isinstance(merge[1], yaml.SequenceNode) else [merge[1]]:
            if not isinstance(source, yaml.MappingNode):
                raise _FileError(f"line {_line(merge[0])}: << needs a mapping or a list of mappings")
            if source in merging:
                around.add(source)
                pairs = list(merging[source].values())
            else:
                self._expand(source, merging=merging)
                pairs = source.value
            self._merged += 1 + len(pairs)
            self._limit(self._merged)
            blocks.append(pairs)
        if around:
            chain = list(merging)
            self._partial.update(chain[min(map(chain.index, around)) + 1 :])
        # Backwards, so that the first block wins.
        return {self._key(pair[0]): pair for pairs in reversed(blocks) for pair in pairs}

    def _key(self, node: yaml.Node) -> Hashable:
        if node.tag == "tag:yaml.org,2002:value":  # a plain =, which PyYAML reads as text only later
            return str(node.value)
        key = self.construct_object(node)
        if not isinstance(key, Hashable):
            raise _FileError(f"line {_line(node)}: a key must be a single value")
        return key

    def _timestamp(self, node: yaml.Node) -> Any:
        # PyYAML accepts a block with the key = here, and then reads that block as text.
        if not isinstance(node, yaml.ScalarNode):
            raise _FileError(f"line {_line(node)}: a !!timestamp must be a single value")
        return self.construct_yaml_timestamp(node)

    @staticmethod
    def _limit(size: int) -> None:
        if size > _MAX_EXPANDED_VALUES:
            raise _FileError(
                f"aliases expand the file to more than {_MAX_EXPANDED_VALUES} keys and values; "
                "repeat shorter blocks or texts, or split the file"
            )


_Loader.add_constructor("tag:yaml.org,2002:timestamp", _Loader._timestamp)


def _line(node: yaml.Node) -> int:
    return int(node.start_mark.line) + 1


def _name(key: yaml.Node) -> str:
    """Return a key as written, but leave room for the advice after a long one."""
    return str(key.value)[:80] or "''" if isinstance(key, yaml.ScalarNode) else "in a block"


def _short(text: str) -> str:
    return text if len(text) <= 80 else f"{text[:80]}…"


# Errors inside these fields name the chosen kind after the field, such as `packaging.bounded`. It is no key.
_FIELDS_WITH_KINDS = frozenset(
    ("active_service", "demand", "packaging", "flake_probability", "probability", "delay_seconds", "duration_seconds")
)


def _location(kind: str, parts: tuple[int | str, ...]) -> str:
    """Name only what is in the file; pydantic also marks a wrong key with `[key]` after it."""
    if parts[-1:] == ("[key]",) and kind != "extra_forbidden":
        parts = parts[:-1]
    return ".".join(
        str(part)[:80] for before, part in zip(("", *parts), parts, strict=False) if before not in _FIELDS_WITH_KINDS
    )


def _number_as_text(kind: str, value: object) -> str | None:
    """Return how to write a number that YAML read as text, such as 1e2 or a quoted one."""
    if kind not in ("float_type", "int_type", "int_parsing") or not isinstance(value, str):
        return None
    if kind != "float_type":
        with suppress(ValueError):
            return str(int(value))
    try:
        number = float(value)
    except ValueError:
        return None
    if kind != "float_type":
        # From 2**53 on, a float can stand for another whole number than the text.
        return str(int(number)) if number.is_integer() and abs(number) < 2**53 else None
    if not math.isfinite(number):
        return None
    # YAML needs a point and a sign for an exponent, as in 1.0e+20.
    return yaml.safe_dump(number).split()[0]


def _load_config[ConfigT: BaseModel](path: Path, model: type[ConfigT], *, quote: bool = True) -> ConfigT:
    """Load one file. Without `quote`, messages hold no key or value of it, only the names the contract knows."""

    def invalid(cause: str) -> ValueError:
        message = f"invalid configuration {path.name}: {cause}"
        # Keys and tags come from the file, so they may hold terminal controls or be very long.
        return ValueError(printable(message[:500]))

    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_CONFIG_BYTES + 1)
    except OSError:
        raise invalid("cannot read the file") from None
    if len(raw) > _MAX_CONFIG_BYTES:
        raise invalid("exceeds one megabyte")
    try:
        value = yaml.load(raw.decode("utf-8"), Loader=_Loader)
    except RecursionError:
        raise invalid("nested too deeply") from None
    except _FileError as exc:
        raise invalid(str(exc) if quote else exc.unquoted) from None
    # PyYAML leaks lookup, attribute and arithmetic errors for a tag whose value does not fit.
    except (yaml.YAMLError, ValueError, LookupError, AttributeError, ArithmeticError):
        raise invalid("not valid YAML") from None
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise invalid("schema_version must be 1")
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False)[0]
        location, cause = _location(first["type"], first["loc"]), first["msg"]
        cut, end = len("Input tag '") + 80, cause.rfind("' found using ")
        if first["type"] == "union_tag_invalid" and end > cut:
            cause = f"{cause[:cut]}…{cause[end:]}"
        is_empty_key = first["loc"][-1:] == ("",)
        if first["type"] == "extra_forbidden" and (is_empty_key or not quote):
            # The last part of the location is the unknown key itself.
            location = _location(first["type"], first["loc"][:-1])
            cause = _EMPTY_KEY if is_empty_key else "unknown key; merge-carlo schema exports the known ones"
        number = _number_as_text(first["type"], first["input"]) if quote else None
        if number is not None:
            cause = f"write {_short(number)} without quotes; YAML reads {_short(first['input'].strip())} as text"
        raise invalid(f"{location}: {cause}" if location else cause) from None
    except RecursionError:
        raise invalid("nested too deeply") from None


def load_assumption_config(path: Path) -> AssumptionConfig:
    """Load bounded, data-only assumption YAML."""
    return _load_config(path, AssumptionConfig)


def load_scenario_config(path: Path) -> ScenarioConfig:
    """Load bounded, data-only scenario YAML."""
    return _load_config(path, ScenarioConfig)


def load_quality_signals(path: Path) -> QualitySignals:
    """Load bounded, data-only quality signals. Unlike the other files, they come from records about real work."""
    return _load_config(path, QualitySignals, quote=False)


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

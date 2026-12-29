"""Resolve persisted calibration/configuration contracts into local experiments."""

import hashlib
import json
import os
from dataclasses import dataclass, fields
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Annotated, cast

from pydantic import Field, TypeAdapter, ValidationError

from merge_carlo.artifacts import (
    MODEL_VERSION,
    ArtifactLineage,
    Evidence,
    bundle_file,
    rewrite_report_in_bundle,
    write_experiment,
)
from merge_carlo.calibration import (
    MAX_JSON_BYTES,
    PIPELINE_DURATION,
    Basis,
    CalibratedModel,
    DurationDistribution,
    Parameter,
    PipelineCalibration,
    service_distribution,
)
from merge_carlo.configuration import (
    AssumptionConfig,
    AssumptionSetConfig,
    CalendarConfig,
    ExecutionConfig,
    MergeQueueConfig,
    OriginOverrideConfig,
    ScenarioConfig,
    ScenarioEntryConfig,
    load_assumption_config,
    load_scenario_config,
    not_a_number,
)
from merge_carlo.reporting import describe_unset_eligibility, render_report, write_report
from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI
from merge_carlo.simulation.calendars import (
    DutyCalendar,
    LocalAbsence,
    WeeklyWindow,
    materialize_run_bounds,
    time_zone,
)
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.engine import Abandonment, OriginOverride, RevisionLoops
from merge_carlo.simulation.integration import QUEUE_OUTCOME_SOURCES
from merge_carlo.simulation.messages import DeclarationError, quoted
from merge_carlo.simulation.runner import (
    MAX_ARRIVALS,
    MAX_PARAMETER_VALUES,
    MAX_TEMPLATES,
    AssumptionSet,
    Experiment,
    PairedRuns,
    RunName,
    Scenario,
    ServiceDistribution,
)
from merge_carlo.validation import ValidationResult, render_fit_diagnostics
from merge_carlo.yaml_files import printable

_MAX_MODEL_PARAMETERS = 1_000
_DESCRIPTIVE_DURATION_PARAMETERS = frozenset(("first_substantive_review_elapsed", "ready_to_merge_elapsed"))
_OBSERVED_DELAYS_ADAPTER = TypeAdapter(list[Annotated[float, Field(ge=0, allow_inf_nan=False)]])
_ATTEMPT_DURATIONS_ADAPTER = TypeAdapter(
    Annotated[tuple[Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)], ...], Field(min_length=1)]
)
_DURATION_ADAPTER: TypeAdapter[DurationDistribution] = TypeAdapter(DurationDistribution)
# Exact keys: a later optional field must also be accepted when an older model lacks it.
_MODEL_FIELDS = frozenset(field.name for field in fields(CalibratedModel))
# Absent from models written before the field existed.
_OPTIONAL_MODEL_FIELDS = frozenset(("pipeline",))
_PIPELINE_FIELDS = frozenset(field.name for field in fields(PipelineCalibration))
_UNAVAILABLE_FIELDS = frozenset(("value", "reason"))
_ARRIVAL_FIELDS = frozenset(("offset", "author_id", "origin"))
_WEEK_FIELDS = frozenset(("week_start", "arrivals"))
_PARAMETER_FIELDS = frozenset(
    (
        "name",
        "value_specification",
        "unit",
        "basis",
        "sample_count",
        "missingness_treatment",
        "grouping_rule",
        "fallback_rule",
        "evidence_references",
        "confidence_interval",
    )
)


@dataclass(frozen=True, slots=True)
class ModelSource:
    """Validated model plus the canonical content hash used for lineage."""

    model: CalibratedModel
    content_hash: str
    parameter_provenance: tuple[tuple[str, Basis], ...]


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def _read_json(path: Path, *, label: str) -> tuple[object, bytes]:
    try:
        payload = path.read_bytes()
    except OSError:
        raise ValueError(f"invalid {label} artifact") from None
    if len(payload) > MAX_JSON_BYTES:
        raise ValueError(f"{label} artifact exceeds 16 MiB")
    try:
        return json.loads(payload), payload
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        raise ValueError(f"invalid {label} artifact") from None


def _exact_keys(value: object, expected: frozenset[str], label: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"invalid {label} contract")
    return cast(dict[str, object], value)


def _validate_model_shape(data: object) -> dict[str, object]:
    absent = _OPTIONAL_MODEL_FIELDS - data.keys() if isinstance(data, dict) else frozenset()
    root = _exact_keys(data, _MODEL_FIELDS - absent, "model")
    if type(root.get("schema_version")) is not int or root["schema_version"] != 1:
        raise ValueError("unsupported model schema version")
    for name in ("seed", "rng_scheme", "reviewer_roster", "initialization_scheme"):
        _exact_keys(root[name], _UNAVAILABLE_FIELDS, f"model.{name}")
    if (pipeline := root.get("pipeline")) is not None:
        unavailable = _exact_keys(pipeline, _PIPELINE_FIELDS, "model.pipeline")["unavailable"]
        if not isinstance(unavailable, dict):
            raise ValueError("invalid model.pipeline.unavailable contract")
        for value in unavailable.values():
            # An edited file can hold any name, which must not reach the terminal.
            _exact_keys(value, _UNAVAILABLE_FIELDS, "model.pipeline.unavailable")
    templates = root["arrival_templates"]
    if not isinstance(templates, list) or len(templates) > MAX_TEMPLATES:
        raise ValueError("invalid model.arrival_templates contract")
    arrival_count = 0
    for index, template in enumerate(templates):
        week = _exact_keys(template, _WEEK_FIELDS, f"model.arrival_templates[{index}]")
        arrivals = week["arrivals"]
        if not isinstance(arrivals, list) or len(arrivals) > MAX_ARRIVALS:
            raise ValueError("invalid model arrival list")
        arrival_count += len(arrivals)
        if arrival_count > MAX_ARRIVALS:
            raise ValueError("model arrivals exceed the resource limit")
        for arrival_index, arrival in enumerate(arrivals):
            _exact_keys(arrival, _ARRIVAL_FIELDS, f"model.arrival_templates[{index}].arrivals[{arrival_index}]")
    parameters = root["parameters"]
    if not isinstance(parameters, list) or len(parameters) > _MAX_MODEL_PARAMETERS:
        raise ValueError("invalid model.parameters contract")
    for index, parameter in enumerate(parameters):
        item = _exact_keys(parameter, _PARAMETER_FIELDS, f"model.parameters[{index}]")
        _exact_keys(item["confidence_interval"], _UNAVAILABLE_FIELDS, f"model.parameters[{index}].confidence_interval")
        specification = item["value_specification"]
        if (
            isinstance(specification, dict)
            and isinstance(specification.get("seconds"), list)
            and len(specification["seconds"]) > MAX_PARAMETER_VALUES
        ):
            raise ValueError("model parameter values exceed the resource limit")
        if isinstance(specification, dict) and "kind" in specification and not isinstance(specification["kind"], str):
            raise ValueError(f"invalid model.parameters[{index}].value_specification contract")
        if isinstance(specification, dict) and specification.get("kind") in {"constant", "lognormal", "empirical"}:
            if item.get("name") in _DESCRIPTIVE_DURATION_PARAMETERS and specification.get("kind") == "empirical":
                # Observed delays may be absent or zero; active effort may be neither.
                try:
                    _OBSERVED_DELAYS_ADAPTER.validate_python(specification["seconds"], strict=True)
                except (KeyError, ValidationError):
                    raise ValueError(f"invalid model.parameters[{index}].value_specification contract") from None
                if set(specification) != {"kind", "seconds"}:
                    raise ValueError(f"invalid model.parameters[{index}].value_specification contract")
                continue
            try:
                _DURATION_ADAPTER.validate_json(_canonical(specification), strict=True)
            except (TypeError, ValidationError, ValueError):
                raise ValueError(f"invalid model.parameters[{index}].value_specification contract") from None
    return root


def load_model(path: Path) -> ModelSource:
    """Load one bounded, versioned, strict calibration model artifact."""
    data, payload = _read_json(path, label="model")
    root = _validate_model_shape(data)
    try:
        # Pydantic reads a quoted number as seconds since 1970.
        not_a_number(root["training_cutoff"])
        for week in cast(list[dict[str, object]], root["arrival_templates"]):
            not_a_number(week["week_start"])
        model = TypeAdapter(CalibratedModel).validate_json(payload, strict=True)
    except (TypeError, ValidationError, ValueError):
        raise ValueError("invalid model artifact") from None
    if type(model.schema_version) is not int or model.schema_version != 1:
        raise ValueError("unsupported model schema version")
    if model.training_cutoff.tzinfo is None or model.training_cutoff.utcoffset() != timedelta(0):
        raise ValueError("model training_cutoff must be an aware UTC datetime")
    if model.model_version != MODEL_VERSION:
        raise ValueError("unsupported model version")
    names = tuple(parameter.name for parameter in model.parameters)
    if len(set(names)) != len(names):
        raise ValueError("model parameter names must be unique")
    provenance = tuple((parameter.name, parameter.basis) for parameter in model.parameters)
    return ModelSource(model, hashlib.sha256(_canonical(root)).hexdigest(), provenance)


def _service_distribution(parameters: tuple[Parameter, ...]) -> ServiceDistribution:
    effort = next((parameter for parameter in parameters if parameter.name == "review_effort.human"), None)
    if effort is None:
        raise ValueError("model is missing review_effort.human")
    specification = effort.value_specification
    kind = specification.get("kind")
    if kind == "constant":
        value = specification.get("seconds")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("model review_effort.human has an invalid duration")
        return ServiceDistribution("constant", (float(value),))
    if kind == "lognormal":
        median_seconds = specification.get("median_seconds")
        sigma = specification.get("sigma")
        if (
            isinstance(median_seconds, bool)
            or not isinstance(median_seconds, (int, float))
            or isinstance(sigma, bool)
            or not isinstance(sigma, (int, float))
        ):
            raise ValueError("model review_effort.human has an invalid lognormal duration")
        return ServiceDistribution("lognormal", (float(median_seconds), float(sigma)))
    if kind == "empirical":
        values = specification.get("seconds")
        if not isinstance(values, (list, tuple)) or not values:
            raise ValueError("model review_effort.human has an invalid empirical duration")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values):
            raise ValueError("model review_effort.human has an invalid empirical duration")
        return ServiceDistribution("empirical", tuple(float(value) for value in values))
    raise ValueError("model review_effort.human has an unsupported duration distribution")


def _calendar(config: CalendarConfig) -> DutyCalendar:
    try:
        return DutyCalendar(
            config.timezone,
            tuple(WeeklyWindow(window.name, window.weekday, window.start, window.end) for window in config.windows),
            tuple(LocalAbsence(absence.start, absence.end) for absence in config.absences),
        )
    except (ValueError, OverflowError) as exc:
        raise DeclarationError(f"duty calendar {quoted(config.name)}: {exc}", "scenarios") from None


def _calendar_map(config: ScenarioConfig) -> dict[str, DutyCalendar]:
    execution = config.execution
    declared = list(execution.calendars if execution is not None else ())
    if not declared:
        declared = [calendar for scenario in config.scenarios for calendar in scenario.calendars]
    calendars: dict[str, DutyCalendar] = {}
    for item in declared:
        value = _calendar(item)
        prior = calendars.setdefault(item.name, value)
        if prior != value:
            raise DeclarationError(f"conflicting calendar definition: {quoted(item.name)}", "scenarios")
    return calendars


def _reviewer_calendars(config: ScenarioConfig, calendars: dict[str, DutyCalendar]) -> tuple[tuple[str, str], ...]:
    execution = config.execution
    if execution is not None and execution.reviewers:
        return tuple((reviewer.name, reviewer.calendar) for reviewer in execution.reviewers)
    reviewers = sorted({absence.reviewer for scenario in config.scenarios for absence in scenario.absences})
    if not calendars:
        if reviewers:
            raise DeclarationError("scenario absences require a declared reviewer calendar", "scenarios")
        return ()
    default_calendar = sorted(calendars)[0]
    return tuple((reviewer, default_calendar) for reviewer in reviewers) or (("reviewer", default_calendar),)


def _scenario(entry: ScenarioEntryConfig) -> Scenario:
    demand = None
    if entry.demand is not None:
        demand = (
            AdditiveAI(entry.demand.fraction)
            if entry.demand.kind == "additive_ai"
            else ReplacementAI(entry.demand.fraction)
        )
    calendars = tuple((calendar.name, _calendar(calendar)) for calendar in entry.calendars)
    absences = tuple(
        (item.reviewer, tuple(LocalAbsence(absence.start, absence.end) for absence in item.absences))
        for item in entry.absences
    )
    integration = entry.integration_workflow()
    return Scenario(
        entry.name,
        demand=demand,
        calendars=calendars,
        absences=absences,
        bypass=entry.review_bypass() if integration is None else None,
        merge_queue=entry.merge_queue.policy() if entry.merge_queue is not None and integration is None else None,
        integration=integration,
    )


def asks_for_calibration(entry: ScenarioEntryConfig) -> bool:
    return entry.pipeline is not None and entry.pipeline.duration_seconds == "calibrated"


def _calibrated_durations(model: CalibratedModel, scenario: str) -> tuple[Parameter, tuple[float, ...]]:
    """Return the observed durations of a deployment attempt, or say why the model has none."""
    parameter = next((item for item in model.parameters if item.name == PIPELINE_DURATION), None)
    if parameter is not None:
        try:
            seconds = parameter.value_specification.get("seconds")
            return parameter, _ATTEMPT_DURATIONS_ADAPTER.validate_python(seconds)
        except ValidationError:
            raise ValueError(f"model has an invalid {PIPELINE_DURATION}") from None
    reason = "the model was calibrated before merge-carlo derived pipeline durations. Calibrate it again"
    if model.pipeline is not None:
        missing = model.pipeline.unavailable.get("duration_seconds")
        # An edited file can hold any text, which must not reach the terminal.
        stated = missing.reason[:80] if missing is not None and missing.reason.isidentifier() else "no reason given"
        reason = f"the model has none ({stated}). See its model card"
    raise DeclarationError(
        f"scenario {quoted(scenario)} asks for calibrated pipeline durations, but {reason}, or declare "
        "duration_seconds",
        "scenarios",
    )


def _with_calibrated_pipelines(model: CalibratedModel, config: ScenarioConfig) -> ScenarioConfig:
    """Fill in observed durations where a scenario asks for them; declared ones are never replaced."""

    def resolved(entry: ScenarioEntryConfig) -> ScenarioEntryConfig:
        if entry.pipeline is None or not asks_for_calibration(entry):
            return entry
        parameter, seconds = _calibrated_durations(model, entry.name)
        return entry.model_copy(update={"pipeline": entry.pipeline.with_durations(seconds, parameter.basis)})

    return config.model_copy(update={"scenarios": tuple(resolved(entry) for entry in config.scenarios)})


def _calibrated_pipeline_values(model: CalibratedModel, config: ScenarioConfig) -> dict[str, object]:
    """Say for each scenario which pipeline values come from observations, and how good these are."""
    values: dict[str, object] = {}
    for entry in filter(asks_for_calibration, config.scenarios):
        parameter, _ = _calibrated_durations(model, entry.name)
        values[entry.name] = {
            "duration_seconds": {
                "model_parameter": parameter.name,
                "basis": parameter.basis,
                "sample_count": parameter.sample_count,
                "collection_status": parameter.value_specification.get("collection_status"),
            }
        }
    return values


def _execution(model: CalibratedModel, config: ScenarioConfig) -> ExecutionConfig:
    try:
        zone = time_zone(model.timezone)
    except ValueError as exc:
        raise ValueError(f"model has an {exc}") from None
    if config.execution is not None:
        return config.execution
    local_cutoff = model.training_cutoff.astimezone(zone)
    return ExecutionConfig(observation_start=datetime.combine(local_cutoff.date(), time()))


def _overrides_by_origin(entry: AssumptionSetConfig) -> dict[WorkOrigin, OriginOverrideConfig]:
    """Return an entry for all four origins; an undeclared one overrides nothing."""
    declared = {item.origin: item for item in entry.origin_overrides}
    return {origin: declared.get(origin, OriginOverrideConfig(origin=origin)) for origin in WorkOrigin}


def _assumption_set(entry: AssumptionSetConfig) -> AssumptionSet:
    distribution = service_distribution(entry.active_service)

    def resolved(own: float | None, shared: float) -> float:
        return shared if own is None else own

    return AssumptionSet(
        entry.name,
        distribution.reference_seconds,
        loops=RevisionLoops(**entry.loops.model_dump()),
        abandonment=None if entry.abandonment is None else Abandonment(**entry.abandonment.model_dump()),
        coordination_seconds=entry.coordination_seconds,
        service_distribution=distribution,
        effort_multiplier=entry.effort_multiplier,
        origin_overrides=tuple(
            OriginOverride(
                origin,
                resolved(item.first_change_probability, entry.loops.first_change_probability),
                resolved(item.repeat_change_probability, entry.loops.repeat_change_probability),
                item.effort_factor,
            )
            for origin, item in _overrides_by_origin(entry).items()
        ),
    )


def _assumption_provenance(source: ModelSource, config: AssumptionConfig) -> dict[str, object]:
    """Tell declared values from defaults, and name the model effort they replace."""

    def basis(declared: bool) -> dict[str, str]:
        return {"basis": "assumed", "source": "assumptions_file" if declared else "default"}

    sets: dict[str, dict[str, dict[str, str]]] = {}
    for entry in config.assumptions:
        fields_set = entry.model_fields_set
        resolved = {
            name: basis(name in fields_set)
            for name in type(entry).model_fields
            if name not in ("name", "loops", "origin_overrides")
        }
        for name in type(entry.loops).model_fields:
            resolved[f"loops.{name}"] = basis(name in entry.loops.model_fields_set)
        for origin, item in _overrides_by_origin(entry).items():
            for name in type(item).model_fields:
                if name != "origin":
                    resolved[f"origin_overrides.{origin}.{name}"] = basis(name in item.model_fields_set)
        sets[entry.name] = resolved
    replaced = sorted(name for name, _ in source.parameter_provenance if name.startswith("review_effort."))
    return {"replaced_model_parameters": replaced, "sets": sets}


def _merge_queue_provenance(config: ScenarioConfig) -> dict[str, dict[str, dict[str, str]]]:
    """Give every parameter of each declared queue its basis, and tell declared values from defaults."""

    def resolved(policy: MergeQueueConfig, batches: bool) -> dict[str, dict[str, str]]:
        bases = {str(name): basis for name, basis in policy.basis.items()}
        return {
            name: {
                "basis": bases.get(name, "assumed"),
                "source": "scenario_file" if name in policy.model_fields_set else "default",
            }
            for name in type(policy).model_fields
            if name != "basis" and not (batches and name in QUEUE_OUTCOME_SOURCES)
        }

    return {
        entry.name: resolved(entry.merge_queue, entry.integration is not None)
        for entry in config.scenarios
        if entry.merge_queue is not None
    }


def build_experiment(
    source: ModelSource, config: ScenarioConfig, assumptions: AssumptionConfig | None = None
) -> Experiment:
    """Resolve model arrivals and strict scenario/run inputs without file I/O.

    Declared assumption sets replace the model's review effort for every origin.
    """
    config = _with_calibrated_pipelines(source.model, config)
    execution = _execution(source.model, config)
    if execution.observation_start is None:
        raise DeclarationError("execution observation_start is required", "scenarios")
    try:
        bounds = materialize_run_bounds(
            execution.observation_start,
            source.model.timezone,
            horizon_days=execution.horizon_days,
            warmup_days=execution.warmup_days,
        )
    except (ValueError, OverflowError) as exc:
        if config.execution is None:  # the start is the model's cutoff
            raise
        raise DeclarationError(
            f"run bounds from observation_start, horizon_days and warmup_days: {exc}", "scenarios"
        ) from None
    calendars = _calendar_map(config)
    reviewer_calendars = _reviewer_calendars(config, calendars)
    scenarios = tuple(_scenario(entry) for entry in config.scenarios)
    calendar_names = set(calendars)
    reviewer_names = {name for name, _ in reviewer_calendars}
    for scenario in scenarios:
        for kind, overrides, declared in (
            ("calendar", scenario.calendars, calendar_names),
            ("absence reviewer", scenario.absences, reviewer_names),
        ):
            for name, _ in overrides:
                if name not in declared:
                    raise DeclarationError(
                        f"scenario {quoted(scenario.name)}: {kind} {quoted(name)} is not declared by execution",
                        "scenarios",
                    )
    if assumptions is None:
        distribution = _service_distribution(source.model.parameters)
        sets: tuple[AssumptionSet, ...] = (
            AssumptionSet("base", distribution.reference_seconds, service_distribution=distribution),
        )
    else:
        # Sorted, so the order of sets in the file cannot reach an artifact.
        sets = tuple(_assumption_set(entry) for entry in sorted(assumptions.assumptions, key=lambda item: item.name))
    return Experiment(
        templates=source.model.arrival_templates,
        timezone=source.model.timezone,
        bounds=bounds,
        calendars=tuple(sorted(calendars.items())),
        reviewer_calendars=tuple(sorted(reviewer_calendars)),
        assumptions=sets,
        scenarios=scenarios,
        root_seed=execution.root_seed,
        replications=execution.replications,
        trace_replications=execution.trace_replications,
        fixed_horizon_seconds=execution.fixed_horizon_seconds,
        backlog_threshold=execution.backlog_threshold,
        # Sorted, so the order of comparisons in the file cannot reach an artifact.
        comparisons=tuple(
            sorted(
                PairedRuns(RunName(**item.run.model_dump()), RunName(**item.compared_with.model_dump()))
                for item in config.comparisons
            )
        ),
    )


def _lineage(source: ModelSource) -> ArtifactLineage:
    return ArtifactLineage(
        dataset_content_hash=source.model.dataset_content_hash,
        model_content_hash=source.content_hash,
        model_version=source.model.model_version,
        parameter_provenance=dict(source.parameter_provenance),
        readiness_policy=source.model.readiness_policy,
        evidence_status=source.model.evidence_status,
    )


def simulate(
    model_path: Path,
    scenarios_path: Path,
    out: Path,
    *,
    assumptions_path: Path | None = None,
    overwrite: bool = False,
) -> list[str]:
    """Publish a reproducible experiment bundle from persisted inputs, and return notices about its scenarios."""
    source = load_model(model_path)
    config = load_scenario_config(scenarios_path)
    assumptions = None if assumptions_path is None else load_assumption_config(assumptions_path)
    model = source.model
    evidence = Evidence(
        synthetic=model.evidence_status == "synthetic_demonstration",
        training_cutoff=model.training_cutoff.isoformat(),
        template_basis="derived" if model.evidence_status != "synthetic_demonstration" else "assumed",
    )
    try:
        experiment = build_experiment(source, config, assumptions)
        experiment.check_duty()
        write_experiment(
            experiment,
            evidence,
            out,
            overwrite=overwrite,
            lineage=_lineage(source),
            assumption_provenance=None if assumptions is None else _assumption_provenance(source, assumptions),
            merge_queue_provenance=_merge_queue_provenance(config),
            calibrated_pipeline_values=_calibrated_pipeline_values(model, config),
        )
    except DeclarationError as exc:
        paths = {"scenarios": scenarios_path, "assumptions": assumptions_path}
        # Without an assumptions file, the only set holds the model's review effort, so no file is to blame.
        names = [printable(path.name) for source_name in exc.declared_in if (path := paths[source_name]) is not None]
        raise ValueError(f"{' and '.join(names)}: {exc}" if names else str(exc)) from None
    unset = sorted(
        entry.name for entry in config.scenarios if entry.bypass is not None and entry.bypass.eligible_fraction is None
    )
    return [describe_unset_eligibility([*map(quoted, unset)])] if unset else []


def _validation(path: Path) -> ValidationResult:
    data, payload = _read_json(path, label="validation")
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("unsupported validation schema version")
    try:
        return ValidationResult.model_validate_json(payload)
    except (TypeError, ValidationError, ValueError):
        raise ValueError("invalid validation artifact") from None


def _check_lineage(results: Path, validation: ValidationResult) -> None:
    manifest_data, _ = _read_json(results / "manifest.json", label="results manifest")
    if not isinstance(manifest_data, dict):
        raise ValueError("invalid results manifest contract")
    manifest = cast(dict[str, object], manifest_data)
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("unsupported results manifest schema version")
    source_model_hash = manifest.get("source_model_content_hash")
    source_model_version = manifest.get("source_model_version")
    dataset_hash = manifest.get("dataset_content_hash")
    if (
        not isinstance(source_model_hash, str)
        or not isinstance(source_model_version, str)
        or not isinstance(dataset_hash, str)
    ):
        raise ValueError("results manifest is missing model lineage")
    if any(
        len(value) != 64 or any(character not in "0123456789abcdef" for character in value)
        for value in (source_model_hash, dataset_hash)
    ):
        raise ValueError("results manifest is missing model lineage")
    if (
        validation.model_version != source_model_version
        or validation.dataset_content_hash != dataset_hash
        or validation.source_model_content_hash not in (None, source_model_hash)
    ):
        raise ValueError("validation and results lineage do not match")
    if (
        len(validation.model_content_hash) != 64
        or any(character not in "0123456789abcdef" for character in validation.model_content_hash)
        or validation.model_content_hash == "0" * 64
    ):
        raise ValueError("validation artifact has an unbound model content hash")


def report(results: Path, validation: Path, out: Path, *, overwrite: bool = False) -> None:
    """Render saved results and validation without running the simulation."""
    evidence = _validation(validation)
    for name in ("manifest.json", "summary.json", "resolved-scenarios.json"):
        path = results / name
        # Reading a FIFO would wait forever.
        if path.exists() and not path.is_file():
            raise ValueError(f"{name} in the results directory is not a regular file; put a regular file there")
    _check_lineage(results, evidence)
    text = render_report(
        results,
        validation_status=evidence.status,
        validation_diagnostics=render_fit_diagnostics(evidence),
    )
    # Not `out` itself: "missing/../file" leads to the file only after write_report creates the directory.
    target = Path(os.path.realpath(out.parent), out.name)
    if target.is_symlink():
        raise ValueError("report output must not be a symlink, but --out names one")
    if target.exists() and target.samefile(validation):
        raise ValueError("--out names the --validation file, which report never replaces; choose another file")
    file = bundle_file(results, target)
    if file == "report.md":
        rewrite_report_in_bundle(results, text, overwrite=overwrite, validation_status=evidence.status)
    elif file is not None:
        raise ValueError(
            f"--out names {file} of the results bundle, where report writes only report.md; choose another file"
        )
    else:
        write_report(text, out, overwrite=overwrite)

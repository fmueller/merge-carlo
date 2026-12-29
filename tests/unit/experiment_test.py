"""Persisted model/configuration experiment and report workflow."""

import hashlib
import html
import json
import os
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
from typer.testing import CliRunner

import merge_carlo.experiment as experiment_module
from merge_carlo.calibration import CalibratedModel, Parameter, PipelineCalibration, Unavailable
from merge_carlo.cli import app
from merge_carlo.configuration import (
    AbsenceConfig,
    AdditiveDemandConfig,
    CalendarConfig,
    ExecutionConfig,
    ReplacementDemandConfig,
    ReviewBypassConfig,
    ReviewerAbsencesConfig,
    ReviewerConfig,
    ScenarioConfig,
    ScenarioEntryConfig,
    WeeklyWindowConfig,
)
from merge_carlo.experiment import (
    ModelSource,
    _calendar,
    _calendar_map,
    _canonical,
    _check_lineage,
    _exact_keys,
    _execution,
    _read_json,
    _reviewer_calendars,
    _scenario,
    _service_distribution,
    _validate_model_shape,
    _validation,
    build_experiment,
    load_model,
)
from merge_carlo.reporting import Summary, render_report, write_report
from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI, TemplateArrival, WeekTemplate
from merge_carlo.simulation.calendars import DutyCalendar, LocalAbsence, WeeklyWindow
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.engine import ReviewBypass
from merge_carlo.simulation.randomness import random_stream
from merge_carlo.simulation.runner import ServiceDistribution
from merge_carlo.validation import Estimate, ValidationResult

pytestmark = pytest.mark.unit


def model() -> CalibratedModel:
    return CalibratedModel(
        schema_version=1,
        model_version="fifo-v0.1",
        feature_version="features-v1",
        training_cutoff=datetime(2026, 9, 1, tzinfo=UTC),
        timezone="UTC",
        dataset_content_hash="a" * 64,
        assumptions_content_hash="b" * 64,
        application_version="0.1.0",
        python_version="3.12.0",
        dependency_versions={"numpy": "1"},
        seed=Unavailable(None, "not_applicable_to_calibration"),
        rng_scheme=Unavailable(None, "not_applicable_to_calibration"),
        reviewer_roster=Unavailable(None, "downstream_simulation_input"),
        initialization_scheme=Unavailable(None, "downstream_simulation_input"),
        readiness_policy="strict",
        evidence_status="empirically_informed",
        evidence_flags=(),
        arrival_templates=(
            WeekTemplate(
                date(2026, 9, 7),
                (TemplateArrival(timedelta(days=1, hours=1), "author", WorkOrigin.HUMAN),),
            ),
        ),
        parameters=(
            Parameter(
                "review_effort.human",
                {"kind": "constant", "seconds": 10.0},
                "active_service_seconds",
                "assumed",
                0,
                "operator supplied",
                "declared human cohort",
                "none",
                ("calibration_assumptions.review_effort",),
                Unavailable(None, "not_declared"),
            ),
        ),
    )


def write_model(path: Path, value: CalibratedModel | None = None) -> None:
    path.write_text(
        json.dumps(TypeAdapter(CalibratedModel).dump_python(value or model(), mode="json"), sort_keys=True) + "\n",
        encoding="utf-8",
    )


PIPELINE_FIELDS: dict[str, object] = {
    "deployment_status": "partial",
    "trunk_check_status": "partial",
    "attempts": {},
    "unavailable": {},
}


def write_scenarios(path: Path) -> None:
    path.write_text(
        """schema_version: 1
execution:
  observation_start: 2026-09-08T00:00:00
  horizon_days: 1
  warmup_days: 1
  root_seed: 7
  replications: 2
  calendars:
    - name: duty
      timezone: UTC
      windows:
        - name: tuesday
          weekday: 1
          start: "00:00:00"
          end: "02:00:00"
  reviewers:
    - name: reviewer
      calendar: duty
scenarios:
  - name: additive
    demand:
      kind: additive_ai
      fraction: 0.5
""",
        encoding="utf-8",
    )


def simulate_args(tmp_path: Path, out: Path, assumptions: str | None = None) -> list[str]:
    """Write the synthetic inputs and return simulate arguments for them."""
    model_path, scenarios_path = tmp_path / "model.json", tmp_path / "scenarios.yaml"
    write_model(model_path)
    write_scenarios(scenarios_path)
    args = ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)]
    if assumptions is not None:
        path = tmp_path / "assumptions.yaml"
        path.write_text(assumptions, encoding="utf-8")
        args += ["--assumptions", str(path)]
    return args


def model_payload() -> dict[str, object]:
    payload = TypeAdapter(CalibratedModel).dump_python(model(), mode="json")
    assert isinstance(payload, dict)
    return payload


@pytest.mark.parametrize(
    ("stamp", "warmup", "timezone", "calendar_zone", "absence"),
    [
        ("9999-12-31T00:00:00", 1, "UTC", "UTC", ""),
        ("0001-01-01T00:00:00", 1, "UTC", "UTC", ""),
        ("0001-01-01T00:00:00", 0, "Asia/Tokyo", "UTC", ""),
        ("9999-12-30T23:00:00", 0, "America/New_York", "UTC", ""),
        ("0001-01-01T00:00:00", 0, "UTC", "America/New_York", ""),
        ("9999-12-30T23:00:00", 0, "UTC", "Asia/Tokyo", ""),
        ("2026-09-08T00:00:00", 1, "UTC", "UTC", "0001-01-01T00:00:00+01:00"),
        ("2026-09-08T00:00:00", 1, "UTC", "UTC", "9999-12-31T23:00:00-02:00"),
    ],
)
@pytest.mark.parametrize("overwrite", [False, True])
def test_simulate_rejects_unrepresentable_calendar_dates(
    tmp_path: Path, stamp: str, warmup: int, timezone: str, calendar_zone: str, absence: str, overwrite: bool
) -> None:
    model_path, scenarios_path, out = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "out"
    write_model(model_path, replace(model(), timezone=timezone))
    write_scenarios(scenarios_path)
    text = scenarios_path.read_text().replace("2026-09-08T00:00:00", stamp)
    text = text.replace("warmup_days: 1", f"warmup_days: {warmup}").replace(
        "timezone: UTC", f"timezone: {calendar_zone}"
    )
    if absence:
        start, end = (
            (absence, "2026-09-09T00:00:00+00:00")
            if absence.startswith("0001")
            else ("2026-09-09T00:00:00+00:00", absence)
        )
        text = text.replace(
            "      windows:", f'      absences:\n        - start: "{start}"\n          end: "{end}"\n      windows:'
        )
    scenarios_path.write_text(text)
    before = {"nested/retained.bin": b"existing bundle\x00", "report.md": b"old report"}
    if overwrite:
        for name, data in before.items():
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    result = CliRunner().invoke(
        app,
        ["--json", "simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)]
        + (["--overwrite"] if overwrite else []),
    )
    assert result.exit_code == 2, result.output
    record = json.loads(result.stdout)
    assert record["status"] == "error"
    assert record["exit_code"] == 2
    assert record["message"].startswith("Cannot simulate: scenarios.yaml: ")
    assert "out of range" in record["message"]
    assert "Traceback" not in result.output
    assert not result.stderr
    if overwrite:
        assert {str(path.relative_to(out)): path.read_bytes() for path in out.rglob("*") if path.is_file()} == before
    else:
        assert not out.exists()
    assert not list(tmp_path.glob(".out-*"))


def test_simulate_says_how_to_replace_a_start_from_a_cutoff_near_the_last_year(tmp_path: Path) -> None:
    model_path, scenarios_path = tmp_path / "model.json", tmp_path / "scenarios.yaml"
    write_model(model_path, replace(model(), training_cutoff=datetime(9999, 12, 28, tzinfo=UTC)))
    scenarios_path.write_text("schema_version: 1\nscenarios: []\n", encoding="utf-8")

    result = CliRunner().invoke(
        app,
        ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(tmp_path / "out")],
    )

    assert result.exit_code == 2
    assert "; set execution.observation_start in the scenario file" in result.stderr
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("stamp", ["0001-01-01T00:00:00", "0001-01-02T00:00:00", "9999-12-30T00:00:00"])
@pytest.mark.parametrize("overnight", [False, True])
def test_simulate_accepts_representable_nearby_calendar_dates(tmp_path: Path, stamp: str, overnight: bool) -> None:
    model_path, scenarios_path, out = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "out"
    write_model(model_path)
    write_scenarios(scenarios_path)
    text = scenarios_path.read_text().replace("2026-09-08T00:00:00", stamp).replace("warmup_days: 1", "warmup_days: 0")
    text = text.replace("replications: 2", "replications: 1")
    if overnight:
        text = text.replace(
            "      windows:",
            "      windows:\n        - name: friday-night\n          weekday: 4\n"
            '          start: "22:00:00"\n          end: "03:00:00"',
        )
    scenarios_path.write_text(text)
    result = CliRunner().invoke(
        app, ["--json", "simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert (out / "report.md").is_file()
    resolved = json.loads((out / "resolved-scenarios.json").read_text())
    assert resolved["elapsed_seconds"] == {"measurement": 86400.0, "warmup": 0.0}
    bounds = resolved["experiment"]["bounds"]
    assert datetime.fromisoformat(bounds["observation"]["start"]) == datetime.fromisoformat(stamp).replace(tzinfo=UTC)
    assert datetime.fromisoformat(bounds["observation"]["end"]) == (
        datetime.fromisoformat(stamp).replace(tzinfo=UTC) + timedelta(days=1)
    )


def calendar_config(
    name: str = "duty",
    *,
    windows: tuple[WeeklyWindowConfig, ...] | None = None,
    absences: tuple[AbsenceConfig, ...] = (),
) -> CalendarConfig:
    if windows is None:
        windows = (WeeklyWindowConfig(name="morning", weekday=1, start=time(1), end=time(2)),)
    return CalendarConfig(name=name, timezone="UTC", windows=windows, absences=absences)


def effort_parameter(specification: dict[str, object]) -> Parameter:
    return replace(model().parameters[0], value_specification=specification)


def validation(model_hash: str) -> ValidationResult:
    return ValidationResult(
        status="pass",
        protocol="held_out",
        model_version="fifo-v0.1",
        dataset_content_hash="a" * 64,
        model_content_hash=model_hash,
        replay_arrivals_content_hash="c" * 64,
        training_cutoff=datetime(2026, 9, 1, tzinfo=UTC),
        validation_interval_start=datetime(2026, 9, 8, tzinfo=UTC),
        validation_interval_end=datetime(2026, 9, 9, tzinfo=UTC),
        thresholds={},
        observed_mature_pull_requests=1,
        replay_replications=1,
        evidence_flags=(),
        gates=(),
        benchmark_label="descriptive_reference_not_intervention_model",
        benchmark_capacity_queue=False,
        benchmark_observations_content_hash="d" * 64,
        benchmark_completion_categories=(),
        benchmark_comparison=(),
        initialization_discrepancy=Estimate(value=0, low=0, high=0, sample_size=1),
        absolute_backlog_forecast_supported=False,
        unsupported={"policy_safety": Unavailable(None, "unsupported_in_v0_1")},
        structural_fit_limitations=(
            "multiple_required_approvals",
            "reviewer_routing",
            "merge_queues",
            "full_branch_protection",
        ),
    )


def test_simulate_resolves_contracts_and_propagates_lineage(tmp_path: Path) -> None:
    model_path, scenarios_path, out = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "out"
    write_model(model_path)
    write_scenarios(scenarios_path)

    result = CliRunner().invoke(
        app,
        ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["dataset_content_hash"] == "a" * 64
    assert manifest["source_model_version"] == "fifo-v0.1"
    assert manifest["source_model_content_hash"]
    card = json.loads((out / "model-card.json").read_text())
    assert card["parameter_provenance"]["review_effort.human"] == "assumed"
    resolved = json.loads((out / "resolved-scenarios.json").read_text())
    assert resolved["experiment"]["bounds"]["observation"]["start"] == "2026-09-08T00:00:00Z"
    assert resolved["demand_kinds"] == {"additive": "additive"}


def test_simulate_accepts_empty_descriptive_duration_observations(tmp_path: Path) -> None:
    descriptive = (
        Parameter(
            "first_substantive_review_elapsed",
            {"kind": "empirical", "seconds": []},
            "seconds",
            "derived",
            0,
            "missing when no qualifying decision exists",
            "pooled descriptive latency",
            "none",
            ("feature_set.pull_requests",),
            Unavailable(None, "not_estimated"),
        ),
        Parameter(
            "ready_to_merge_elapsed",
            {"kind": "empirical", "seconds": []},
            "seconds",
            "derived",
            0,
            "completion conditioned",
            "observed merges only",
            "none",
            ("feature_set.ready_to_merge",),
            Unavailable(None, "not_estimated"),
        ),
    )
    model_path, scenarios_path, out = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "out"
    write_model(model_path, replace(model(), parameters=(*model().parameters, *descriptive)))
    write_scenarios(scenarios_path)

    result = CliRunner().invoke(
        app,
        ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    assert (out / "report.md").is_file()

    invalid_effort = replace(
        model(),
        parameters=(
            replace(model().parameters[0], value_specification={"kind": "empirical", "seconds": []}),
            *descriptive,
        ),
    )
    invalid_path = tmp_path / "invalid-effort.json"
    write_model(invalid_path, invalid_effort)
    invalid = CliRunner().invoke(
        app,
        [
            "simulate",
            "--model",
            str(invalid_path),
            "--scenarios",
            str(scenarios_path),
            "--out",
            str(tmp_path / "invalid"),
        ],
    )
    assert invalid.exit_code == 2
    assert "value_specification contract" in invalid.output

    invalid_descriptive = replace(
        descriptive[0],
        value_specification={"kind": "empirical", "seconds": [], "unexpected": "rejected"},
    )
    invalid_descriptive_path = tmp_path / "invalid-descriptive.json"
    write_model(
        invalid_descriptive_path,
        replace(model(), parameters=(*model().parameters, invalid_descriptive, descriptive[1])),
    )
    invalid_descriptive_result = CliRunner().invoke(
        app,
        [
            "simulate",
            "--model",
            str(invalid_descriptive_path),
            "--scenarios",
            str(scenarios_path),
            "--out",
            str(tmp_path / "invalid-descriptive"),
        ],
    )
    assert invalid_descriptive_result.exit_code == 2
    assert "value_specification contract" in invalid_descriptive_result.output


def test_simulate_is_semantically_reproducible_and_rejects_invalid_inputs(tmp_path: Path) -> None:
    model_path, scenarios_path = tmp_path / "model.json", tmp_path / "scenarios.yaml"
    write_model(model_path)
    write_scenarios(scenarios_path)
    first, second = tmp_path / "first", tmp_path / "second"
    runner = CliRunner()
    args = ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path)]
    assert runner.invoke(app, [*args, "--out", str(first)]).exit_code == 0
    assert runner.invoke(app, [*args, "--out", str(second)]).exit_code == 0
    assert {path.name: path.read_bytes() for path in first.iterdir()} == {
        path.name: path.read_bytes() for path in second.iterdir()
    }

    bad_model = tmp_path / "bad-model.json"
    write_model(bad_model)
    payload = json.loads(bad_model.read_text())
    payload["unknown"] = True
    bad_model.write_text(json.dumps(payload))
    failure = runner.invoke(app, [*args, "--model", str(bad_model), "--out", str(tmp_path / "bad")])
    assert failure.exit_code == 2
    assert "invalid" in failure.output.lower()

    bad_version = tmp_path / "bad-version.json"
    write_model(bad_version)
    bad_version_payload = json.loads(bad_version.read_text())
    bad_version_payload["schema_version"] = True
    bad_version.write_text(json.dumps(bad_version_payload), encoding="utf-8")
    failure = runner.invoke(app, [*args, "--model", str(bad_version), "--out", str(tmp_path / "bad-version")])
    assert failure.exit_code == 2

    bad_model_version = tmp_path / "bad-model-version.json"
    write_model(bad_model_version, replace(model(), model_version="other-v0.1"))
    failure = runner.invoke(
        app, [*args, "--model", str(bad_model_version), "--out", str(tmp_path / "bad-model-version")]
    )
    assert failure.exit_code == 2

    bad_parameter = tmp_path / "bad-parameter.json"
    write_model(bad_parameter)
    bad_parameter_payload = json.loads(bad_parameter.read_text())
    bad_parameter_payload["parameters"][0]["sample_count"] = True
    bad_parameter.write_text(json.dumps(bad_parameter_payload), encoding="utf-8")
    failure = runner.invoke(app, [*args, "--model", str(bad_parameter), "--out", str(tmp_path / "bad-parameter")])
    assert failure.exit_code == 2

    bad_distribution = tmp_path / "bad-distribution.json"
    write_model(bad_distribution)
    bad_distribution_payload = json.loads(bad_distribution.read_text())
    bad_distribution_payload["parameters"][0]["value_specification"]["unknown"] = True
    bad_distribution.write_text(json.dumps(bad_distribution_payload), encoding="utf-8")
    failure = runner.invoke(app, [*args, "--model", str(bad_distribution), "--out", str(tmp_path / "bad-distribution")])
    assert failure.exit_code == 2

    naive_cutoff = tmp_path / "naive-cutoff.json"
    write_model(naive_cutoff, replace(model(), training_cutoff=datetime(2026, 9, 1)))
    failure = runner.invoke(app, [*args, "--model", str(naive_cutoff), "--out", str(tmp_path / "naive-cutoff")])
    assert failure.exit_code == 2

    bad_scenarios = tmp_path / "bad-scenarios.yaml"
    bad_scenarios.write_text(
        scenarios_path.read_text().replace("schema_version: 1", "schema_version: true", 1), encoding="utf-8"
    )
    failure = runner.invoke(
        app,
        [
            "simulate",
            "--model",
            str(model_path),
            "--scenarios",
            str(bad_scenarios),
            "--out",
            str(tmp_path / "bad-scenarios"),
        ],
    )
    assert failure.exit_code == 2

    oversized = tmp_path / "oversized.yaml"
    oversized.write_text(scenarios_path.read_text().replace("replications: 2", "replications: 10001"), encoding="utf-8")
    failure = runner.invoke(
        app,
        ["simulate", "--model", str(model_path), "--scenarios", str(oversized), "--out", str(tmp_path / "oversized")],
    )
    assert failure.exit_code == 2

    nonconstant = tmp_path / "nonconstant.json"
    effort = replace(
        model().parameters[0],
        value_specification={"kind": "lognormal", "median_seconds": 10.0, "sigma": 0.5},
    )
    write_model(nonconstant, replace(model(), parameters=(effort,)))
    nonconstant_out = tmp_path / "nonconstant"
    failure = runner.invoke(app, [*args, "--model", str(nonconstant), "--out", str(nonconstant_out)])
    assert failure.exit_code == 0, failure.output
    resolved = json.loads((nonconstant_out / "resolved-scenarios.json").read_text())
    distribution = resolved["experiment"]["assumptions"][0]["service_distribution"]
    assert distribution["kind"] == "lognormal"
    assert distribution["parameters"] == [10.0, 0.5]

    subsecond = tmp_path / "subsecond.json"
    effort = replace(model().parameters[0], value_specification={"kind": "constant", "seconds": 0.5})
    write_model(subsecond, replace(model(), parameters=(effort,)))
    subsecond_out = tmp_path / "subsecond"
    success = runner.invoke(app, [*args, "--model", str(subsecond), "--out", str(subsecond_out)])
    assert success.exit_code == 0, success.output
    subsecond_resolved = json.loads((subsecond_out / "resolved-scenarios.json").read_text())
    assert subsecond_resolved["experiment"]["assumptions"][0]["service_seconds"] == 1


def test_canonical_json_is_stable_and_rejects_nonfinite_values() -> None:
    assert _canonical({"é": {"z": 2, "a": 1}}) == b'{"\\u00e9":{"a":1,"z":2}}'
    with pytest.raises(ValueError):
        _canonical({"value": float("nan")})


def test_bounded_json_reader_enforces_size_and_parse_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(experiment_module, "MAX_JSON_BYTES", 2)
    valid = tmp_path / "valid.json"
    valid.write_bytes(b"{}")
    assert _read_json(valid, label="sample") == ({}, b"{}")

    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b"{}x")
    with pytest.raises(ValueError, match="sample artifact exceeds 16 MiB"):
        _read_json(oversized, label="sample")

    invalid_json = tmp_path / "invalid.json"
    invalid_json.write_bytes(b"[")
    with pytest.raises(ValueError, match="invalid sample artifact"):
        _read_json(invalid_json, label="sample")

    invalid_encoding = tmp_path / "invalid-encoding.json"
    invalid_encoding.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="invalid sample artifact"):
        _read_json(invalid_encoding, label="sample")

    # Python converts at most 4,300 digits and names neither the file nor a usable remedy.
    monkeypatch.setattr(experiment_module, "MAX_JSON_BYTES", 5_000)
    overlong_number = tmp_path / "overlong-number.json"
    overlong_number.write_bytes(b"1" * 5_000)
    with pytest.raises(ValueError, match="^invalid sample artifact$"):
        _read_json(overlong_number, label="sample")

    with pytest.raises(ValueError, match="invalid sample artifact"):
        _read_json(tmp_path / "missing.json", label="sample")


def test_model_shape_validation_rejects_each_nested_contract() -> None:
    root = model_payload()
    invalid: list[tuple[dict[str, object], str]] = []

    unknown_root = model_payload()
    unknown_root["unknown"] = True
    invalid.append((unknown_root, "invalid model contract"))

    unsupported_schema = model_payload()
    unsupported_schema["schema_version"] = 2
    invalid.append((unsupported_schema, "unsupported model schema version"))

    unavailable = model_payload()
    seed = unavailable["seed"]
    assert isinstance(seed, dict)
    seed["extra"] = True
    invalid.append((unavailable, "invalid model.seed contract"))

    invalid_templates = model_payload()
    invalid_templates["arrival_templates"] = {}
    invalid.append((invalid_templates, "invalid model.arrival_templates contract"))

    invalid_week = model_payload()
    weeks = invalid_week["arrival_templates"]
    assert isinstance(weeks, list)
    assert isinstance(weeks[0], dict)
    weeks[0]["extra"] = True
    invalid.append((invalid_week, "invalid model.arrival_templates[0] contract"))

    invalid_arrivals = model_payload()
    weeks = invalid_arrivals["arrival_templates"]
    assert isinstance(weeks, list)
    assert isinstance(weeks[0], dict)
    weeks[0]["arrivals"] = {}
    invalid.append((invalid_arrivals, "invalid model arrival list"))

    invalid_arrival = model_payload()
    weeks = invalid_arrival["arrival_templates"]
    assert isinstance(weeks, list)
    assert isinstance(weeks[0], dict)
    arrivals = weeks[0]["arrivals"]
    assert isinstance(arrivals, list)
    assert isinstance(arrivals[0], dict)
    arrivals[0]["extra"] = True
    invalid.append((invalid_arrival, "invalid model.arrival_templates[0].arrivals[0] contract"))

    invalid_parameters = model_payload()
    invalid_parameters["parameters"] = {}
    invalid.append((invalid_parameters, "invalid model.parameters contract"))

    invalid_parameter = model_payload()
    parameters = invalid_parameter["parameters"]
    assert isinstance(parameters, list)
    assert isinstance(parameters[0], dict)
    parameters[0]["extra"] = True
    invalid.append((invalid_parameter, "invalid model.parameters[0] contract"))

    invalid_interval = model_payload()
    parameters = invalid_interval["parameters"]
    assert isinstance(parameters, list)
    assert isinstance(parameters[0], dict)
    interval = parameters[0]["confidence_interval"]
    assert isinstance(interval, dict)
    interval["extra"] = True
    invalid.append((invalid_interval, "invalid model.parameters[0].confidence_interval contract"))

    for pipeline, message in (
        ({"attempts": {}}, "invalid model.pipeline contract"),
        ({**PIPELINE_FIELDS, "unavailable": []}, "invalid model.pipeline.unavailable contract"),
        ({**PIPELINE_FIELDS, "unavailable": {"\x1b[2J": {}}}, "invalid model.pipeline.unavailable contract"),
    ):
        invalid.append((model_payload() | {"pipeline": pipeline}, message))

    invalid_duration = model_payload()
    parameters = invalid_duration["parameters"]
    assert isinstance(parameters, list)
    assert isinstance(parameters[0], dict)
    parameters[0]["value_specification"] = {"kind": "constant", "seconds": "10"}
    invalid.append((invalid_duration, "invalid model.parameters[0].value_specification contract"))

    for value, message in invalid:
        with pytest.raises(ValueError) as error:
            _validate_model_shape(value)
        assert str(error.value) == message

    assert _validate_model_shape(root) == root


def test_model_shape_validation_enforces_resource_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = model_payload()
    monkeypatch.setattr(experiment_module, "MAX_TEMPLATES", 1)
    assert _validate_model_shape(payload) == payload
    payload["arrival_templates"] = [payload["arrival_templates"], payload["arrival_templates"]]
    with pytest.raises(ValueError, match="invalid model.arrival_templates contract"):
        _validate_model_shape(payload)

    payload = model_payload()
    monkeypatch.setattr(experiment_module, "MAX_ARRIVALS", 1)
    assert _validate_model_shape(payload) == payload
    weeks = payload["arrival_templates"]
    assert isinstance(weeks, list)
    assert isinstance(weeks[0], dict)
    weeks[0]["arrivals"] = [weeks[0]["arrivals"], weeks[0]["arrivals"]]
    with pytest.raises(ValueError, match="invalid model arrival list"):
        _validate_model_shape(payload)

    payload = model_payload()
    monkeypatch.setattr(experiment_module, "_MAX_MODEL_PARAMETERS", 1)
    assert _validate_model_shape(payload) == payload
    payload["parameters"] = [payload["parameters"], payload["parameters"]]
    with pytest.raises(ValueError, match="invalid model.parameters contract"):
        _validate_model_shape(payload)

    payload = model_payload()
    monkeypatch.setattr(experiment_module, "MAX_PARAMETER_VALUES", 1)
    parameters = payload["parameters"]
    assert isinstance(parameters, list)
    assert isinstance(parameters[0], dict)
    parameters[0]["value_specification"] = {"kind": "empirical", "seconds": [1.0]}
    assert _validate_model_shape(payload) == payload
    parameters[0]["value_specification"] = {"kind": "empirical", "seconds": [1.0, 2.0]}
    with pytest.raises(ValueError, match="model parameter values exceed the resource limit"):
        _validate_model_shape(payload)


@pytest.mark.parametrize("kind", [[], {}])
def test_load_model_rejects_nonscalar_duration_kind(tmp_path: Path, kind: object) -> None:
    path = tmp_path / "model.json"
    write_model(path, replace(model(), parameters=(effort_parameter({"kind": kind, "seconds": 10}),)))
    with pytest.raises(ValueError, match="invalid model.*value_specification contract"):
        load_model(path)


@pytest.mark.parametrize("kind", [[], {}, None, True, 12, "unsupported"])
@pytest.mark.parametrize("overwrite", [False, True])
def test_simulate_rejects_invalid_duration_kind(tmp_path: Path, kind: object, overwrite: bool) -> None:
    model_path, scenarios_path, out = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "out"
    write_model(model_path, replace(model(), parameters=(effort_parameter({"kind": kind, "seconds": 10}),)))
    write_scenarios(scenarios_path)
    before = {"nested/retained.bin": b"existing bundle\x00", "report.md": b"old report"}
    if overwrite:
        for name, data in before.items():
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    result = CliRunner().invoke(
        app,
        ["--json", "simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(out)]
        + (["--overwrite"] if overwrite else []),
    )
    assert result.exit_code == 2, result.output
    record = json.loads(result.stdout)
    assert record["status"] == "error"
    assert record["exit_code"] == 2
    assert "Cannot simulate:" in record["message"]
    assert "Traceback" not in result.output
    assert not result.stderr
    if overwrite:
        assert {str(path.relative_to(out)): path.read_bytes() for path in out.rglob("*") if path.is_file()} == before
    else:
        assert not out.exists()
    assert not list(tmp_path.glob(".out-*"))


@pytest.mark.parametrize(
    "specification",
    [
        {"kind": "constant", "seconds": 4.5},
        {"kind": "lognormal", "median_seconds": 4.5, "sigma": 0.25},
        {"kind": "empirical", "seconds": [1, 2.5]},
    ],
)
def test_load_model_accepts_duration_kinds(tmp_path: Path, specification: dict[str, object]) -> None:
    path = tmp_path / "model.json"
    write_model(path, replace(model(), parameters=(effort_parameter(specification),)))
    assert load_model(path).model.parameters[0].value_specification == specification


def test_load_model_enforces_utc_identity_and_hash_contract(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    write_model(path)
    source = load_model(path)
    payload = model_payload()
    assert source.content_hash == hashlib.sha256(_canonical(payload)).hexdigest()
    assert source.parameter_provenance == (("review_effort.human", "assumed"),)

    invalid_json = tmp_path / "invalid.json"
    invalid_json.write_text("[", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid model artifact"):
        load_model(invalid_json)

    offset = tmp_path / "offset.json"
    write_model(offset)
    offset_payload = model_payload()
    offset_payload["training_cutoff"] = "2026-09-01T01:00:00+01:00"
    offset.write_text(json.dumps(offset_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="model training_cutoff must be an aware UTC datetime"):
        load_model(offset)

    # The same instants as in the valid model, as seconds since 1970.
    text = path.read_text(encoding="utf-8")
    for old, number in (("2026-09-01T00:00:00Z", "1788220800"), ("2026-09-07", "1788739200")):
        assert text.count(f'"{old}"') == 1
        offset.write_text(text.replace(old, number), encoding="utf-8")
        with pytest.raises(ValueError, match="invalid model artifact"):
            load_model(offset)

    duplicate = model_payload()
    parameters = duplicate["parameters"]
    assert isinstance(parameters, list)
    parameters.append(parameters[0])
    duplicate_path = tmp_path / "duplicate.json"
    duplicate_path.write_text(json.dumps(duplicate), encoding="utf-8")
    with pytest.raises(ValueError, match="model parameter names must be unique"):
        load_model(duplicate_path)


def test_service_distribution_resolves_all_kinds_and_rejects_invalid_shapes() -> None:
    assert _service_distribution((effort_parameter({"kind": "constant", "seconds": 4.5}),)) == ServiceDistribution(
        "constant", (4.5,)
    )
    assert _service_distribution(
        (effort_parameter({"kind": "lognormal", "median_seconds": 4.5, "sigma": 0.25}),)
    ) == ServiceDistribution("lognormal", (4.5, 0.25))
    assert _service_distribution(
        (effort_parameter({"kind": "empirical", "seconds": [1, 2.5]}),)
    ) == ServiceDistribution("empirical", (1.0, 2.5))

    invalid: tuple[tuple[Parameter, ...], str] = ((effort_parameter({"kind": "constant", "seconds": True}),), "invalid")
    with pytest.raises(ValueError, match="model is missing review_effort.human"):
        _service_distribution(())
    with pytest.raises(ValueError, match="model review_effort.human has an invalid duration"):
        _service_distribution(invalid[0])
    with pytest.raises(ValueError, match="model review_effort.human has an invalid lognormal duration"):
        _service_distribution((effort_parameter({"kind": "lognormal", "median_seconds": True, "sigma": 0.2}),))
    with pytest.raises(ValueError, match="model review_effort.human has an invalid lognormal duration"):
        _service_distribution((effort_parameter({"kind": "lognormal", "median_seconds": 2, "sigma": False}),))
    with pytest.raises(ValueError, match="model review_effort.human has an invalid empirical duration"):
        _service_distribution((effort_parameter({"kind": "empirical", "seconds": []}),))
    with pytest.raises(ValueError, match="model review_effort.human has an invalid empirical duration"):
        _service_distribution((effort_parameter({"kind": "empirical", "seconds": [True]}),))
    with pytest.raises(ValueError, match="model review_effort.human has an unsupported duration distribution"):
        _service_distribution((effort_parameter({"kind": "other", "seconds": [1]}),))


def test_exact_keys_and_calendar_resolution_preserve_contracts() -> None:
    value = {"a": 1, "b": 2}
    assert _exact_keys(value, frozenset(("a", "b")), "value") == value
    with pytest.raises(ValueError, match="invalid value contract"):
        _exact_keys({"a": 1}, frozenset(("a", "b")), "value")
    with pytest.raises(ValueError, match="invalid value contract"):
        _exact_keys([], frozenset(("a", "b")), "value")

    absence = AbsenceConfig(start=datetime(2026, 9, 8, 1), end=datetime(2026, 9, 8, 2))
    config = calendar_config(absences=(absence,))
    resolved = _calendar(config)
    assert resolved == DutyCalendar(
        "UTC",
        (WeeklyWindow("morning", 1, time(1), time(2)),),
        (LocalAbsence(absence.start, absence.end),),
    )


def test_calendar_maps_and_reviewer_defaults_are_deterministic() -> None:
    duty = calendar_config()
    different_duty = calendar_config(
        windows=(WeeklyWindowConfig(name="evening", weekday=1, start=time(3), end=time(4)),)
    )
    execution = ExecutionConfig(
        calendars=(duty,),
        reviewers=(ReviewerConfig(name="alice", calendar="duty"),),
    )
    declared = ScenarioConfig(schema_version=1, execution=execution, scenarios=())
    assert tuple(_calendar_map(declared)) == ("duty",)
    assert _reviewer_calendars(declared, {"duty": _calendar(duty)}) == (("alice", "duty"),)

    fallback = ScenarioConfig(
        schema_version=1,
        scenarios=(ScenarioEntryConfig(name="load", calendars=(duty,)),),
    )
    assert tuple(_calendar_map(fallback)) == ("duty",)
    assert _reviewer_calendars(fallback, {"duty": _calendar(duty)}) == (("reviewer", "duty"),)

    absence = AbsenceConfig(start=datetime(2026, 9, 8, 1), end=datetime(2026, 9, 8, 2))
    with_absences = ScenarioConfig(
        schema_version=1,
        scenarios=(
            ScenarioEntryConfig(
                name="load",
                absences=(ReviewerAbsencesConfig(reviewer="bob", absences=(absence,)),),
            ),
            ScenarioEntryConfig(
                name="other",
                absences=(ReviewerAbsencesConfig(reviewer="alice", absences=(absence,)),),
            ),
        ),
    )
    assert _reviewer_calendars(with_absences, {"duty": _calendar(duty)}) == (
        ("alice", "duty"),
        ("bob", "duty"),
    )
    assert _reviewer_calendars(ScenarioConfig(schema_version=1, scenarios=()), {}) == ()
    with pytest.raises(ValueError, match="scenario absences require a declared reviewer calendar"):
        _reviewer_calendars(with_absences, {})

    conflicting = ScenarioConfig(
        schema_version=1,
        scenarios=(
            ScenarioEntryConfig(name="one", calendars=(duty,)),
            ScenarioEntryConfig(name="two", calendars=(different_duty,)),
        ),
    )
    with pytest.raises(ValueError, match="conflicting calendar definition: 'duty'"):
        _calendar_map(conflicting)


def test_scenario_and_execution_resolution_preserve_demand_capacity_and_timezone() -> None:
    absence = AbsenceConfig(start=datetime(2026, 9, 8, 1), end=datetime(2026, 9, 8, 2))
    entry = ScenarioEntryConfig(
        name="replacement",
        demand=ReplacementDemandConfig(kind="replacement_ai", fraction=0.25),
        calendars=(calendar_config(),),
        absences=(ReviewerAbsencesConfig(reviewer="alice", absences=(absence,)),),
        bypass=ReviewBypassConfig(eligible_fraction=0.5, audit_fraction=0.2),
    )
    resolved = _scenario(entry)
    assert resolved.name == "replacement"
    assert resolved.demand == ReplacementAI(0.25)
    assert resolved.calendars == (("duty", _calendar(calendar_config())),)
    assert resolved.absences == (("alice", (LocalAbsence(absence.start, absence.end),)),)
    assert resolved.bypass == ReviewBypass(0.5, 0.2)
    additive = _scenario(
        ScenarioEntryConfig(name="additive", demand=AdditiveDemandConfig(kind="additive_ai", fraction=2))
    )
    assert additive.demand == AdditiveAI(2)

    explicit = ExecutionConfig(observation_start=datetime(2026, 9, 8), horizon_days=2)
    explicit_config = ScenarioConfig(schema_version=1, execution=explicit, scenarios=())
    assert _execution(model(), explicit_config) is explicit

    local_cutoff = replace(
        model(),
        timezone="America/New_York",
        training_cutoff=datetime(2026, 9, 1, 1, tzinfo=UTC),
    )
    fallback = _execution(local_cutoff, ScenarioConfig(schema_version=1, scenarios=()))
    assert fallback.observation_start == datetime(2026, 8, 31)
    with pytest.raises(ValueError, match="model has an unknown timezone: 'not/a-zone'"):
        _execution(replace(model(), timezone="not/a-zone"), ScenarioConfig(schema_version=1, scenarios=()))


def test_build_experiment_propagates_execution_and_rejects_undeclared_overrides() -> None:
    calendar = calendar_config()
    absence = AbsenceConfig(start=datetime(2026, 9, 8, 1), end=datetime(2026, 9, 8, 2))
    entry = ScenarioEntryConfig(
        name="replacement",
        demand=ReplacementDemandConfig(kind="replacement_ai", fraction=0.25),
        calendars=(calendar,),
        absences=(ReviewerAbsencesConfig(reviewer="alice", absences=(absence,)),),
        bypass=ReviewBypassConfig(eligible_fraction=0.5, audit_fraction=0.2),
    )
    execution = ExecutionConfig(
        observation_start=datetime(2026, 9, 8),
        horizon_days=2,
        warmup_days=1,
        root_seed=9,
        replications=2,
        trace_replications=(1,),
        fixed_horizon_seconds=99,
        backlog_threshold=3,
        calendars=(calendar,),
        reviewers=(ReviewerConfig(name="alice", calendar="duty"),),
    )
    source = ModelSource(model(), "c" * 64, (("review_effort.human", "assumed"),))
    experiment = build_experiment(source, ScenarioConfig(schema_version=1, execution=execution, scenarios=(entry,)))
    assert experiment.bounds.observation.seconds == 2 * 86_400
    assert experiment.bounds.warmup_seconds == 86_400
    assert experiment.root_seed == 9
    assert experiment.replications == 2
    assert experiment.trace_replications == (1,)
    assert experiment.fixed_horizon_seconds == 99
    assert experiment.backlog_threshold == 3
    assert experiment.reviewer_calendars == (("alice", "duty"),)
    assert experiment.assumptions[0].service_distribution == ServiceDistribution("constant", (10.0,))
    assert experiment.scenarios == (_scenario(entry),)

    with pytest.raises(ValueError, match="execution observation_start is required"):
        build_experiment(source, ScenarioConfig(schema_version=1, execution=ExecutionConfig(), scenarios=()))

    undeclared_calendar = ScenarioConfig(
        schema_version=1,
        execution=ExecutionConfig(observation_start=datetime(2026, 9, 8), calendars=(calendar,)),
        scenarios=(ScenarioEntryConfig(name="load", calendars=(calendar_config("other"),)),),
    )
    with pytest.raises(ValueError, match="^scenario 'load': calendar 'other' is not declared by execution$"):
        build_experiment(source, undeclared_calendar)

    undeclared_reviewer = ScenarioConfig(
        schema_version=1,
        execution=ExecutionConfig(
            observation_start=datetime(2026, 9, 8),
            calendars=(calendar,),
            reviewers=(ReviewerConfig(name="alice", calendar="duty"),),
        ),
        scenarios=(
            ScenarioEntryConfig(
                name="load",
                absences=(ReviewerAbsencesConfig(reviewer="bob", absences=(absence,)),),
            ),
        ),
    )
    with pytest.raises(ValueError, match="^scenario 'load': absence reviewer 'bob' is not declared by execution$"):
        build_experiment(source, undeclared_reviewer)


def test_validation_and_results_lineage_contracts_reject_incompatible_artifacts(tmp_path: Path) -> None:
    valid = validation("c" * 64)
    validation_path = tmp_path / "validation.json"
    validation_path.write_text(valid.model_dump_json(), encoding="utf-8")
    assert _validation(validation_path).status == "pass"

    invalid_schema = valid.model_dump(mode="json")
    invalid_schema["schema_version"] = True
    validation_path.write_text(json.dumps(invalid_schema), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported validation schema version"):
        _validation(validation_path)

    # The last three hold a time as seconds since 1970.
    times = ("training_cutoff", "validation_interval_start", "validation_interval_end")
    payload = valid.model_dump(mode="json")
    numbers = [{**payload, name: str(int(getattr(valid, name).timestamp()))} for name in times]
    for changed in ({"schema_version": 1}, *numbers):
        validation_path.write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(ValueError, match="invalid validation artifact"):
            _validation(validation_path)

    results = tmp_path / "results"
    results.mkdir()
    manifest_path = results / "manifest.json"
    manifest: dict[str, object] = {
        "schema_version": 1,
        "source_model_content_hash": "d" * 64,
        "source_model_version": "fifo-v0.1",
        "dataset_content_hash": "a" * 64,
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _check_lineage(results, valid)
    _check_lineage(results, valid.model_copy(update={"source_model_content_hash": "d" * 64}))
    with pytest.raises(ValueError, match="validation and results lineage do not match"):
        _check_lineage(results, valid.model_copy(update={"source_model_content_hash": "e" * 64}))

    manifest_path.write_text(json.dumps([]), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid results manifest contract"):
        _check_lineage(results, valid)
    manifest_path.write_text(json.dumps({**manifest, "schema_version": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported results manifest schema version"):
        _check_lineage(results, valid)
    manifest_path.write_text(json.dumps({**manifest, "source_model_content_hash": "short"}), encoding="utf-8")
    with pytest.raises(ValueError, match="results manifest is missing model lineage"):
        _check_lineage(results, valid)
    manifest_path.write_text(json.dumps({**manifest, "dataset_content_hash": "g" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="results manifest is missing model lineage"):
        _check_lineage(results, valid)
    manifest_path.write_text(json.dumps({**manifest, "source_model_version": "other"}), encoding="utf-8")
    with pytest.raises(ValueError, match="validation and results lineage do not match"):
        _check_lineage(results, valid)
    manifest_path.write_text(json.dumps({**manifest, "dataset_content_hash": "b" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="validation and results lineage do not match"):
        _check_lineage(results, valid)

    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    for invalid_hash in ("", "g" * 64, "0" * 64):
        with pytest.raises(ValueError, match="validation artifact has an unbound model content hash"):
            _check_lineage(results, valid.model_copy(update={"model_content_hash": invalid_hash}))


def test_report_renders_saved_results_with_validation_and_atomic_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_path, scenarios_path, results = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "results"
    write_model(model_path)
    write_scenarios(scenarios_path)
    runner = CliRunner()
    assert (
        runner.invoke(
            app,
            ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(results)],
        ).exit_code
        == 0
    )
    manifest = json.loads((results / "manifest.json").read_text())
    validation_path = tmp_path / "validation.json"
    validation_path.write_text(validation(manifest["source_model_content_hash"]).model_dump_json(), encoding="utf-8")
    report = tmp_path / "report.md"

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("report must not execute simulation")

    monkeypatch.setattr("merge_carlo.simulation.runner.run_fifo", forbidden)
    written = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(report),
        ],
    )
    assert written.exit_code == 0, written.output
    assert "CONDITIONAL MODEL OUTPUT" in report.read_text()
    assert "Validation: pass" in report.read_text()
    combined_report = report.read_text()
    assert "## Fit diagnostics" in combined_report
    assert "Protocol: `held_out`" in combined_report
    assert "multiple required approvals" in combined_report
    assert "structural-fit limitations to investigate, not measured causes" in combined_report

    report.write_text("keep", encoding="utf-8")
    refused = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(report),
        ],
    )
    assert refused.exit_code == 2
    assert report.read_text() == "keep"
    replaced = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(report),
            "--overwrite",
        ],
    )
    assert replaced.exit_code == 0
    assert "Validation: pass" in report.read_text()

    in_bundle = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(results / "report.md"),
            "--overwrite",
        ],
    )
    assert in_bundle.exit_code == 0, in_bundle.output
    manifest = json.loads((results / "manifest.json").read_text())
    assert manifest["content_hashes"]["report.md"] == hashlib.sha256((results / "report.md").read_bytes()).hexdigest()
    assert manifest["validation_status"] == "pass"


@pytest.mark.parametrize("name", ["manifest.json", "summary.json", "resolved-scenarios.json"])
def test_report_refuses_to_read_a_special_file(tmp_path: Path, name: str) -> None:
    # Reading a FIFO would wait forever; the null device is refused by the same check and never blocks this test.
    (tmp_path / name).symlink_to(os.devnull)
    source = tmp_path / "validation.json"
    source.write_text(validation("e" * 64).model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match=f"{name} in the results directory is not a regular file"):
        experiment_module.report(tmp_path, source, tmp_path / "out.md")


@pytest.mark.parametrize(
    "old,new,message",
    [
        ('"2026-01-19T00:00:00+00:00"', "1778500000", "invalid summary.json"),
        ('"training_cutoff":', '"PRIVATE_KEY":"PRIVATE_VALUE","training_cutoff":', "invalid summary.json"),
        ('"schema_version":1}\n', '"schema_version":2,"PRIVATE_KEY":1}\n', "unsupported summary.json schema version"),
        ('"schema_version":1,"synthetic"', '"schema_version":2,"synthetic"', "invalid summary.json"),
        (
            '"requested_replications":2,',
            '"requested_replications":3,',
            "invalid summary.json: replication counts must match requested replications",
        ),
        (
            '{"comparison_incomplete"',
            "PRIVATE_VALUE",
            "invalid summary.json: Invalid JSON: expected value at line 1 column 1",
        ),
    ],
    ids=["wrong type", "unknown key", "newer version", "nested version", "own check", "not JSON"],
)
def test_report_names_a_damaged_summary_without_its_content(tmp_path: Path, old: str, new: str, message: str) -> None:
    for name, text in json.loads((Path(__file__).parent / "fixtures" / "bundle-v0.1.1.json").read_text()).items():
        (tmp_path / name).write_text(text)
    summary, out = tmp_path / "summary.json", tmp_path / "out.md"
    args = ["report", "--results", str(tmp_path), "--validation", str(tmp_path / "validation.json"), "--out", str(out)]
    assert CliRunner().invoke(app, args).exit_code == 0
    out.unlink()

    assert summary.read_text().count(old) == 1
    summary.write_text(summary.read_text().replace(old, new))
    result = CliRunner().invoke(app, args)
    assert (result.exit_code, result.stderr, out.exists()) == (2, f"Cannot report: {message}\n", False)
    with pytest.raises(ValueError) as error:
        render_report(tmp_path)
    # The Pydantic error holds the refused values, and a traceback would show it.
    assert (str(error.value), error.value.__context__) == (message, None)


REPORT_INPUTS = (
    "manifest.json",
    "model-card.json",
    "paired-deltas.jsonl",
    "replications.jsonl",
    "resolved-scenarios.json",
    "summary.csv",
    "summary.json",
    "traces.jsonl",
)


def results_to_report(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write a bundle and a validation file with only what `report` checks before it writes."""
    monkeypatch.chdir(root)
    monkeypatch.setattr(experiment_module, "render_report", lambda *args, **kwargs: "new")
    (root / "bundle").mkdir()
    for name in (*REPORT_INPUTS, "report.md"):
        (root / "bundle" / name).write_text(name, encoding="utf-8")
    lineage = {"source_model_content_hash": "d" * 64, "source_model_version": "fifo-v0.1"}
    manifest = {"schema_version": 1, "dataset_content_hash": "a" * 64, "content_hashes": {}, **lineage}
    (root / "bundle" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "validation.json").write_text(validation("e" * 64).model_dump_json(), encoding="utf-8")


def files(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() if path.is_file() else b"" for path in root.rglob("*")}


def drop_traces(root: Path) -> None:
    (root / "bundle" / "traces.jsonl").unlink()


def dangling_traces(root: Path) -> None:
    drop_traces(root)
    (root / "bundle" / "traces.jsonl").symlink_to(root / "x.md")


def ignore_case(root: Path) -> None:
    """Give two files the second name under which a file system that ignores case also finds them."""
    drop_traces(root)
    for name in ("manifest.json", "report.md"):
        if not (root / "bundle" / name.upper()).exists():
            os.link(root / "bundle" / name, root / "bundle" / name.upper())


@pytest.mark.parametrize(
    ("prepare", "out", "named"),
    [
        *((None, f"bundle/{name}", name) for name in REPORT_INPUTS),
        (None, "validation.json", "--validation"),
        (None, "bundle/../validation.json", "--validation"),
        # The directory in front of ".." would be created first, and then the path leads to the file.
        (None, "bundle/none/../summary.json", "summary.json"),
        (drop_traces, "bundle/traces.jsonl", "traces.jsonl"),
        (lambda root: (root / "link").symlink_to("bundle"), "link/summary.json", "summary.json"),
        (lambda root: (root / "link").symlink_to("."), "link/validation.json", "--validation"),
        (lambda root: os.link(root / "bundle/summary.json", root / "x.md"), "x.md", "summary.json"),
        (lambda root: os.link(root / "validation.json", root / "x.md"), "x.md", "--validation"),
        (dangling_traces, "x.md", "traces.jsonl"),
        (lambda root: (root / "x.md").symlink_to("bundle/report.md"), "none/../x.md", "one"),
        (ignore_case, "bundle/Traces.jsonl", "traces.jsonl"),
    ],
)
def test_report_refuses_to_replace_or_create_a_file_of_its_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepare: Callable[[Path], object] | None, out: str, named: str
) -> None:
    results_to_report(tmp_path, monkeypatch)
    if prepare is not None:
        prepare(tmp_path)
    before = files(tmp_path)
    for overwrite in (False, True):
        with pytest.raises(ValueError, match=rf"--out names (the )?{named}\b"):
            experiment_module.report(Path("bundle"), Path("validation.json"), Path(out), overwrite=overwrite)
        assert files(tmp_path) == before


@pytest.mark.parametrize("out", ["bundle/second.md", "new/deep/second.md", "x.md"])
def test_report_still_writes_other_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, out: str) -> None:
    results_to_report(tmp_path, monkeypatch)
    before = files(tmp_path)
    # Only the bundle's own name for its report belongs to the manifest.
    os.link(tmp_path / "bundle" / "report.md", tmp_path / "x.md")
    experiment_module.report(Path("bundle"), Path("validation.json"), Path(out), overwrite=out == "x.md")
    assert Path(out).read_text() == "new"
    assert before.items() <= files(tmp_path).items()


def test_report_does_not_confuse_other_files_with_a_file_system_that_ignores_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_to_report(tmp_path, monkeypatch)
    if Path("bundle/MANIFEST.JSON").exists():
        pytest.skip("this file system ignores case")
    for name in ("MANIFEST.JSON", "REPORT.md"):
        Path("bundle", name).write_text("mine", encoding="utf-8")
    before = files(tmp_path)
    experiment_module.report(Path("bundle"), Path("validation.json"), Path("bundle/REPORT.md"), overwrite=True)
    assert files(tmp_path) == {**before, Path("bundle/REPORT.md"): b"new"}


def test_report_updates_the_manifest_when_a_file_system_ignores_the_case_of_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_to_report(tmp_path, monkeypatch)
    ignore_case(tmp_path)
    experiment_module.report(Path("bundle"), Path("validation.json"), Path("bundle/REPORT.MD"), overwrite=True)
    assert Path("bundle/report.md").read_text() == "new"
    hashes = json.loads(Path("bundle/manifest.json").read_text())["content_hashes"]
    assert hashes == {"report.md": hashlib.sha256(b"new").hexdigest()}


def test_report_rejects_an_unbound_validation_model_hash(tmp_path: Path) -> None:
    model_path, scenarios_path, results = tmp_path / "model.json", tmp_path / "scenarios.yaml", tmp_path / "results"
    write_model(model_path)
    write_scenarios(scenarios_path)
    runner = CliRunner()
    assert (
        runner.invoke(
            app,
            ["simulate", "--model", str(model_path), "--scenarios", str(scenarios_path), "--out", str(results)],
        ).exit_code
        == 0
    )
    manifest = json.loads((results / "manifest.json").read_text())
    validation_path = tmp_path / "validation.json"
    invalid_schema = validation("e" * 64).model_dump(mode="json")
    invalid_schema["schema_version"] = True
    validation_path.write_text(json.dumps(invalid_schema), encoding="utf-8")
    report = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(tmp_path / "invalid-schema.md"),
        ],
    )
    assert report.exit_code == 2

    validation_path.write_text(validation("0" * 64).model_dump_json(), encoding="utf-8")
    report = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(validation_path),
            "--out",
            str(tmp_path / "report.md"),
        ],
    )
    assert report.exit_code == 2
    assert "unbound" in report.output.lower()

    mismatched = tmp_path / "mismatched.json"
    mismatched.write_text(validation("e" * 64).model_dump_json(), encoding="utf-8")
    report = runner.invoke(
        app,
        [
            "report",
            "--results",
            str(results),
            "--validation",
            str(mismatched),
            "--out",
            str(tmp_path / "mismatched.md"),
        ],
    )
    assert report.exit_code == 0, report.output
    assert manifest["source_model_content_hash"] != "e" * 64


def test_write_report_does_not_clobber_after_a_concurrent_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "report.md"

    def concurrent_create(*args: object, **kwargs: object) -> None:
        Path(str(args[1])).write_text("keep", encoding="utf-8")
        raise FileExistsError

    monkeypatch.setattr("merge_carlo.reporting.os.link", concurrent_create)
    with pytest.raises(FileExistsError):
        write_report("replace", out)
    assert out.read_text() == "keep"


def test_simulate_applies_every_assumption_and_saves_its_provenance(tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = simulate_args(
        tmp_path,
        out,
        """schema_version: 1
assumptions:
  - name: reworked
    active_service: {kind: constant, seconds: 2.4}
    effort_multiplier: 1.5
    loops: {verification_seconds: 30, author_response_seconds: 60, first_change_probability: 1}
    coordination_seconds: 5
    origin_overrides:
      - {origin: unknown, repeat_change_probability: 0.5, effort_factor: 1}
      - {origin: ai, first_change_probability: 0, effort_factor: 0.8}
  - name: abandoned
    active_service: {kind: constant, seconds: 7}
    loops:
      verification_seconds: 30
      author_response_seconds: 40
      verification_failure_probability: 0.1
      first_change_probability: 0.2
      repeat_change_probability: 0.3
      max_review_visits: 5
      max_verification_attempts: 6
    abandonment: {probability: 1, elapsed_seconds: [20]}
    origin_overrides: [{origin: human, first_change_probability: 0.9, effort_factor: 2}]
""",
    )
    scenarios = tmp_path / "scenarios.yaml"
    scenarios.write_text(
        scenarios.read_text()
        .replace("replications: 2", "replications: 1\n  trace_replications: [0]")
        .replace("fraction: 0.5", "fraction: 1")
    )
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output

    traces = {
        row["assumption"]: row["diagnostics"]
        for row in map(json.loads, (out / "traces.jsonl").read_text().splitlines())
    }
    baseline, demand = traces["reworked"]
    (work,) = baseline["pull_requests"]
    # Verify 30, review 4, respond 60, verify 30, review 4, coordinate 5. Rounding twice would review for 5.
    assert (work["state"], work["terminal_at"] - work["ready_at"]) == ("merged", 133)
    assert (work["review_visit_count"], work["active_review_seconds"]) == (2, 8)
    # The file's effort replaces the model's for every origin. AI work is approved at once, after ceil(2.4 x 1.5 x 0.8).
    assert {(p["origin"], p["active_review_seconds"]) for p in demand["pull_requests"]} == {("human", 8), ("ai", 3)}
    for pull_request in (p for side in traces["abandoned"] for p in side["pull_requests"]):
        assert pull_request["terminal_reason"] == "abandoned"
        assert pull_request["terminal_at"] - pull_request["ready_at"] == 20

    saved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["assumptions"]
    assert [item["name"] for item in saved] == ["abandoned", "reworked"]
    assert saved[1]["service_distribution"] == {"kind": "constant", "parameters": [2.4]}
    assert [item["effort_multiplier"] for item in saved] == [1, 1.5]
    assert saved[1]["coordination_seconds"] == 5
    assert saved[0]["loops"] == {
        "verification_seconds": 30,
        "author_response_seconds": 40,
        "verification_failure_probability": 0.1,
        "first_change_probability": 0.2,
        "repeat_change_probability": 0.3,
        "max_review_visits": 5,
        "max_verification_attempts": 6,
    }
    # Every set saves all four origins. A missing field takes the set's shared probability or a factor of one.
    origins = ["human", "ai", "non_ai_automation", "unknown"]
    for item, resolved in (
        (saved[0], [(0.9, 0.3, 2), *[(0.2, 0.3, 1)] * 3]),
        (saved[1], [(1, 0, 1), (0, 0, 0.8), (1, 0, 1), (1, 0.5, 1)]),
    ):
        assert item["origin_overrides"] == [
            {"origin": o, "first_change_probability": f, "repeat_change_probability": r, "effort_factor": e}
            for o, (f, r, e) in zip(origins, resolved, strict=True)
        ]
    provenance = json.loads((out / "model-card.json").read_text())["assumption_provenance"]
    assert provenance["replaced_model_parameters"] == ["review_effort.human"]
    declared, default = (
        {"basis": "assumed", "source": "assumptions_file"},
        {"basis": "assumed", "source": "default"},
    )
    assert provenance["sets"]["reworked"] == {
        "active_service": declared,
        "effort_multiplier": declared,
        "coordination_seconds": declared,
        "abandonment": default,
        "loops.verification_seconds": declared,
        "loops.author_response_seconds": declared,
        "loops.verification_failure_probability": default,
        "loops.first_change_probability": declared,
        "loops.repeat_change_probability": default,
        "loops.max_review_visits": default,
        "loops.max_verification_attempts": default,
        **{
            f"origin_overrides.{origin}.{field}": default
            for origin in origins
            for field in ("first_change_probability", "repeat_change_probability", "effort_factor")
        },
        "origin_overrides.unknown.repeat_change_probability": declared,
        "origin_overrides.unknown.effort_factor": declared,
        "origin_overrides.ai.first_change_probability": declared,
        "origin_overrides.ai.effort_factor": declared,
    }
    assert "assumption sets replace the review effort" in (out / "report.md").read_text()


def test_assumption_sets_share_draws_and_their_order_changes_nothing(tmp_path: Path) -> None:
    def entry(name: str) -> str:
        return f"""  - name: {name}
    active_service: {{kind: lognormal, median_seconds: 900, sigma: 0.8}}
    loops: {{author_response_seconds: 60, first_change_probability: 0.5, verification_failure_probability: 0.3}}
"""

    header = "schema_version: 1\nassumptions:\n"
    bundles = []
    for index, names in enumerate((("twin-b", "other", "twin-a"), ("twin-a", "twin-b", "other"))):
        out = tmp_path / f"out-{index}"
        text = header + "".join(entry(name) for name in names)
        text = text.replace("- name: other\n", "- name: other\n    effort_multiplier: 2\n")
        # Overrides that repeat the shared values change nothing, and neither does their order.
        neutral = [
            "{origin: human, first_change_probability: 0.5, repeat_change_probability: 0, effort_factor: 1}",
            "{origin: ai}",
        ]
        declared = "[" + ", ".join(neutral if index else reversed(neutral)) + "]"
        text = text.replace("- name: twin-b\n", f"- name: twin-b\n    origin_overrides: {declared}\n")
        args = simulate_args(tmp_path, out, text)
        scenarios = tmp_path / "scenarios.yaml"
        scenarios.write_text(scenarios.read_text().replace("replications: 2", "replications: 4"))
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        bundles.append({path.name: path.read_bytes() for path in out.iterdir()})
    assert bundles[0] == bundles[1]

    rows: dict[str, list[dict[str, object]]] = {}
    for row in map(json.loads, bundles[0]["replications.jsonl"].splitlines()):
        rows.setdefault(row.pop("assumption"), []).append(row)
    assert rows["twin-a"] == rows["twin-b"]
    assert rows["twin-a"] != rows["other"]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("effort_multiplier: 2", "effort_multiplier: 0", "assumptions.0.effort_multiplier: Input should be greater"),
        (
            "effort_multiplier: 2",
            "loops: {first_change_probability: yes}",
            "assumptions.0.loops.first_change_probability: Input should be a valid number",
        ),
        ("effort_multiplier: 2", "effort_multiplier: 1.0e+308", "assumptions.0: Value error, active service"),
        ("effort_multiplier: 2", '"\\e[2J": 2', "assumptions.0.\\x1b[2J: Extra inputs"),
        ("effort_multiplier: 2", "effort_multiplier: !!bool maybe", "not valid YAML"),
        (
            "effort_multiplier: 2",
            "effort_multiplier: !!timestamp {=: 2020-01-01}",
            "line 5: a !!timestamp must be a single value",
        ),
        ("effort_multiplier: 2", "effort: 2", "assumptions.0.effort: Extra inputs are not permitted"),
        ("effort_multiplier: 2", "effort_multiplier: 1e2", "effort_multiplier: write 100.0 without quotes; YAML reads"),
        ("effort_multiplier: 2", "effort_multiplier: 1e20", "effort_multiplier: write 1.0e+20 without quotes"),
        ("effort_multiplier: 2", "effort_multiplier: 1e999", "effort_multiplier: Input should be a valid number"),
        ("effort_multiplier: 2", "loops: {max_review_visits: '5'}", "max_review_visits: write 5 without quotes"),
        # A float would round it, and the advice would change the value.
        ("effort_multiplier: 2", "loops: {max_review_visits: '9007199254740993'}", "write 9007199254740993 without"),
        ("effort_multiplier: 2", "loops: {max_review_visits: '9007199254740993.0'}", "Input should be a valid integer"),
        ("effort_multiplier: 2", "loops: {max_review_visits: 2e2}", "max_review_visits: write 200 without quotes"),
        ("effort_multiplier: 2", "loops: {max_review_visits: 1e23}", "max_review_visits: Input should be a valid int"),
        ("effort_multiplier: 2", "loops: {max_review_visits: 5e-1}", "max_review_visits: Input should be a valid int"),
        ("effort_multiplier: 2", "loops: {max_review_visits: 10001}", "Input should be less than or equal to 10000"),
        ("effort_multiplier: 2", "loops: {max_verification_attempts: 10001}", "less than or equal to 10000"),
        (
            "assumptions:",
            "assumptions: []\nassumptions:",
            "the key assumptions is set on line 2 and again on line 3; join them or delete one",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, effort_factor: 2, effort_factor: 3}]",
            "the key effort_factor is set on line 5 and again on line 5",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, effort_factor: 2}, {origin: ai, first_change_probability: 1}]",
            "assumptions.0: Value error, origin overrides must name each origin at most once",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: bot}]",
            "assumptions.0.origin_overrides.0.origin: Input should be 'human', 'ai', 'non_ai_automation' or 'unknown'",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, repeat_change_probability: 1.1}]",
            "assumptions.0.origin_overrides.0.repeat_change_probability: Input should be less than or equal to 1",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, first_change_probability: .nan}]",
            "assumptions.0.origin_overrides.0.first_change_probability: Input should be",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, repeat_change_probability: }]",
            "assumptions.0.origin_overrides.0.repeat_change_probability: Value error, leave the field out",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, effort_factor: 0}]",
            "assumptions.0.origin_overrides.0.effort_factor: Input should be greater than 0",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai, effort_factor: .inf}]",
            "assumptions.0.origin_overrides.0.effort_factor: Input should be a finite number",
        ),
        (
            "effort_multiplier: 2",
            "origin_overrides: [{origin: ai}, {origin: unknown, effort_factor: 1.0e+308}]",
            "assumptions.0: Value error, effort_factor of origin unknown: active service",
        ),
        ("name: high", "name: low", "assumption names must be unique"),
        ("schema_version: 1", "schema_version: 2", "schema_version must be 1"),
        ("assumptions:", "assumptions: [", "not valid YAML"),
        (None, None, "cannot read the file"),
    ],
)
def test_invalid_assumptions_name_the_cause_and_write_nothing(
    tmp_path: Path, old: str | None, new: str | None, message: str
) -> None:
    text = """schema_version: 1
assumptions:
  - name: high
    active_service: {kind: constant, seconds: 10}
    effort_multiplier: 2
  - name: low
    active_service: {kind: constant, seconds: 10}
"""
    args = simulate_args(tmp_path, tmp_path / "new" / "out", text.replace(old, new) if old and new else text)
    if old is None:
        (tmp_path / "assumptions.yaml").unlink()
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2, result.output
    assert "Cannot simulate: invalid configuration assumptions.yaml: " in result.output
    assert message in result.output
    assert not (tmp_path / "new").exists()


def test_artifacts_written_by_v0_1_1_still_load(tmp_path: Path) -> None:
    """Guard the compatibility rule in docs/artifacts.md; never regenerate this fixture."""
    frozen = json.loads((Path(__file__).parent / "fixtures" / "bundle-v0.1.1.json").read_text())
    args = simulate_args(tmp_path, tmp_path / "out")
    for name, content in frozen.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    simulated = CliRunner().invoke(app, args)
    assert simulated.exit_code == 0, simulated.output
    assert simulated.stdout == f"Experiment: {tmp_path / 'out' / 'report.md'}\n"  # nothing to notice
    (tmp_path / "out" / "notes.txt").write_text("keep", encoding="utf-8")
    refused = CliRunner().invoke(app, [*args, "--overwrite"])
    assert refused.exit_code == 2 and "Cannot simulate: output directory holds" in refused.output
    assert "'notes.txt'; choose another directory" in refused.output
    assert (tmp_path / "out" / "notes.txt").read_text() == "keep"
    # The model version is unchanged, so every measurement v0.1.1 saved must come out the same.
    before, after = (
        {(row["scenario"], row["metric"]): row["summary"] for row in json.loads(text)["rows"]}
        for text in (frozen["summary.json"], (tmp_path / "out" / "summary.json").read_text())
    )
    assert before["baseline", "all_work.merges"]["median"]["value"] > 0
    assert {key: after[key] for key in before} == before
    # Without new inputs, the resolved inputs and model card keep the bytes v0.1.1 wrote.
    released, current = (
        json.loads(text)["content_hashes"]
        for text in (frozen["manifest.json"], (tmp_path / "out" / "manifest.json").read_text())
    )
    for name in ("resolved-scenarios.json", "model-card.json"):
        assert current[name] == released[name]
    reported = CliRunner().invoke(
        app,
        ["report", "--results", str(tmp_path), "--validation", str(tmp_path / "validation.json")]
        + ["--out", str(tmp_path / "report.md")],
    )
    assert reported.exit_code == 0, reported.output
    report = (tmp_path / "report.md").read_text().replace("&#95;", "_")
    assert "| base | additive | 2 | 2 | 0 |" in report and "No review is bypassed" not in report
    # v0.1.1 did not measure the first decision, so the report says so instead of showing a zero.
    assert "| base | additive | all_work | First reviews: ready to decision | null (not_recorded) |" in report
    start = next(
        line for line in report.splitlines() if "| base | additive | all_work | First reviews: ready to review" in line
    )
    assert before["additive", "all_work.first_review_median"]["defined"] == 2
    assert f"| {before['additive', 'all_work.first_review_median']['median']['value']:.6g} [" in start
    missing = "null (not_recorded)"
    waits, used = (
        "{median[value]:.6g} [{low[value]:.6g}, {high[value]:.6g}]".format(**before["additive", f"all_work.{name}"])
        for name in ("queue_wait_seconds", "review_utilization")
    )
    assert f"| base | additive | {waits} | {missing} | {used} | {missing} | {missing} | {missing} |" in report
    ratio = next(line for line in report.splitlines() if "| base | additive | base / baseline |" in line)
    assert ratio.endswith(f" | {missing} | {missing} | not_recorded: 2 |")
    assert "Overrides by origin" not in report
    assert "### Merge queue" not in report and "Trunk breakage" not in report


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ("active_service: {kind: lognormal, median_seconds: 900, sigma: 100000}", "active service"),
        (
            "active_service: {kind: constant, seconds: 9}\n"
            "    abandonment: {probability: 1, elapsed_seconds: [5.0e-324]}",
            "abandonment_deadline must be after readiness",
        ),
        (
            "active_service: {kind: lognormal, median_seconds: 1, sigma: 1}\n"
            "    origin_overrides: [{origin: human, effort_factor: 1.7e+308}]",
            "effort_factor of origin human: active service",
        ),
        # The multiplier is the cause here, so no origin is named.
        (
            "active_service: {kind: lognormal, median_seconds: 1, sigma: 1}\n    effort_multiplier: 1.7e+308",
            "active service",
        ),
    ],
)
def test_values_that_fail_during_the_run_name_their_assumption_set(tmp_path: Path, fields: str, message: str) -> None:
    text = f"schema_version: 1\nassumptions:\n  - name: wild\n    {fields}\n"
    result = CliRunner().invoke(app, simulate_args(tmp_path, tmp_path / "out", text))
    assert result.exit_code == 2, result.output
    assert f"Cannot simulate: assumptions.yaml: assumption set 'wild': {message}" in result.output
    assert not (tmp_path / "out").exists()


def test_a_single_declared_set_is_not_presented_as_sensitivity(tmp_path: Path) -> None:
    text = """schema_version: 1
assumptions:
  - name: solo
    active_service: {kind: constant, seconds: 10}
"""
    result = CliRunner().invoke(app, simulate_args(tmp_path, tmp_path / "out", text))
    assert result.exit_code == 0, result.output
    assert "Only the solo assumption set was run." in (tmp_path / "out" / "report.md").read_text()


COMPARED_SETS = """schema_version: 1
assumptions:
  - name: quick
    active_service: {kind: lognormal, median_seconds: 600, sigma: 0.8}
    loops: {author_response_seconds: 60, first_change_probability: 0.5}
  - name: slow
    active_service: {kind: lognormal, median_seconds: 600, sigma: 0.8}
    loops: {author_response_seconds: 60, first_change_probability: 0.5}
    effort_multiplier: 3
"""


def compare_args(tmp_path: Path, out: Path, comparisons: str, assumptions: str | None = COMPARED_SETS) -> list[str]:
    """Return simulate arguments for added demand with and without bypassed review."""
    args = simulate_args(tmp_path, out, assumptions)
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        path.read_text().replace("replications: 2", "replications: 5").replace("fraction: 0.5", "fraction: 2")
        + """  - name: additive-bypass
    demand: {kind: additive_ai, fraction: 2}
    bypass: {eligible_fraction: 0.5, audit_fraction: 0}
"""
        + comparisons
    )
    return args


def test_declared_comparisons_pair_replications_across_scenarios_and_sets(tmp_path: Path) -> None:
    declared = [
        (("quick", "additive-bypass"), ("quick", "additive")),
        (("quick", "baseline"), ("quick", "additive")),
        (("slow", "additive"), ("quick", "additive")),
        (("slow", "additive-bypass"), ("slow", "additive")),
    ]
    bundles = []
    for index, order in enumerate((declared, declared[::-1])):
        text = "comparisons:\n" + "".join(
            f"  - run: {{assumption: {a}, scenario: {s}}}\n"
            f"    compared_with: {{assumption: {other_a}, scenario: {other_s}}}\n"
            for (a, s), (other_a, other_s) in order
        )
        out = tmp_path / f"out-{index}"
        result = CliRunner().invoke(app, compare_args(tmp_path, out, text))
        assert result.exit_code == 0, result.output
        bundles.append({path.name: path.read_bytes() for path in out.iterdir()})
    assert bundles[0] == bundles[1]

    resolved = json.loads(bundles[0]["resolved-scenarios.json"])["experiment"]["comparisons"]
    assert [
        tuple((pair[side]["assumption"], pair[side]["scenario"]) for side in ("run", "compared_with"))
        for pair in resolved
    ] == declared

    # Recompute each delta from the saved runs instead of from the saved comparison.
    runs: dict[tuple[str, str, int], dict[str, float | dict[str, float]]] = {}
    for row in map(json.loads, bundles[0]["replications.jsonl"].splitlines()):
        runs[row["assumption"], row["scenario"], row["replication"]] = row["result"]["metrics"]["all_work"]
        runs[row["assumption"], "baseline", row["replication"]] = row["baseline"]["metrics"]["all_work"]

    def measured(run: tuple[str, str], replication: int, name: str) -> float | None:
        value = runs[(*run, replication)][name]
        return value["value"] if isinstance(value, dict) else value

    saved = [json.loads(line) for line in bundles[0]["paired-deltas.jsonl"].splitlines()]
    assert len(saved) == 4 * 5
    for run, other in declared:
        rows = [
            row
            for row in saved
            if (row["assumption"], row["scenario"]) == run
            and (row["compared_with"]["assumption"], row["compared_with"]["scenario"]) == other
        ]
        assert [row["replication"] for row in rows] == list(range(5))
        assert {row["measure"] for row in rows} == {"all_work.merges"}
        for name in (
            "merges",
            "arrivals",
            "wip_end",
            "queue_time_average",
            "first_review_median",
            "ready_to_merge_median",
            "review_utilization",
        ):
            deltas = [
                row["absolute"] if name == "merges" else row["other_measures"][f"all_work.{name}"] for row in rows
            ]
            for row, delta in zip(rows, deltas, strict=True):
                first, second = (measured(side, row["replication"], name) for side in (run, other))
                assert delta["value"] == (None if first is None or second is None else first - second)
        for row in rows:
            merges = measured(other, row["replication"], "merges")
            assert row["relative"]["value"] == (row["absolute"]["value"] / merges if merges else None)
        waits = {row["other_measures"]["all_work.ready_to_merge_median"]["value"] for row in rows}
        assert len(waits) > 2  # replications differ, so pairing the wrong ones would show

    comparisons = json.loads(bundles[0]["summary.json"])["comparisons"]
    assert [
        (
            (pair["assumption"], pair["scenario"]),
            (pair["compared_with"]["assumption"], pair["compared_with"]["scenario"]),
        )
        for pair in comparisons
    ] == declared
    across = comparisons[2]
    assert across["other_measures"]["all_work.arrivals"]["median"]["value"] == 0  # shared proposals
    assert across["other_measures"]["all_work.ready_to_merge_median"]["median"]["value"] > 0

    validation_path = tmp_path / "validation.json"
    validation_path.write_text(validation("c" * 64).model_dump_json(), encoding="utf-8")
    reported = CliRunner().invoke(
        app,
        ["report", "--results", str(tmp_path / "out-0"), "--validation", str(validation_path)]
        + ["--out", str(tmp_path / "report.md")],
    )
    assert reported.exit_code == 0, reported.output
    report = (tmp_path / "report.md").read_text()
    assert "| slow | additive | quick / additive | all&#95;work.ready&#95;to&#95;merge&#95;median (seconds) |" in (
        report.replace("&#46;", ".")
    )
    assert "Only the declared comparisons are shown." in report
    assert "merge&#95;queue" not in report  # without a queue, its measures would only repeat why they are missing


CUT = "u" * 49 + "…" + "u" * 29


@pytest.mark.parametrize(
    ("run", "other", "message"),
    [
        (f"{{assumption: q{'u' * 99}, scenario: additive}}", None, f"names unknown assumption set 'q{CUT}'"),
        (None, f"{{assumption: quick, scenario: m{'u' * 99}}}", f"names unknown scenario 'm{CUT}'"),
        ("{assumption: quick, scenario: baseline}", None, "compares ('quick', 'baseline') with itself"),
    ],
)
def test_invalid_comparisons_name_the_cause_and_write_nothing(
    tmp_path: Path, run: str | None, other: str | None, message: str
) -> None:
    text = f"""comparisons:
  - run: {run or "{assumption: quick, scenario: additive}"}
    compared_with: {other or "{assumption: quick, scenario: baseline}"}
"""
    result = CliRunner().invoke(app, compare_args(tmp_path, tmp_path / "new" / "out", text))
    assert result.exit_code == 2, result.output
    assert result.output.startswith("Cannot simulate: scenarios.yaml: comparison ")
    assert message in result.output
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("comparisons: []\n", "comparisons: Tuple should have at least 1 item"),
        (
            "comparisons:\n" + "  - run: {assumption: base, scenario: additive}\n"
            "    compared_with: {assumption: base, scenario: baseline}\n" * 2,
            "('base', 'additive') with ('base', 'baseline') is declared more than once",
        ),
    ],
)
def test_comparison_list_must_be_nonempty_and_unique(tmp_path: Path, text: str, message: str) -> None:
    result = CliRunner().invoke(app, compare_args(tmp_path, tmp_path / "out", text, None))
    assert result.exit_code == 2, result.output
    assert message in result.output
    assert not (tmp_path / "out").exists()


QUEUES = """  - name: no-queue
    bypass: &bypass {eligible_fraction: 1, audit_fraction: 0}
  - name: one
    bypass: *bypass
    merge_queue: &queue {build_seconds: [600], basis: {build_seconds: proxy}}
  - name: three
    bypass: *bypass
    merge_queue: {<<: *queue, max_group_size: 3, isolation: bisect}
  - name: parallel
    bypass: *bypass
    merge_queue: {<<: *queue, build_seconds: [600, 600], max_concurrent_builds: 3}
  - name: stuck
    bypass: *bypass
    merge_queue:
      build_seconds: [90000, 100000]
      max_group_size: 4
      min_group_size: 2
      max_wait_seconds: 5
      member_failure_probability: 0.1
      merge_conflict_probability: 0.2
      flake_probability: 0.3
      max_build_attempts: 4
      max_queue_attempts: 50
      max_builds: 60
comparisons:
  - {run: {assumption: base, scenario: one}, compared_with: {assumption: base, scenario: no-queue}}
  - {run: {assumption: base, scenario: stuck}, compared_with: {assumption: base, scenario: no-queue}}
  - {run: {assumption: base, scenario: three}, compared_with: {assumption: base, scenario: one}}
"""


def queue_args(tmp_path: Path, out: Path, scenarios: str) -> list[str]:
    """Return simulate arguments for three pull requests that are ready at the same moment, as in the spec's example."""
    args = simulate_args(tmp_path, out)
    (week,) = model().arrival_templates
    write_model(
        tmp_path / "model.json", replace(model(), arrival_templates=(replace(week, arrivals=week.arrivals * 3),))
    )
    path = tmp_path / "scenarios.yaml"
    path.write_text(path.read_text().split("scenarios:")[0] + "scenarios:\n" + scenarios)
    return args


def test_merge_queue_scenarios_save_and_report_the_example_of_the_spec(tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = queue_args(tmp_path, out, QUEUES)
    path = tmp_path / "scenarios.yaml"
    path.write_text(path.read_text().replace("replications: 2", "replications: 2\n  trace_replications: [0]"))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"]): row for row in summary["rows"]}

    def median(scenario: str, metric: str) -> float | None:
        value = rows[scenario, metric]["summary"]["median"]["value"]
        assert value is None or isinstance(value, float)
        return value

    # Merges at 600, 1200 and 1800 with one entry per group, and all at 600 with one group or three builds at once.
    names = ("no-queue", "one", "three", "parallel")
    assert [median(name, "all_work.ready_to_merge_median") for name in names] == [0, 1200, 600, 600]
    assert [median(name, "merge_queue.enqueue_to_merge_median") for name in names] == [None, 1200, 600, 600]
    assert [median(name, "merge_queue.builds_per_merge") for name in names] == [None, 1, pytest.approx(1 / 3), 1]
    assert [median(name, "merge_queue.build_concurrency_utilization") for name in names[1:]] == [
        pytest.approx(seconds / 86400) for seconds in (1800, 600, 600)
    ]
    for scenario in ("baseline", "no-queue"):
        queue_rows = [row for (name, metric), row in rows.items() if name == scenario and "merge_queue." in metric]
        assert len(queue_rows) == 24
        assert all(row["undefined_reasons"] == {"no_merge_queue": 2} for row in queue_rows)

    pairs = {(pair["scenario"], pair["compared_with"]["scenario"]): pair for pair in summary["comparisons"]}
    batched = pairs["three", "one"]["other_measures"]
    assert batched["merge_queue.enqueue_to_merge_median"]["median"]["value"] == -600
    assert batched["merge_queue.builds_per_merge"]["median"]["value"] == pytest.approx(-2 / 3)
    assert batched["all_work.verification_attempts_per_merge"]["median"]["value"] == 0
    # A pair with only one queue says so, also when that queue merges nothing.
    for scenario in ("one", "stuck"):
        undefined = pairs[scenario, "no-queue"]["undefined_reasons"]
        assert undefined["merge_queue.enqueue_to_merge_median"] == {"no_merge_queue": 2}
        assert undefined["merge_queue.builds_per_merge"] == {"no_merge_queue": 2}
    assert rows["stuck", "merge_queue.builds_per_merge"]["undefined_reasons"] == {"no_merges": 2}

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    assert "merge_queue" not in resolved[0]
    assert resolved[2]["merge_queue"] == {
        "build_seconds": [600],
        "max_group_size": 3,
        "min_group_size": 1,
        "max_wait_seconds": 0,
        "max_concurrent_builds": 1,
        "member_failure_probability": 0,
        "merge_conflict_probability": 0,
        "isolation": "bisect",
        "flake_probability": 0,
        "max_build_attempts": 3,
        "max_queue_attempts": 100,
        "max_builds": 100,
    }
    provenance = json.loads((out / "model-card.json").read_text())["merge_queue_provenance"]
    assert resolved[4]["merge_queue"] == {
        "build_seconds": [90000, 100000],
        "max_group_size": 4,
        "min_group_size": 2,
        "max_wait_seconds": 5,
        "max_concurrent_builds": 1,
        "member_failure_probability": 0.1,
        "merge_conflict_probability": 0.2,
        "isolation": "oracle_isolation",
        "flake_probability": 0.3,
        "max_build_attempts": 4,
        "max_queue_attempts": 50,
        "max_builds": 60,
    }
    assert set(provenance) == {"one", "three", "parallel", "stuck"}
    assert set(provenance["three"]) == set(resolved[2]["merge_queue"])
    assert provenance["three"]["build_seconds"] == {"basis": "proxy", "source": "scenario_file"}
    assert provenance["three"]["max_group_size"] == {"basis": "assumed", "source": "scenario_file"}
    assert provenance["one"]["max_group_size"] == {"basis": "assumed", "source": "default"}

    traces = {row["scenario"]: row["diagnostics"] for row in map(json.loads, (out / "traces.jsonl").open())}
    assert [len(build["members"]) for build in traces["three"][1]["merge_queue"]["builds"]] == [3]
    assert "merge_queue" not in traces["three"][0] and "merge_queue" not in traces["no-queue"][1]

    report = html.unescape((out / "report.md").read_text())
    # Each table that shows runs with and without a queue carries the limitation.
    sections = {part.splitlines()[0].split(" \u2014 ")[0]: part for part in re.split(r"\n##+ ", report)}
    for heading in (
        "Scenario comparison",
        "Review clocks and open work",
        "Work balance and reviewer service",
        "Merge queue",
        "Uncertainty and robustness",
        "Merge difference per added arrival",
    ):
        assert "Trunk breakage is not modeled, with or without a merge queue." in sections[heading], heading
        assert "leave out its main benefit and are not a net result." in sections[heading], heading
    clocks = sections["Review clocks and open work"]
    assert "the coordination delay comes before a pull request enters that queue" in clocks
    assert "- trunk_breakage_not_modeled" in sections["Assumptions and data coverage"]
    assert " loss" not in report
    assert "| one | oracle_isolation (optimistic bound) | 1 | 1 | constant |" in report
    assert "| three | bisect | 3 | 1 | constant |" in report
    assert "| parallel | oracle_isolation (optimistic bound) | 1 | 3 | constant |" in report
    assert report.count("cover the review queue, not the merge queue") == 3
    assert "| stuck | oracle_isolation (optimistic bound) | 4 | 1 | vary |" in report
    assert "Build durations vary in stuck." in report
    assert "one paired run can favor either size by chance" in report
    assert "null [null, null]; undefined in 2 of 2 (no_merges: 2)" in report
    assert "not runner utilization" in report
    assert "some scenarios add a merge queue" in sections["Interpretation"]
    assert "oracle_isolation (optimistic bound) in one, parallel, stuck; bisect in three. " in report
    assert "| base | no-queue |" not in sections["Merge queue"]


def test_a_queue_for_added_demand_is_compared_with_that_demand(tmp_path: Path) -> None:
    text = """  - name: load
    demand: &load {kind: additive_ai, fraction: 1}
  - name: queue
    merge_queue: &queue {build_seconds: [600]}
  - name: queue-load
    demand: *load
    merge_queue: *queue
  - name: larger
    merge_queue: {<<: *queue, max_group_size: 2}
comparisons:
  - {run: {assumption: base, scenario: queue-load}, compared_with: {assumption: base, scenario: load}}
  - {run: {assumption: base, scenario: queue-load}, compared_with: {assumption: base, scenario: queue}}
  - {run: {assumption: base, scenario: queue-load}, compared_with: {assumption: base, scenario: baseline}}
  - {run: {assumption: base, scenario: queue-load}, compared_with: {assumption: base, scenario: larger}}
"""
    result = CliRunner().invoke(app, queue_args(tmp_path, tmp_path / "out", text))
    assert result.exit_code == 0, result.output
    pairs = {
        pair["compared_with"]["scenario"]: pair
        for pair in json.loads((tmp_path / "out" / "summary.json").read_text())["comparisons"]
    }
    assert pairs["load"]["other_measures"]["all_work.arrivals"]["median"]["value"] == 0
    # Three more pull requests all merge, but only a pair with the same queue differs in demand alone.
    assert pairs["queue"]["merges_per_added_arrival"]["median"]["value"] == 1
    for other in ("baseline", "larger"):
        assert pairs[other]["undefined_reasons"]["merges_per_added_arrival"] == {"unmatched_runs": 2}


@pytest.mark.parametrize(
    ("policy", "message"),
    [
        ("{}", "merge_queue.build_seconds: Field required"),
        ("{build_seconds: 600}", "merge_queue.build_seconds: Value error, must be a list of seconds, such as [600]"),
        ("{build_seconds: [600, -1]}", "merge_queue.build_seconds.1: Input should be greater than or equal to 0"),
        ("{build_seconds: [1], min_group_size: 2}", "min_group_size must not exceed max_group_size, which is 1"),
        ("{build_seconds: [1], max_concurrent_builds: yes}", "max_concurrent_builds: Input should be a valid integer"),
        ("{build_seconds: [1], flake_probability: 1.1}", "flake_probability: Input should be less than or equal to 1"),
        ("{build_seconds: [1], max_builds: 0}", "max_builds: Input should be greater"),
        *(
            (
                f"{{build_seconds: [1], {name}: 10001}}",
                f"merge_queue.{name}: Input should be less than or equal to 10000",
            )
            for name in ("max_build_attempts", "max_queue_attempts", "max_builds")
        ),
        ("", "merge_queue: Value error, is empty; declare the merge queue, or leave the key merge_queue out"),
        ("{build_seconds: [1], isolation: guess}", "isolation: Input should be 'oracle_isolation' or 'bisect'"),
        (
            "{build_seconds: [1], basis: {builds: proxy}}",
            "merge_queue.basis.builds: Input should be 'build_seconds'",
        ),
        (
            "{build_seconds: [1], basis: {max_group_size: observed}}",
            "basis names max_group_size, which this merge_queue does not set",
        ),
        (
            "{build_seconds: [1], basis: {max_builds: guess}}",
            "merge_queue.basis.max_builds: Input should be 'observed'",
        ),
    ],
)
def test_invalid_queue_values_name_their_field_and_what_is_allowed(tmp_path: Path, policy: str, message: str) -> None:
    text = f"  - {{name: queued, merge_queue: {policy}}}\n"
    result = CliRunner().invoke(app, queue_args(tmp_path, tmp_path / "out", text))
    assert result.exit_code == 2, result.output
    assert "invalid configuration scenarios.yaml: scenarios.0.merge_queue" in result.output
    assert message in result.output
    assert not (tmp_path / "out").exists()


BATCH_SETS = """schema_version: 1
assumptions:
  - name: base
    active_service: {kind: constant, seconds: 300}
    loops: {verification_seconds: 600}
"""
SINGLE = """
      policy: short_lived_pull_request
      packaging: {rule: one_increment_per_batch}
      gate: direct_verification
      review: blocking_review
"""
DEPLOY = (
    "trigger: per_integration, duration_seconds: [600], increment_failure_probability: 0, flake_probability: 0, "
    "max_run_attempts: 1, fix_forward_seconds: 0"
)
BATCHES = f"""  - name: short
    integration: &short{SINGLE}
  - name: capped
    integration:
      <<: *short
      packaging: {{rule: bounded, batch_sizes: [5, 9], max_batch_size: 1, batch_age_seconds: [90, 100],
        max_batch_age_seconds: 80}}
  - name: long
    integration: &long
      <<: *short
      policy: long_lived_pull_request
      packaging: &packaging
        rule: bounded
        batch_sizes: [3]
        max_batch_size: 4
        batch_age_seconds: [10000]
        max_batch_age_seconds: 20000
        cadence_seconds: 100000000
        basis: {{batch_sizes: proxy}}
"""


def batch_args(
    tmp_path: Path, out: Path, scenarios: str, assumptions: str = BATCH_SETS, seconds: tuple[int, ...] = ()
) -> list[str]:
    """Return simulate arguments with work ready at these seconds of the run, whose window starts at 86400."""
    args = simulate_args(tmp_path, out, assumptions)
    (week,) = model().arrival_templates
    arrivals = tuple(replace(week.arrivals[0], offset=timedelta(seconds=at)) for at in seconds or (90_000,))
    write_model(tmp_path / "model.json", replace(model(), arrival_templates=(replace(week, arrivals=arrivals),)))
    path = tmp_path / "scenarios.yaml"
    all_day = '{name: monday, weekday: 0, start: "00:00:00", end: "23:59:59"}'
    path.write_text(
        path.read_text()
        .split("scenarios:")[0]
        .replace('end: "02:00:00"', 'end: "23:59:59"')
        .replace("      windows:\n", f"      windows:\n        - {all_day}\n")
        .replace("replications: 2", "replications: 2\n  trace_replications: [1]")
        + "scenarios:\n"
        + scenarios
    )
    return args


def test_integration_policies_save_and_report_the_same_work_in_different_batches(tmp_path: Path) -> None:
    out = tmp_path / "out"
    declared = """comparisons:
  - {run: {assumption: base, scenario: long}, compared_with: {assumption: base, scenario: short}}
  - {run: {assumption: base, scenario: long}, compared_with: {assumption: base, scenario: baseline}}
"""
    # Alone, each increment integrates after 900 seconds. The first two do so before the window starts at 86400.
    ready = (83_400, 85_400, 87_400, 88_400, 172_300)
    result = CliRunner().invoke(app, batch_args(tmp_path, out, BATCHES + declared, seconds=ready))
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"]): row for row in summary["rows"]}

    def medians(scenario: str, *names: str) -> list[float | None]:
        return [rows[scenario, f"integration.{name}"]["summary"]["median"]["value"] for name in names]

    balance = (
        *("open_increments_start", "ready_increments", "integrated_increments", "abandoned_increments"),
        *("open_increments_end", "ready_to_integration_median", "ready_to_integration_p95"),
    )
    batches = (
        *("integrated_batches", "batch_size_median", "batch_age_median", "branch_lifetime_median"),
        "open_batches_end",
    )
    # A sampled size or age above its maximum is lowered, so `capped` holds one increment per batch.
    for scenario in ("baseline", "short", "capped"):
        assert medians(scenario, *balance) == [0, 3, 2, 0, 1, 900, 900], scenario
    for scenario in ("short", "capped"):
        assert medians(scenario, *batches) == [2, 1, 0, 900, 1], scenario
    # The first batch closes with its third increment at 87400 and integrates at 88900. The next one closes at its
    # age of 10000 seconds with one increment and integrates at 99300. The last one is still open at the end.
    # Ready to integration takes 5500, 3500, 1500 and 10900 seconds.
    assert medians("long", *balance) == [2, 3, 4, 0, 1, 4500, pytest.approx(10_090)]
    assert medians("long", *batches) == [2, 2, 7000, 8200, 1]
    assert medians("long", "batch_size_p95", "batch_age_p95", "branch_lifetime_p95") == pytest.approx(
        [2.9, 9700, 10_630]
    )
    # A measure that a run does not have says why, and is never a zero.
    assert rows["baseline", "integration.branch_lifetime_median"]["undefined_reasons"] == {"no_integration_policy": 2}
    for metric in ("all_work.merges", "new_ready.arrivals", "all_work.backlog_exceeded", "all_work.merged.total"):
        assert rows["long", metric]["undefined_reasons"] == {"not_a_pull_request_run": 2}
    assert rows["long", "merge_queue.builds"]["undefined_reasons"] == {"no_merge_queue": 2}
    # Review service in the window: 300 seconds for each of four increments.
    assert rows["long", "review_service.consumed_seconds"]["summary"]["median"]["value"] == 1200
    assert rows["long", "all_work.review_utilization"]["summary"]["median"]["value"] == 1200 / 86_399
    assert {count["scenario"]: count["unit"] for count in summary["replication_counts"]} == {
        "baseline": "pull_request",
        **dict.fromkeys(("short", "capped", "long"), "batch"),
    }
    assert [item["scenario"] for item in summary["integration_policies"]] == ["capped", "long", "short"]
    assert "trunk_breakage_not_modeled" in summary["limitations"]
    # Every review comes first, and nothing deploys.
    assert "post_integration_remediation_not_modeled" not in summary["limitations"]
    assert "rollback_runner_capacity_and_activation_not_modeled" not in summary["limitations"]

    against_pulls, against_short = summary["comparisons"]
    assert against_pulls["compared_with"]["scenario"] == "baseline"
    for pair, reason in ((against_pulls, "different_units"), (against_short, "not_a_pull_request_run")):
        assert pair["absolute"]["defined"] == pair["more_merges"]["trials"] == 0
        assert pair["undefined_reasons"]["all_work.merges"] == {reason: 2}
        deltas = {name: stats["median"]["value"] for name, stats in pair["other_measures"].items()}
        assert deltas["integration.integrated_increments"] == 2
        assert deltas["integration.open_increments_end"] == 0
        assert deltas["integration.ready_to_integration_median"] == 3600
        assert deltas["review_service.consumed_seconds"] == 600
    assert against_short["other_measures"]["integration.branch_lifetime_median"]["median"]["value"] == 7300
    assert against_pulls["undefined_reasons"]["integration.branch_lifetime_median"] == {"no_integration_policy": 2}

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    assert resolved[0]["integration"]["packaging"] == {"rule": "one_increment_per_batch"}
    assert resolved[2]["integration"]["packaging"] == {
        "rule": "bounded",
        "batch_sizes": [3],
        "max_batch_size": 4,
        "batch_age_seconds": [10_000],
        "max_batch_age_seconds": 20_000,
        "cadence_seconds": 100_000_000,
        "basis": dict.fromkeys(
            ("max_batch_size", "batch_age_seconds", "max_batch_age_seconds", "cadence_seconds"), "assumed"
        )
        | {"batch_sizes": "proxy"},
    }
    card = json.loads((out / "model-card.json").read_text())["packaging_provenance"]
    assert set(card) == {"capped", "long"} and "cadence_seconds" not in card["capped"]
    assert card["long"] == resolved[2]["integration"]["packaging"]["basis"]

    (tmp_path / "validation.json").write_text(validation("c" * 64).model_dump_json(), encoding="utf-8")
    # The report needs nothing but the summary and the manifest.
    saved = tmp_path / "saved"
    saved.mkdir()
    for name in ("summary.json", "manifest.json"):
        (saved / name).write_bytes((out / name).read_bytes())
    reported = CliRunner().invoke(
        app,
        ["report", "--results", str(saved), "--validation", str(tmp_path / "validation.json")]
        + ["--out", str(tmp_path / "report.md")],
    )
    assert reported.exit_code == 0, reported.output
    report = html.unescape((tmp_path / "report.md").read_text())
    assert "names for the packaging declared here, and differ in nothing else." in report
    assert (
        "| long | long_lived_pull_request | direct_verification | blocking_review | bounded | 3 (maximum 4) | "
        "10000 (maximum 20000) | 100000000 |"
    ) in report
    assert "| capped | short_lived_pull_request | direct_verification | blocking_review | bounded | 1 (maximum 1) | "
    assert "80 (maximum 80) | none |" in report
    assert "| short | short_lived_pull_request | direct_verification | blocking_review | one increment per batch |" in (
        report
    )
    assert "| base | long | 2 [2, 2] | 3 [3, 3] | 4 [4, 4] | 0 [0, 0] | 1 [1, 1] | 4500 [4500, 4500] |" in report
    assert "| base | baseline | 0 [0, 0] | 3 [3, 3] | 2 [2, 2] | 0 [0, 0] | 1 [1, 1] | 900 [900, 900] |" in report
    assert "(increments) | 2 [2, 2]; 2/2 defined | - |" in report
    assert (
        "| base | long | base / baseline | integration.branch_lifetime_median (seconds) | no value; 0/2 defined |"
        in report
    )
    assert "It is neither a deployment nor a release." in report
    assert not re.search(r"deploys|deployed|released", report)
    # Before every table of these runs, the report says that trunk breakage is missing.
    assert report.count("Trunk breakage is not modeled: a batch") == 3
    # Tables of pull requests leave these runs out instead of filling them with nulls.
    assert "| base | long | all_work" not in report and "not_a_pull_request_run" not in report


REVIEWS = f"""  - name: blocking
    integration: &single{SINGLE}
  - name: continuous
    integration: &continuous {{<<: *single, policy: direct_to_trunk, review: continuous_post_integration_review}}
  - name: nobody
    absences: &away [{{reviewer: reviewer, absences: [{{start: 2026-09-07T00:00:00, end: 2026-09-09T00:00:00}}]}}]
    integration: *continuous
  - name: bypass
    bypass: {{eligible_fraction: 1, audit_fraction: 0}}
    integration: {{<<: *single, policy: direct_to_trunk}}
  - name: audited
    bypass: {{eligible_fraction: 1, audit_fraction: 1}}
    integration: *single
  - name: stuck
    absences: *away
    integration: *single
comparisons:
  - {{run: {{assumption: base, scenario: continuous}}, compared_with: {{assumption: base, scenario: blocking}}}}
  - {{run: {{assumption: base, scenario: bypass}}, compared_with: {{assumption: base, scenario: baseline}}}}
  - {{run: {{assumption: base, scenario: stuck}}, compared_with: {{assumption: base, scenario: bypass}}}}
"""


def test_review_after_integration_and_bypass_are_saved_and_reported(tmp_path: Path) -> None:
    out = tmp_path / "out"
    sets = BATCH_SETS.replace("verification_seconds: 600", "verification_seconds: 600, first_change_probability: 1")
    # Verification takes 600 seconds and a review 300. The window is 86400-172800, and duty ends at 172799.
    # The first item is created at 86000, before the window, and reviewed until 86300. The second is created at
    # 86200, waits 100 seconds and completes at 86601, because duty pauses for a second at midnight. The last is
    # created at 172600 and never completes.
    ready = (85_400, 85_600, 90_000, 172_000)
    result = CliRunner().invoke(app, batch_args(tmp_path, out, REVIEWS, sets, ready))
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"]): row for row in summary["rows"]}

    def medians(scenario: str, group: str, *names: str) -> list[float | None]:
        return [rows[scenario, f"{group}.{name}"]["summary"]["median"]["value"] for name in names]

    items = ("review_debt_start", "created_items", "completed_items", "review_debt_end", "unreviewed_increments_end")
    times = (
        *("started_reviews", "integration_to_review_start_median", "integration_to_review_completion_median"),
        *("reviews_with_findings", "review_debt_age_median", "waiting_items_peak"),
    )
    assert medians("continuous", "post_integration_review", *items) == [1, 2, 2, 1, 1]
    assert medians("continuous", "post_integration_review", *times) == [2, 0, 350.5, 2, 200, 0]
    # Without duty nothing is reviewed. No time is defined, and the debt grows by every item.
    assert medians("nobody", "post_integration_review", *items) == [2, 2, 0, 4, 4]
    assert medians("nobody", "post_integration_review", *times) == [0, None, None, 0, pytest.approx(84_400), 4]
    for name, reason in (
        ("integration_to_review_start_p95", "no_started_reviews"),
        ("integration_to_review_completion_p95", "no_completed_reviews"),
    ):
        assert rows["nobody", f"post_integration_review.{name}"]["undefined_reasons"] == {reason: 2}
    assert rows["nobody", "all_work.review_utilization"]["undefined_reasons"] == {"no_declared_review_capacity": 2}
    # Integration does not depend on the review.
    for scenario in ("continuous", "nobody", "bypass"):
        assert medians(scenario, "integration", "integrated_increments", "ready_to_integration_p95") == [2, 600]
        reasons = rows[scenario, "integration.branch_lifetime_median"]["undefined_reasons"]
        assert reasons == {"no_pull_request_branch": 2}
    assert medians("bypass", "integration", "bypassed_increments") == [2]
    assert medians("audited", "integration", "bypassed_increments") == [0]
    assert medians("bypass", "review_service", "demanded_seconds", "consumed_seconds") == [0, 0]
    assert rows["continuous", "integration.bypassed_increments"]["undefined_reasons"] == {"no_review_bypass": 2}
    # The first review of each batch requests changes, and the second approves. The second review of the first batch
    # and both of the next two complete in the window, and nothing waits in it. Without duty, two batches wait all
    # day, one from 90600 and one for the last 200 seconds.
    reviews = (
        *("blocking_review_queue_peak", "blocking_review_queue_time_average"),
        *("completed_blocking_reviews", "blocking_reviews_requesting_changes"),
    )
    for scenario in ("blocking", "audited"):
        assert medians(scenario, "integration", *reviews) == [0, 0, 5, 2]
    assert medians("baseline", "all_work", "queue_peak", "queue_time_average", "requested_changes") == [0, 0, 2]
    assert medians("stuck", "integration", *reviews) == [4, pytest.approx(255_200 / 86_400), 0, 0]
    for scenario, reason in (
        *(("baseline", "no_integration_policy"), ("bypass", "every_review_bypassed")),
        *(("continuous", "reviewed_after_integration"), ("nobody", "reviewed_after_integration")),
    ):
        assert all(rows[scenario, f"integration.{name}"]["undefined_reasons"] == {reason: 2} for name in reviews)
    # Runs without review after integration have none of its measures, and say so.
    for scenario in ("baseline", "bypass"):
        found = [
            row
            for (name, metric), row in rows.items()
            if name == scenario and metric.startswith("post_integration_review.")
        ]
        assert len(found) == 15
        assert all(row["undefined_reasons"] == {"no_post_integration_review": 2} for row in found)
    assert "post_integration_remediation_not_modeled" in summary["limitations"]
    # Nothing integrates without a reviewer, but the missing branch is the reason that holds for the whole run.
    (stuck,) = (pair for pair in summary["comparisons"] if pair["scenario"] == "stuck")
    assert stuck["undefined_reasons"]["integration.branch_lifetime_median"] == {"no_pull_request_branch": 2}

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    declared = {scenario["name"]: scenario["integration"].get("bypass", "none") for scenario in resolved}
    assert declared == {
        **dict.fromkeys(("blocking", "continuous", "nobody", "stuck"), "none"),
        "bypass": {"eligible_fraction": 1, "audit_fraction": 0},
        "audited": {"eligible_fraction": 1, "audit_fraction": 1},
    }
    traces = {row["scenario"]: row["diagnostics"][1] for row in map(json.loads, (out / "traces.jsonl").open())}
    assert [item["completed_at"] for item in traces["continuous"]["review_items"]] == [86_300, 86_601, 90_900, None]
    assert {len(batch["increments"]) for batch in traces["continuous"]["batches"]} == {1}
    assert "review_items" not in traces["bypass"]
    assert {batch["review_bypassed"] for batch in traces["bypass"]["batches"]} == {True}

    report = html.unescape((out / "report.md").read_text())
    sections = {part.splitlines()[0]: part for part in re.split(r"\n##+ ", report)}
    after = sections["Review after integration"]
    assert "Remediation after a post-integration finding is not modeled" in after
    assert "| base | continuous | 1 [1, 1] | 2 [2, 2] | 2 [2, 2] | 1 [1, 1] | 1 [1, 1] | 200 [200, 200] |" in after
    assert "| base | nobody | 0 [0, 0] | no value (no_started_reviews) |" in after
    assert "Trunk breakage is not modeled" in after
    assert "| base | bypass |" not in after
    assert "need not add up" in after
    policies = sections["Integration policies"]
    assert "| blocking_review, bypass: eligible 1, audited 0 |" in policies
    assert "no human review is scheduled for" in policies
    assert "With the same packaging, review and bypass they give the same results." in policies
    assert "Integrated work can still wait for its review" in policies
    assert "| base | stuck | 2.9537 [2.9537, 2.9537] | 4 [4, 4] | 0 [0, 0] | 0 [0, 0] |" in policies
    assert "| base | audited | 0 [0, 0] | 0 [0, 0] | 5 [5, 5] | 2 [2, 2] |" in policies
    # The table of blocking review leaves out runs without one instead of showing nulls.
    assert "every_review_bypassed" not in policies and "reviewed_after_integration" not in policies
    limits = next(part for name, part in sections.items() if name.startswith("Interpretation"))
    assert "a batch reaches trunk before its one review" in limits
    assert "a batch gets no human review if every increment in it is eligible and none is audited" in limits
    compared = sections["Comparisons with an integration policy"]
    assert "Remediation after a post-integration finding is not modeled" in compared
    # The debt stands beside the deltas, so that faster integration does not read as finished work.
    assert "| base | continuous | 1 [1, 1] | 1 [1, 1] | no value (no_review_bypass) |" in compared
    assert "| base | nobody |" not in compared
    # A pull-request run has no row in that table, whether or not it bypasses reviews.
    assert "A bypass can leave out whole reviews" in compared
    assert "For pull-request runs, see Bypassed merges" in compared
    assert (
        "| Review debt at the end | Unreviewed increments at the end | Increments that bypassed review in the window |"
    ) in compared

    def only(scenario: str) -> str:
        kept = [pair for pair in summary["comparisons"] if pair["scenario"] == scenario]
        (tmp_path / "summary.json").write_text(json.dumps(summary | {"comparisons": kept}))
        return render_report(tmp_path).split("### Comparisons with an integration policy\n")[1].split("\n## ")[0]

    # The text and the table cover only the runs that are compared.
    after_integration, bypassed = only("continuous"), only("stuck")
    assert "Remediation after a post-integration finding is not modeled" in after_integration
    assert "leave out whole reviews" not in after_integration and "Bypassed merges" not in after_integration
    assert "leave out whole reviews" in bypassed and "Remediation after" not in bypassed
    assert "| base | bypass | no value" in bypassed and "| base | stuck | no value" not in bypassed
    assert not re.search(r"deploys|deployed|released|(is|are) safe", report)


LONG_UNSET = "pulls-queue*unset" + "x" * 70
UNSET = f"""  - name: batches*unset
    bypass: &unset {{audit_fraction: 0}}
    integration: &single{SINGLE}
  - name: batches-queue*unset
    bypass: *unset
    integration: &queued {{<<: *single, gate: merge_queue}}
    merge_queue: &queue {{build_seconds: [600]}}
  - name: pulls*unset
    bypass: {{eligible_fraction: null, audit_fraction: 1}}
  - name: {LONG_UNSET}
    bypass: *unset
    merge_queue: *queue
  - name: plain
    demand: null
  - name: pulls-zero
    bypass: &zero {{eligible_fraction: 0, audit_fraction: 0}}
  - name: pulls-tiny
    bypass: {{eligible_fraction: 1.0e-9, audit_fraction: 0}}
  - name: batches-zero
    bypass: *zero
    integration: *single
"""


def test_a_bypass_without_eligible_work_is_named_in_the_output_and_every_report(tmp_path: Path) -> None:
    out, again = tmp_path / "out", tmp_path / "again.md"
    args = batch_args(tmp_path, out, UNSET)
    scenarios = tmp_path / "scenarios.yaml"
    once = scenarios.read_text().replace("replications: 2\n  trace_replications: [1]", "replications: 1")
    scenarios.write_text(once)
    result = CliRunner().invoke(app, ["--json", *args])
    assert result.exit_code == 0, result.output
    _, notice = map(json.loads, result.stdout.splitlines())
    assert (notice["status"], notice["exit_code"]) == ("ok", 0)
    names = "batches*unset", "batches-queue*unset", "pulls*unset", LONG_UNSET
    shown_names = *names[:3], "pulls-queue*unset" + "x" * 33 + "…" + "x" * 29
    assert f"No review is bypassed in {', '.join(map(repr, shown_names))}, because " in notice["message"]
    advice = notice["message"].split(", because ")[1]
    assert "without eligible_fraction" in advice and "set eligible_fraction" in advice

    (tmp_path / "validation.json").write_text(validation("e" * 64).model_dump_json())
    args = ["report", "--results", str(out), "--validation", str(tmp_path / "validation.json"), "--out", str(again)]

    def shown() -> str:
        result = CliRunner().invoke(app, [*args, "--overwrite"])
        assert result.exit_code == 0, result.output
        return again.read_text()

    def expected(*names: str) -> str:
        escaped = (name.replace("*", "&#42;").replace("-", "&#45;") for name in names)
        return f"No review is bypassed in {', '.join(escaped)}, because {advice}"

    for report in ((out / "report.md").read_text(), shown()):
        assert report.count(advice) == 1 and expected(*names) in report
    # Only this file has the bypass of a pull-request run; summary.json has the one of a batch run.
    (out / "resolved-scenarios.json").unlink()
    assert expected(*names[:2]) in shown()


PIPELINES = f"""  - name: plain
    integration: &single{SINGLE}
  - name: prompt
    integration: *single
    pipeline: &prompt
      trigger: per_integration
      duration_seconds: [600]
      increment_failure_probability: 0
      flake_probability: 0
      max_run_attempts: 1
      fix_forward_seconds: 1000
      basis: {{duration_seconds: proxy}}
  - name: scheduled
    integration: *single
    pipeline: {{<<: *prompt, trigger: scheduled, cadence_seconds: 43200}}
  - name: weekly
    integration: *single
    pipeline: {{<<: *prompt, trigger: scheduled,
      calendar: {{timezone: Europe/Berlin, times: [{{weekday: 1, at: "02:00:00"}}]}}}}
  - name: failing
    integration: {{<<: *single, policy: direct_to_trunk, review: continuous_post_integration_review}}
    pipeline: &failing {{<<: *prompt, increment_failure_probability: 1}}
  - name: limited
    integration: *single
    pipeline: {{<<: *failing, duration_seconds: [600, 900, 300], max_deployment_attempts: 1}}
comparisons:
  - {{run: {{assumption: base, scenario: plain}}, compared_with: {{assumption: base, scenario: prompt}}}}
  - {{run: {{assumption: base, scenario: scheduled}}, compared_with: {{assumption: base, scenario: prompt}}}}
  - {{run: {{assumption: base, scenario: failing}}, compared_with: {{assumption: base, scenario: plain}}}}
  - {{run: {{assumption: base, scenario: plain}}, compared_with: {{assumption: base, scenario: baseline}}}}
"""


def test_pipelines_deploy_the_same_integrations_at_other_times(tmp_path: Path) -> None:
    out = tmp_path / "out"
    # Each integrates after 600 seconds of verification and 300 of review, at 85800, 86100, 90900 and 172500. The
    # window is 86400-172800.
    args = batch_args(tmp_path, out, PIPELINES, seconds=(84_900, 85_100, 90_000, 171_600))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"].removeprefix("pipeline.")): row for row in summary["rows"]}

    def medians(scenario: str, *names: str) -> list[float | None]:
        return [rows[scenario, name]["summary"]["median"]["value"] for name in names]

    balance = (
        *("undeployed_increments_start", "integration.integrated_increments"),
        *("deployed_increments", "undeployed_increments_end"),
    )
    measures = (
        *("ready_to_deployment_median", "integration_to_deployment_median", "finished_runs", "run_failure_rate"),
        *("increments_per_successful_run", "attempts_per_deployed_increment", "blocked_seconds"),
    )
    # Runs end at 86400, 87000 and 91500, and the last one would end after the horizon.
    assert medians("prompt", *balance) == [2, 2, 3, 1]
    assert medians("prompt", *measures) == [1500, 600, 3, 0, 1, 1, 0]
    # Runs start at 86400 with two increments and at 129600 with one. Nothing starts at the horizon.
    assert medians("scheduled", *balance) == [2, 2, 3, 1]
    assert medians("scheduled", *measures) == [2100, 1200, 2, 0, 1.5, 1, 0]
    # Tuesday 02:00 in Berlin is midnight UTC, the start of the window.
    assert medians("weekly", *balance) == [2, 2, 2, 2]
    # Reviews come after integration, so the first run starts at 85500. Every run fails after 600 seconds and blocks
    # 1000. Runs 2 to 55 end in the window. The first delay leaves 700 blocked seconds, 53 more last in full, and
    # the last 300 seconds belong to another.
    assert medians("failing", *balance) == [2, 2, 0, 4]
    assert medians("failing", *measures) == [None, None, 54, 1, None, None, 54_000]
    assert medians("failing", "increment_failure_runs", "retry_exhausted_runs") == [54, 0]
    for name, reason in (
        ("integration_to_deployment_p95", "no_deployed_increments"),
        ("increments_per_successful_run", "no_successful_runs"),
    ):
        assert rows["failing", name]["undefined_reasons"] == {reason: 2}
    # A run without a pipeline gives a reason and never a zero, and so does one that reached the deployment limit.
    saved = [name for scenario, name in rows if scenario == "plain" and rows[scenario, name]["metric"] != name]
    assert len(saved) == 14
    for name in saved:
        assert rows["plain", name]["undefined_reasons"] == rows["baseline", name]["undefined_reasons"]
        assert rows["plain", name]["undefined_reasons"] == {"no_pipeline": 2}
        assert rows["limited", name]["undefined_reasons"] == {"deployment_limit_reached": 2}
    # No pipeline changes anything else that a run measures.
    others = [name for scenario, name in rows if scenario == "plain" and name not in saved]
    for name in others:
        for scenario in ("prompt", "scheduled", "limited"):
            assert rows[scenario, name]["summary"] == rows["plain", name]["summary"]

    failing, _, _, scheduled = summary["comparisons"]
    deltas = {name: stats["median"]["value"] for name, stats in scheduled["other_measures"].items()}
    assert {name: value for name, value in deltas.items() if name.startswith("pipeline.")} == {
        "pipeline.deployed_increments": 0,
        "pipeline.undeployed_increments_end": 0,
        "pipeline.ready_to_deployment_median": 600,
        "pipeline.integration_to_deployment_median": 600,
        "pipeline.blocked_seconds": 0,
    }
    assert failing["undefined_reasons"]["pipeline.blocked_seconds"] == {"no_pipeline": 2}
    # The missing pipeline holds for the whole run, so it comes before what the other run lacks.
    assert failing["undefined_reasons"]["pipeline.integration_to_deployment_median"] == {"no_pipeline": 2}
    assert "rollback_runner_capacity_and_activation_not_modeled" in summary["limitations"]

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    assert "pipeline" not in resolved[0]["integration"]
    weekly = resolved[3]["integration"]["pipeline"]
    assert weekly["calendar"] == {"timezone": "Europe/Berlin", "times": [{"weekday": 1, "at": "02:00:00"}]}
    card = json.loads((out / "model-card.json").read_text())["pipeline_provenance"]
    assert set(card) == {"prompt", "scheduled", "weekly", "failing", "limited"}
    assert card["weekly"] == {name: basis for name, basis in weekly["basis"].items() if name != "cadence_seconds"}
    assert {name for name, basis in card["weekly"].items() if basis != "assumed"} == {"duration_seconds"}
    assert not {"cadence_seconds", "calendar"} & card["prompt"].keys()
    traces = {row["scenario"]: row["diagnostics"][1] for row in map(json.loads, (out / "traces.jsonl").open())}
    assert "pipeline" not in traces["plain"]
    assert [run["ended_at"] for run in traces["prompt"]["pipeline"]["runs"]] == [86_400, 87_000, 91_500, None]
    # At the deployment limit, the integration is complete and the log of the pipeline is not.
    assert not traces["limited"]["engine_truncated"] and traces["limited"]["pipeline"]["engine_truncated"]
    assert traces["limited"]["batches"] == traces["plain"]["batches"]
    assert [run["outcome"] for run in traces["limited"]["pipeline"]["runs"]] == ["increment_failure"]

    report = html.unescape((out / "report.md").read_text())
    sections = {part.splitlines()[0]: part for part in re.split(r"\n##+ ", report)}
    pipeline = sections["Deployment pipeline"]
    assert "| prompt | per_integration | none | 600 | 0 | 0 | 1 | 1000 | 100 |" in pipeline
    assert "| limited | per_integration | none | 300 to 900 | 1 | 0 | 1 | 1000 | 1 |" in pipeline
    assert "| weekly | scheduled | weekly times: 1, Europe/Berlin | 600 |" in pipeline
    assert "Fix-forward is not modeled as coding effort." in pipeline
    assert "not evidence of a defect. Rollback, runner capacity and feature activation are not modeled." in pipeline
    assert "Deployed work has reached production. That does not mean that users received it." in pipeline
    failed = (
        "| base | failing | 0 of 2 | 2 [2, 2] | 2 [2, 2] | 0 [0, 0] | 4 [4, 4] | no value (no_deployed_increments) |"
    )
    assert failed in pipeline
    assert "undeployed at the end is neither deployed nor failed." in pipeline
    assert "| base | plain |" not in pipeline
    assert "It is neither a deployment nor a release." in sections["Integration policies"]
    assert "| base | limited | 2 of 2 | no value (deployment_limit_reached) | 2 [2, 2] | no value" in pipeline
    assert "| base | prompt | 0 of 2 | 2 [2, 2] |" in pipeline
    compared = sections["Comparisons with an integration policy"]
    assert "base / prompt | pipeline.integration_to_deployment_median (seconds) | 600 [600, 600]; 2/2" in compared
    assert "Counts of runs, the run failure rate" in compared
    # A pair without any pipeline has no rows about one.
    assert "| base | failing | base / plain | pipeline.blocked_seconds (seconds) | no value" in compared
    assert "| base | plain | base / prompt | pipeline.blocked_seconds (seconds) | no value" in compared
    assert "How many depends on the load" in compared
    assert "| base | plain | base / baseline | integration." in compared
    assert "| base | plain | base / baseline | pipeline." not in compared
    limits = next(part for name, part in sections.items() if name.startswith("Interpretation"))
    assert "no rollback, no runner capacity and no feature activation" in limits


OBSERVED = Parameter(
    "pipeline.duration_seconds",
    {"kind": "empirical_elapsed", "seconds": [1200.0], "collection_status": "partial"},
    "elapsed_seconds",
    "derived",
    24,
    "successful attempts only",
    "one environment",
    "none",
    ("feature_set.pipeline",),
    Unavailable(None, "not_estimated"),
)
CALIBRATED = f"""  - name: declared
    integration: &single{SINGLE}
    pipeline: &declared {{{DEPLOY}, basis: {{duration_seconds: proxy}}}}
  - name: observed
    integration: *single
    pipeline: {{<<: *declared, duration_seconds: calibrated, basis: {{trigger: observed}}}}
"""


def test_only_a_scenario_that_asks_for_calibrated_durations_gets_them(tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = batch_args(tmp_path, out, CALIBRATED)
    source = load_model(tmp_path / "model.json").model
    write_model(tmp_path / "model.json", replace(source, parameters=(*source.parameters, OBSERVED)))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    medians = {
        row["scenario"]: row["summary"]["median"]["value"]
        for row in json.loads((out / "summary.json").read_text())["rows"]
        if row["metric"] == "pipeline.integration_to_deployment_median"
    }
    assert medians == {"baseline": None, "declared": 600, "observed": 1200}
    card = json.loads((out / "model-card.json").read_text())
    assert card["pipeline_provenance"]["declared"]["duration_seconds"] == "proxy"
    observed = card["pipeline_provenance"]["observed"]
    assert (observed["duration_seconds"], observed["trigger"], observed["flake_probability"]) == (
        "derived",
        "observed",
        "assumed",
    )
    assert card["calibrated_pipeline_values"] == {
        "observed": {
            "duration_seconds": {
                "model_parameter": "pipeline.duration_seconds",
                "basis": "derived",
                "sample_count": 24,
                "collection_status": "partial",
            }
        }
    }
    # Without a request, the observed durations change nothing and the card names no such value.
    path = tmp_path / "scenarios.yaml"
    path.write_text(path.read_text().split("  - name: observed")[0])
    assert CliRunner().invoke(app, [*args, "--overwrite"]).exit_code == 0
    assert "calibrated_pipeline_values" not in json.loads((out / "model-card.json").read_text())


@pytest.mark.parametrize(
    ("pipeline", "seconds", "message"),
    [
        (None, None, "the model was calibrated before merge-carlo derived pipeline durations"),
        (
            PipelineCalibration(
                "partial", "unavailable", {}, {"duration_seconds": Unavailable(None, "too_few_measured_attempts")}
            ),
            None,
            "the model has none (too_few_measured_attempts)",
        ),
        # An edited reason is not repeated, even if it is printable.
        (
            PipelineCalibration("partial", "partial", {}, {"duration_seconds": Unavailable(None, "All is well.")}),
            None,
            "the model has none (no reason given)",
        ),
        (
            PipelineCalibration("partial", "partial", {}, {"duration_seconds": Unavailable(None, "x" * 81)}),
            None,
            f"the model has none ({'x' * 80})",
        ),
        (None, [], "invalid pipeline.duration_seconds"),
        (None, [60.0, -1.0], "invalid pipeline.duration_seconds"),
    ],
)
def test_a_missing_calibrated_duration_is_refused_and_never_replaced(
    tmp_path: Path, pipeline: PipelineCalibration | None, seconds: list[object] | None, message: str
) -> None:
    out = tmp_path / "out"
    args = batch_args(tmp_path, out, CALIBRATED)
    source = load_model(tmp_path / "model.json").model
    added = () if seconds is None else (replace(OBSERVED, value_specification={"seconds": seconds}),)
    write_model(tmp_path / "model.json", replace(source, parameters=(*source.parameters, *added), pipeline=pipeline))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2
    assert message in result.output
    if seconds is None:
        assert "scenario 'observed'" in result.output
    assert not out.exists()


def test_friction_reaches_the_saved_measures_and_the_report(tmp_path: Path) -> None:
    text = f"""  - name: plain
    integration: &single{SINGLE}
  - name: conflicting
    integration: *single
    friction:
      conflicts:
        probability: {CURVE}
        delay_seconds: [1200]
        basis: {{delay_seconds: proxy}}
  - name: idle
    integration: *single
    friction:
      retries: {{flake_probability: 0, max_attempts: 1}}
      conflicts: {{probability: 0}}
  - name: trunk
    integration: &trunk {{<<: *single, policy: direct_to_trunk, review: continuous_post_integration_review}}
    pipeline: {{{DEPLOY}}}
    friction:
      conflicts:
        probability: {{input: intervening_integrations, points: [{{at: 0, value: 0}}, {{at: 0.5, value: 0}}]}}
        delay_seconds: {{input: batch_size, points: [{{at: 1, value: 5}}, {{at: 2, value: 7}}, {{at: 3, value: 7}}]}}
  - name: truncated
    integration: *trunk
    friction:
      retries:
        flake_probability:
          input: batch_size
          points: [{{at: 1, value: 1}}, {{at: 2, value: 1}}, {{at: 3, value: 1}}]
          fit:
            evidence: study
            training_cutoff: 2026-01-01T00:00:00Z
            holdout_end: "2026-02-01T00:00:00Z"
            holdout_status: pass
        max_attempts: 3
        basis: {{flake_probability: observed, max_attempts: proxy}}
  - name: queue
    merge_queue: {{build_seconds: [600]}}
comparisons:
  - {{run: {{assumption: base, scenario: conflicting}}, compared_with: {{assumption: base, scenario: idle}}}}
  - {{run: {{assumption: base, scenario: conflicting}}, compared_with: {{assumption: base, scenario: baseline}}}}
  - {{run: {{assumption: base, scenario: idle}}, compared_with: {{assumption: base, scenario: conflicting}}}}
  - {{run: {{assumption: base, scenario: plain}}, compared_with: {{assumption: base, scenario: idle}}}}
"""
    out = tmp_path / "out"
    args = batch_args(tmp_path, out, text, seconds=(84_900, 85_100, 90_000, 171_600))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"]): row for row in summary["rows"]}

    def medians(scenario: str, *names: str) -> list[float | None]:
        return [rows[scenario, f"friction.{name}"]["summary"]["median"]["value"] for name in names]

    # Each batch is verified for 600 seconds, reviewed for 300, and conflicts once: at 85800, 86100, 90900 and 172500.
    # It is verified again after 1200 seconds. The window is 86400-172800.
    attempts = ("finished_attempts", "failed_attempts", "unfinished_attempts_end", "attempts_per_integrated_increment")
    conflicts = ("conflicts", "conflict_delay_seconds", "conflict_delay_per_integrated_increment")
    # Attempts end at 87600, 87900, 90600, 92700 and 172200.
    assert medians("conflicting", *attempts) == [5, 0, 0, 2]
    # The delays have 600, 900, 1200 and 300 seconds in the window, and the last one is unfinished.
    assert medians("conflicting", *conflicts, "conflict_delays_unfinished_end") == [2, 3000, 1200, 1]
    # Only the second batch is checked within the range, at an age of exactly 1000. All later checks are beyond it.
    assert medians("conflicting", "curve_values", "extrapolated_values") == [7, 6]
    assert medians("idle", "flaky_retries", *conflicts) == [0, 0, 0, 0]
    # What a scenario does not declare has a reason instead of a zero.
    for scenario, name, reason in (
        ("conflicting", "flaky_retries", "no_flaky_verification"),
        ("plain", "conflicts", "no_declared_conflicts"),
        ("idle", "extrapolated_values", "no_response_curve"),
        ("baseline", "finished_attempts", "no_integration_policy"),
        ("truncated", "finished_attempts", "engine_truncated"),
    ):
        assert rows[scenario, f"friction.{name}"]["undefined_reasons"] == {reason: 2}
    # Friction that never occurs changes nothing else.
    for (scenario, name), row in rows.items():
        if scenario == "plain" and not name.startswith("friction."):
            assert row["summary"] == rows["idle", name]["summary"]
    # Deployed at 86100, 86700 and 91200, and a run that would end at the horizon.
    assert rows["trunk", "pipeline.deployed_increments"]["summary"]["median"]["value"] == 2
    assert summary["curve_uses"] == [
        {"schema_version": 1, "assumption": "base", "scenario": "conflicting", "values": 14, "extrapolated": 12}
        | {"extrapolated_replications": 2},
        {"schema_version": 1, "assumption": "base", "scenario": "truncated", "values": 0, "extrapolated": 0}
        | {"extrapolated_replications": 0},
        # The first batch integrates at 85500, while the second is verified from 85100 to 85700. No others overlap.
        {"schema_version": 1, "assumption": "base", "scenario": "trunk", "values": 8, "extrapolated": 2}
        | {"extrapolated_replications": 2},
    ]
    assert "friction_curve_extrapolated" in summary["limitations"]

    with_baseline, with_idle, _, _ = summary["comparisons"]
    delay, count = (f"friction.{name}" for name in (conflicts[-1], attempts[-1]))
    assert with_idle["other_measures"][delay]["median"]["value"] == 1200
    # A pull request is one increment, and its checks are its attempts.
    assert with_baseline["other_measures"][count]["median"]["value"] == 1
    assert with_baseline["undefined_reasons"][delay] == {"no_integration_policy": 2}

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    declared = {item["name"]: item["integration"] for item in resolved if "integration" in item}
    assert "friction" not in declared["plain"]
    assert declared["conflicting"]["friction"]["conflicts"]["delay_seconds"] == [1200]
    card = json.loads((out / "model-card.json").read_text())["friction_provenance"]
    assert set(card) == {"conflicting", "idle", "trunk", "truncated"}
    assert card["conflicting"] == {"conflicts": {"probability": "assumed", "delay_seconds": "proxy"}}
    assert card["idle"]["conflicts"] == {"probability": "assumed"}
    assert card["truncated"] == {"retries": {"flake_probability": "observed", "max_attempts": "proxy"}}
    traces = {row["scenario"]: row["diagnostics"][1] for row in map(json.loads, (out / "traces.jsonl").open())}
    assert "friction" not in traces["plain"]
    assert [value["extrapolated"] for value in traces["conflicting"]["friction"]["curve_values"]].count(False) == 1

    report = html.unescape((out / "report.md").read_text())
    sections = {part.splitlines()[0]: part for part in re.split(r"\n##+ ", report)}
    friction = sections["Verification retries and conflicts"]
    event = "not evidence of a defect or a measure of developer productivity"
    assert event in friction and event in sections["Comparisons with an integration policy"]
    assert (
        "| conflicting | not modeled | not modeled | 1 to 0, falling curve over branch_age_seconds from 1000 to 1001 | "
        "1200 |"
    ) in friction
    assert "| 5 to 7, rising curve over batch_size from 1 to 3 |" in friction
    # The size matters only where a curve says so.
    assert (
        "In truncated, trunk, friction also follows a declared curve over batch_size."
        in sections["Integration policies"]
    )
    assert "| base | conflicting | 14 | **12** | 2 |" in friction
    assert "| base | truncated | 0 | 0 | 0 |" in friction
    assert "| truncated | 1, curve over batch_size from 1 to 3; fitted, as declared | 3 |" in friction
    assert "| base | plain | 5 " not in friction and "| base | baseline |" not in friction
    compared = sections["Comparisons with an integration policy"]
    assert "**Some of these results are extrapolated.**" in compared
    assert "with a merge queue, attempts" not in compared
    assert f"| base | plain | base / idle | {delay} (seconds) | no value" in compared
    # The runs of trunk are extrapolated too, but not compared.
    assert "base / conflicting (12 of 14 values)." in compared and "base / trunk" not in compared
    trade_offs = sections["Trade-offs of each scenario"]
    assert "base / conflicting (12 of 14 values), base / trunk (2 of 8 values)." in trade_offs
    assert f"| base | conflicting | base / idle | {delay} (seconds) | 1200 [1200, 1200]; 2/2" in compared
    undefined = next(line for line in compared.splitlines() if f"base / baseline | {delay} " in line)
    assert undefined.endswith("0/2 defined | no_integration_policy: 2 |")


def test_batches_go_through_a_merge_queue_from_the_scenario_file_to_the_report(tmp_path: Path) -> None:
    text = f"""  - name: single
    integration: &single {{<<: {{{", ".join(SINGLE.split(chr(10))[1:-1])}}}, gate: merge_queue}}
    merge_queue: &queue {{build_seconds: [600], basis: {{build_seconds: proxy}}}}
  - name: trunk
    integration: &trunk {{<<: *single, policy: direct_to_trunk, review: continuous_post_integration_review}}
    merge_queue: {{<<: *queue, max_group_size: 3}}
    friction: {{conflicts: {{probability: 0}}}}
  - name: trunk-direct
    integration: {{<<: *trunk, gate: direct_verification}}
  - name: packed
    integration: {{<<: *trunk, packaging: {{rule: bounded, batch_sizes: [3], max_batch_size: 3,
      batch_age_seconds: [9], max_batch_age_seconds: 9}}}}
    merge_queue: *queue
  - name: pulls
    merge_queue: *queue
comparisons:
""" + "".join(
        f"  - {{run: {{assumption: base, scenario: {run}}}, compared_with: {{assumption: base, scenario: {other}}}}}\n"
        for run, other in (("trunk", "trunk-direct"), ("trunk", "packed"), ("single", "pulls"))
    )
    out = tmp_path / "out"
    result = CliRunner().invoke(app, batch_args(tmp_path, out, text, seconds=(90_000,) * 3))
    assert result.exit_code == 0, result.output
    summary = json.loads((out / "summary.json").read_text())
    rows = {(row["scenario"], row["metric"]): row for row in summary["rows"]}

    def medians(metric: str) -> list[float | None]:
        return [rows[name, metric]["summary"]["median"]["value"] for name in ("single", "trunk", "packed", "pulls")]

    # Reviews of 300 seconds end at 300, 600 and 900, and builds of 600 at 900, 1500 and 2100. Trunk builds all at once.
    # A pull request is also verified for 600 seconds before its review.
    assert medians("integration.ready_to_integration_median") == [1500, 600, 600, 2100]
    assert medians("merge_queue.enqueue_to_merge_median") == [900, 600, 600, 900]
    assert medians("merge_queue.builds_per_merge") == [1, pytest.approx(1 / 3), 1, 1]
    assert medians("friction.attempts_per_integrated_increment") == [1, 1, 1, 1]
    for scenario, metric, reason in (
        ("trunk", "friction.finished_attempts", "verified_in_merge_queue"),
        ("trunk", "merge_queue.flaky_retry_builds", "no_flaky_verification"),
        ("single", "merge_queue.merge_conflict_ejections", "no_declared_conflicts"),
        ("trunk-direct", "merge_queue.builds", "no_merge_queue"),
    ):
        assert rows[scenario, metric]["undefined_reasons"] == {reason: 2}
    assert rows["trunk", "merge_queue.merge_conflict_ejections"]["summary"]["median"]["value"] == 0

    pulls, packaging, across = summary["comparisons"]
    assert across["other_measures"]["integration.ready_to_integration_median"]["median"]["value"] == 0
    queue_measures = ("merge_queue.enqueue_to_merge_median", "merge_queue.builds_per_merge")
    attempts = "friction.attempts_per_integrated_increment"
    assert [across["undefined_reasons"][name] for name in queue_measures] == [{"no_merge_queue": 2}] * 2
    # A queue entry is a batch of one here and of three there, or a pull request.
    for pair in (packaging, pulls):
        assert [pair["undefined_reasons"][name] for name in queue_measures] == [{"different_units": 2}] * 2
    assert packaging["other_measures"][attempts]["median"]["value"] == 0
    assert pulls["undefined_reasons"][attempts] == {"different_units": 2}
    forged = {**pulls["other_measures"], attempts: packaging["other_measures"][attempts]}
    pulls |= {"other_measures": forged, "undefined_reasons": {}}
    with pytest.raises(ValidationError, match="queued batches and of queued pull requests cannot be compared"):
        Summary.model_validate(summary)

    resolved = json.loads((out / "resolved-scenarios.json").read_text())["experiment"]["scenarios"]
    declared = {item["name"]: item for item in resolved}
    provenance = json.loads((out / "model-card.json").read_text())["merge_queue_provenance"]
    assert "merge_queue" not in declared["trunk"] and "merge_queue" not in declared["trunk-direct"]["integration"]
    assert declared["trunk"]["integration"]["merge_queue"] == {
        **{"build_seconds": [600], "max_group_size": 3, "min_group_size": 1, "max_wait_seconds": 0},
        **{"max_concurrent_builds": 1, "isolation": "oracle_isolation", "max_queue_attempts": 100, "max_builds": 100},
    }
    assert set(provenance["trunk"]) == set(declared["trunk"]["integration"]["merge_queue"])
    assert provenance["trunk"]["build_seconds"] == {"basis": "proxy", "source": "scenario_file"}
    assert "flake_probability" in provenance["pulls"]
    traces = {row["scenario"]: row["diagnostics"][1] for row in map(json.loads, (out / "traces.jsonl").open())}
    assert [len(build["members"]) for build in traces["trunk"]["merge_queue"]["builds"]] == [3]
    assert "merge_queue" not in traces["trunk-direct"]

    report = html.unescape((out / "report.md").read_text())
    sections = {part.splitlines()[0]: part for part in re.split(r"\n##+ ", report)}
    compared = sections["Comparisons with an integration policy"]
    assert "Trunk breakage is not modeled, with or without a merge queue." in compared
    assert "do not mean that it is absent" in compared
    assert "Queue times and builds are not compared if an entry is a batch" in compared
    assert "In a pull-request run with a merge queue, attempts are the checks outside the queue" in compared
    # With a queue, other batches can hold up one that does not wait for its review.
    assert "can integrate earlier than with blocking review" in sections["Review after integration"]
    assert "A batch integrates earlier than with blocking review" not in report
    queue = sections["Merge queue"]
    assert "| trunk | oracle_isolation (optimistic bound) | 3 | 1 | constant | batches |" in queue
    assert "| pulls | oracle_isolation (optimistic bound) | 1 | 1 | constant | pull requests |" in queue
    # Merged entries are batches: three of one increment, and one of three.
    assert "| base | trunk | 600 [600, 600] | 600 [600, 600] | 3 [3, 3] |" in queue
    assert "| base | packed | 600 [600, 600] | 600 [600, 600] | 1 [1, 1] |" in queue
    # What every run lacks for one reason has no numbers, in tables of batches and of pull requests.
    assert "no value (no_declared_conflicts)" in queue and "null [null, null]" not in report
    policies = sections["Integration policies"]
    assert "one verification attempt, or one build of a merge queue, takes the same time for a batch of any" in policies
    assert "limit of verification attempts have no effect" in policies
    assert "Conflicts and integrated batches then do not add up" in sections["Verification retries and conflicts"]


def test_comparing_a_batch_with_a_merge_queue_shows_both_limitations(tmp_path: Path) -> None:
    text = f"""  - name: queue
    merge_queue: {{build_seconds: [600]}}
  - name: short
    integration:{SINGLE}    friction: {{conflicts: {{probability: 0}}}}
comparisons:
  - {{run: {{assumption: base, scenario: short}}, compared_with: {{assumption: base, scenario: queue}}}}
"""
    result = CliRunner().invoke(app, batch_args(tmp_path, tmp_path / "out", text))
    assert result.exit_code == 0, result.output
    report = html.unescape((tmp_path / "out" / "report.md").read_text())
    for heading in ("Integration policies", "Comparisons with an integration policy"):
        section = report.split(f"### {heading}\n")[1].split("\n#")[0]
        assert "Trunk breakage is not modeled, with or without a merge queue." in section
        assert "Trunk breakage is not modeled: a batch" in section
    assert "| base | short |" not in report.split("### Merge queue\n")[1].split("\n#")[0]
    assert "In a pull-request run with a merge queue, attempts are the checks outside the queue" in report
    # The queue delays the merge by 600 seconds, and the batch has no queue.
    assert "| base | short | base / queue | integration.ready_to_integration_median (seconds) | -600 " in report
    elsewhere = "Comparisons with a run that has an integration policy are left out; they are under"
    assert f"No comparison has pull requests on both sides. {elsewhere}" in report


@pytest.mark.parametrize(
    "change",
    [
        "",
        "    demand: {kind: additive_ai, fraction: 1.5}\n",
        "    demand: {kind: replacement_ai, fraction: 0.5}\n",
        "    absences: [{reviewer: reviewer, absences: [{start: 2026-09-07T00:00:00, end: 2026-09-09T00:00:00}]}]\n",
        "    calendars: [{name: duty, timezone: UTC, windows: "
        '[{name: tuesday, weekday: 1, start: "00:20:00", end: "00:30:00"}]}]\n',
    ],
)
def test_every_policy_accounts_for_the_same_increments(tmp_path: Path, change: str) -> None:
    sets = BATCH_SETS.replace(
        "verification_seconds: 600", "verification_seconds: 600, first_change_probability: 0.5"
    ) + ("    abandonment: {probability: 0.5, elapsed_seconds: [500, 5000, 50000]}\n")
    text = (
        f"  - name: pulls\n{change}  - name: short\n{change}    integration: &short{SINGLE}  - name: long\n{change}"
        "    integration: {<<: *short, policy: long_lived_pull_request, packaging: {rule: bounded, "
        "batch_sizes: [2, 3], max_batch_size: 3, batch_age_seconds: [7000], max_batch_age_seconds: 7000}}\n"
    )
    out = tmp_path / "out"
    ready = tuple(80_000 + 700 * index for index in range(18))
    result = CliRunner().invoke(app, batch_args(tmp_path, out, text, sets, ready))
    assert result.exit_code == 0, result.output
    runs, arrivals = {}, {}
    for row in map(json.loads, (out / "replications.jsonl").open()):
        counts = row["result"]
        if counts["batch_metrics"] is None:
            work = counts["metrics"]["all_work"]
            balance = [work[key] for key in ("wip_start", "arrivals", "merges", "abandonments", "wip_end")]
            service = counts["metrics"]["review_service"]
        else:
            assert counts["metrics"] is counts["merges"] is None
            service = counts["batch_metrics"]["review_service"]
            work = counts["batch_metrics"]["integration"]
            names = ("open_increments_start", "ready_increments", "integrated_increments", "abandoned_increments")
            balance = [work[key] for key in (*names, "open_increments_end")]
        start, arrived, done, left, end = balance
        assert start + arrived == done + left + end
        runs[row["scenario"], row["replication"]] = (balance, service, sorted(row["limitations"]))
        arrivals[row["scenario"], row["replication"]] = arrived
    for replication in range(2):
        # One increment per batch behaves like a pull request, so duty, draws and demand must all reach the run.
        assert runs["short", replication] == runs["pulls", replication]
        assert arrivals["long", replication] == arrivals["pulls", replication]

    # The trace has the same increments in both policies, and the pull requests with the same deadlines.
    held = {}
    for row in map(json.loads, (out / "traces.jsonl").open()):
        side = row["diagnostics"][1]
        if "batches" in side:
            items = [item for batch in side["batches"] for item in batch["increments"] + batch["abandoned"]]
            held[row["scenario"]] = sorted((i["increment_id"], i["origin"], i["abandonment_deadline"]) for i in items)
        else:
            pulls = side["pull_requests"]
    expected = sorted((p["pr_id"], p["origin"], p["abandonment_deadline"]) for p in pulls)
    assert held["short"] == held["long"] == expected
    assert len({deadline for _, _, deadline in expected}) > 2


SUITE = """
  - name: short
    integration: &short {policy: short_lived_pull_request, packaging: {rule: one_increment_per_batch},
      gate: direct_verification, review: blocking_review}
    pipeline: &prompt {trigger: per_integration, duration_seconds: [600], increment_failure_probability: 0.1,
      flake_probability: 0, max_run_attempts: 1, fix_forward_seconds: 900}
    friction: &friction {conflicts: {probability: 0.2, delay_seconds: [400]}}
  - name: long
    integration: &long {<<: *short, policy: long_lived_pull_request, packaging: {rule: bounded, batch_sizes: [3],
      max_batch_size: 3, batch_age_seconds: [3000], max_batch_age_seconds: 3000}}
    pipeline: *prompt
    friction: *friction
  - name: trunk
    integration: &trunk {<<: *short, policy: direct_to_trunk, review: continuous_post_integration_review}
    pipeline: *prompt
    friction: *friction
  - name: trunk-queue
    integration: {<<: *trunk, gate: merge_queue}
    merge_queue: &queue {build_seconds: [600]}
    friction: *friction
  - name: short-queue
    integration: {<<: *short, gate: merge_queue}
    merge_queue: *queue
    friction: *friction
  - name: strained-short
    demand: &demand {kind: additive_ai, fraction: 1}
    absences: &away [{reviewer: reviewer, absences: [{start: 2026-09-07T00:00:00, end: 2026-09-09T00:00:00}]}]
    integration: *short
    friction: *friction
  - name: strained-long
    demand: *demand
    absences: *away
    integration: *long
    friction: *friction
  - name: strained-trunk
    demand: *demand
    absences: *away
    integration: *trunk
    friction: *friction
  - name: recovering-trunk
    demand: *demand
    absences: [{reviewer: reviewer, absences: [{start: 2026-09-07T00:00:00, end: 2026-09-08T12:00:00}]}]
    integration: *trunk
    friction: *friction
  - name: trunk-scheduled
    integration: *trunk
    pipeline: {<<: *prompt, trigger: scheduled, cadence_seconds: 43200}
    friction: *friction
  - name: short-slow
    integration: *short
    pipeline: &slow {<<: *prompt, duration_seconds: [1200], increment_failure_probability: 0.3}
    friction: *friction
  - name: long-slow
    integration: *long
    pipeline: *slow
    friction: *friction
  - name: trunk-slow
    integration: *trunk
    pipeline: *slow
    friction: *friction
comparisons:
"""


def test_the_scenario_suite_of_the_spec_shows_every_trade_off_over_the_same_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pairs = (
        *(("short", "long"), ("trunk", "long"), ("trunk", "short")),
        *(("trunk-queue", "trunk"), ("trunk-queue", "short-queue"), ("trunk", "short-queue")),
        *(("strained-short", "strained-long"), ("strained-trunk", "strained-short")),
        *(("trunk-scheduled", "trunk"), ("short-slow", "long-slow"), ("trunk-slow", "short-slow")),
    )
    text = SUITE.lstrip("\n") + "".join(
        f"  - {{run: {{assumption: base, scenario: {run}}}, compared_with: {{assumption: base, scenario: {other}}}}}\n"
        for run, other in pairs
    )
    sets = BATCH_SETS.replace("{kind: constant, seconds: 300}", "{kind: empirical, seconds: [200, 300, 400]}").replace(
        "600}", "600, author_response_seconds: 100, verification_failure_probability: 0.3}"
    )
    out = tmp_path / "out"
    args = batch_args(tmp_path, out, text, sets, (80_000, 90_000, 90_200, 90_400))
    scenarios = tmp_path / "scenarios.yaml"
    once = "replications: 1\n  trace_replications: [0]"
    scenarios.write_text(scenarios.read_text().replace("replications: 2\n  trace_replications: [1]", once))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output

    # Every scenario starts from the same increments, whatever its policy, gate, demand or pipeline.
    held: dict[str, dict[str, tuple[Any, ...]]] = {}
    rows = [json.loads(line) for line in (out / "traces.jsonl").open()]
    traces = {row["scenario"]: row["diagnostics"][1] for row in rows}
    names = ("author_id", "origin", "ready_at", "abandonment_deadline")
    pulls = {p["pr_id"]: tuple(p[name] for name in names) for p in rows[0]["diagnostics"][0]["pull_requests"]}
    assert [ready for _, _, ready, _ in pulls.values()] == [80_000, 90_000, 90_200, 90_400]

    def draws(name: str, purpose: str, probability: float) -> int:
        """Count the unfavorable draws of an increment before its first favorable one, by the key in the spec."""
        number = 1
        while random_stream(7, 0, name, number, purpose).random() < probability:
            number += 1
        return number - 1

    strained = ("strained-short", "strained-long", "strained-trunk", "recovering-trunk")
    for scenario, run in traces.items():
        work = [(batch, item) for batch in run["batches"] for item in batch["increments"] + batch["abandoned"]]
        held[scenario] = {item["increment_id"]: tuple(item[name] for name in names) for _, item in work}
        assert len(work) == len(held[scenario]) == (8 if scenario in strained else 4)
        assert held[scenario].items() >= pulls.items()
        reviewed = {item["batch_id"]: item for item in run.get("review_items", ())}
        ejected = Counter(
            v["item_id"] for v in run.get("merge_queue", {}).get("visits", ()) if v["outcome"] == "member_failure"
        )
        for batch in run["batches"]:
            members = [item["increment_id"] for item in batch["increments"]]
            if batch["state"] != "integrated":
                continue
            # A batch fails as often as its most often failing increment, and conflicts as often as in any packaging.
            failures = max(draws(name, "verification", 0.3) for name in members)
            conflicts = max(draws(name, "integration-conflict", 0.2) for name in members)
            batch_id = members[0]
            found = [c for c in run["friction"]["conflicts"] if c["batch_id"] == batch_id]
            assert len(found) == conflicts
            if "merge_queue" in run:
                assert ejected[batch_id] == failures
            else:
                assert batch["verification_count"] == 1 + failures + conflicts
            effort = sum(
                (200, 300, 400)[int(random_stream(7, 0, name, "review-effort").integers(3))] for name in members
            )
            visit = reviewed.get(batch_id)
            if visit is None:
                assert batch["active_review_seconds"] == effort * batch["review_visit_count"] > 0
            elif visit["completed_at"] is not None:
                assert visit["active_review_seconds"] == effort
        for name in pulls if scenario.endswith("-slow") else ():
            failed = sum(name in item["failed_increments"] for item in run["pipeline"]["runs"])
            assert failed == draws(name, "deployment-failure", 0.3)
    assert all(held[scenario] == held["strained-trunk"] for scenario in strained)
    # The first and third increments never fail. The second conflicts once, and the last fails twice.
    base = sorted(pulls)
    assert [draws(name, "verification", 0.3) for name in base] == [0, 0, 0, 2]
    assert [draws(name, "integration-conflict", 0.2) for name in base] == [0, 1, 0, 0]
    assert held["long"].keys() == pulls.keys() and len(traces["long"]["batches"]) == 2

    for name in ("run_fifo", "run_integration"):
        monkeypatch.setattr(f"merge_carlo.simulation.runner.{name}", lambda *args, **kwargs: pytest.fail("simulated"))
    assert render_report(out) == (out / "report.md").read_text()

    report = html.unescape((out / "report.md").read_text())
    shown = report.split("### Trade-offs of each scenario\n")[1].split("\n#")[0]
    header, _, *lines = [line for line in shown.splitlines() if line.startswith("|")]
    columns = [cell.strip() for cell in header.strip("|").split("|")]
    cells = {
        (line.split(" | ")[1], scenario): cell.strip().split(" [")[0]
        for line in lines
        for scenario, cell in zip(columns[2:], line.strip("| ").split(" | ")[2:], strict=True)
    }
    times = ("Ready to integration, median (s)", "Increments open at the end")
    deployments = (
        *("Ready to deployment, median (s)", "Integrated increments not in production at the end"),
        *("Run failure rate", "Time blocked by fix-forward (s)"),
    )
    debt = ("Unfinished reviews at the end", "Unreviewed increments at the end", "Debt age, median (s)")
    costs = (
        *("Attempts per integrated increment, mean", "Builds started"),
        "Conflict delay per integrated increment, mean (s)",
    )

    def column(scenario: str, labels: tuple[str, ...]) -> list[str]:
        return [cells[label, scenario] for label in labels]

    # Verification takes 600 seconds, rework 100 and a conflict 400. The second increment integrates 1600 seconds
    # after it was ready, the third 600 and the last, which fails twice, 2000.
    assert column("trunk", times) == ["1600", "0"]
    # A blocking review adds 400, 300 and 200 seconds, the first because the conflict needs another one.
    assert column("short", times) == ["2000", "0"]
    # One batch closes at 90400, fails twice, is reviewed for 700 seconds, conflicts and repeats both until 94800.
    assert column("long", times) == ["4600", "0"]
    # The conflict comes before the build. Builds end at 90800, 91400 and, after two failed ones, 93400.
    assert column("trunk-queue", times) == ["1400", "0"]
    # Reviews come before the queue and again after the conflict and each failure. Merges at 91100, 92300 and 93800.
    assert column("short-queue", times) == ["2300", "0"]
    # The added increments, ready at 80000, 90200, 90000 and 90400, need one verification each except the first.
    assert column("strained-trunk", times) == ["600", "0"]
    for scenario in ("strained-short", "strained-long"):
        assert column(scenario, times) == ["no value (no_integrated_increments)", "8"]
        assert column(scenario, debt) == ["no value (no_post_integration_review)"] * 3
    # Without a reviewer all eight items stay, integrated between 80600 and 92400. After an absence that ends at
    # noon, 2300 seconds of review clear them.
    assert column("strained-trunk", debt) == ["8", "8", "82000"]
    assert column("recovering-trunk", debt) == ["0", "0", "no value (no_review_debt)"]
    saved = {(r["scenario"], r["metric"]): r for r in json.loads((out / "summary.json").read_text())["rows"]}
    for scenario, finished in (("strained-trunk", 0), ("recovering-trunk", 8)):
        for name, count in (("review_debt_start", 2), ("created_items", 6), ("completed_items", finished)):
            assert saved[scenario, f"post_integration_review.{name}"]["summary"]["median"]["value"] == count

    # Runs take 600 seconds and the last increment fails its first one, which blocks 900.
    assert column("trunk", deployments) == ["2200", "0", "0.25", "900"]
    assert column("short", deployments) == ["2600", "0", "0.25", "900"]
    assert column("long", deployments) == ["6700", "0", "0.5", "900"]
    # The run at 86400 deploys the first increment. The one at 129600 fails with the other three, until the horizon.
    assert column("trunk-scheduled", deployments) == ["7000", "3", "0.5", "900"]
    assert column("trunk-scheduled", times) == column("trunk", times)
    # Runs of 1200 seconds: the second increment fails twice and the last once, partly in one run.
    assert column("trunk-slow", deployments) == ["7000", "0", "0.5", "1800"]
    assert column("short-slow", deployments) == ["7300", "0", "0.5", "1800"]
    assert column("long-slow", deployments) == ["10000", "0", "0.666667", "1800"]
    assert column("strained-trunk", deployments) == ["no value (no_pipeline)"] * 4

    # Two, one and three attempts, or four for the whole batch. In the queue, a conflict causes no build.
    for scenario in ("trunk", "short"):
        assert column(scenario, costs) == ["2", "no value (no_merge_queue)", "133.333"]
    assert column("long", costs) == ["4", "no value (no_merge_queue)", "400"]
    for scenario in ("trunk-queue", "short-queue"):
        assert column(scenario, costs) == ["1.66667", "5", "133.333"]
    assert column("baseline", costs)[1:] == ["no value (no_merge_queue)", "no value (no_integration_policy)"]
    assert "Trunk breakage is not modeled, with or without a merge queue." in shown
    pipeline = report.split("### Deployment pipeline\n")[1].split("\n#")[0]
    assert "Trunk breakage is not modeled, with or without a merge queue." in pipeline
    # Attempts leave out rework that is not modeled, and count something else for a batch in a queue.
    assert "Rework after a post-integration finding is not modeled" in shown
    assert "With the gate merge_queue, they are the builds with a result" in shown
    compared = report.split("### Comparisons with an integration policy\n")[1].split("\n#")[0]
    assert "Trunk breakage is not modeled, with or without a merge queue." in compared
    for (run, other), delta in (
        *((("short", "long"), -2600), (("trunk", "long"), -3000), (("trunk", "short"), -400)),
        *((("trunk-queue", "trunk"), -200), (("trunk-queue", "short-queue"), -900), (("trunk", "short-queue"), -700)),
        (("trunk-scheduled", "trunk"), 0),
    ):
        measure = "integration.ready_to_integration_median (seconds)"
        assert f"| base | {run} | base / {other} | {measure} | {delta} [" in compared
    assert not re.search(r"released|(is|are) safe|superior|winner is", report)


def test_a_reversal_between_sets_names_the_input_to_measure(tmp_path: Path) -> None:
    text = f"""  - name: short
    integration: &short{SINGLE}  - name: trunk
    integration: {{<<: *short, policy: direct_to_trunk, review: continuous_post_integration_review,
      packaging: {{rule: bounded, batch_sizes: [3], max_batch_size: 3, batch_age_seconds: [3000],
        max_batch_age_seconds: 3000}}}}
comparisons:
""" + "".join(
        f"  - {{run: {{assumption: {name}, scenario: trunk}}, "
        f"compared_with: {{assumption: {name}, scenario: short}}}}\n"
        for name in ("base", "slow")
    )
    # The batch waits 3000 seconds to close, which takes longer than one short review and less than a long one.
    slow = BATCH_SETS.split("assumptions:\n")[1].replace("base", "slow").replace("seconds: 300}", "seconds: 9000}")
    out = tmp_path / "out"
    result = CliRunner().invoke(app, batch_args(tmp_path, out, text, BATCH_SETS + slow))
    assert result.exit_code == 0, result.output
    report = html.unescape((out / "report.md").read_text())
    directions = report.split("### Direction of comparisons with an integration policy\n")[1].split("\n## ")[0]
    measure = "integration.ready_to_integration_median (seconds)"
    assert f"| trunk vs. short | {measure} | base (2 of 2 pairs) | slow (2 of 2 pairs) | - | - |" in directions
    # Both sets differ in the review effort alone, so that is what to measure.
    assert (
        f"- Reversal: trunk vs. short, {measure}: higher under base (2 of 2 pairs) and lower under slow (2 of 2 "
        "pairs). Measure active_service, which differs between these sets, before relying on either direction."
    ) in directions
    assert directions.count("Reversal: ") == 1
    assert "loops" not in directions and "lost to a limit" not in directions


LONG, SHOWN = "é" + "n" * 995 + "\x1b\u202e", "é" + "n" * 49 + "…" + "n" * 26 + r"\x1b\u202e"


REPEATED = "{start: 2026-10-25T02:30:00, end: 2026-10-26T00:00:00}"


@pytest.mark.parametrize(
    ("scenarios", "sets", "message"),
    [
        (
            f"  - name: ONE\n    absences: [{{reviewer: THREE, absences: [{REPEATED}]}}]\n",
            BATCH_SETS,
            "scenarios.yaml: scenario 'SHOWN1': duty calendar 'SHOWN2' of reviewer 'SHOWN3': ambiguous local "
            "boundary 2026-10-25T02:30:00 in Europe/Berlin; a time change repeats it, so choose another time",
        ),
        (
            f"  - name: ONE\n    integration:{SINGLE}    pipeline: {{{DEPLOY.replace('[600]', 'calibrated')}}}\n",
            BATCH_SETS,
            "scenarios.yaml: scenario 'SHOWN1' asks for calibrated pipeline durations, but the model was calibrated "
            "before merge-carlo derived pipeline durations. Calibrate it again, or declare duration_seconds",
        ),
        (
            f"  - name: ONE\n    integration:{SINGLE}",
            BATCH_SETS.replace("base", "TWO") + "    coordination_seconds: 1\n",
            "scenarios.yaml and assumptions.yaml: assumption set 'SHOWN2' uses coordination_seconds, which is not "
            "supported with the integration policy of scenario 'SHOWN1'; simulate that scenario with sets that leave "
            "it out",
        ),
        (
            "  - name: ONE\n  - name: TWO\ncomparisons:\n"
            + "  - {run: {assumption: base, scenario: ONE}, compared_with: {assumption: base, scenario: TWO}}\n" * 2,
            BATCH_SETS,
            "scenarios.yaml: the comparison of ('base', 'SHOWN1') with ('base', 'SHOWN2') is declared more than once",
        ),
        (
            "  - name: a\n",
            BATCH_SETS.replace("base", "ONE") + "    abandonment: {probability: 1, elapsed_seconds: [5.0e-324]}\n",
            "assumptions.yaml: assumption set 'SHOWN1': abandonment_deadline must be after readiness",
        ),
    ],
)
def test_errors_after_loading_name_the_file_and_stay_readable_with_long_and_odd_names(
    tmp_path: Path, scenarios: str, sets: str, message: str
) -> None:
    def named(text: str) -> str:
        for number, placeholder in enumerate(("ONE", "TWO", "THREE"), 1):
            text = text.replace(placeholder, json.dumps(f"{LONG}{number}"))
        return text

    args = batch_args(tmp_path, tmp_path / "out", named(scenarios), named(sets))
    path = tmp_path / "scenarios.yaml"
    text = path.read_text().replace("name: reviewer", named("name: THREE"))
    text = text.replace("name: duty", named("name: TWO")).replace("calendar: duty", named("calendar: TWO"))
    path.write_text(text.replace("timezone: UTC", "timezone: Europe/Berlin"))
    result = CliRunner().invoke(app, ["--json", *args])
    assert json.loads(result.output) == {
        "exit_code": 2,
        "message": f"Cannot simulate: {message.replace('SHOWN', SHOWN)}",
        "status": "error",
    }


@pytest.mark.parametrize(
    ("scenarios", "message"),
    [
        ("execution: {}\nscenarios: []\n", "execution observation_start is required"),
        (
            """execution:
  observation_start: 2026-03-28T02:30:00
  horizon_days: 1
scenarios: []
""",
            "run bounds from observation_start, horizon_days and warmup_days: nonexistent local boundary "
            "2026-03-29T02:30:00 in Europe/Berlin; a time change skips it, so choose another time",
        ),
        (
            """execution:
  observation_start: 2026-03-30T00:00:00
  calendars:
    - {name: d, timezone: Europe/Berlin, windows: [{name: w, weekday: 6, start: "02:30", end: "05:00"}]}
  reviewers: [{name: r, calendar: d}]
scenarios: []
""",
            "duty calendar 'd' of reviewer 'r': nonexistent local boundary 2026-03-29T02:30:00 in Europe/Berlin; a "
            "time change skips it, so choose another time",
        ),
        (
            f"""scenarios:
  - {{name: a, calendars: [&one {{name: "{"d" * 99}\\e", timezone: UTC, windows: []}}]}}
  - {{name: b, calendars: [{{<<: *one, timezone: Asia/Tokyo}}]}}
""",
            rf"conflicting calendar definition: '{'d' * 50}…{'d' * 28}\x1b'",
        ),
    ],
)
def test_problems_of_the_scenario_file_name_it(tmp_path: Path, scenarios: str, message: str) -> None:
    write_model(tmp_path / "model.json", replace(model(), timezone="Europe/Berlin"))
    path = tmp_path / "odd\x1b.yaml"
    path.write_text("schema_version: 1\n" + scenarios)
    args = [
        "simulate",
        "--model",
        str(tmp_path / "model.json"),
        "--scenarios",
        str(path),
        "--out",
        str(tmp_path / "out"),
    ]
    result = CliRunner().invoke(app, args)
    assert result.output == rf"Cannot simulate: odd\x1b.yaml: {message}" + "\n"


def test_an_error_from_the_model_names_no_file_of_scenarios_or_assumptions(tmp_path: Path) -> None:
    args = simulate_args(tmp_path, tmp_path / "out")
    wild = {"kind": "lognormal", "median_seconds": 900.0, "sigma": 100000.0}
    (effort,) = model().parameters
    write_model(tmp_path / "model.json", replace(model(), parameters=(replace(effort, value_specification=wild),)))
    result = CliRunner().invoke(app, args)
    assert result.output.startswith("Cannot simulate: assumption set 'base': active service and its factors")
    write_model(tmp_path / "model.json", replace(model(), timezone="Mars/\x1b[31m"))
    result = CliRunner().invoke(app, args)
    assert result.output == "Cannot simulate: model has an unknown timezone: 'Mars/\\x1b[31m'\n"
    # Without an execution, the run starts at the model's cutoff, here at a midnight that a time change skips.
    cutoff = datetime(2026, 9, 6, 12, tzinfo=UTC)
    write_model(tmp_path / "model.json", replace(model(), timezone="America/Santiago", training_cutoff=cutoff))
    (tmp_path / "scenarios.yaml").write_text("schema_version: 1\nscenarios: []\n")
    result = CliRunner().invoke(app, args)
    assert result.output.startswith("Cannot simulate: nonexistent local boundary 2026-09-06T00:00:00")


CURVE = "{input: branch_age_seconds, points: [{at: 1000, value: 1}, {at: 1001, value: 0}]}"


@pytest.mark.parametrize(
    ("start", "scenario", "message"),
    [
        ("2026-09-08", f"    pipeline: {{{DEPLOY}}}\n", "pipeline deploys what an integration policy integrates"),
        (
            "2026-09-08",
            "    friction: {conflicts: {probability: 0.5}}\n",
            "friction acts on the batches of an integration policy, so this scenario also needs integration",
        ),
        ("2026-09-08", "    integration:\n", "scenarios.0.integration: Value error, is empty; declare the integration"),
        (
            "2026-03-30",  # the time falls in the warm-up
            "    calendars: [{name: duty, timezone: Europe/Berlin, "
            'windows: [{name: early, weekday: 6, start: "02:30:00", end: "05:00:00"}]}]\n',
            "scenarios.yaml: scenario 'deployed': duty calendar 'duty' of reviewer 'reviewer': nonexistent local "
            "boundary 2026-03-29T02:30:00 in Europe/Berlin; a time change skips it",
        ),
        (
            "2026-09-08",  # dated absences are checked in every run
            "    calendars: [{name: duty, timezone: Europe/Berlin, windows: [], "
            "absences: [{start: 2026-10-25T02:30:00, end: 2026-10-26T00:00:00}]}]\n",
            "scenarios.yaml: duty calendar 'duty': ambiguous local boundary 2026-10-25T02:30:00 in Europe/Berlin",
        ),
        (
            "2026-09-08",
            "    absences: [{reviewer: reviewer, "
            "absences: [{start: 2026-11-01T01:30:00, end: 2026-11-02T00:00:00}]}]\n",
            "scenario 'deployed': duty calendar 'duty' of reviewer 'reviewer': ambiguous local boundary 2026-11-01",
        ),
        (
            "2026-03-30",  # the time falls in the warm-up
            f"    integration:{SINGLE}    pipeline: {{<<: {{{DEPLOY}}}, trigger: scheduled, "
            'calendar: {timezone: Europe/Berlin, times: [{weekday: 6, at: "02:30:00"}]}}\n',
            "scenarios.yaml: pipeline calendar of scenario 'deployed': nonexistent local boundary 2026-03-29T02:30:00",
        ),
    ],
)
def test_a_scenario_that_cannot_run_is_rejected_before_anything_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, start: str, scenario: str, message: str
) -> None:
    args = batch_args(tmp_path, tmp_path / "new" / "out", f"  - name: deployed\n{scenario}")
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        path.read_text().replace("2026-09-08", start).replace("timezone: UTC", "timezone: America/New_York")
    )
    monkeypatch.setattr("merge_carlo.simulation.runner.run_fifo", lambda *args, **kwargs: pytest.fail("simulated"))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2, result.output
    assert message in result.output
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize(
    ("scenario", "assumption", "message"),
    [
        ("policy: direct_to_trunk", "", "direct_to_trunk cannot be combined with blocking_review"),
        (
            "policy: direct_to_trunk}, bypass: {eligible_fraction: 0.5, audit_fraction: 0",
            "",
            "unless a bypass with eligible fraction one and audit fraction zero removes every review",
        ),
        ("gate: merge_queue", "", "the gate merge_queue needs merge_queue, which declares the queue"),
        *(
            (
                f"gate: merge_queue}}, merge_queue: {{build_seconds: [1], {name}: {value}",
                "",
                f"merge_queue cannot set {name} with an integration policy, whose batches use {source} with "
                "every gate; declare it only there. If << copies it, copy from a queue without it",
            )
            # A value that repeats the default is not ignored either.
            for name, value, source in (
                ("member_failure_probability", 0, "verification_failure_probability in the assumptions"),
                ("merge_conflict_probability", 0.1, "friction.conflicts.probability"),
                ("flake_probability", 0.1, "friction.retries.flake_probability"),
                ("max_build_attempts", 3, "friction.retries.max_attempts"),
            )
        ),
        ("gate: none", "", "integration.gate: Input should be 'direct_verification' or 'merge_queue'"),
        ("packaging: {rule: bounded}", "", "scenarios.0.integration.packaging.batch_sizes: Field required"),
        (
            "packaging: {batch_sizes: [3]}",
            "",
            "packaging: Value error, needs rule: one_increment_per_batch, or rule: bo",
        ),
        (
            "gate: merge_queue}, merge_queue: {build_seconds: [1], build_seconds: [1]",
            "",
            "the key build_seconds is set",
        ),
        ("<<: {gate: merge_queue}", "", "the key << is set on line 22 and again on line 22; write one list"),
        (
            "packaging: {rule: bounded, batch_sizes: 3, max_batch_size: 3, batch_age_seconds: [1], "
            "max_batch_age_seconds: 1}",
            "",
            "packaging.batch_sizes: Value error, must be a list of whole numbers, such as [3]",
        ),
        (
            "packaging: {rule: bounded, batch_sizes: [3], max_batch_size: 3, batch_age_seconds: [1], "
            "max_batch_age_seconds: 1, basis: {cadence_seconds: proxy}}",
            "",
            "basis names cadence_seconds, which this packaging does not set",
        ),
        ("packaging: {rule: weekly}", "", "scenarios.0.integration.packaging: Input tag 'weekly'"),
        (
            "review: continuous_post_integration_review}, bypass: {eligible_fraction: 1, audit_fraction: 0",
            "",
            "review bypass cannot be combined with continuous_post_integration_review",
        ),
        (
            "}, merge_queue: {build_seconds: [1]",
            "",
            "merge_queue cannot be combined with the integration gate direct_verification",
        ),
        ("", "coordination_seconds: 1", "assumption set 'base' uses coordination_seconds, which is not supported"),
        ("", "origin_overrides: [{origin: ai, effort_factor: 2}]", "assumption set 'base' uses origin_overrides"),
        ("", "origin_overrides: [{origin: ai, repeat_change_probability: 1}]", "'base' uses origin_overrides"),
        ("", "origin_overrides: [{origin: ai, repeat_change_probability: 0}]", None),
        *(
            ("", f"\n  - {{name: later, active_service: {{kind: constant, seconds: 1}}, {fields}}}", "set 'later' uses")
            for fields in ("coordination_seconds: 1", "origin_overrides: [{origin: ai, effort_factor: 2}]")
        ),
        (f"}}, pipeline: {{{DEPLOY}", "", None),
        ("}, friction: {conflicts: {probability: 0.5}", "", None),
        ("}, friction: {", "", "friction needs retries, conflicts or both"),
        ("}, friction: {retries: , conflicts: {probability: 0}", "", "friction.retries: Value error, is empty"),
        ("}, friction: {retries: {flake_probability: 0.5}", "", "friction.retries.max_attempts: Field required"),
        ("}, friction: {conflicts: {probability: 2}", "", "friction.conflicts.probability: Input should be less"),
        (
            "}, friction: {conflicts: {probability: 1, delay_seconds: 9}",
            "",
            "delay_seconds: Value error, must be a list of seconds, such as [600]",
        ),
        (
            "}, friction: {conflicts: {probability: 1, basis: {delay_seconds: proxy}}",
            "",
            "basis names delay_seconds, which these conflicts do not set",
        ),
        (
            f"}}, friction: {{conflicts: {{probability: {CURVE}, basis: {{probability: derived}}}}",
            "",
            "probability is a curve with the basis derived, so it was fitted from history; that is unsupported unless",
        ),
        (
            f"}}, friction: {{conflicts: {{probability: {CURVE.replace('1001', '1000')}}}",
            "",
            "friction.conflicts.probability: Value error, a curve needs at least two points in increasing order",
        ),
        *(
            (
                f"}}, friction: {{conflicts: {{probability: {CURVE[:-1]}, fit: {{evidence: study, "
                f"holdout_status: pass, {dates}}}}}}}",
                "",
                f"probability.fit.{wrong}: Value error, must be a date and time",
            )
            for wrong, dates in (
                ("training_cutoff", "training_cutoff: 1700000000, holdout_end: 2026-02-01T00:00:00Z"),
                ("training_cutoff", "training_cutoff: 1.7e+9, holdout_end: 2026-02-01T00:00:00Z"),
                ("holdout_end", "training_cutoff: 2026-01-01T00:00:00Z, holdout_end: '1800000000'"),
            )
        ),
        (
            "policy: direct_to_trunk, review: continuous_post_integration_review}, "
            f"friction: {{conflicts: {{probability: {CURVE}}}",
            "",
            "conflict_probability is a curve over branch_age_seconds, but direct_to_trunk has no branch",
        ),
        (
            f"}}, pipeline: {{<<: {{{DEPLOY}}}, fix_forward_seconds: null",
            "",
            "pipeline.fix_forward_seconds: Input should be",
        ),
        ("}, pipeline: {trigger: per_integration", "", "pipeline.duration_seconds: Field required"),
        (
            f"}}, pipeline: {{{DEPLOY}, cadence_seconds: 60",
            "",
            "the trigger per_integration takes neither cadence_seconds nor calendar",
        ),
        *(
            (
                f"}}, pipeline: {{{DEPLOY}, basis: {{{name}: proxy}}",
                "",
                f"basis names {name}, which this pipeline does not",
            )
            for name in ("max_deployment_attempts", "calendar")
        ),
        *(
            (
                f"}}, pipeline: {{<<: {{{DEPLOY}}}, trigger: scheduled, calendar: {{timezone: UTC, "
                f"times: [{{weekday: 0, at: {at}}}]}}",
                "",
                "pipeline.calendar.times.0.at: Value error, write a local time in quotes",
            )
            for at in ("15:00", '"15:00:00,5"', '"15:00:00.1234567"')
        ),
        *(
            (f"}}, pipeline: {{<<: {{{DEPLOY}}}, duration_seconds: {wrong}", "", f"pipeline.duration_seconds{cause}")
            for wrong, cause in (
                ("[600, -1]", ".1: Input should be greater than or equal to 0"),
                ("measured", ": Value error, must be a list of seconds, such as [600]"),
            )
        ),
        (
            f"}}, pipeline: {{<<: {{{DEPLOY}}}, duration_seconds: calibrated, basis: {{duration_seconds: assumed}}",
            "",
            "the model states the basis of a calibrated value",
        ),
        (
            f"}}, pipeline: {{{DEPLOY}, max_deployment_attempts: 10001",
            "",
            "Input should be less than or equal to 10000",
        ),
    ],
)
def test_unsupported_and_invalid_integration_choices_are_never_ignored(
    tmp_path: Path, scenario: str, assumption: str, message: str | None
) -> None:
    values = "policy: short_lived_pull_request, packaging: {rule: one_increment_per_batch}, gate: direct_verification"
    text = f"  - {{name: batches, integration: {{<<: {{{values}, review: blocking_review}}, {scenario}}}}}\n"
    text = text.replace(", }", "}")
    args = batch_args(tmp_path, tmp_path / "new" / "out", text, BATCH_SETS + f"    {assumption}\n")
    result = CliRunner().invoke(app, args)
    if message is None:  # An override that changes nothing is no override.
        assert result.exit_code == 0, result.output
        return
    assert result.exit_code == 2, result.output
    assert message in result.output
    assert not (tmp_path / "new").exists()

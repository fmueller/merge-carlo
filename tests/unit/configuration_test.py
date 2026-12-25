"""Versioned, data-only configuration contracts and schema export."""

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from merge_carlo.configuration import (
    export_schemas,
    load_assumption_config,
    load_scenario_config,
)
from merge_carlo.simulation.calendars import LocalAbsence

pytestmark = pytest.mark.unit


def test_shipped_examples_validate_against_exported_schemas(tmp_path: Path) -> None:
    export_schemas(tmp_path)
    examples = Path("examples")

    for contract, name in (
        ("assumptions", "assumptions"),
        ("scenarios", "scenarios"),
        ("scenarios", "merge-queue"),
        ("scenarios", "integration-policies"),
        ("scenarios", "deployment-pipeline"),
        ("scenarios", "review-policies"),
        ("scenarios", "verification-friction"),
        ("assumptions", "verification-friction-assumptions"),
        ("assumptions", "review-policies-assumptions"),
    ):
        schema = json.loads((tmp_path / f"{contract}.schema.json").read_text(encoding="utf-8"))
        document = yaml.safe_load((examples / f"{name}.yaml").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(document)

    load_assumption_config(examples / "assumptions.yaml")
    load_scenario_config(examples / "scenarios.yaml")


def test_export_is_deterministic_and_documents_effort_composition(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"

    export_schemas(first)
    export_schemas(second)

    assert (first / "assumptions.schema.json").read_bytes() == (second / "assumptions.schema.json").read_bytes()
    assert {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in first.iterdir()} == {
        "assumptions.schema.json": "3c3df4bf97052fb303cd05fb2d54c1ef3969ec1b14a3813429afdb2975e7824a",
        "scenarios.schema.json": "d4b2dd9bb354ab944e51f52eaea360aca1ffb57205e86a3161b219dc247c7b86",
    }
    scenarios = json.loads((first / "scenarios.schema.json").read_text(encoding="utf-8"))
    assert "default" not in scenarios["properties"]["comparisons"]  # an empty list is rejected
    schema = json.loads((first / "assumptions.schema.json").read_text(encoding="utf-8"))
    multiplier = schema["$defs"]["AssumptionSetConfig"]["properties"]["effort_multiplier"]
    composition = "ceil(sampled active-service seconds × effort_multiplier × effort_factor of the origin)"
    assert composition in multiplier["description"]
    assert "minimum of one second" in multiplier["description"]


def test_exported_schema_rejects_nonpositive_empirical_service(tmp_path: Path) -> None:
    export_schemas(tmp_path)
    schema = json.loads((tmp_path / "assumptions.schema.json").read_text(encoding="utf-8"))
    document = yaml.safe_load(Path("examples/assumptions.yaml").read_text(encoding="utf-8"))
    document["assumptions"][0]["active_service"] = {"kind": "empirical", "seconds": [10, 0]}

    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(document)


@pytest.mark.parametrize("loader", [load_assumption_config, load_scenario_config])
def test_configuration_rejects_unknown_keys_and_unsafe_yaml(loader: object, tmp_path: Path) -> None:
    assert callable(loader)
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text("schema_version: 1\nunknown: true\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid configuration"):
        loader(unknown)

    marker = tmp_path / "executed"
    unsafe = tmp_path / "unsafe.yaml"
    unsafe.write_text(f"!!python/object/apply:os.system ['touch {marker}']\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid configuration"):
        loader(unsafe)
    assert not marker.exists()


def test_scenario_rejects_unbounded_additive_demand(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        """schema_version: 1
scenarios:
  - name: excessive
    demand:
      kind: additive_ai
      fraction: 1000000000
""",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="invalid configuration"):
        load_scenario_config(path)


def test_calendar_times_reject_offsets_and_absences_normalize_fixed_offsets(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        """schema_version: 1
scenarios:
  - name: capacity
    calendars:
      - name: duty
        timezone: Europe/Berlin
        windows:
          - name: morning
            weekday: 0
            start: 09:00:00+02:00
            end: 12:00:00
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid configuration"):
        load_scenario_config(path)

    path.write_text(
        """schema_version: 1
scenarios:
  - name: absent
    absences:
      - reviewer: reviewer-1
        absences:
          - start: 2026-01-01T09:00:00+02:00
            end: 2026-01-01T10:00:00+02:00
""",
        encoding="utf-8",
    )
    interval = load_scenario_config(path).scenarios[0].absences[0].absences[0]

    LocalAbsence(interval.start, interval.end)


def test_export_refuses_nonempty_output_without_changing_it(tmp_path: Path) -> None:
    out = tmp_path / "schemas"
    out.mkdir()
    existing = out / "keep.txt"
    existing.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError, match="output directory must be empty or absent"):
        export_schemas(out)

    assert existing.read_text(encoding="utf-8") == "keep"


def test_export_creates_missing_parent_directories(tmp_path: Path) -> None:
    out = tmp_path / "missing" / "nested" / "schemas"

    export_schemas(out)

    assert (out / "assumptions.schema.json").is_file()

"""Versioned, data-only configuration contracts and schema export."""

import hashlib
import json
import re
from datetime import datetime, time
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from pydantic import ValidationError

from merge_carlo.calibration import EmpiricalDuration
from merge_carlo.configuration import (
    AssumptionConfig,
    MergeQueueConfig,
    ScenarioConfig,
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
        "assumptions.schema.json": "4f3e00cd4332dc32a9004914529d866f4394198187f05c494a90406dbd494337",
        "quality-signals.schema.json": "709810457010d30f0111fe3e9e35f74fe4db91ae8886705f47a67ad926040a60",
        "scenarios.schema.json": "f8c967f25e59e282e475e89f3f24f2c4bba23644e286910f1df990feab6e49ea",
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


def test_merges_keep_every_value_and_reject_unclear_ones(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"

    def queue(text: str) -> MergeQueueConfig | None:
        path.write_text(
            "schema_version: 1\nscenarios:\n"
            "  - {name: a, merge_queue: &a {build_seconds: [1], max_builds: 5}}\n"
            "  - {name: b, merge_queue: &b {<<: *a, max_group_size: 2}}\n"
            f"  - {{name: c, merge_queue: {{{text}}}}}\n",
            encoding="utf-8",
        )
        return load_scenario_config(path).scenarios[2].merge_queue

    assert queue("<<: *b, max_builds: 7") == MergeQueueConfig(build_seconds=(1,), max_builds=7, max_group_size=2)
    # Both mappings hold the same entries of a, so there is nothing to choose between.
    assert queue("<<: [*a, *b]") == MergeQueueConfig(build_seconds=(1,), max_builds=5, max_group_size=2)
    assert queue("<<: [*a, {max_builds: 5}]") == MergeQueueConfig(build_seconds=(1,), max_builds=5)
    assert queue("max_builds: 7, <<: [*a, {max_builds: 6}]") == MergeQueueConfig(build_seconds=(1,), max_builds=7)
    for text, message in (
        ("<<: [*a, {max_builds: 6}]", "line 5: more than one mapping after << sets the key max_builds"),
        ("<<: 3", "line 5: << needs a mapping or a list of mappings"),
        ("<<: [*a, 3]", "line 5: << needs a mapping or a list of mappings"),
        ("? [1] : 2", "line 5: a key must be a single value"),
        ("on: 1", "line 5: the key on is not text, and every known key is; remove it"),
        ("build_seconds: [1], '[key]': 1", "scenarios.2.merge_queue.[key]: Extra inputs"),
        ("build_seconds: [1], basis: {'[key]': proxy}", "scenarios.2.merge_queue.basis.[key]: Input should be"),
        ("build_seconds: [1], =: 1", "scenarios.2.merge_queue.=: Extra inputs"),
        (f"{'k' * 600}: 1, {'k' * 600}: 2", "is set on line 5 and again on line 5; join them or delete one"),
        (", ".join(f"k{i}: 1" for i in range(101)), "the block on line 5 has more than 100 keys"),
        ("max_builds: " + ":".join(["1"] * 6_000), "line 5: the number is too long; write it without colons"),
        ("<<: *a, basis: &self {max_builds: *self}", "the block on line 5 contains an alias of itself"),
    ):
        with pytest.raises(ValueError, match=re.escape(message)):
            queue(text)


def test_a_set_of_many_numbers_still_loads(tmp_path: Path) -> None:
    # v0.1.1 accepts a set as a list of numbers.
    path = tmp_path / "assumptions.yaml"
    numbers = ", ".join(f"{index}.5" for index in range(101))
    path.write_text(
        "schema_version: 1\nassumptions:\n"
        f"  - {{name: a, active_service: {{kind: empirical, seconds: !!set {{{numbers}}}}}}}\n",
        encoding="utf-8",
    )
    service = load_assumption_config(path).assumptions[0].active_service
    assert isinstance(service, EmpiricalDuration)
    assert sorted(service.seconds) == [index + 0.5 for index in range(101)]


def test_aliases_cannot_multiply_a_small_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "scenarios.yaml"
    lists = "".join(f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]\n" for i in range(1, 8))
    path.write_text("schema_version: 1\na0: &a0 [1]\n" + lists, encoding="utf-8")
    with pytest.raises(ValueError, match="aliases expand the file to more than 3000000 keys and values"):
        load_scenario_config(path)

    path.write_text(
        "schema_version: 1\nscenarios:\n"  # 5: a mapping, its two keys, 1 and a list
        "  - {name: c, merge_queue: &q {build_seconds: [1, 1]}}\n"  # 9, of which 5 are in the queue
        "  - {name: d, merge_queue: *q}\n"  # 9
        "  - {name: e, merge_queue: {<<: *q, max_builds: 2}}\n",  # 11
        encoding="utf-8",
    )
    monkeypatch.setattr("merge_carlo.configuration._MAX_EXPANDED_VALUES", 34)
    load_scenario_config(path)
    monkeypatch.setattr("merge_carlo.configuration._MAX_EXPANDED_VALUES", 33)
    with pytest.raises(ValueError, match="more than 33 keys and values; repeat shorter blocks, or split the file"):
        load_scenario_config(path)


def test_an_invalid_list_that_aliases_repeat_is_reported_once() -> None:
    service = {"kind": "empirical", "seconds": ["x"] * 3}
    sets = [{"name": str(index), "active_service": service} for index in range(3)]
    absences = [{"reviewer": str(index), "absences": [{"start": "x", "end": "y"}] * 3} for index in range(3)]
    for model, document in (
        (AssumptionConfig, {"schema_version": 1, "assumptions": sets}),
        (ScenarioConfig, {"schema_version": 1, "scenarios": [{"name": str(i), "absences": absences} for i in "ab"]}),
    ):
        with pytest.raises(ValidationError) as caught:
            model.model_validate(document)
        assert caught.value.error_count() == 3  # of the first entry, and that each list it is in is then too short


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
    with pytest.raises(ValueError, match=r"calendars\.0\.windows\.0\.start: Value error, write a local time in quotes"):
        load_scenario_config(path)
    text = path.read_text(encoding="utf-8").replace("12:00:00", '"12:00:00"')
    path.write_text(text.replace("09:00:00+02:00", '"09:00:00,5"'), encoding="utf-8")
    with pytest.raises(ValueError, match="without an offset"):
        load_scenario_config(path)
    # v0.1.1 and its schema accept this window, so version 1 keeps accepting it.
    path.write_text(text.replace("09:00:00+02:00", '"09:00:00.1234567"'), encoding="utf-8")
    assert load_scenario_config(path).scenarios[0].calendars[0].windows[0].start == time(9, 0, 0, 123456)

    text = """schema_version: 1
scenarios:
  - name: absent
    absences:
      - reviewer: reviewer-1
        absences:
          - start: 2026-01-01T09:00:00+02:00
            end: 2026-01-01T10:00:00+02:00
"""
    path.write_text(text, encoding="utf-8")
    interval = load_scenario_config(path).scenarios[0].absences[0].absences[0]

    LocalAbsence(interval.start, interval.end)
    for number in ("1700000000", "'1700000000'", "'1.5'"):
        path.write_text(text.replace("2026-01-01T09:00:00+02:00", number), encoding="utf-8")
        with pytest.raises(ValueError, match=r"absences\.0\.start: Value error, must be a date and time, such as 2026"):
            load_scenario_config(path)
    path.write_text(text.replace("T09:00:00+02:00", "").replace("T10:00:00+02:00", "T10:00:00"), encoding="utf-8")
    assert load_scenario_config(path).scenarios[0].absences[0].absences[0].start == datetime(2026, 1, 1)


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

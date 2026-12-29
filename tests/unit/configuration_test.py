"""Versioned, data-only configuration contracts and schema export."""

import hashlib
import json
import re
from datetime import datetime, time
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from merge_carlo import calibration, configuration, quality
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


class _EditorLoader(yaml.SafeLoader):
    """Keep unquoted times as text, as editors do. PyYAML turns them into date objects."""

    yaml_implicit_resolvers = {
        first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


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
        ("scenarios", "batch-merge-queue"),
        ("assumptions", "verification-friction-assumptions"),
        ("assumptions", "review-policies-assumptions"),
        ("assumptions", "batch-merge-queue-assumptions"),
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
        "assumptions.schema.json": "9c983958794ab5b674707dc5c11349e41eaef4d078a818aa43ddd927a962d267",
        "quality-signals.schema.json": "709810457010d30f0111fe3e9e35f74fe4db91ae8886705f47a67ad926040a60",
        "scenarios.schema.json": "6c90a9b5afd576f5a898722498098dd941946f6b24ff08b2fbca2802a3ce0bc8",
    }
    scenarios = json.loads((first / "scenarios.schema.json").read_text(encoding="utf-8"))
    assert "default" not in scenarios["properties"]["comparisons"]  # an empty list is rejected
    # `format` needs a UTC offset, which local times do not have. Only the times of a fitted curve need one.
    assert {name for name, part in scenarios["$defs"].items() if '"format"' in json.dumps(part)} == {"CurveFitConfig"}
    schema = json.loads((first / "assumptions.schema.json").read_text(encoding="utf-8"))
    multiplier = schema["$defs"]["AssumptionSetConfig"]["properties"]["effort_multiplier"]
    composition = "ceil(sampled active-service seconds × effort_multiplier × effort_factor of the origin)"
    assert composition in multiplier["description"]
    assert "minimum of one second" in multiplier["description"]


def test_exported_schemas_and_loaders_agree_on_limits_of_single_values(tmp_path: Path) -> None:
    export_schemas(tmp_path)
    assumptions = json.loads((tmp_path / "assumptions.schema.json").read_text(encoding="utf-8"))
    assert assumptions["$defs"]["EmpiricalDuration"]["properties"]["seconds"]["maxItems"] == 100_000  # as in the loader
    path = tmp_path / "input.yaml"
    empirical = "{schema_version: 1, assumptions: [{name: a, active_service: {kind: empirical, seconds: [10, VALUE]}}]}"
    abandonment = (
        "{schema_version: 1, assumptions: [{name: a, active_service: {kind: constant, seconds: 1}, "
        "abandonment: {probability: 1, elapsed_seconds: [10, VALUE]}}]}"
    )
    trace = "{schema_version: 1, execution: {trace_replications: [VALUE]}, scenarios: []}"
    name = "{schema_version: 1, scenarios: [{name: VALUE}]}"
    friction = """
schema_version: 1
scenarios:
  - name: a
    integration:
      policy: short_lived_pull_request
      packaging: {rule: one_increment_per_batch}
      gate: direct_verification
      review: blocking_review
    friction: """
    flakes = friction + "{retries: {max_attempts: 1, flake_probability: CURVE}}"
    conflicts = friction + "{conflicts: {probability: CURVE}}"
    delays = friction + "{conflicts: {probability: 0, delay_seconds: CURVE}}"
    fitted = friction + (
        "{conflicts: {probability: 0, basis: {delay_seconds: proxy}, delay_seconds: {input: batch_size, "
        "points: [{at: 1, value: 0}, {at: 2, value: 1}], fit: {evidence: e, training_cutoff: '2026-01-01T00:00:00Z', "
        "holdout_end: '2026-02-01T00:00:00Z', holdout_status: VALUE}}}}"
    )
    curve = "{input: batch_size, points: [{at: 1, value: 0}, {at: 2, value: VALUE}]}"
    start = "{schema_version: 1, execution: {observation_start: VALUE}, scenarios: []}"
    local = ("2026-09-07", "2026-9-7 9:00:00", "'2026-09-07 09:00'", "'2026-09-07T09:00:00,5'")
    absence = (
        "{schema_version: 1, scenarios: [{name: a, absences: [{reviewer: r, absences: [{start: VALUE, end: END}]}]}]}"
    )
    naive, aware = absence.replace("END", "'2026-10-01'"), absence.replace("END", "'2026-10-01T00:00:00Z'")
    offsets = ("2026-9-7 9:00:00 +2", "'2026-09-07T09:00-05:00'", "'2026-09-07T09:00:00Z'")
    for contract, text, accepted, refused, message in (
        ("assumptions", empirical, ("0.5",), ("0",), "active_service.seconds.1: Input should be greater than 0"),
        ("assumptions", abandonment, ("0.5",), ("0", "-1"), "elapsed_seconds.1: Input should be greater than 0"),
        ("scenarios", trace, ("0", "1.0"), ("-1",), "trace_replications.0: Input should be greater than or equal to 0"),
        ("scenarios", name, ("base",), ("baseline",), "scenario names must be unique and cannot be baseline"),
        ("scenarios", friction + "VALUE", (), ("{}",), "friction needs retries, conflicts or both"),
        ("scenarios", flakes, ("1",), ("1.5",), "flake_probability must be between zero and"),
        ("scenarios", conflicts, ("1",), ("1.5",), "probability must be between zero and one"),
        ("scenarios", delays, ("1.5",), ("-1",), "value: Input should be greater than or equal"),
        ("scenarios", fitted, ("pass",), ("fail", "insufficient_evidence"), "did not pass its temporal holdout"),
        ("scenarios", start, local, ("'2026-09-07T09:00z'", *offsets), "observation_start must be a naive local"),
        ("scenarios", naive, local, ("1700000000", "'1700000000'"), "start: Value error, must be a date and time"),
        ("scenarios", aware, offsets, ("'09:00'",), "start: Input should be a valid datetime"),
    ):
        schema = Draft202012Validator(json.loads((tmp_path / f"{contract}.schema.json").read_text(encoding="utf-8")))
        loader = load_assumption_config if contract == "assumptions" else load_scenario_config
        for value in (*accepted, *refused):
            document = text.replace("CURVE", curve).replace("VALUE", value)
            assert schema.is_valid(yaml.load(document, Loader=_EditorLoader)) == (value in accepted), (message, value)
            path.write_text(document, encoding="utf-8")
            if value in accepted:
                loader(path)
            else:
                with pytest.raises(ValueError, match=re.escape(message)):
                    loader(path)
    path.write_text(abandonment.replace("VALUE", ".inf"), encoding="utf-8")  # JSON Schema has no word for this
    with pytest.raises(ValueError, match=re.escape("elapsed_seconds.1: Input should be a finite number")):
        load_assumption_config(path)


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


def test_merges_take_the_first_value_and_reject_unclear_keys(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"

    def queue(text: str) -> MergeQueueConfig | None:
        path.write_text(
            "schema_version: 1\nscenarios:\n"
            "  - {name: a, merge_queue: &a {build_seconds: [1], max_builds: 5}}\n"
            "  - {name: b, merge_queue: &b {<<: *a, max_group_size: 2}}\n"
            f"  - {{name: c, merge_queue: &c {{{text}}}}}\n",
            encoding="utf-8",
        )
        return load_scenario_config(path).scenarios[2].merge_queue

    assert queue("<<: *b, max_builds: 7") == MergeQueueConfig(build_seconds=(1,), max_builds=7, max_group_size=2)
    assert queue("<<: [*a, *b]") == MergeQueueConfig(build_seconds=(1,), max_builds=5, max_group_size=2)
    assert queue("max_builds: 7, <<: [*a, {max_builds: 6}]") == MergeQueueConfig(build_seconds=(1,), max_builds=7)
    # The first block wins, as in version 0.1.1, also over a value that only looks the same.
    five = MergeQueueConfig(build_seconds=(1,), max_builds=5)
    for text in (
        "<<: [*a, {max_builds: 6, build_seconds: [2]}]",
        "<<: [{max_builds: 5}, {max_builds: '5'}, *a]",
        "<<: [{<<: [{max_builds: 5}, {max_builds: 6}]}, {max_builds: 7}, *a]",
        "<<: *c, max_builds: 5, build_seconds: [1]",
        "<<: {<<: *c, max_builds: 6}, max_builds: 5, build_seconds: [1]",
    ):
        assert queue(text) == five
    longest = queue(f"build_seconds: [1], max_group_size: {'9' * 4300}")
    assert longest == MergeQueueConfig(build_seconds=(1,), max_group_size=10**4300 - 1)
    for text, message in (
        ("<<: [{max_builds: '5'}, *a]", "scenarios.2.merge_queue.max_builds: write 5 without quotes"),
        ("build_seconds: &s [{<<: *c}]", "the block on line 5 contains an alias of itself"),
        ("<<: [&d {<<: *c}, *d]", "the block on line 5 merges a block around it, so no alias can repeat it"),
        ("<<: 3", "line 5: << needs a mapping or a list of mappings"),
        ("<<: [*a, 3]", "line 5: << needs a mapping or a list of mappings"),
        ("? [1] : 2", "line 5: a key must be a single value"),
        ("build_seconds: [1], '': 1", "scenarios.2.merge_queue: a key is empty; write its name or remove it"),
        (
            f"build_seconds: [1]}}, demand: {{kind: '{'k ' * 300}'",
            "k k …' found using 'kind' does not match any of the",
        ),
        (
            f"build_seconds: [1]}}, calendars: [{{name: {'n' * 1_001}, timezone: UTC, windows: []}}], bypass: {{",
            "scenarios.2.calendars.0.name: String should have at most 1000 characters",
        ),
        ("? : 1", "line 5: a key is empty; write its name or remove it"),
        ("on: 1", "line 5: the key on is not text, and every known key is; remove it"),
        ("build_seconds: [1], '[key]': 1", "scenarios.2.merge_queue.[key]: Extra inputs"),
        ("build_seconds: [1], basis: {'[key]': proxy}", "scenarios.2.merge_queue.basis.[key]: Input should be"),
        ("build_seconds: [1], =: 1", "scenarios.2.merge_queue.=: Extra inputs"),
        (f"{'k' * 600}: 1, {'k' * 600}: 2", "is set on line 5 and again on line 5; join them or delete one"),
        (", ".join(f"k{i}: 1" for i in range(101)), "the block on line 5 has more than 100 keys"),
        ("max_builds: " + ":".join(["1"] * 6_000), "line 5: the number for max_builds is too long; write it without"),
        (f"build_seconds: [1{'0' * 400}.{'0' * 2_000}]", "build_seconds.0: Input should be a finite number"),
        # The largest number that Python writes has 4300 digits, and this one has one more.
        (f"max_builds: {hex(10**4300)}", "line 5: the number for max_builds has more than 4300 digits"),
        (f"build_seconds: [1{'0' * 4300}]", "line 5: the number for build_seconds has more than 4300 digits"),
        (
            f"build_seconds: [1], max_builds: '{'9' * 4000}'",
            f"write {'9' * 80}… without quotes; YAML reads {'9' * 80}… as text",
        ),
        ("<<: *a, basis: &self {max_builds: *self}", "the block on line 5 contains an alias of itself"),
    ):
        with pytest.raises(ValueError, match=re.escape(message)):
            queue(text)


def test_a_long_chain_of_merges_loads_like_a_flat_list(tmp_path: Path) -> None:
    path = tmp_path / "assumptions.yaml"
    chain = "&s0 {name: s0, active_service: {kind: constant, seconds: 1}}"
    chain += "".join(f", &s{index} {{<<: *s{index - 1}, name: s{index}}}" for index in range(1, 400))
    for text in (
        f"<<: {{assumptions: [{chain}]}}\nassumptions: [*s399]\n",
        f"assumptions: [{chain}]\n<<: {{assumptions: [*s399]}}\n",
    ):
        path.write_text(f"schema_version: 1\n{text}", encoding="utf-8")
        assert load_assumption_config(path).assumptions[-1].name == "s399"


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
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", 34)
    load_scenario_config(path)
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", 33)
    with pytest.raises(ValueError, match="more than 33 keys and values; repeat shorter blocks or texts, or split"):
        load_scenario_config(path)

    # Merges count what they copy, even if a later block replaces all of it or there is nothing to copy.
    path.write_text(
        "schema_version: 1\nq: &q {a: 1}\nr: {<<: [" + "*q, " * 10 + "]}\ns: {<<: [&e {}" + ", *e" * 9 + "]}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", 30)
    with pytest.raises(ValueError, match="scenarios: Field required"):
        load_scenario_config(path)
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", 29)
    with pytest.raises(ValueError, match="more than 29 keys and values"):
        load_scenario_config(path)


@pytest.mark.parametrize(
    ("name", "characters"), [("w" * 100, 100), ("é" * 50, 300), ("w" * 1_000, 1_000), ("!!binary " + "d3d3" * 10, 200)]
)
def test_aliases_cannot_multiply_a_long_text(
    name: str, characters: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        "schema_version: 1\nexecution:\n  calendars:\n"
        f"    - {{name: a, timezone: UTC, windows: &w [{{name: {name}, weekday: 0, start: '09:00', end: '10:00'}}]}}\n"
        "    - {name: b, timezone: UTC, windows: *w}\nscenarios: []\n",
        encoding="utf-8",
    )
    # 9 + 2 × 16 without long names; every 4 characters after the first 100 count once more, as JSON writes them.
    # Base64 can hold control characters, which JSON writes in up to five times its length.
    values = 41 + 2 * ((characters - 100) // 4)
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", values)
    load_scenario_config(path)
    monkeypatch.setattr("merge_carlo.yaml_files._MAX_EXPANDED_VALUES", values - 1)
    with pytest.raises(ValueError, match="repeat shorter blocks or texts, or split the file"):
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


def test_no_field_reads_yes_or_a_quoted_number_as_a_number(tmp_path: Path) -> None:
    export_schemas(tmp_path / "schemas")
    models = vars(calibration) | vars(quality) | vars(configuration)
    accepted, numeric = set(), 0
    for path in (tmp_path / "schemas").iterdir():
        schema = json.loads(path.read_text(encoding="utf-8"))
        for name, definition in (schema["$defs"] | {schema["title"]: schema}).items():
            for field, declared in definition.get("properties", {}).items():
                is_number = re.search(r'"type": "(number|integer)"', json.dumps(declared)) is not None
                numeric += is_number
                for value in (True, [True], *(("1", ["1"]) if is_number else ())):
                    with pytest.raises(ValidationError) as caught:
                        models[name].model_validate({field: value, "unknown": 1})
                    if not any(error["loc"][0] == field for error in caught.value.errors()):
                        accepted.add((name, field))
    assert numeric > 60
    # The loaders check schema_version themselves.
    assert {(name, field) for name, field in accepted if field != "schema_version"} == set()


def test_fractions_and_the_fixed_horizon_take_only_plain_numbers(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"
    text = """schema_version: 1
execution: {fixed_horizon_seconds: 1}
scenarios:
  - {name: a, bypass: {eligible_fraction: 1, audit_fraction: 0}, demand: {kind: replacement_ai, fraction: 0.25}}
"""
    for written, field in (
        ("eligible_fraction: 1", "scenarios.0.bypass.eligible_fraction"),
        ("audit_fraction: 0", "scenarios.0.bypass.audit_fraction"),
        (" fraction: 0.25", "scenarios.0.demand.fraction"),
        ("fixed_horizon_seconds: 1", "execution.fixed_horizon_seconds"),
    ):
        key = written.split(":")[0]
        for value, cause in (
            ("yes", "Input should be a valid number"),
            ("'0.5'", "write 0.5 without quotes; YAML reads 0.5 as text"),
        ):
            path.write_text(text.replace(written, f"{key}: {value}"), encoding="utf-8")
            with pytest.raises(ValueError, match=re.escape(f"{path.name}: {field}: {cause}")):
                load_scenario_config(path)

    for value, expected in (("0", 0), ("1", 1), ("1.0", 1), ("0.5", 0.5), ("null", None)):
        path.write_text(text.replace("eligible_fraction: 1", f"eligible_fraction: {value}"), encoding="utf-8")
        bypass = load_scenario_config(path).scenarios[0].bypass
        assert bypass is not None and (bypass.eligible_fraction, bypass.audit_fraction) == (expected, 0)


def test_trace_replications_take_only_plain_whole_numbers(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"
    for value, expected in (
        ("[0, 1]", (0, 1)),
        ("[1.0, 0.0]", (1, 0)),  # valid in the schema and in 0.1.1
        ("[0, yes]", "execution.trace_replications.1: Input should be a valid integer"),
        ("[no]", "execution.trace_replications.0: Input should be a valid integer"),
        ("['1']", "execution.trace_replications.0: write 1 without quotes; YAML reads 1 as text"),
        ("[1.5]", "execution.trace_replications.0: Input should be a valid integer, got a number with a fractional"),
        ("[-1]", "execution.trace_replications.0: Input should be greater than or equal to 0"),
        ("[2.0]", "execution: Value error, trace replication indexes must be within the execution"),
        (str([0] * 1_001), "execution.trace_replications: Tuple should have at most 1000 items"),
    ):
        path.write_text(
            f"schema_version: 1\nexecution: {{replications: 2, trace_replications: {value}}}\nscenarios: []\n",
            encoding="utf-8",
        )
        if isinstance(expected, str):
            with pytest.raises(ValueError, match=re.escape(f"{path.name}: {expected}")):
                load_scenario_config(path)
        else:
            execution = load_scenario_config(path).execution
            assert execution is not None and execution.trace_replications == expected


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
    path.write_text(text.replace("09:00:00+02:00", '"09:00:00"').replace("Europe/Berlin", "Europe"), encoding="utf-8")
    with pytest.raises(ValueError, match=r"calendars\.0: Value error, unknown timezone: 'Europe'"):
        load_scenario_config(path)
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
    path.write_text(text.replace("2026-01-01T10:00:00+02:00", "1900000000"), encoding="utf-8")
    with pytest.raises(ValueError, match=r"absences\.0\.end: Value error, must be a date and time, such as 2026"):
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

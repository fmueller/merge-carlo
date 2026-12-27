"""Quality signals keep their evidence tiers apart, and missing evidence stays unavailable."""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import yaml
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

from merge_carlo.cli import app
from merge_carlo.configuration import export_schemas, load_quality_signals
from merge_carlo.inspection import inspect_dataset, render_inspection
from merge_carlo.store import Batch, Manifest, ProjectedStore, WorkspaceKey

pytestmark = pytest.mark.unit
STAMP = "2026-04-02T00:00:00Z"
EXAMPLE = Path("examples/quality-signals.yaml")
FIXTURES = Path(__file__).parent / "fixtures"
WINDOW = {"start": "2026-01-01T00:00:00Z", "end": "2026-04-01T00:00:00Z"}
MANIFEST = Manifest(
    id=UUID(int=21),
    repository_id=91,
    api_version="2022-11-28",
    analysis_start=datetime.fromisoformat("2026-01-01T00:00:00Z"),
    analysis_end=datetime.fromisoformat("2026-04-01T00:00:00Z"),
    retrieved_at=datetime.fromisoformat(STAMP),
)
# Pull-request number: merge day and declared origin.
PULLS = {
    11: ("2026-01-10", "ai"),
    12: ("2026-01-20", "human"),
    13: (None, "unknown"),
    14: ("2026-01-15", "unknown"),
    15: (None, "non_ai_automation"),
    16: ("2025-12-20", "human"),
}


def _check(identifier: int, conclusion: str | None, day: str | None, **fields: object) -> dict[str, object]:
    return {
        "id": identifier,
        "source": "check_run",
        "scope": "pull_request_head",
        "head_sha": "a" * 40,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "completed_at": day and f"{day}T00:00:00Z",
        "observed_at": STAMP,
        **fields,
    }


def _status(identifier: int, conclusion: str | None, day: str, name: str | None = "ci") -> dict[str, object]:
    created_at = f"{day}T00:00:00Z"
    fields = {"source": "commit_status", "created_at": created_at, "check": {"name": name}}
    return _check(identifier, conclusion, None, **fields, **({} if conclusion else {"status": "pending"}))


CHECKS = {
    # The failure on 11 January ran on trunk after the merge. GitHub lists it for the same commit.
    11: [
        _check(1, "failure", "2026-01-08"),
        _check(2, "success", "2026-01-10"),
        _check(3, "failure", "2026-01-11"),
    ],
    12: [
        _check(4, "success", "2026-01-18"),
        _check(5, "cancelled", "2026-01-18"),
        _check(6, None, None, started_at="2026-01-18T00:00:00Z"),
        _check(7, "failure", None, started_at="2026-01-18T00:00:00Z"),
        # Two reports of one check, so the first is not unfinished. The third came after the merge.
        _status(31, None, "2026-01-17"),
        _status(32, "success", "2026-01-18"),
        _status(33, None, "2026-01-21"),
    ],
    14: [_check(8, "timed_out", "2026-01-14")],
    15: [_status(9, "error", "2026-01-19"), _status(34, None, "2026-01-20"), _status(35, None, "2026-01-19", "other")],
    # None of these is a verdict.
    16: [
        _check(identifier, conclusion, "2025-12-19")
        for identifier, conclusion in enumerate(("skipped", "neutral", "stale", "action_required"), 10)
    ],
}


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    path = tmp_path / "dataset.sqlite"
    pulls: list[dict[str, object]] = []
    batches = []
    for number, (merged, origin) in PULLS.items():
        merged_at = merged and f"{merged}T00:00:00Z"
        pr_id = number + 1000
        pulls.append(
            {
                "id": pr_id,
                "number": number,
                "state": "closed" if merged else "open",
                "created_at": "2025-12-01T00:00:00Z",
                "updated_at": STAMP,
                "merged_at": merged_at,
                "observed_at": STAMP,
                "head": {"sha": "a" * 40},
            }
        )
        feature = {
            "id": pr_id,
            "readiness_basis": "unknown",
            "readiness_policy": "strict",
            "origin": origin,
            "origin_basis": "unmapped" if origin == "unknown" else "synthetic",
            "fit_eligible": False,
            "fit_exclusion_reason": "unknown_readiness",
            "basis": "derived",
        }
        batches.append(Batch("derived_features", [feature], pr_id=pr_id))
        if number == 13:
            batches.append(Batch("ci_observations", [], pr_id=pr_id, status="not_requested"))
        elif number == 14:
            batches.append(Batch("ci_observations", CHECKS[14], pr_id=pr_id, status="partial", reason="page_limit"))
        else:
            batches.append(Batch("ci_observations", CHECKS[number], pr_id=pr_id))
    group = _check(20, "failure", "2026-01-19", scope="merge_group")
    batches.append(Batch("ci_observations", [group], pr_id=1012, scope="merge_group"))
    trunk = _check(21, "failure", "2026-01-19", scope="trunk")
    batches.append(Batch("ci_observations", [trunk], pr_id=1012, scope="trunk"))
    with ProjectedStore(path, WorkspaceKey.create(tmp_path / "private")) as store:
        store.save(MANIFEST, [Batch("pull_requests", pulls), *batches])
    return path


@pytest.fixture
def signals(tmp_path: Path) -> Callable[..., Path]:
    def write(**tiers: object) -> Path:
        path = tmp_path / "signals.yaml"
        path.write_text(json.dumps({"schema_version": 1, "repository_id": 91, **tiers}), encoding="utf-8")
        return path

    return write


def _tier(*found: dict[str, object], completeness: str = "complete", **fields: object) -> dict[str, object]:
    return {"window": WINDOW, "completeness": completeness, "basis": "observed", "signals": list(found), **fields}


def test_example_is_described_by_tier_beside_the_unchanged_report(
    runner: CliRunner, dataset: Path, tmp_path: Path
) -> None:
    args = ["inspect", "--dataset", str(dataset), "--out"]
    plain, described = tmp_path / "plain", tmp_path / "described"

    assert runner.invoke(app, [*args, str(plain)]).exit_code == 0
    result = runner.invoke(app, [*args, str(described), "--quality-signals", str(EXAMPLE)])

    assert result.exit_code == 0, result.output
    assert "Quality signals that name a pull request outside the dataset: 1." in result.output.splitlines()
    report = json.loads((described / "inspection.json").read_text(encoding="utf-8"))
    quality = report.pop("quality_signals")
    assert report == json.loads((plain / "inspection.json").read_text(encoding="utf-8"))
    before, heading, rest = (described / "report.md").read_text(encoding="utf-8").partition("## Quality signals\n")
    section, limitations, after = rest.partition("## Extraction limitations\n")
    assert before + limitations + after == (plain / "report.md").read_text(encoding="utf-8")
    assert heading + section == (FIXTURES / "quality-signals-report.md").read_text(encoding="utf-8")

    tiers = quality["tiers"]
    checks = tiers["pre_merge_failure"]
    assert (checks["status"], checks["signals"]) == ("partial", 3)
    assert checks["conclusions"] == {
        "action_required": 1,
        "cancelled": 1,
        "error": 1,
        "failure": 1,
        "neutral": 1,
        "skipped": 1,
        "stale": 1,
        "success": 3,
        "timed_out": 1,
    }
    # The check that had not finished, the repeated status of 15 and its other one.
    assert checks["missing"]["checks_unfinished"] == 3
    assert checks["missing"]["checks_after_merge"] == 2
    assert {name: tier["denominator"]["pull_requests"] for name, tier in tiers.items()} == {
        "pre_merge_failure": 3,
        "static_analysis_finding": 3,
        "confirmed_defect": 3,
        "production_incident": 3,
        "revert": 3,
        "remediation_change": 3,
    }
    # The unlinked defect, and the incident of an unknown pull request, belong to no origin.
    assert tiers["confirmed_defect"]["denominator"]["by_origin"] == {
        "human": {"pull_requests": 1, "with_signal": 0},
        "ai": {"pull_requests": 1, "with_signal": 1},
        "non_ai_automation": {"pull_requests": 0, "with_signal": 0},
        "unknown": {"pull_requests": 1, "with_signal": 0},
    }
    assert tiers["production_incident"]["linkage"]["outside_dataset"] == {
        "count": 1,
        "listed": [{"signal": 5, "pull_request": 99}],
    }
    assert {name: row["value"] for name, row in quality["unsupported"].items()} == {
        "defect_escape_rate": None,
        "policy_safety": None,
        "security_risk_change": None,
    }


def test_missing_evidence_is_unavailable_and_an_empty_complete_tier_is_not(
    dataset: Path, signals: Callable[..., Path]
) -> None:
    empty = _tier(completeness="partial")
    # From the merge of 11 to that of 12, which is outside.
    merges = {"start": "2026-01-10T00:00:00Z", "end": "2026-01-20T00:00:00Z"}
    path = signals(
        revert=_tier(window=merges),
        production_incident=empty,
        remediation_change=empty,
        static_analysis_finding=_tier(),
    )

    report: dict[str, Any] = inspect_dataset(dataset, signals=load_quality_signals(path))

    tiers = report["quality_signals"]["tiers"]
    assert {name: (tier["status"], tier["reason"], tier["signals"]) for name, tier in tiers.items()} == {
        "pre_merge_failure": ("partial", None, 3),
        "static_analysis_finding": ("complete", None, 0),
        "confirmed_defect": ("unavailable", "not_declared", None),
        "production_incident": ("unavailable", "partial_without_signals", None),
        "revert": ("complete", None, 0),
        "remediation_change": ("unavailable", "partial_without_signals", None),
    }
    assert tiers["production_incident"]["denominator"] is None
    # Without the examined pull requests, nobody knows how many could have had a finding.
    assert tiers["static_analysis_finding"]["denominator"]["pull_requests"] is None
    assert tiers["revert"]["denominator"]["pull_requests"] == 2
    markdown = render_inspection(report)
    assert "| Static-analysis finding | 0 of unknown |" in markdown
    assert "| Confirmed functional defect | unavailable (not_declared) | n/a | n/a | n/a |" in markdown
    assert "| Confirmed functional defect | unavailable | unavailable |" in markdown
    assert "### Remediation change" not in markdown


@pytest.mark.parametrize(
    ("record", "status", "reason", "found"),
    [
        (None, "unavailable", "not_requested", None),
        (_check(1, "neutral", "2026-01-08"), "unavailable", "no_conclusive_check", None),
        # The shape of version 0.1.1, without source and scope.
        ({"id": 1, "status": "completed", "conclusion": "failure"}, "partial", None, 1),
    ],
)
def test_pre_merge_tier_needs_a_conclusive_check(
    tmp_path: Path,
    signals: Callable[..., Path],
    record: dict[str, object] | None,
    status: str,
    reason: str | None,
    found: int | None,
) -> None:
    pull: dict[str, object] = {"id": 1, "number": 11, "state": "open", "created_at": STAMP, "updated_at": STAMP}
    checks = (
        Batch("ci_observations", [record], pr_id=1)
        if record
        else Batch("ci_observations", [], pr_id=1, status="not_requested")
    )
    path = tmp_path / "small.sqlite"
    with ProjectedStore(path, WorkspaceKey.create(tmp_path / "small-key")) as store:
        store.save(MANIFEST, [Batch("pull_requests", [pull]), checks])

    report: dict[str, Any] = inspect_dataset(path, signals=load_quality_signals(signals()))

    tier = report["quality_signals"]["tiers"]["pre_merge_failure"]
    assert (tier["status"], tier["reason"], tier["signals"]) == (status, reason, found)
    assert (tier["denominator"] is None) == (found is None)


@pytest.mark.parametrize(
    ("checks", "unfinished"),
    [
        ([_status(2, None, "2026-01-08"), _status(1, "success", "2026-01-09")], 0),
        ([_status(2, "success", "2026-01-08"), _status(1, None, "2026-01-09")], 1),
        # Nobody knows whether two unnamed statuses belong to the same check.
        ([_status(1, None, "2026-01-08", None), _status(2, "success", "2026-01-09", None)], 1),
        # A check run and a status can share an ID.
        ([_check(1, None, None), _status(1, None, "2026-01-08"), _status(2, "success", "2026-01-09")], 1),
        # The result came after the merge on 10 January, so there was none at the merge.
        ([_status(1, None, "2026-01-08"), _status(2, "success", "2026-01-12")], 1),
        ([_check(1, None, None, started_at="2026-01-12T00:00:00Z")], 0),
    ],
)
def test_a_check_is_unfinished_if_it_had_no_result_at_the_merge(
    tmp_path: Path, signals: Callable[..., Path], checks: list[dict[str, object]], unfinished: int
) -> None:
    def pull(number: int, merged_at: str | None) -> dict[str, object]:
        row = {"number": number, "state": "closed", "created_at": STAMP, "updated_at": STAMP, "merged_at": merged_at}
        return {"id": number, **row}

    path = tmp_path / "small.sqlite"
    with ProjectedStore(path, WorkspaceKey.create(tmp_path / "small-key")) as store:
        pulls = Batch("pull_requests", [pull(11, "2026-01-10T00:00:00Z"), pull(12, None)])
        # The same check of another pull request replaces nothing in this one.
        other = Batch("ci_observations", [_status(3, "success", "2026-01-10")], pr_id=12)
        store.save(MANIFEST, [pulls, Batch("ci_observations", checks, pr_id=11), other])

    report: dict[str, Any] = inspect_dataset(path, signals=load_quality_signals(signals()))

    assert report["quality_signals"]["tiers"]["pre_merge_failure"]["missing"]["checks_unfinished"] == unfinished


def test_many_signals_outside_the_dataset_are_counted_and_the_first_named(
    dataset: Path, signals: Callable[..., Path]
) -> None:
    found = [_signal(id=i, pull_request={"number": 100 + i, "basis": "observed"}) for i in range(1, 22)]

    report: dict[str, Any] = inspect_dataset(dataset, signals=load_quality_signals(signals(revert=_tier(*found))))

    outside = report["quality_signals"]["tiers"]["revert"]["linkage"]["outside_dataset"]
    assert outside["count"] == 21
    assert [row["signal"] for row in outside["listed"]] == list(range(1, 21))
    assert "signal 20 names number 120, and more)." in render_inspection(report)


def test_timing_needs_the_merge_or_proof_that_it_had_not_happened(dataset: Path, signals: Callable[..., Path]) -> None:
    def defect(identifier: int, number: int, at: str) -> dict[str, object]:
        return {"id": identifier, "at": at, "pull_request": {"number": number, "basis": "proxy"}}

    tier = _tier(
        defect(1, 11, "2026-01-10T02:00:00+02:00"),  # the moment of the merge
        defect(2, 11, "2026-01-09T23:59:59Z"),
        defect(3, 13, STAMP),  # still open when the list was read
        defect(4, 13, "2026-04-02T00:00:01Z"),
    )
    tier["window"] = {**WINDOW, "end": "2026-05-01T00:00:00Z"}

    report: dict[str, Any] = inspect_dataset(dataset, signals=load_quality_signals(signals(confirmed_defect=tier)))

    defects = report["quality_signals"]["tiers"]["confirmed_defect"]
    assert defects["timing"] == {"after_merge": 1, "before_merge": 2, "unknown": 1}
    assert defects["detection_delay"]["measured"] == 1
    assert defects["detection_delay"]["maximum_seconds"] == 0
    assert defects["denominator"]["with_signal_outside"] == 1
    assert "The window ends after the dataset was read." in render_inspection(report)


def _signal(**fields: object) -> dict[str, object]:
    return {"id": 1, "at": "2026-01-19T00:00:00Z", **fields}


@pytest.mark.parametrize(
    ("tiers", "message"),
    [
        # A proxy cannot carry the fields of a defect, and no tier takes a failed check.
        (
            {"static_analysis_finding": _tier(_signal(severity="high"))},
            "static_analysis_finding.signals.0: unknown key",
        ),
        ({"revert": _tier(_signal(detected_by="test"))}, "revert.signals.0: unknown key"),
        ({"pre_merge_failure": _tier()}, "signals.yaml: unknown key"),
        ({"PRIVATE_NAME": 1}, "signals.yaml: unknown key"),
        ({"revert": _tier(_signal(at="PRIVATE:NAME"))}, "revert.signals.0.at: Input should be a valid datetime"),
        ({"revert": _tier(_signal(at=1768780800))}, "revert.signals.0.at: Value error, must be a date and time"),
        ({"revert": _tier(_signal(at="0001-01-01T00:00:00+02:00"))}, "revert.signals.0.at: Value error, is out of"),
        ({"revert": _tier(_signal(id="12345678"))}, "revert.signals.0.id: Input should be a valid integer"),
        ({"revert": _tier(_signal(at=WINDOW["end"]))}, "revert: Value error, every signal must be inside the window"),
        ({"revert": _tier(window={**WINDOW, "end": WINDOW["start"]})}, "window: Value error, start must be before end"),
        ({"revert": _tier(_signal()), "confirmed_defect": _tier(_signal())}, "signal IDs must be unique in the file"),
        ({"remediation_change": _tier(_signal(remediates=1))}, "remediates must be the ID of a signal of another tier"),
        ({"remediation_change": _tier(_signal(remediates=2))}, "remediates must be the ID of a signal of another tier"),
        (
            {
                "static_analysis_finding": _tier(
                    _signal(pull_request={"number": 12, "basis": "observed"}), examined_pull_requests=[11]
                )
            },
            "examined_pull_requests must include every pull request with a finding",
        ),
        ({"static_analysis_finding": _tier(examined_pull_requests=[11, 11])}, "examined_pull_requests must be unique"),
        ({"schema_version": 2}, "schema_version must be 1"),
        ({"repository_id": 92}, "repository_id of the quality signals is not that of the dataset"),
    ],
)
def test_invalid_signals_exit_2_and_write_nothing(
    runner: CliRunner,
    dataset: Path,
    signals: Callable[..., Path],
    tmp_path: Path,
    tiers: dict[str, object],
    message: str,
) -> None:
    out = tmp_path / "out"

    result = runner.invoke(
        app, ["inspect", "--dataset", str(dataset), "--out", str(out), "--quality-signals", str(signals(**tiers))]
    )

    assert result.exit_code == 2
    assert message in result.output
    assert "PRIVATE" not in result.output
    assert "12345678" not in result.output
    assert not out.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("PRIVATE: 1\nPRIVATE: 2", "a key is set on line 1 and again on line 2; join them or delete one"),
        ("2026-01-01: PRIVATE", "line 1: a key is not text"),
        (f"PRIVATE: 1{'0' * 4300}", "line 1: the number has more than 4300 digits; write a shorter one"),
        ("!!python/name:PRIVATE", "not valid YAML"),
        ("PRIVATE: !!timestamp {=: PRIVATE}", "line 1: a !!timestamp must be a single value"),
    ],
)
def test_messages_about_yaml_do_not_quote_the_file(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "signals.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match="^invalid configuration signals.yaml: ") as caught:
        load_quality_signals(path)

    assert message in str(caught.value)
    assert "PRIVATE" not in str(caught.value)
    assert "2026" not in str(caught.value)


def test_exported_schema_accepts_the_example_and_rejects_a_promoted_finding(tmp_path: Path) -> None:
    export_schemas(tmp_path / "schemas")
    schema = json.loads((tmp_path / "schemas" / "quality-signals.schema.json").read_text(encoding="utf-8"))
    document = yaml.load(EXAMPLE.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    # BaseLoader keeps times as the text that JSON Schema expects, and numbers too.
    document = json.loads(
        json.dumps(document), object_hook=lambda row: {k: int(v) if str(v).isdigit() else v for k, v in row.items()}
    )
    document["static_analysis_finding"]["examined_pull_requests"] = [11, 12, 13]
    validator = Draft202012Validator(schema)

    Draft202012Validator.check_schema(schema)
    validator.validate(document)
    document["static_analysis_finding"]["signals"][0]["severity"] = "high"
    assert not validator.is_valid(document)

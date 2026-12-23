import json
import os
import re
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from typer.testing import CliRunner

from merge_carlo import __version__
from merge_carlo.cli import app
from merge_carlo.store import ProjectedStore, WorkspaceKey
from tests.unit.documentation_test import synthetic_calibration_inputs


@pytest.mark.unit
def test_version_option_prints_the_package_version(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == __version__

    for args in (["--json", "--version"], ["--version", "--json"]):
        machine = runner.invoke(app, args)
        assert machine.exit_code == 0
        assert json.loads(machine.stdout) == {"exit_code": 0, "message": __version__, "status": "ok"}


@pytest.mark.unit
def test_help_describes_the_tool(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--help"])
    # Typer forces styled help under GITHUB_ACTIONS, which splits "--json" with ANSI codes.
    text = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)

    assert result.exit_code == 0
    assert "review capacity" in text
    assert "--json" in text


@pytest.mark.unit
def test_bare_invocation_reports_invalid_input(runner: CliRunner) -> None:
    # Exit code 2 is the documented "invalid input" code; a bare invocation
    # prints usage rather than doing anything.
    result = runner.invoke(app, [])

    assert result.exit_code == 2


@pytest.mark.unit
def test_schema_command_exports_configuration_contracts(runner: CliRunner, tmp_path: Path) -> None:
    out = tmp_path / "schemas"

    result = runner.invoke(app, ["schema", "--out", str(out)])

    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == f"Configuration schemas: {out}"
    assert sorted(path.name for path in out.iterdir()) == ["assumptions.schema.json", "scenarios.schema.json"]


@pytest.mark.unit
def test_schema_command_preserves_invalid_input_error_semantics(runner: CliRunner, tmp_path: Path) -> None:
    out = tmp_path / "schemas"
    out.mkdir()
    (out / "existing").write_text("keep", encoding="utf-8")

    result = runner.invoke(app, ["schema", "--out", str(out)])

    assert result.exit_code == 2
    assert result.stderr.strip() == "Cannot export schemas: invalid or inaccessible output."
    assert (out / "existing").read_text(encoding="utf-8") == "keep"


@pytest.mark.unit
def test_json_console_mode_reports_success_and_invalid_input(runner: CliRunner, tmp_path: Path) -> None:
    out = tmp_path / "schemas"

    success = runner.invoke(app, ["--json", "schema", "--out", str(out)])
    failure = runner.invoke(app, ["--json", "schema", "--out", str(out)])

    assert success.exit_code == 0
    assert json.loads(success.stdout) == {
        "exit_code": 0,
        "message": f"Configuration schemas: {out}",
        "status": "ok",
    }
    assert failure.exit_code == 2
    assert failure.stderr == ""
    assert json.loads(failure.stdout) == {
        "exit_code": 2,
        "message": "Cannot export schemas: invalid or inaccessible output.",
        "status": "error",
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["schema"], "Missing option '--out'"),
        (["demo", "--out", "out", "--replications", "0"], "Invalid value for '--replications'"),
        (["unknown"], "No such command 'unknown'"),
    ],
)
def test_json_console_mode_structures_parser_errors(runner: CliRunner, args: list[str], message: str) -> None:
    result = runner.invoke(app, ["--json", *args])

    assert result.exit_code == 2
    assert result.stderr == ""
    record = json.loads(result.stdout)
    assert record["exit_code"] == 2
    assert record["status"] == "error"
    assert message in record["message"]


@pytest.mark.unit
def test_validate_strict_exits_four_only_for_failed_criteria(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from merge_carlo.validation import ValidationResult

    source = tmp_path / "evidence.json"
    failed = ValidationResult.model_construct(status="fail")
    monkeypatch.setattr("merge_carlo.cli.load_validation_evidence", lambda path: object())
    monkeypatch.setattr("merge_carlo.cli.run_validation", lambda request: failed)
    monkeypatch.setattr("merge_carlo.cli.write_validation", lambda result, out: None)

    exploratory = runner.invoke(app, ["validate", "--input", str(source), "--out", str(tmp_path / "out")])
    strict = runner.invoke(
        app,
        ["validate", "--input", str(source), "--out", str(tmp_path / "strict"), "--strict"],
    )

    assert exploratory.exit_code == 0
    assert "failed with warnings" in exploratory.stdout
    assert strict.exit_code == 4
    assert f"Validation fail: {tmp_path / 'strict' / 'report.md'}" in strict.stdout
    assert strict.stderr == ""

    machine = runner.invoke(
        app,
        ["--json", "validate", "--input", str(source), "--out", str(tmp_path / "machine"), "--strict"],
    )
    assert machine.exit_code == 4
    assert json.loads(machine.stdout) == {
        "exit_code": 4,
        "message": f"Validation fail: {tmp_path / 'machine' / 'report.md'}",
        "status": "error",
    }


@pytest.mark.unit
def test_incomplete_collection_status_remains_on_human_stdout(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        headers = {"Link": '<?page=2>; rel="next"'} if request.url.path.endswith("/pulls") else {}
        return httpx.Response(200, json=[], headers=headers)

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    result = runner.invoke(
        app,
        [
            "collect",
            "--repo",
            "example/repo",
            "--start",
            "2026-01-01T00:00:00Z",
            "--end",
            "2026-02-01T00:00:00Z",
            "--out",
            str(tmp_path / "out"),
            "--workspace",
            str(tmp_path / "private"),
            "--max-pages",
            "1",
        ],
    )

    assert result.exit_code == 3
    assert result.stdout.strip() == "Collection incomplete; resume to reconcile."
    assert result.stderr == ""


@pytest.mark.unit
def test_collect_cli_and_resume(runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 91} if request.url.path == "/repos/example/repo" else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    args = [
        "collect",
        "--repo",
        "example/repo",
        "--start",
        "2026-01-01T00:00:00Z",
        "--end",
        "2026-02-01T00:00:00Z",
        "--out",
        str(tmp_path / "out"),
        "--workspace",
        str(tmp_path / "private"),
    ]
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert "complete" in first.stdout
    assert (tmp_path / "out" / "dataset.sqlite").is_file()
    assert runner.invoke(app, args).exit_code == 2
    assert runner.invoke(app, [*args, "--resume"]).exit_code == 0
    (tmp_path / "out" / "unrelated").write_text("KEEP")
    assert runner.invoke(app, [*args, "--resume"]).exit_code == 2
    assert (tmp_path / "out" / "unrelated").read_text() == "KEEP"


@pytest.mark.unit
def test_collect_accepts_explicit_attribution_config(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if request.url.path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "number": 11,
                        "state": "open",
                        "created_at": "2026-01-05T00:00:00Z",
                        "updated_at": "2026-01-06T00:00:00Z",
                        "draft": False,
                        "user": {"id": 42, "type": "Bot"},
                    }
                ],
            )
        return httpx.Response(200, json=[])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    config = tmp_path / "attribution.yaml"
    config.write_text(
        "readiness_policy: created_at_proxy\nactor_origins:\n  - actor_id: 42\n    origin: ai\n    basis: assumed\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        [
            "collect",
            "--repo",
            "example/repo",
            "--start",
            "2026-01-01T00:00:00Z",
            "--end",
            "2026-02-01T00:00:00Z",
            "--out",
            str(tmp_path / "out"),
            "--workspace",
            str(tmp_path / "private"),
            "--attribution-config",
            str(config),
        ],
    )

    assert result.exit_code == 0, result.output
    with ProjectedStore(
        tmp_path / "out" / "dataset.sqlite", WorkspaceKey(tmp_path / "private"), existing_only=True
    ) as store:
        features = store.export(store.manifests()[0].id)["derived_features"]
    assert isinstance(features, list)
    assert [(row["readiness_policy"], row["origin"]) for row in features] == [("created_at_proxy", "ai")]


@pytest.mark.unit
@pytest.mark.parametrize("fail_identity", [True, False])
def test_collect_source_failures_exit_three(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_identity: bool
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if not fail_identity and request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        return httpx.Response(403)

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    result = runner.invoke(
        app,
        [
            "collect",
            "--repo",
            "example/repo",
            "--start",
            "2026-01-01T00:00:00Z",
            "--end",
            "2026-02-01T00:00:00Z",
            "--out",
            str(tmp_path / "out"),
            "--workspace",
            str(tmp_path / "private"),
        ],
    )
    assert result.exit_code == 3


@pytest.mark.unit
@pytest.mark.parametrize("failure", ["identity", "malformed", "invalid_repo", "interrupt"])
def test_collect_can_retry_after_pre_manifest_failure(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    failed = True

    def respond(request: httpx.Request) -> httpx.Response:
        if failed:
            if failure == "interrupt":
                raise KeyboardInterrupt
            return httpx.Response(403) if failure == "identity" else httpx.Response(200, json={"id": "PRIVATE"})
        return httpx.Response(200, json={"id": 91} if request.url.path == "/repos/example/repo" else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    args = [
        "collect",
        "--repo",
        "bad/path?PRIVATE" if failure == "invalid_repo" else "example/repo",
        "--start",
        "2026-01-01T00:00:00Z",
        "--end",
        "2026-02-01T00:00:00Z",
        "--out",
        str(tmp_path / "out"),
        "--workspace",
        str(tmp_path / "private"),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code != 0
    assert "PRIVATE" not in result.output
    assert not (tmp_path / "out" / "dataset.sqlite").exists()
    failed = False
    args[2] = "example/repo"
    assert runner.invoke(app, args).exit_code == 0


def _calibrate_args(paths: dict[str, Path], out: Path) -> list[str]:
    options = {
        "--dataset": paths["data/cohort/dataset.sqlite"],
        "--workspace": paths["/private/path/merge-carlo-key"],
        "--coverage": paths["data/cohort/calibration-coverage.json"],
        "--calibration-assumptions": paths["configs/calibration-assumptions.json"],
        "--human-reviewers": paths["configs/human-reviewers.json"],
        "--cutoff": "2026-09-01T00:00:00Z",
        "--timezone": "Europe/Berlin",
        "--outcome-horizon-days": 7,
        "--out": out,
    }
    return ["--json", "calibrate", *(str(part) for option in options.items() for part in option)]


def _add_extraction(paths: dict[str, Path]) -> str:
    """Store an empty second extraction ahead of the original one and return the original ID."""
    with sqlite3.connect(paths["data/cohort/dataset.sqlite"]) as database:
        ((original, manifest),) = database.execute("SELECT id, manifest FROM extractions").fetchall()
        other = str(uuid4())
        changed = json.dumps({**json.loads(manifest), "id": other})
        database.execute("INSERT INTO extractions (rowid, id, manifest) VALUES (0, ?, ?)", (other, changed))
    return str(original)


@pytest.mark.unit
def test_calibrate_selects_an_extraction_and_replaces_a_bundle_only_on_request(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(**kwargs: object) -> httpx.HTTPTransport:
        raise AssertionError("calibrate must stay offline")

    monkeypatch.setattr(httpx, "HTTPTransport", no_network)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    paths, dataset_hash = synthetic_calibration_inputs(tmp_path / "inputs")
    original = _add_extraction(paths)
    out = tmp_path / "model"
    args = [*_calibrate_args(paths, out), "--extraction", original]

    synthetic = runner.invoke(app, args)

    assert synthetic.exit_code == 0, synthetic.output
    records = [json.loads(line) for line in synthetic.stdout.splitlines()]
    assert {(record["exit_code"], record["status"]) for record in records} == {(0, "ok")}
    model = json.loads((out / "model.json").read_text(encoding="utf-8"))
    assert model["dataset_content_hash"] == dataset_hash
    assert "too_few_usable_pull_requests" in model["evidence_flags"]
    assert [record["message"] for record in records] == [
        f"Model: {out / 'model.json'}",
        "Evidence status: synthetic_demonstration",
        *(f"Evidence flag: {flag}" for flag in model["evidence_flags"]),
    ]

    coverage = paths["data/cohort/calibration-coverage.json"]
    coverage.write_text(coverage.read_text(encoding="utf-8").replace('"synthetic_data":true', '"synthetic_data":false'))
    refused = runner.invoke(app, args)
    assert refused.exit_code == 2
    assert "synthetic_demonstration" in (out / "model.json").read_text(encoding="utf-8")
    replaced = runner.invoke(app, [*args, "--overwrite"])
    assert replaced.exit_code == 0, replaced.output
    assert "Evidence status: exploratory_only" in replaced.stdout
    assert "exploratory_only" in (out / "model.json").read_text(encoding="utf-8")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("case", "exit_code", "message"),
    [
        ("coverage hash", 2, "coverage does not match the exported dataset"),
        ("coverage content", 2, "invalid calibration coverage"),
        ("coverage policy", 2, "do not match the declared readiness policy"),
        ("unknown extraction", 2, "no extraction 00000000-0000-0000-0000-000000000000"),
        ("ambiguous extraction", 2, "holds 2 extractions"),
        ("missing cohort", 2, "assumptions missing: review_effort.ai"),
        ("naive cutoff", 2, "cutoff must be timezone aware"),
        ("unknown timezone", 2, "invalid timezone"),
        ("zero horizon", 2, "--outcome-horizon-days"),
        ("only later pull requests", 2, "known readiness and author from before the training cutoff"),
        ("partial collection", 3, "complete pull-request collection required"),
        ("unreadable dataset", 3, "cannot read projected dataset"),
        ("crafted dataset", 3, "invalid dataset"),
        ("dataset without permission", 3, "cannot read projected dataset"),
        ("unreadable key", 3, "invalid private workspace"),
        ("key directory without permission", 3, "invalid private workspace"),
    ],
)
def test_calibrate_failures_name_the_cause_and_write_nothing(
    runner: CliRunner, tmp_path: Path, case: str, exit_code: int, message: str
) -> None:
    if case.endswith("without permission") and os.geteuid() == 0:
        pytest.skip("root ignores file permissions")
    paths, dataset_hash = synthetic_calibration_inputs(tmp_path / "inputs")
    dataset, workspace = paths["data/cohort/dataset.sqlite"], paths["/private/path/merge-carlo-key"]
    coverage, effort = paths["data/cohort/calibration-coverage.json"], paths["configs/calibration-assumptions.json"]
    extra: list[str] = []
    match case:
        case "coverage hash":
            coverage.write_text(coverage.read_text(encoding="utf-8").replace(dataset_hash, "b" * 64))
        case "coverage content":
            private = "private@example.com"
            invalid = {private: 1, "analysis_start": private}
            coverage.write_text(json.dumps({**json.loads(coverage.read_bytes()), **invalid}))
        case "coverage policy":
            coverage.write_text(
                json.dumps({**json.loads(coverage.read_bytes()), "readiness_policy": "created_at_proxy"})
            )
        case "unknown extraction":
            extra = ["--extraction", "00000000-0000-0000-0000-000000000000"]
        case "ambiguous extraction":
            _add_extraction(paths)
        case "missing cohort":
            assumptions = json.loads(effort.read_bytes())
            del assumptions["review_effort"]["ai"]
            effort.write_text(json.dumps(assumptions))
        case "naive cutoff":
            extra = ["--cutoff", "2026-09-01T00:00:00"]
        case "unknown timezone":
            extra = ["--timezone", "Nowhere/Land"]
        case "zero horizon":
            extra = ["--outcome-horizon-days", "0"]
        case "only later pull requests":
            # The only pull request was created exactly then.
            extra = ["--cutoff", "2026-08-04T09:00:00Z"]
        case "partial collection":
            with sqlite3.connect(dataset) as database:
                database.execute("UPDATE collection_status SET status = 'partial' WHERE kind = 'pull_requests'")
            with ProjectedStore(dataset, WorkspaceKey(workspace), existing_only=True) as store:
                changed_hash = store.content_hash(store.manifests()[0].id)
            coverage.write_text(coverage.read_text(encoding="utf-8").replace(dataset_hash, changed_hash))
        case "unreadable dataset":
            dataset.write_bytes(b"private@example.com")
        case "crafted dataset":
            with sqlite3.connect(dataset) as database:
                # Without its foreign key, the parent column may hold anything.
                database.executescript(
                    "CREATE TABLE copy AS SELECT extraction_id, CAST(pr_id AS BLOB) AS pr_id, id, payload FROM reviews;"
                    "DROP TABLE reviews; ALTER TABLE copy RENAME TO reviews;"
                )
        case "dataset without permission":
            dataset.chmod(0)
        case "unreadable key":
            (workspace / "actor.key").unlink()
        case "key directory without permission":
            workspace.chmod(0)

    result = runner.invoke(app, [*_calibrate_args(paths, tmp_path / "model"), *extra])

    workspace.chmod(0o700)
    assert result.exit_code == exit_code, result.output
    record = json.loads(result.stdout)
    assert (record["exit_code"], record["status"]) == (exit_code, "error")
    assert message in record["message"]
    assert "private@example.com" not in result.output
    assert [path.name for path in tmp_path.iterdir()] == ["inputs"]

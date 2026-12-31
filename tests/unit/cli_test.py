import json
import os
import re
import resource
import signal
import sqlite3
from collections.abc import Callable
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from typer.testing import CliRunner

from merge_carlo import __version__
from merge_carlo.cli import app
from merge_carlo.github import GitHubTransport
from merge_carlo.store import Batch, ProjectedStore, WorkspaceKey
from tests.unit.documentation_test import synthetic_calibration_inputs

DENIED = (
    "permission: GitHub denied access. Your GITHUB_TOKEN may lack a permission, or an organization policy may block "
    "it. Read access needed for a private repository:"
)
CLASSIC_TOKEN = "A fine-grained token needs the permissions in brackets, a classic token the repo scope."
NO_CHECKS = " A fine-grained personal token cannot have Checks, so use a classic token or a GitHub App token for them."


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
    assert "from review to production" in text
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
    assert sorted(path.name for path in out.iterdir()) == [
        "assumptions.schema.json",
        "quality-signals.schema.json",
        "scenarios.schema.json",
    ]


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
    assert result.stdout.splitlines() == [
        "Collection incomplete. Parts affected: 1.",
        "- pull-request list: page_limit",
        "page_limit (1): There are more pages than --max-pages allows. Repeat the collection with --resume and a "
        "higher --max-pages.",
    ]
    assert result.stderr == ""


@pytest.mark.unit
def test_rejected_and_unsupported_records_are_named_without_their_content(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pull(identifier: object, number: object) -> dict[str, object]:
        created = "2026-01-05T00:00:00Z"
        return {"id": identifier, "number": number, "state": "open", "created_at": created, "updated_at": created}

    dismissed = {"review_id": {"MARKER": ["MARKER"]}, "state": "MARKER", "dismissal_message": "MARKER"}

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            return httpx.Response(200, json=[pull(1001, 11), pull(1002, 12), pull(777123, "MARKER")])
        if path.endswith("/11/events"):
            event = {"id": 1, "event": "review_dismissed", "created_at": "2026-01-06T00:00:00Z"}
            return httpx.Response(200, json=[{"event": "MARKER"}, {**event, "dismissed_review": dismissed}])
        if path.endswith("/12/reviews"):
            return httpx.Response(200, json=[{"id": 888456, "state": "MARKER", "user": {"MARKER": "MARKER"}}])
        return httpx.Response(404 if path.endswith("/12/events") else 200, json=[])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    out = tmp_path / "out"
    args = ["--json", "collect", "--repo", "example/repo", "--out", str(out), "--workspace", str(tmp_path / "private")]
    args += ["--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    named = [
        "Collection incomplete. Parts affected: 3.",
        "- pull-request list: invalid_record",
        "- reviews of pull request 1002 (number 12): invalid_record",
        "- lifecycle events of pull request 1002 (number 12): unavailable",
    ]
    output = ""
    for extra in ([], ["--resume"]):
        result = runner.invoke(app, [*args, *extra])
        output += result.output
        assert (result.exit_code, result.stderr) == (3, "")
        records = [json.loads(line) for line in result.stdout.splitlines()]
        assert {(record["exit_code"], record["status"]) for record in records} == {(3, "error")}
        messages = [record["message"] for record in records]
        assert messages[:4] == named
        assert [message.split(":")[0] for message in messages[4:6]] == ["invalid_record (2)", "unavailable (1)"]
        assert messages[6:] == ["Dismissals with an unknown original state or review ID: 1."]

    inspected = runner.invoke(
        app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(tmp_path / "inspection")]
    )
    assert inspected.exit_code == 0, inspected.output
    assert inspected.stdout.splitlines()[2:] == messages
    markdown = (tmp_path / "inspection/report.md").read_text(encoding="utf-8")
    assert all(line in markdown for line in messages[:6])
    assert "- Stored dismissals: 1\n- Unknown original state or review ID: 1\n" in markdown
    report = (tmp_path / "inspection/inspection.json").read_text(encoding="utf-8")
    assert json.loads(report)["incomplete_collections"]["listed"][1] == {
        "kind": "reviews", "pr_id": 1002, "pr_number": 12, "status": "partial", "reason": "invalid_record",
    }  # fmt: skip
    for text in (output, inspected.output, markdown, report, (out / "dataset.sqlite").read_bytes().decode("latin-1")):
        assert not any(marker in text for marker in ("MARKER", "777123", "888456"))


@pytest.mark.unit
def test_denied_ci_succeeds_without_advising_resume_and_core_failures_still_exit_three(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = "2026-01-05T00:00:00Z"
    pulls = [
        {
            "id": identifier,
            "number": identifier + 10,
            "state": "open",
            "created_at": created,
            "updated_at": created,
            "head": {"sha": letter * 40},
        }
        for identifier, letter in ((1, "a"), (2, "b"))
    ]
    core = 200

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            return httpx.Response(200, json=pulls)
        if "/commits/" in path:
            empty = {"total_count": 0, "check_runs": []} if path.endswith("check-runs") else []
            return httpx.Response(403 if "a" * 40 in path else 200, json=empty)
        return httpx.Response(core, json=[])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    out = tmp_path / "out"
    args = ["collect", "--repo", "example/repo", "--out", str(out), "--workspace", str(tmp_path / "private")]
    args += ["--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z", "--ci-checks"]
    ci_lines = [
        "Optional CI checks could not be fully read for 1 of 2 pull requests: permission (1). This does not "
        "affect pull requests, reviews and lifecycle events. Estimates based on CI checks leave out these pull "
        "requests.",
        "Pull requests for which GitHub returned no CI check: 1. Their CI result is unknown, not successful.",
        f"{DENIED} CI checks (Checks, Commit statuses).",
        CLASSIC_TOKEN + NO_CHECKS,
    ]
    result = runner.invoke(app, args)
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout.splitlines() == ["Collection complete.", *ci_lines]

    inspected = runner.invoke(
        app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(tmp_path / "inspection")]
    )
    assert inspected.stdout.splitlines()[2:] == ci_lines
    markdown = (tmp_path / "inspection/report.md").read_text(encoding="utf-8")
    assert all(f"- {line}" in markdown for line in ci_lines)
    assert "## Incomplete collections" not in markdown
    assert "do not show which result came from a first attempt" in markdown
    assert "Partial and unavailable endpoint collections" in markdown

    core = 404
    result = runner.invoke(app, [*args, "--resume"])
    assert result.exit_code == 3
    assert result.stdout.splitlines()[0] == "Collection incomplete. Parts affected: 4."
    assert result.stdout.splitlines()[-4:] == ci_lines


@pytest.mark.unit
def test_queue_history_is_never_reported_as_no_queue(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    created = "2026-01-05T00:00:00Z"
    pull = {"id": 1, "number": 11, "state": "open", "created_at": created, "updated_at": created}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": None, "errors": [{"type": "FORBIDDEN"}]})
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        return httpx.Response(200, json=[pull] if request.url.path.endswith("/pulls") else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    lines: dict[str, list[str]] = {}
    for name, options in (("denied", ["--merge-queue"]), ("unasked", [])):
        out = tmp_path / name
        args = ["collect", "--repo", "example/repo", "--out", str(out), "--workspace", str(tmp_path / "private")]
        result = runner.invoke(
            app, [*args, "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z", *options]
        )
        assert (result.exit_code, result.stderr) == (0, "")
        lines[name] = result.stdout.splitlines()
        inspection = tmp_path / f"{name}-inspection"
        inspected = runner.invoke(app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(inspection)])
        assert inspected.stdout.splitlines()[2:] == lines[name][1:]
        report = json.loads((inspection / "inspection.json").read_text(encoding="utf-8"))
        assert report["merge_queue"]["history"]["status"] == "unavailable"
        # The head checks were not requested, whatever happened to those of the merge group.
        coverage = {
            part: {status for status, count in row["statuses"].items() if count}
            for part, row in report["endpoint_coverage"].items()
            if part.startswith("ci_observations")
        }
        group = {"ci_observations:merge_group": {"unavailable"}} if name == "denied" else {}
        assert coverage == {"ci_observations": {"not_requested"}, **group}
        markdown = (inspection / "report.md").read_text(encoding="utf-8")
        assert ("## Merge queue" in markdown) == ("No simulation assumption" in markdown) == (name == "denied")
        assert ("Partial and unavailable endpoint collections" in markdown) == (name == "denied")
    denied = "pull requests: permission (1). This does not affect pull requests, reviews and lifecycle events."
    assert lines["denied"] == [
        "Collection complete.",
        "Merge queue history: unavailable. This does not show that the repository has no queue.",
        "Merge queue settings of the default branch: unavailable (permission).",
        "Merge-group commits with checks: 0. Verification time measured: 0.",
        f"Optional merge queue events could not be fully read for 1 of 1 {denied}",
        f"Optional merge-group checks could not be fully read for 1 of 1 {denied}",
        f"{DENIED} merge queue events (Merge queues, Pull requests), merge queue settings (Merge queues), "
        "merge-group checks (Actions, Checks).",
        CLASSIC_TOKEN + NO_CHECKS,
    ]
    assert lines["unasked"] == ["Collection complete."]


@pytest.mark.unit
def test_delivery_history_never_guesses_production_and_never_changes_the_exit_code(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    created = "2026-01-05T00:00:00Z"
    deployment = {"id": 2, "sha": "a" * 40, "environment": "production", "task": "deploy", "created_at": created}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91, "default_branch": "main"})
        if request.url.path.endswith("/deployments"):
            return httpx.Response(200, json=[deployment])
        return httpx.Response(403 if request.url.path.endswith(("/activity", "/statuses")) else 200, json=[])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    args = ["collect", "--repo", "example/repo", "--workspace", str(tmp_path / "private")]
    args += ["--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    declared = ["--production-environment", "Production"]
    refused = runner.invoke(app, [*args, "--out", str(tmp_path / "refused"), *declared])
    assert (refused.exit_code, (tmp_path / "refused").exists()) == (2, False)
    assert "needs --delivery-history" in refused.output

    lines: dict[str, list[str]] = {}
    for name, options in (("undeclared", []), ("declared", declared)):
        out = tmp_path / name
        result = runner.invoke(app, [*args, "--out", str(out), "--delivery-history", *options])
        assert (result.exit_code, result.stderr) == (0, "")
        lines[name] = result.stdout.splitlines()
        assert "--resume" not in result.stdout
        inspection = tmp_path / f"{name}-inspection"
        inspected = runner.invoke(app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(inspection)])
        assert inspected.stdout.splitlines()[2:] == lines[name][1:]
        markdown = (inspection / "report.md").read_text(encoding="utf-8")
        assert all(f"- {line}" in markdown for line in lines[name][1:])
        assert "a declared environment counts as production" in markdown
    unstated = "conflict work (not_stated), review tool metadata (not_stated)"
    trunk = "trunk updates (permission), trunk checks (permission)"
    assert lines["undeclared"] == [
        "Collection complete.",
        "Production deployment history: unavailable. Deployments stored: 1, none to an environment declared with "
        "--production-environment. This does not show that there is no pipeline.",
        "Updates of the default branch: none stored. Checks on it: 0.",
        "Direct commits to the default branch: unavailable. Pushes stored: 0.",
        f"Optional delivery history that is not complete: {trunk}, {unstated}. This does not affect pull "
        "requests, reviews and lifecycle events.",
        f"{DENIED} trunk updates (Contents), trunk checks (Actions, Checks).",
        CLASSIC_TOKEN + NO_CHECKS,
    ]
    assert lines["declared"][1] == (
        "Production deployment history: partial. Deployments: 1. With a success: 0. With a failure or error: 0. "
        "Retries after a failure: 0. Redeployments: 0. Rollbacks: 0. Relation to earlier ones unknown: 0."
    )
    assert "deployment statuses (permission), trunk updates" in lines["declared"][-3]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status", "cause"),
    [
        (401, "authentication: GITHUB_TOKEN is not set, or GitHub rejected it. Set a valid token if you want this "
        "data."),
        (403, "permission: GitHub denied access. Your GITHUB_TOKEN may lack a permission, or an organization policy "
        "may block it."),
        (404, "unavailable: GitHub returned nothing or did not find it. That can be normal, for example if there is no "
        "such data or GitHub deleted it. If you expect data, your GITHUB_TOKEN may lack access."),
    ],
)  # fmt: skip
def test_one_cause_for_all_optional_data_is_explained_once_with_the_access_of_each_part(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, cause: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    created = "2026-01-05T00:00:00Z"
    pulls = [
        {"id": number, "number": number, "state": "open", "created_at": created, "updated_at": created}
        | {"head": {"sha": f"{number:040x}"}}
        for number in range(1, 26)
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91, "default_branch": "main"})
        if path.endswith("/pulls"):
            return httpx.Response(200, json=pulls)
        if "/pulls/" in path or "/issues/" in path:
            return httpx.Response(200, json=[])
        return httpx.Response(status, json={"message": "MARKER https://github.example"})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    out = tmp_path / "out"
    args = ["collect", "--repo", "example/repo", "--out", str(out), "--workspace", str(tmp_path / "private")]
    args += ["--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z", "--ci-checks", "--merge-queue"]
    result = runner.invoke(app, [*args, "--delivery-history", "--production-environment", "MARKER"])
    assert (result.exit_code, result.stderr) == (0, "")
    lines = result.stdout.splitlines()
    assert lines[-2:] == [
        f"{cause} Read access needed for a private repository: CI checks (Checks, Commit statuses), merge queue events "
        "(Merge queues, Pull requests), merge queue settings (Merge queues), merge-group checks (Actions, Checks), "
        "deployments (Deployments), deployment statuses (Deployments), trunk updates (Contents), trunk checks "
        "(Actions, Checks).",
        CLASSIC_TOKEN + NO_CHECKS,
    ]
    # Refused deployments say nothing about the declared environments.
    reason = cause.partition(":")[0]
    assert (
        f"Production deployment history: unavailable. GitHub returned no deployment ({reason}). This does not show "
        "that there is no pipeline." in lines
    )
    assert sum("GITHUB_TOKEN" in line for line in lines) == 1
    inspection = tmp_path / "inspection"
    inspected = runner.invoke(app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(inspection)])
    assert inspected.stdout.splitlines()[2:] == lines[1:]
    markdown = (inspection / "report.md").read_text(encoding="utf-8")
    assert "## Access to optional data\n\n" + "".join(f"- {line}\n" for line in lines[-2:]) in markdown
    for text in (result.output, inspected.output, markdown):
        assert not any(marker in text for marker in ("private-token", "MARKER", "https://"))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("answered", "requests", "left_out", "first"),
    [
        # Refused are the reviews and events of the second pull request and the reviews of the third.
        (5, 5 + 3 * 4, "20", "Collection incomplete. Parts affected: 6."),
        # Refused are both CI requests of the first pull request and one of the second.
        (11, 11 + 3 * 4, "16, all of them optional", "Collection complete."),
        # Refused are the queue settings and the events of two pull requests. Deployments and trunk still arrive.
        (None, 11 + 8 + 3 * 4 + 2, "4, all of them optional", "Collection complete."),
    ],
    ids=["core", "optional", "graphql"],
)
def test_a_run_that_github_keeps_refusing_stops_and_says_so_once(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answered: int | None,
    requests: int,
    left_out: str,
    first: str,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    monkeypatch.setattr("merge_carlo.cli.GitHubTransport", partial(GitHubTransport, sleep=lambda _: None))
    created = "2026-01-05T00:00:00Z"
    pulls = [
        {"id": number, "number": number, "state": "open", "created_at": created, "updated_at": created}
        | {"head": {"sha": f"{number:040x}"}}
        for number in range(1, 5)
    ]
    sent = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal sent
        sent += 1
        path = request.url.path
        if path == "/graphql" if answered is None else sent > answered:
            return httpx.Response(403, text="You have exceeded a secondary rate limit.")
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91, "default_branch": "main"})
        if path.endswith("/check-runs"):
            return httpx.Response(200, json={"check_runs": []})
        return httpx.Response(200, json=pulls if path.endswith("/pulls") else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    out = tmp_path / "out"
    args = ["collect", "--repo", "example/repo", "--out", str(out), "--workspace", str(tmp_path / "private")]
    args += ["--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    result = runner.invoke(app, [*args, "--ci-checks", "--merge-queue", "--delivery-history"])
    assert (result.exit_code, result.stderr) == (3 if answered == 5 else 0, "")
    assert sent == requests
    lines = result.stdout.splitlines()
    stop = (
        f"Stopped early: GitHub kept refusing requests because of a rate limit. Parts left out: {left_out}. Wait, for "
        "example for an hour, then repeat the collection with --resume. It collects everything again and replaces "
        "this dataset."
    )
    assert (lines[0], lines.count(stop)) == (first, 1)
    inspection = tmp_path / "inspection"
    inspected = runner.invoke(app, ["inspect", "--dataset", str(out / "dataset.sqlite"), "--out", str(inspection)])
    assert inspected.stdout.splitlines()[2:] == [line for line in lines if line != "Collection complete."]
    assert (inspection / "report.md").read_text(encoding="utf-8").count(f"- {stop}\n") == 1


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
    assert runner.invoke(app, [*args, "--resume", "--merge-queue"]).exit_code == 0
    dataset = tmp_path / "out" / "dataset.sqlite"
    with sqlite3.connect(dataset) as db:
        db.execute("ALTER TABLE collection_status RENAME COLUMN scope TO other")
    db.close()
    inspect = ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / "report")]
    for advice in ("collect it again into a new directory.", "upgrade merge-carlo."):
        for command in ([*args, "--resume"], inspect):
            refused = runner.invoke(app, command)
            assert refused.exit_code == 2
            assert advice in " ".join(refused.output.split())
        with sqlite3.connect(dataset) as db:
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (99)")
        db.close()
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
@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            "actor_origins: []\nactor_origins: []\n",
            "invalid configuration origins.yaml: the key actor_origins is set on line 1 and again on line 2; "
            "join them or delete one",
        ),
        (None, "cannot read the attribution file origins.yaml"),
    ],
)
def test_collect_refuses_a_bad_attribution_file_before_it_starts(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None, message: str
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: pytest.fail("started to collect"))
    config = tmp_path / "origins.yaml"
    if text is not None:
        config.write_text(text, encoding="utf-8")
    before = list(tmp_path.iterdir())
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    args += ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]

    result = runner.invoke(app, [*args, "--attribution-config", str(config)])

    assert (result.exit_code, result.stderr) == (2, f"Cannot collect: {message}.\n")
    assert list(tmp_path.iterdir()) == before


@pytest.mark.unit
@pytest.mark.parametrize(
    ("option", "date"), [("--start", "0001-01-01T00:00:00+14:00"), ("--end", "9999-12-31T23:59:59-14:00")]
)
def test_collect_names_a_date_that_utc_cannot_hold_before_it_starts(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str, date: str
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: pytest.fail("started to collect"))
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    args += ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]

    result = runner.invoke(app, [*args, option, date])

    message = f"Cannot collect: {option} is outside the years 1 to 9999 in UTC; choose another date.\n"
    assert (result.exit_code, result.stderr) == (2, message)
    assert not list(tmp_path.iterdir())


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status", "headers", "message"),
    [
        (401, {}, "GitHub rejected your GITHUB_TOKEN. "),
        (403, {}, "GitHub denied access to the repository. GITHUB_TOKEN may "),
        (404, {}, "GitHub did not return the repository. Check its name, and --api-version if you set it. It may not "),
        (429, {"Retry-After": "7200"}, "GitHub asked for a wait of more than an hour because of a rate limit. "),
        (403, {"Retry-After": "7200"}, "GitHub asked for a wait of more than an hour because of a rate limit. "),
        (None, {}, ""),
    ],
)
def test_collect_source_failures_exit_three_and_name_a_refusal(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: int | None,
    headers: dict[str, str],
    message: str,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")

    def respond(request: httpx.Request) -> httpx.Response:
        if status is None and request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        return httpx.Response(status or 403, headers=headers, json={"message": "MARKER https://github.example"})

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
    if status is not None:
        assert result.output.startswith(f"Cannot collect: {message}")
    # A wait is no missing access.
    assert ("GITHUB_TOKEN" in result.output) == (not headers)
    assert not any(text in result.output for text in ("private-token", "MARKER", "https://", "example/repo"))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("malformed", "corrected"), [("Zq7Xw9Kv\r", "Zq7Xw9Kv"), ("Zq7Xw9\u200bKv", "Zq7Xw9Kv"), ("\n", ""), ("  ", None)]
)
def test_collect_says_when_the_token_is_malformed_and_can_be_repeated(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, malformed: str, corrected: str | None
) -> None:
    sent: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"id": 91} if request.url.path == "/repos/example/repo" else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    args += ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]
    # The whole text is fixed, so it cannot depend on the token.
    message = (
        "Cannot collect: GITHUB_TOKEN holds a space, a line break or another character that is not allowed. "
        "Set it to the token alone. If you copied it, copy it again without the text around it. If it comes from a "
        "file or a CI variable, remove everything else there, such as spaces, line breaks and Windows line ends."
    )

    monkeypatch.setenv("GITHUB_TOKEN", malformed)
    refused = runner.invoke(app, args)
    as_json = runner.invoke(app, ["--json", *args])

    assert (refused.exit_code, refused.output) == (2, f"{message}\n")
    assert as_json.exit_code == 2
    assert json.loads(as_json.output) == {"exit_code": 2, "message": message, "status": "error"}
    assert not sent
    if corrected is None:
        monkeypatch.delenv("GITHUB_TOKEN")
    else:
        monkeypatch.setenv("GITHUB_TOKEN", corrected)
    assert runner.invoke(app, args).exit_code == 0
    assert set(sent) == {f"Bearer {corrected}" if corrected else None}


@pytest.mark.unit
def test_a_local_file_error_is_not_blamed_on_github(runner: CliRunner, tmp_path: Path) -> None:
    (tmp_path / "file").write_text("")
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    result = runner.invoke(app, [*args, "--out", str(tmp_path / "file/out"), "--workspace", str(tmp_path / "private")])
    assert (result.exit_code, result.output) == (
        3,
        "Cannot collect: the --out directory could not be created (Not a directory).\n",
    )
    # A path that cannot be examined is not reported as a missing dataset.
    args += ["--out", str(tmp_path / ("x" * 300)), "--workspace", str(tmp_path / "private"), "--resume"]
    result = runner.invoke(app, args)
    message = "a local file or directory could not be read or written (File name too long)"
    assert (result.exit_code, result.output) == (3, f"Cannot collect: {message}.\n")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("extra", "stored", "message"),
    [
        ([], "keep", "the --out output directory must be empty or absent unless you use --resume"),
        (
            ["--workspace", "out/key"],
            None,
            "--workspace must be outside --out, so that the private key is not kept with the dataset",
        ),
        (["--workspace", "none/key"], None, "the parent of --workspace must be an existing directory"),
        (["--start", "PRIVATE"], None, "--start is not an ISO 8601 date and time, such as 2026-01-31T09:00:00Z"),
        (["--start", "2026-01-01"], None, "--start must be timezone aware, such as 2026-01-31T09:00:00Z"),
        (["--end", "2026-02-01"], None, "--end must be timezone aware, such as 2026-01-31T09:00:00Z"),
        (["--start", "2026-02-01T00:00:00Z"], None, "--start must be before --end"),
        (["--api-version", "2022"], None, "--api-version must be a date, such as 2022-11-28"),
        (["--resume"], None, "--resume needs the dataset.sqlite of an earlier collection in --out"),
        (
            ["--resume"],
            "a\x1b",
            "--resume needs an --out that holds only the dataset, but it also holds 'a\\x1b'",
        ),
        (
            ["--resume"],
            "dataset.sqlite",
            "cannot open projected store: the file is damaged or is not a merge-carlo dataset",
        ),
    ],
)
def test_collect_names_what_to_correct_and_changes_nothing(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: list[str],
    stored: str | None,
    message: str,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        pytest.fail("started to collect")

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(refuse))
    monkeypatch.chdir(tmp_path)
    WorkspaceKey.create(tmp_path / "private")
    if stored is not None:
        (tmp_path / "out").mkdir()
        for name in {stored, "dataset.sqlite"} if "--resume" in extra else {stored}:
            (tmp_path / "out" / name).write_text("PRIVATE" * 1000)
    before = {path: path.is_file() and path.read_bytes() for path in tmp_path.rglob("*")}
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]

    result = runner.invoke(app, [*args, "--out", "out", "--workspace", "private", *extra])

    assert (result.exit_code, result.output) == (2, f"Cannot collect: {message}.\n")
    assert {path: path.is_file() and path.read_bytes() for path in tmp_path.rglob("*")} == before


def _replace_bytes(old: bytes, new: bytes) -> Callable[[Path], None]:
    def damage(dataset: Path) -> None:
        data = dataset.read_bytes()
        assert old in data and len(old) == len(new)
        dataset.write_bytes(data.replace(old, new, 1))

    return damage


def _miscount_the_pages(dataset: Path) -> None:
    """Damage a second place: SQLite corrects this one by itself as soon as it may write."""
    with closing(sqlite3.connect(dataset)) as database:
        database.execute("DROP TABLE reviews")
    data = bytearray(dataset.read_bytes())
    data[31] = 0
    dataset.write_bytes(data)


def _hide_the_extraction(dataset: Path) -> None:
    """Without this damage named, the dataset looks like one that holds nothing and can be deleted."""
    with closing(sqlite3.connect(dataset)) as database:
        (page,) = database.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'extractions'").fetchone()
        (size,) = database.execute("PRAGMA page_size").fetchone()
    data = bytearray(dataset.read_bytes())
    cells = (page - 1) * size + 3
    assert data[cells : cells + 2] == b"\0\1"
    data[cells + 1] = 0
    dataset.write_bytes(data)


@pytest.mark.unit
@pytest.mark.parametrize(
    "damage",
    [
        _replace_bytes(b"tablecollection_status", b"table\xffollection_status"),
        "DROP TABLE schema_migrations; CREATE TABLE schema_migrations AS SELECT 'PRIVATE' AS version",
        f"UPDATE pull_requests SET payload = '{'[' * 100_000}'",
        # Nothing reads this table before the pull requests are requested.
        "DROP TABLE reviews",
        _miscount_the_pages,
        _hide_the_extraction,
        # Pydantic reads this date, but the later steps do not, and would print it.
        _replace_bytes(b'"analysis_start":"2026-08-03T00:00:00Z"', b'"analysis_start":"2026-08-03T00:00:00z"'),
        "UPDATE pull_requests SET payload = json_set(payload, '$.created_at', 1767225600)",
        "UPDATE extractions SET manifest = json_set(manifest, '$.analysis_end', '2026-W36-2T00:00:00Z')",
    ],
    ids=[
        "schema that is not UTF-8",
        "version stored as text",
        "deeply nested record",
        "missing table",
        "miscounted pages",
        "hidden extraction",
        "date in another notation",
        "date stored as a number",
        "date of a week",
    ],
)
def test_every_command_refuses_a_damaged_dataset_and_keeps_it(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str | Callable[[Path], None]
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        pytest.fail("started to collect")

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(refuse))
    paths, _ = synthetic_calibration_inputs(tmp_path / "inputs")
    (tmp_path / "data").mkdir()
    dataset = paths["data/cohort/dataset.sqlite"].rename(tmp_path / "data/dataset.sqlite")
    paths["data/cohort/dataset.sqlite"] = dataset
    if isinstance(damage, str):
        with closing(sqlite3.connect(dataset)) as database:
            database.executescript(damage)
    else:
        damage(dataset)
    damaged = dataset.read_bytes()
    source = ["--dataset", str(dataset), "--workspace", str(paths["/private/path/merge-carlo-key"])]
    unread = str(paths["configs/human-reviewers.json"])
    resume = ["collect", "--repo", "example/repo", "--start", "2026-08-03T00:00:00Z", "--end", "2026-09-01T00:00:00Z"]
    resume += ["--out", str(dataset.parent), *source[2:], "--resume"]
    prepare = ["prepare-validation", *source, "--cutoff", "2026-08-17T00:00:00Z", "--timezone", "UTC"]
    prepare += ["--human-reviewers", unread, "--assumptions", unread, "--scenarios", unread]

    for args, exit_code in (
        (["inspect", *source[:2], "--out", str(tmp_path / "out")], 2),
        (resume, 2),
        ([*resume, "--ci-checks"], 2),
        (_calibrate_args(paths, tmp_path / "out"), 3),
        ([*prepare, "--out", str(tmp_path / "out")], 2),
    ):
        result = runner.invoke(app, args)
        assert (result.exit_code, type(result.exception)) == (exit_code, SystemExit), args[:2]
        assert "is damaged" in result.output
        assert "PRIVATE" not in result.output
        assert dataset.read_bytes() == damaged, args[:2]
        assert not (tmp_path / "out").exists()


@pytest.mark.unit
def test_a_dataset_without_an_extraction_is_refused_before_any_request(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(lambda _: pytest.fail("sent")))
    (tmp_path / "out").mkdir()
    with ProjectedStore(tmp_path / "out/dataset.sqlite", WorkspaceKey.create(tmp_path / "private")):
        pass
    result = runner.invoke(app, [*_first_run(tmp_path), "--resume"])
    # The documentation tells users to look for this message.
    assert (result.exit_code, result.output) == (2, "Cannot collect: resume requires one existing extraction.\n")


@pytest.mark.unit
@pytest.mark.parametrize("option", ["--out", "--workspace"])
def test_collect_refuses_a_symlink_that_points_to_itself(runner: CliRunner, tmp_path: Path, option: str) -> None:
    # Only Python 3.12 raises a RuntimeError for it.
    (tmp_path / "loop").symlink_to("loop")
    result = runner.invoke(app, [*_first_run(tmp_path), option, str(tmp_path / "loop")])
    assert result.exit_code == 3
    assert result.output.startswith("Cannot collect: ")


@pytest.mark.unit
def test_a_full_disk_is_named_and_keeps_an_extraction_that_can_be_resumed(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = "2026-01-05T00:00:00Z"
    pulls = [
        {"id": number, "number": number, "state": "open", "created_at": created, "updated_at": created}
        for number in range(1, 101)
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        return httpx.Response(200, json=pulls if request.url.path.endswith("/pulls") else [])

    real_connect = sqlite3.connect

    def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        connection: sqlite3.Connection = real_connect(*args, **kwargs)
        # Room for an empty dataset, but not for the pull requests. SQLite reports a full disk in the same way.
        connection.execute("PRAGMA max_page_count = 25")
        return connection

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    args += ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]
    message = "cannot save projected extraction: the disk is full, or a size limit is reached"
    dataset = tmp_path / "out" / "dataset.sqlite"

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect)
        first = runner.invoke(app, args)
        assert (first.exit_code, first.output) == (3, f"Cannot collect: {message}.\n")
        kept = dataset.read_bytes()
        again = runner.invoke(app, [*args, "--resume"])
        assert (again.exit_code, again.output, dataset.read_bytes()) == (3, first.output, kept)

    assert runner.invoke(app, [*args, "--resume"]).exit_code == 0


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
    messages = {
        "malformed": (3, "Cannot collect: GitHub returned no valid repository ID; try again later.\n"),
        "invalid_repo": (2, "Cannot collect: invalid repository.\n"),
    }
    assert result.exit_code != 0
    if failure in messages:
        assert (result.exit_code, result.output) == messages[failure]
    assert "PRIVATE" not in result.output
    assert not (tmp_path / "out" / "dataset.sqlite").exists()
    failed = False
    args[2] = "example/repo"
    assert runner.invoke(app, args).exit_code == 0


def _first_run(tmp_path: Path) -> list[str]:
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    return [*args, "--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]


def _empty_repository(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": 91} if request.url.path == "/repos/example/repo" else [])


@pytest.mark.unit
@pytest.mark.parametrize(
    ("has_key", "room", "message"),
    [
        (False, 31, "cannot create private workspace (File too large)"),
        (True, 0, "cannot open projected store: a local file or directory could not be read or written"),
    ],
)
def test_collect_can_be_repeated_after_a_file_could_not_be_written(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_key: bool, room: int, message: str
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(_empty_repository))
    if has_key:
        WorkspaceKey.create(tmp_path / "private")
    # No file can grow beyond the limit, not even the journal of SQLite. A full disk fails in the same places.
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (room, limits[1]))
    try:
        failed = runner.invoke(app, _first_run(tmp_path))
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)

    assert (failed.exit_code, failed.output) == (3, f"Cannot collect: {message}.\n")
    assert (tmp_path / "private" / "actor.key").exists() == has_key
    assert runner.invoke(app, _first_run(tmp_path)).exit_code == 0


@pytest.mark.unit
@pytest.mark.parametrize("name", ["actor.key", "dataset.sqlite"])
def test_collect_can_be_repeated_after_an_interrupt_right_after_a_file_was_created(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    real_open = os.open

    def interrupted_open(path: Any, *args: Any, **kwargs: Any) -> int:
        descriptor = real_open(path, *args, **kwargs)
        if Path(path).name == name:
            signal.raise_signal(signal.SIGINT)
        return descriptor

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(_empty_repository))
    # A test run in the background can inherit an ignored Ctrl+C.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "open", interrupted_open)
            assert runner.invoke(app, _first_run(tmp_path)).exit_code != 0
    finally:
        signal.signal(signal.SIGINT, previous)

    assert not (tmp_path / "out" / "dataset.sqlite").exists()
    assert runner.invoke(app, _first_run(tmp_path)).exit_code == 0


@pytest.mark.unit
def test_a_first_run_leaves_the_dataset_of_another_first_run_alone(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = tmp_path / "out" / "dataset.sqlite"

    def transport(**kwargs: object) -> httpx.MockTransport:
        # The other run creates its dataset after this one found an empty --out. It has not stored anything yet.
        ProjectedStore(dataset, WorkspaceKey(tmp_path / "private")).__exit__(None, None, None)
        return httpx.MockTransport(lambda request: httpx.Response(403))

    monkeypatch.setattr(httpx, "HTTPTransport", transport)
    result = runner.invoke(app, _first_run(tmp_path))

    assert (result.exit_code, result.output) == (
        3,
        "Cannot collect: cannot open projected store: another program is using the dataset.\n",
    )
    assert dataset.stat().st_size


@pytest.mark.unit
@pytest.mark.parametrize(
    "statement",
    ["INSERT INTO extractions VALUES ('other', '{}')", "DROP TABLE extractions", "BEGIN IMMEDIATE", None],
    ids=["stored", "unreadable", "locked", "replaced"],
)
def test_a_failed_first_run_keeps_a_dataset_that_another_program_uses(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statement: str | None
) -> None:
    dataset = tmp_path / "out" / "dataset.sqlite"
    others: list[sqlite3.Connection] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if statement is None:
            dataset.unlink()
            dataset.touch()
        else:
            others.append(sqlite3.connect(dataset, isolation_level=None))
            others[0].execute(statement)
        return httpx.Response(401)

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    result = runner.invoke(app, _first_run(tmp_path))
    for other in others:
        other.close()

    assert result.exit_code == 3
    assert result.output.startswith("Cannot collect: GitHub ")
    assert dataset.exists()


def _calibrate_args(paths: dict[str, Path], out: Path) -> list[str]:
    options = {
        "--dataset": paths["data/cohort/dataset.sqlite"],
        "--workspace": paths["/private/path/merge-carlo-key"],
        "--coverage": paths["configs/calibration-coverage.json"],
        "--calibration-assumptions": paths["configs/calibration-assumptions.json"],
        "--human-reviewers": paths["configs/human-reviewers.json"],
        "--cutoff": "2026-09-01T00:00:00Z",
        "--timezone": "Europe/Berlin",
        "--outcome-horizon-days": 7,
        "--out": out,
    }
    return ["--json", "calibrate", *(str(part) for option in options.items() for part in option)]


def _update_coverage_hash(paths: dict[str, Path], old: str) -> str:
    """Let the coverage record name the content of a dataset that a test changed."""
    dataset, workspace = paths["data/cohort/dataset.sqlite"], paths["/private/path/merge-carlo-key"]
    with ProjectedStore(dataset, WorkspaceKey(workspace), existing_only=True) as store:
        new = store.content_hash(store.manifests()[0].id)
    coverage = paths["configs/calibration-coverage.json"]
    coverage.write_text(coverage.read_text(encoding="utf-8").replace(old, new))
    return new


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
    paths, collected_hash = synthetic_calibration_inputs(tmp_path / "inputs")
    dismissal = {"id": 99, "event": "review_dismissed", "created_at": "2026-08-05T00:00:00Z"}
    with sqlite3.connect(paths["data/cohort/dataset.sqlite"]) as database:
        # The dismissed review is unknown, so it changes neither the fit nor its evidence.
        database.execute(
            "INSERT INTO lifecycle_events SELECT extraction_id, id, 99, ? FROM pull_requests",
            (json.dumps({**dismissal, "dismissed_review": {"review_id": None, "state": None}}),),
        )
    dataset_hash = _update_coverage_hash(paths, collected_hash)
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
        "Dismissals with an unknown original state or review ID: 1.",
    ]

    coverage = paths["configs/calibration-coverage.json"]
    coverage.write_text(coverage.read_text(encoding="utf-8").replace('"synthetic_data":true', '"synthetic_data":false'))
    refused = runner.invoke(app, args)
    assert refused.exit_code == 2
    assert "synthetic_demonstration" in (out / "model.json").read_text(encoding="utf-8")
    replaced = runner.invoke(app, [*args, "--overwrite"])
    assert replaced.exit_code == 0, replaced.output
    assert "Evidence status: exploratory_only" in replaced.stdout
    assert "exploratory_only" in (out / "model.json").read_text(encoding="utf-8")


@pytest.mark.unit
def test_calibrate_counts_missing_reviewers_without_naming_them_or_changing_the_bundle(
    runner: CliRunner, tmp_path: Path
) -> None:
    paths, _ = synthetic_calibration_inputs(tmp_path / "inputs")
    roster = paths["configs/human-reviewers.json"]
    (known,) = json.loads(roster.read_text(encoding="utf-8"))
    absent = WorkspaceKey(paths["/private/path/merge-carlo-key"]).actor(9000000001)
    out = tmp_path / "model"

    def calibrate(*reviewers: str) -> tuple[list[dict[str, object]], dict[str, bytes]]:
        roster.write_text(json.dumps(reviewers), encoding="utf-8")
        result = runner.invoke(app, [*_calibrate_args(paths, out), "--overwrite"])
        assert result.exit_code == 0, result.output
        assert known not in result.output and absent not in result.output
        return [json.loads(line) for line in result.stdout.splitlines()], {
            path.name: path.read_bytes() for path in out.iterdir()
        }

    records, bundle = calibrate(known)
    warned, same_bundle = calibrate(known, absent, absent)
    assert same_bundle == bundle
    assert warned[:-1] == records
    assert (warned[-1]["exit_code"], warned[-1]["status"]) == (0, "ok")
    assert str(warned[-1]["message"]).startswith(
        "Declared human reviewers who submitted no review in this dataset: 1 of 2. "
    )

    for invalid in (json.dumps([known, 202]), f'["{known}", 202'):
        roster.write_text(invalid, encoding="utf-8")
        refused = runner.invoke(app, [*_calibrate_args(paths, out), "--overwrite"])
        assert refused.exit_code == 2
        assert known not in refused.output and "202" not in json.loads(refused.stdout)["message"]


@pytest.mark.unit
def test_calibrate_reports_a_stored_delivery_history_that_is_too_small(runner: CliRunner, tmp_path: Path) -> None:
    seen = {"environment": {"name": "live", "production": True}, "observed_at": "2026-09-02T00:00:00Z"}
    created = "2026-08-05T09:00:00Z"
    deployments = [
        {"id": number, "sha": f"{number:040x}", "task": "deploy", "created_at": created, **seen}
        | {"repeat": repeat, "statuses": "complete"}
        for number, repeat in ((1, "none"), (2, "rollback"))
    ]
    statuses = [
        {"id": 1, "deployment_id": 1, "state": "in_progress", "created_at": created, **seen},
        {"id": 2, "deployment_id": 1, "state": "success", "created_at": "2026-08-05T09:10:00Z", **seen},
    ]
    history = (Batch("deployments", deployments), Batch("deployment_statuses", statuses))
    paths, _ = synthetic_calibration_inputs(tmp_path / "inputs", history)
    result = runner.invoke(app, _calibrate_args(paths, tmp_path / "model"))
    assert result.exit_code == 0, result.output
    assert (
        "Pipeline duration: unavailable (too_few_measured_attempts). Deployment history before the cutoff: partial. "
        "Attempts without a result, left out: 1." in result.stdout
    )
    pipeline = json.loads((tmp_path / "model/model.json").read_text())["pipeline"]
    assert (pipeline["attempts"]["measured"], pipeline["attempts"]["rollbacks"]) == (1, 1)


@pytest.mark.unit
def test_calibrate_names_the_access_that_a_missing_pipeline_duration_needs(runner: CliRunner, tmp_path: Path) -> None:
    refused = Batch("deployments", [], status="unavailable", reason="permission")
    paths, dataset_hash = synthetic_calibration_inputs(tmp_path / "inputs", (refused,))
    result = runner.invoke(app, _calibrate_args(paths, tmp_path / "model"))
    assert result.exit_code == 0, result.output
    messages = [json.loads(line)["message"] for line in result.stdout.splitlines()]
    assert messages[-3].startswith("Pipeline duration: unavailable (deployment_history_access_denied). ")
    assert messages[-2:] == [
        f"{DENIED} deployments (Deployments), deployment statuses (Deployments).",
        CLASSIC_TOKEN,
    ]
    card = (tmp_path / "model/model-card.md").read_text(encoding="utf-8")
    assert all(f"- {line}\n" in card for line in messages[-2:])

    # A model without the refused reviews is still written, and the command says why they are missing.
    dataset = paths["data/cohort/dataset.sqlite"]
    with sqlite3.connect(dataset) as database:
        database.execute(
            "UPDATE collection_status SET status = 'partial', reason = 'authentication' WHERE kind = 'reviews'"
        )
    _update_coverage_hash(paths, dataset_hash)
    result = runner.invoke(app, _calibrate_args(paths, tmp_path / "second"))
    assert result.exit_code == 0, result.output
    assert "Reviews or lifecycle events are incomplete: GitHub rejected the GITHUB_TOKEN of that " in result.stdout


@pytest.mark.unit
def test_calibrate_says_that_a_stop_left_out_the_deployments(runner: CliRunner, tmp_path: Path) -> None:
    left_out = Batch("deployments", [], status="unavailable", reason="rate_limit_stop")
    paths, _ = synthetic_calibration_inputs(tmp_path / "inputs", (left_out,))
    result = runner.invoke(app, _calibrate_args(paths, tmp_path / "model"))
    assert result.exit_code == 0, result.output
    assert "Pipeline duration: unavailable (no_production_deployment)" in result.stdout
    assert result.stdout.count("Stopped early: ") == 1
    assert "Parts left out: 1, all of them optional." in result.stdout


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
        ("unknown timezone", 2, "unknown timezone: 'Nowhere/Land'"),
        ("zero horizon", 2, "--outcome-horizon-days"),
        ("horizon past the last year", 2, "horizon of 3000000 days ends after the year 9999"),
        ("cutoff outside UTC", 2, "--cutoff is outside the years 1 to 9999 in UTC"),
        ("endless horizon", 2, "choose another --cutoff or --timezone, or fewer --outcome-horizon-days"),
        ("date outside UTC", 2, "the dataset holds a date outside the years 1 to 9999 in UTC"),
        ("only later pull requests", 2, "known readiness and author from before the training cutoff"),
        ("refused events", 2, "incomplete_lifecycle 1); GitHub denied access to some of this data, which needs "),
        # Without a whole week before the cutoff, the events would not help either.
        ("refused events of a short period", 2, "incomplete_lifecycle 1)."),
        # The only pull request was created exactly at the cutoff, so its events would not help.
        ("refused later events", 2, "(created at or after it: 1)."),
        ("partial collection", 3, "collection required; `merge-carlo inspect` names what is missing and what to do"),
        ("refused collection", 3, "required; GitHub denied access to some of this data, which needs read access to "),
        ("unreadable dataset", 3, "cannot read projected dataset: the file is damaged or is not a merge-carlo dataset"),
        ("crafted dataset", 3, "the dataset is damaged"),
        ("dataset without permission", 3, "projected dataset: a local file or directory could not be read or written"),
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
    coverage, effort = paths["configs/calibration-coverage.json"], paths["configs/calibration-assumptions.json"]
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
        case "horizon past the last year":
            extra = ["--outcome-horizon-days", "3000000"]
        case "cutoff outside UTC":
            extra = ["--cutoff", "9999-12-31T23:59:59-14:00"]
        case "endless horizon":
            extra = ["--outcome-horizon-days", "10000000000"]
        case "date outside UTC":
            with sqlite3.connect(dataset) as database:
                database.execute(
                    "UPDATE pull_requests SET payload = json_set(payload, '$.created_at', '0001-01-01T00:00:00+14:00')"
                )
            _update_coverage_hash(paths, dataset_hash)
        case "only later pull requests":
            # The only pull request was created exactly then.
            extra = ["--cutoff", "2026-08-04T09:00:00Z"]
        case "refused events" | "refused events of a short period" | "refused later events":
            cutoffs = {"refused events": "2026-08-18T00:00:00Z", "refused later events": "2026-08-04T09:00:00Z"}
            extra = ["--cutoff", cutoffs.get(case, "2026-08-11T00:00:00Z")]
            with sqlite3.connect(dataset) as database:
                database.execute(
                    "UPDATE collection_status SET status = 'unavailable', reason = 'permission' "
                    "WHERE kind = 'lifecycle_events'"
                )
            _update_coverage_hash(paths, dataset_hash)
        case "partial collection" | "refused collection":
            reason = "permission" if case == "refused collection" else "page_limit"
            with sqlite3.connect(dataset) as database:
                database.execute(
                    "UPDATE collection_status SET status = 'partial', reason = ? WHERE kind = 'pull_requests'",
                    (reason,),
                )
            _update_coverage_hash(paths, dataset_hash)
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

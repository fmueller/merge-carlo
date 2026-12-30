"""Offline contracts for the local authorized-repository workflow runner."""

from __future__ import annotations

import io
import json
import shlex
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Self, cast
from uuid import uuid4

import httpx
import pytest
import yaml

from merge_carlo.calibration import calibrate_model, load_assumptions, write_calibration
from merge_carlo.configuration import load_scenario_config
from merge_carlo.features import build_features
from merge_carlo.github import GitHubTransport
from merge_carlo.store import Manifest, ProjectedStore, WorkspaceKey
from scripts import run_live_workflow as workflow
from tests.unit.holdout_test import CUTOFF, END, OBSERVED, calibrate, dataset
from tests.unit.inspection_test import _leave_an_unfinished_write

pytestmark = pytest.mark.unit


def _manifest() -> Manifest:
    return Manifest(
        id=uuid4(),
        repository_id=91,
        api_version="2022-11-28",
        analysis_start=datetime(2026, 4, 1, tzinfo=UTC),
        analysis_end=datetime(2026, 9, 1, tzinfo=UTC),
        retrieved_at=datetime(2026, 9, 2, tzinfo=UTC),
    )


def _projected_data(status: str = "complete") -> dict[str, object]:
    return {
        "schema_version": 1,
        "manifest": {},
        "pull_requests": [],
        "reviews": [{"user": {"id": "a" * 64}}],
        "lifecycle_events": [],
        "ci_observations": [],
        "derived_features": [
            {
                "readiness_basis": "observed_event",
                "readiness_policy": "strict",
                "origin": "human",
                "fit_exclusion_reason": None,
            }
        ],
        "collection_status": [
            {
                "kind": "pull_requests",
                "pr_id": None,
                "status": status,
                "reason": "record_limit" if status != "complete" else None,
            },
            {
                "kind": "reviews",
                "pr_id": 1,
                "status": status,
                "reason": "record_limit" if status != "complete" else None,
            },
            {
                "kind": "lifecycle_events",
                "pr_id": 1,
                "status": status,
                "reason": "record_limit" if status != "complete" else None,
            },
            {"kind": "ci_observations", "pr_id": 1, "status": "not_requested", "reason": None},
        ],
    }


class _FakeStore:
    data: dict[str, object] = _projected_data()
    manifest = _manifest()

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def export(self, _extraction_id: object) -> dict[str, object]:
        return self.data

    def content_hash(self, _extraction_id: object) -> str:
        return "b" * 64


def _options(tmp_path: Path) -> workflow.RunnerOptions:
    output = tmp_path / "out"
    scenarios = tmp_path / "scenarios.yaml"
    scenarios.write_text("schema_version: 1\nscenarios: []\n", encoding="utf-8")
    namespace = workflow._parser().parse_args(
        ["--repo", "example/repo", "--out", str(output), "--scenarios", str(scenarios)]
    )
    options = workflow._options(namespace)
    output.mkdir()
    return options


def _patch_common(monkeypatch: pytest.MonkeyPatch, data: dict[str, object], tmp_path: Path) -> None:
    _FakeStore.data = data
    _FakeStore.manifest = _manifest()
    monkeypatch.setattr(workflow, "ProjectedStore", _FakeStore)
    monkeypatch.setattr(workflow, "collect_cohort", lambda *_args, **_kwargs: _FakeStore.manifest)

    def write_inspection(dataset: Path, out: Path) -> None:
        assert dataset.is_relative_to(tmp_path / "out")
        out.mkdir(parents=True)
        (out / "report.md").write_text("# inspection\n", encoding="utf-8")

    def build_features(*_args: Any, **_kwargs: Any) -> object:
        return object()

    def calibrate_model(*_args: Any, **_kwargs: Any) -> object:
        return object()

    def write_calibration(_result: object, out: Path) -> None:
        out.mkdir(parents=True)
        (out / "model.json").write_text("{}", encoding="utf-8")
        (out / "model-card.md").write_text("# model\n", encoding="utf-8")

    def simulate(_model: Path, _scenarios: Path, out: Path) -> None:
        out.mkdir(parents=True)
        (out / "report.md").write_text("# experiment\n", encoding="utf-8")

    monkeypatch.setattr(workflow, "write_inspection", write_inspection)
    monkeypatch.setattr(workflow, "build_features", build_features)
    monkeypatch.setattr(workflow, "calibrate_model", calibrate_model)
    monkeypatch.setattr(workflow, "write_calibration", write_calibration)
    monkeypatch.setattr(workflow, "simulate", simulate)


def test_complete_collection_reaches_simulation_and_writes_safe_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "local-secret-token"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    options = _options(tmp_path)
    _patch_common(monkeypatch, _projected_data(), tmp_path)
    key = WorkspaceKey.create(tmp_path / "private")

    result = workflow._run_repository("example/repo", options, key, GitHubTransport())

    assert result.status == "simulated"
    assert result.report is not None and result.report.is_file()
    assert result.model is not None and result.model.is_file()
    assert result.human_reviewers is not None and result.human_reviewers.read_text(encoding="utf-8") == "[]\n"
    artifacts = cast(dict[str, object], result.as_dict(options.output)["artifacts"])
    assert artifacts["report"] == "example__repo/experiment/report.md"
    assert artifacts["human_reviewers"] == "example__repo/inputs/human-reviewers.json"
    assert all(token.encode() not in path.read_bytes() for path in options.output.rglob("*") if path.is_file())


@pytest.mark.parametrize(
    ("history", "message"),
    [
        ("usable", None),
        (
            "unknown readiness",
            "collected at least partly after the training cutoff.*no usable pull request.*3 in the rebuilt history.*"
            "unknown_readiness 3",
        ),
        (
            "all after the cutoff",
            r"no usable pull request.*from before the training cutoff \(created at or after it: 1\)",
        ),
    ],
)
def test_runner_calibrates_a_late_collection_like_the_python_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, history: str, message: str | None
) -> None:
    value = dataset("strict")
    if history == "unknown readiness":
        # Without a dated readiness event, strict readiness is unknown for all of them.
        value.data["lifecycle_events"].clear()
    elif history == "all after the cutoff":
        for name, field in (("pull_requests", "id"), ("derived_features", "pr_id")):
            value.data[name] = [row for row in value.data[name] if row[field] == 10]
    effort = {"kind": "constant", "seconds": 600}
    options = replace(
        _options(tmp_path),
        cutoff=datetime.fromisoformat(CUTOFF),
        timezone="UTC",
        reviewers=frozenset({"human-1"}),
        assumptions=load_assumptions(
            {"review_effort": dict.fromkeys(("human", "ai", "non_ai_automation", "unknown"), effort)}
        ),
    )
    _patch_common(monkeypatch, value.data, tmp_path)
    for name, function in (
        ("build_features", build_features),
        ("calibrate_model", calibrate_model),
        ("write_calibration", write_calibration),
    ):
        monkeypatch.setattr(workflow, name, function)
    monkeypatch.setattr(_FakeStore, "content_hash", lambda *_: "a" * 64)
    _FakeStore.manifest = _manifest().model_copy(
        update={
            "analysis_start": datetime.fromisoformat("2026-01-05T00:00:00Z"),
            "analysis_end": datetime.fromisoformat(END),
            "retrieved_at": datetime.fromisoformat(OBSERVED),
        }
    )

    result = workflow._run_repository(
        "example/repo", options, WorkspaceKey.create(tmp_path / "private"), GitHubTransport()
    )

    if message is None:
        calibrate(value, tmp_path / "api")
        assert result.status == "simulated"
        assert result.model is not None
        for path in (tmp_path / "api").iterdir():
            assert (result.model.parent / path.name).read_bytes() == path.read_bytes()
    else:
        with pytest.raises(ValueError, match=message):
            calibrate(value, tmp_path / "api")
        assert (result.status, result.stage) == ("blocked", "calibration")
        assert "no usable pull request" in (result.error or "")
        assert not (tmp_path / "api").exists()
        assert not (options.output / "example__repo/model").exists()


def test_partial_collection_blocks_calibration_without_fabricating_a_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    options = _options(tmp_path)
    _patch_common(monkeypatch, _projected_data("partial"), tmp_path)
    called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> object:
        nonlocal called
        called = True
        raise AssertionError("build_features must not run for partial source collections")

    monkeypatch.setattr(workflow, "build_features", fail_if_called)
    key = WorkspaceKey.create(tmp_path / "private")

    result = workflow._run_repository("example/repo", options, key, GitHubTransport())

    assert result.status == "blocked"
    assert result.stage == "collection"
    assert not called
    assert result.coverage is not None and result.coverage.is_file()
    assert result.model is None
    assert "not run" in (result.error or "")


def test_resume_after_an_incomplete_collection_replaces_its_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    available = False
    created = "2026-04-05T00:00:00Z"
    pull = {"id": 1001, "number": 11, "state": "open", "created_at": created, "updated_at": created}

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/reviews") and not available:
            return httpx.Response(404)
        if path.endswith("/events"):
            return httpx.Response(200, json=[{"id": 1, "event": "review_dismissed", "created_at": created}])
        return httpx.Response(200, json=[pull] if path.endswith("/pulls") else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    output = tmp_path / "out"
    arguments = ["--repo", "example/repo", "--out", str(output), "--workspace", str(tmp_path / "private")]
    unknown = "example/repo: Dismissals with an unknown original state or review ID: 1.\n"

    assert workflow.main(arguments) == 3
    assert unknown in capsys.readouterr().out
    blocked = (output / "summary.md").read_text()
    assert (
        "possibly because the GITHUB_TOKEN lacked read access to pull requests; inspection/report.md names" in blocked
    )
    inspection = output / "example__repo/inspection/report.md"
    assert "reviews of pull request 1001 (number 11): unavailable" in inspection.read_text()

    available = True
    # The collection is now complete; its only pull request has no known readiness.
    assert workflow.main([*arguments, "--resume"]) == 2
    assert unknown in capsys.readouterr().out
    (repository,) = json.loads((output / "summary.json").read_text())["repositories"]
    assert repository["stage"] == "calibration"
    assert "Incomplete collections" not in inspection.read_text()


@pytest.mark.parametrize(
    ("headers", "second_requested_at"),
    [
        # Three parts with four requests each, and the wait of each answer: 12 * 600, or 3 * (60 + 120 + 240 + 60).
        ({"Retry-After": "600"}, 7200),
        ({}, 1440),
        # More than the script waits for.
        ({"Retry-After": "7200"}, None),
    ],
)
def test_the_next_repository_still_runs_after_a_refused_one_but_not_before_its_wait_is_over(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    headers: dict[str, str],
    second_requested_at: int | None,
) -> None:
    now = 0.0
    second_requests: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "sleep", sleep)
    # The script passes its own sleep. This one keeps the test from waiting if it does not.
    transport = partial(GitHubTransport, sleep=sleep, clock=lambda: now, jitter=lambda: 0)
    monkeypatch.setattr(workflow, "GitHubTransport", transport)
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    created = "2026-04-05T00:00:00Z"
    pulls = [
        {"id": number, "number": number, "state": "open", "created_at": created, "updated_at": created}
        for number in (1, 2, 3)
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/repos/first/repo/") and not path.endswith("/pulls"):
            return httpx.Response(429, headers=headers)
        if path.startswith("/repos/second/repo"):
            second_requests.append(now)
        if path.count("/") == 3:
            return httpx.Response(200, json={"id": 91})
        return httpx.Response(200, json=pulls if path.endswith("/pulls") else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    output = tmp_path / "out"
    arguments = ["--repo", "first/repo", "--repo", "second/repo", "--out", str(output)]
    assert workflow.main([*arguments, "--workspace", str(tmp_path / "private")]) == 3
    printed = capsys.readouterr().out
    first, second = json.loads((output / "summary.json").read_text())["repositories"]
    if second_requested_at is None:
        assert not second_requests
        assert second["error"].startswith("GitHub asked for a wait of more than an hour because of a rate limit.")
        assert "Waiting" not in printed
        return
    assert second_requests[0] == second_requested_at
    # The last wait comes after the first repository has ended.
    assert "Waiting until " in printed.partition("first/repo: blocked")[2]
    assert "first/repo: Stopped early: GitHub kept refusing requests because of a rate limit. Parts left out: 3. " in (
        printed
    )
    assert "because of a rate limit, so the collection stopped early; inspection/report.md" in first["error"]
    # The pull requests of the second repository arrived, but none has a known readiness.
    assert (first["stage"], second["stage"]) == ("collection", "calibration")


@pytest.mark.parametrize("cause", ["missing", "long wait"])
def test_the_summary_says_how_to_collect_a_repository_that_github_never_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    refusing = True
    created = "2026-04-05T00:00:00Z"
    pull = {"id": 1, "number": 1, "state": "open", "created_at": created, "updated_at": created}
    lost, other = ("first/repo", "second/repo") if cause == "missing" else ("second/repo", "first/repo")

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if refusing and cause == "missing" and path == f"/repos/{lost}":
            return httpx.Response(404)
        if path.count("/") == 3:
            return httpx.Response(200, json={"id": 91})
        # The last answer for the first repository.
        wait = {"Retry-After": "7200"} if refusing and cause == "long wait" and path.endswith("/events") else {}
        return httpx.Response(200, json=[pull] if path.endswith("/pulls") else [], headers=wait)

    def run(output: str, *more: str) -> dict[str, tuple[str, str]]:
        workflow.main(["--out", str(tmp_path / output), "--workspace", str(tmp_path / "private"), *more])
        results = json.loads((tmp_path / output / "summary.json").read_text())["repositories"]
        return {result["repository"]: (result["stage"], result["error"]) for result in results}

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    results = run("out", "--repo", "first/repo", "--repo", "second/repo")
    # GitHub returned the other one, but its only pull request has no known readiness.
    assert (results[lost][0], results[other][0]) == ("collection", "calibration")
    assert [name for name, (_, error) in results.items() if "choose a new --out" in error] == [lost]
    # A run with --resume gives the same advice, whether GitHub returns the repository this time or not.
    if cause == "missing":
        assert run("out", "--repo", lost, "--resume")[lost] == results[lost]
    refusing = False
    stage, error = run("out", "--repo", lost, "--resume")[lost]
    assert stage == "collection" and "choose a new --out" in error

    assert run("new", "--repo", lost)[lost][0] == "calibration"


def test_a_wait_goes_on_when_its_message_cannot_be_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    class ClosedPipe(io.StringIO):
        def flush(self) -> None:
            raise BrokenPipeError

    waits: list[float] = []
    monkeypatch.setattr(time, "sleep", waits.append)
    monkeypatch.setattr(sys, "stdout", ClosedPipe())
    workflow._sleep(60)
    assert waits == [60]


class _FinishedRun:
    """A synthetic repository that the script has taken through simulation once, with a user's file in each result."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.pulls = 10
        self.failing = ""
        self.requests: list[str] = []
        self.output = tmp_path / "out"
        self.repo = self.output / "example__repo"
        scenarios = workflow._default_scenarios(
            tmp_path / "scenarios.yaml", datetime(2026, 6, 16, tzinfo=UTC), "UTC", replications=1
        )
        # The baseline alone gives every result file, and each test simulates up to three times.
        scenarios.write_text(scenarios.read_text().split("scenarios:")[0] + "scenarios: []\n")
        self.arguments = [
            "--repo", "example/repo", "--out", str(self.output), "--workspace", str(tmp_path / "private"),
            "--scenarios", str(scenarios),
        ]  # fmt: skip
        monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(self._respond))
        monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
        assert workflow.main(self.arguments) == 0
        for name in ("model", "experiment"):
            (self.repo / name / "notes.md").write_text(f"my {name} notes", encoding="utf-8")
        self.earlier = self.files()
        self.pulls = 11
        self.requests.clear()

    def _respond(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        if self.failing and path.endswith(self.failing):
            return httpx.Response(404)
        if path.count("/") == 3:
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            days = [f"2026-04-{day:02}T09:00:00Z" for day in range(1, self.pulls + 1)]
            return httpx.Response(
                200,
                json=[
                    {
                        "id": day,
                        "number": day,
                        "state": "open",
                        "created_at": created,
                        "updated_at": created,
                        "user": {"id": 7, "type": "User"},
                    }
                    for day, created in enumerate(days, 1)
                ],
            )
        number = int(path.split("/")[-2])
        ready = {"id": number, "event": "ready_for_review", "created_at": f"2026-04-{number:02}T10:00:00Z"}
        review = {"id": number, "state": "APPROVED", "submitted_at": f"2026-04-{number:02}T11:00:00Z"}
        return httpx.Response(200, json=[ready if path.endswith("/events") else review])

    def files(self) -> dict[str, bytes]:
        return {
            path.relative_to(self.output).as_posix(): path.read_bytes()
            for path in self.output.rglob("*")
            if path.is_file()
        }

    def resume(self, *more: str) -> tuple[int, dict[str, Any]]:
        code = workflow.main([*self.arguments, *more, "--resume"])
        return code, json.loads((self.output / "summary.json").read_text())["repositories"][0]

    def assert_results_set_aside(self) -> None:
        """The earlier results are whole, but only under replaced-1."""
        files = self.files()
        for result in ("model/", "experiment/"):
            prefix = f"example__repo/{result}"
            earlier = {name: content for name, content in self.earlier.items() if name.startswith(prefix)}
            for name, content in earlier.items():
                assert files[name.replace(prefix, f"example__repo/replaced-1/{result}")] == content
            # Other files can be the same for both datasets.
            for name in earlier.keys() & {f"{prefix}{own}" for own in ("notes.md", "model.json", "manifest.json")}:
                assert files.get(name) != earlier[name]


@pytest.fixture
def finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _FinishedRun:
    return _FinishedRun(tmp_path, monkeypatch)


def test_resume_after_a_finished_run_replaces_the_results_with_the_dataset(
    finished: _FinishedRun, capsys: pytest.CaptureFixture[str]
) -> None:
    code, repository = finished.resume()

    assert (code, repository["status"]) == (0, "simulated")
    finished.assert_results_set_aside()
    assert "example__repo/replaced-1" in capsys.readouterr().out
    coverage, model, manifest = (
        json.loads((finished.repo / name).read_text())
        for name in ("inputs/calibration-coverage.json", "model/model.json", "experiment/manifest.json")
    )
    assert coverage["readiness_basis_counts"]["observed_event"] == 11
    assert model["dataset_content_hash"] == manifest["dataset_content_hash"] == coverage["dataset_content_hash"]

    # A second replacement leaves the first one alone, and undoes what a killed run left behind.
    first = {name: content for name, content in finished.files().items() if "/replaced-1/" in name}
    _leave_an_unfinished_write(finished.repo / "dataset/dataset.sqlite")
    assert finished.resume()[0] == 0
    assert first.items() <= finished.files().items()
    assert (finished.repo / "replaced-2/model/model.json").is_file()


@pytest.mark.parametrize(
    ("function", "stage", "code", "error"),
    [
        (function, stage, code, error)
        for function, stage, code in (
            ("export", "collection", 3),
            ("write_inspection", "inspection", 2),
            ("_coverage", "calibration-inputs", 2),
            ("/reviews", "collection", 3),
            ("write_calibration", "calibration", 2),
            ("simulate", "simulation", 2),
        )
        for error in (ValueError, OverflowError)
        # A failing request raises neither, so one case is enough.
        if (function, error) != ("/reviews", OverflowError)
    ],
)
def test_resume_that_stops_after_the_dataset_changed_shows_no_earlier_result(
    finished: _FinishedRun,
    monkeypatch: pytest.MonkeyPatch,
    function: str,
    stage: str,
    code: int,
    error: type[Exception],
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error("synthetic failure")

    with monkeypatch.context() as patch:
        if function == "/reviews":
            finished.failing = function
        else:
            patch.setattr(ProjectedStore if function == "export" else workflow, function, fail)
        stopped, repository = finished.resume()

    assert (stopped, repository["stage"]) == (code, stage)
    finished.assert_results_set_aside()
    assert not (finished.repo / "experiment").exists()
    assert (finished.repo / "model").exists() == (stage == "simulation")
    assert repository["artifacts"]["experiment"] is repository["artifacts"]["report"] is None
    assert (repository["artifacts"]["model"] is None) == (stage != "simulation")
    assert all((finished.output / path).exists() for path in repository["artifacts"].values() if path)
    assert "not replaced" not in repository["error"]
    assert ("--horizon-days" in repository["error"]) == (error is OverflowError)
    has_inputs = function not in ("export", "write_inspection", "_coverage")
    assert (repository["artifacts"]["human_reviewers"] is not None) == has_inputs
    assert (finished.repo / "inputs/reviewer-candidates.json").exists() == has_inputs
    files = finished.files()
    for name in ("inspection/inspection.json", "inspection/report.md", "inputs/calibration-coverage.json"):
        assert files.get(f"example__repo/{name}") != finished.earlier[f"example__repo/{name}"]

    finished.failing = ""
    assert finished.resume()[0] == 0


def test_a_horizon_that_only_the_data_rules_out_blocks_each_repository(finished: _FinishedRun, tmp_path: Path) -> None:
    output = tmp_path / "second"
    # With --scenarios, only the outcomes use the horizon, so the dates of the pull requests decide.
    arguments = [*finished.arguments, "--repo", "example/other", "--out", str(output), "--horizon-days", "3000000"]

    assert workflow.main(arguments) == 2

    repositories = json.loads((output / "summary.json").read_text())["repositories"]
    assert [(row["repository"], row["stage"]) for row in repositories] == [
        ("example/repo", "calibration"),
        ("example/other", "calibration"),
    ]
    assert all("horizon of 3000000 days ends after the year 9999" in row["error"] for row in repositories)


def test_resume_that_cannot_collect_keeps_the_earlier_run_and_says_so(finished: _FinishedRun) -> None:
    finished.failing = "/repos/example/repo"

    code, repository = finished.resume()

    assert (code, repository["stage"]) == (3, "collection")
    assert repository["error"].startswith("GitHub did not return the repository. ")
    assert "The dataset was not replaced" in repository["error"]
    assert "--out" not in repository["error"]
    kept = {name: content for name, content in finished.earlier.items() if "/" in name}
    assert kept.items() <= finished.files().items()


@pytest.mark.parametrize("damage", ["review record", "index page"])
def test_resume_refuses_a_damaged_dataset_before_any_request_for_it(
    finished: _FinishedRun, capsys: pytest.CaptureFixture[str], damage: str
) -> None:
    shutil.copytree(finished.repo, finished.output / "example__other")
    path = finished.repo / "dataset/dataset.sqlite"
    with closing(sqlite3.connect(path)) as database, database:
        if damage == "review record":
            database.execute("UPDATE reviews SET payload = json_set(payload, '$.state', 'PRIVATE') WHERE id = 1")
        query = "SELECT rootpage FROM sqlite_schema WHERE name = 'sqlite_autoindex_reviews_1'"
        (page,) = database.execute(query).fetchone()
        (size,) = database.execute("PRAGMA page_size").fetchone()
    if damage == "index page":
        data = bytearray(path.read_bytes())
        data[(page - 1) * size] = 0xFF
        path.write_bytes(data)

    def damaged_files() -> dict[str, bytes]:
        return {name: content for name, content in finished.files().items() if name.startswith("example__repo/")}

    before = damaged_files()

    code = workflow.main([*finished.arguments, "--repo", "example/other", "--resume"])

    assert code == 3
    blocked, other = json.loads((finished.output / "summary.json").read_text())["repositories"]
    assert (blocked["stage"], other["status"]) == ("collection", "simulated")
    assert "is damaged" in blocked["error"] and "The dataset was not replaced" in blocked["error"]
    assert "PRIVATE" not in capsys.readouterr().out + (finished.output / "summary.md").read_text()
    assert finished.requests and not any("/example/repo" in request for request in finished.requests)
    assert damaged_files() == before


@pytest.mark.parametrize("stored", [False, True])
def test_interrupted_resume_leaves_no_summary_of_replaced_results(
    finished: _FinishedRun, monkeypatch: pytest.MonkeyPatch, stored: bool
) -> None:
    save = ProjectedStore.save

    def interrupt(*args: Any, **_kwargs: object) -> None:
        if stored:
            save(*args)
        raise KeyboardInterrupt

    # The earliest moment with a new dataset, or the last one with the old dataset.
    if stored:
        monkeypatch.setattr(ProjectedStore, "save", interrupt)
    else:
        monkeypatch.setattr(workflow, "collect_cohort", interrupt)
    with pytest.raises(KeyboardInterrupt):
        finished.resume()

    if not stored:
        assert finished.files() == finished.earlier
    else:
        finished.assert_results_set_aside()
        assert not list(finished.output.glob("summary.*"))


@pytest.mark.parametrize(
    "obstacle", ["model", "experiment", "inspection", "inspection/my.md", "inputs/human-reviewers.json"]
)
def test_resume_refuses_what_it_cannot_replace_before_it_collects(
    finished: _FinishedRun, tmp_path: Path, obstacle: str
) -> None:
    path = finished.repo / obstacle
    if obstacle == "inspection/my.md":
        path.write_text("my notes", encoding="utf-8")
    else:
        path.rename(tmp_path / "elsewhere")
        path.symlink_to(tmp_path / "elsewhere")
    before = finished.files()

    code = workflow.main([*finished.arguments, "--repo", "example/other", "--resume"])

    assert code == 2
    (blocked, _) = json.loads((finished.output / "summary.json").read_text())["repositories"]
    assert blocked["stage"] == "input"
    assert ("inspection/ holds" if obstacle == "inspection/my.md" else "symlinks") in blocked["error"]
    assert "The dataset was not replaced" in blocked["error"]
    assert not finished.requests
    kept = {name: content for name, content in before.items() if "/" in name}
    assert kept.items() <= finished.files().items()


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(**kwargs: object) -> httpx.HTTPTransport:
        raise AssertionError("a run without a usable token must not send a request")

    monkeypatch.setattr(httpx, "HTTPTransport", refuse)


@pytest.mark.usefixtures("no_network")
def test_runner_requires_a_token_and_redacts_it_from_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    arguments = ["--repo", "example/repo", "--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]
    monkeypatch.setenv("GITHUB_TOKEN", "")
    assert workflow.main(arguments) == 2
    monkeypatch.delenv("GITHUB_TOKEN")
    assert workflow.main(arguments) == 2
    assert not list(tmp_path.iterdir())

    token = "sensitive-token"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    assert token not in workflow._safe_error(ValueError(f"transport failed with {token}"))


@pytest.mark.usefixtures("no_network")
@pytest.mark.parametrize(("token", "more"), [("Zq7Xw9Kv\r", []), ("\n", []), (" ", ["--timezone", "Bad/Zone"])])
def test_runner_refuses_a_malformed_token_before_it_creates_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], token: str, more: list[str]
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", token)

    out, private = tmp_path / "out", tmp_path / "private"
    arguments = ["--repo", "example/repo", "--out", str(out), "--workspace", str(private), *more]
    assert workflow.main(arguments) == 2

    # Redaction would replace each space of an error for the last token, also of one about an option.
    assert capsys.readouterr().err == (
        "ERROR: GITHUB_TOKEN holds a space, a line break or another character that is not allowed. "
        "Set it to the token alone. If you copied it, copy it again without the text around it. If it comes from a "
        "file or a CI variable, remove everything else there, such as spaces, line breaks and Windows line ends\n"
    )
    assert not list(tmp_path.iterdir())


def test_runner_rejects_more_than_five_repositories() -> None:
    arguments = [
        item for repository in (f"example/repo-{index}" for index in range(6)) for item in ("--repo", repository)
    ]
    namespace = workflow._parser().parse_args(arguments)

    with pytest.raises(workflow.RunnerInputError, match="between one and five"):
        workflow._options(namespace)


@pytest.mark.usefixtures("no_network")
def test_runner_names_an_unknown_timezone_but_no_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    token = "github_pat_" + "Zq7Xw9Kv" * 10
    monkeypatch.setenv("GITHUB_TOKEN", token)
    for name, shown in (("Europe", "Europe"), (token, "[REDACTED]")):
        assert workflow.main(["--repo", "example/repo", "--out", str(tmp_path / "out"), "--timezone", name]) == 2
        assert capsys.readouterr().err == f"ERROR: unknown timezone: '{shown}'\n"


def test_main_continues_after_a_blocked_repository_and_matches_generated_horizon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    calls: list[str] = []

    def run_repository(
        repository: str, _options: workflow.RunnerOptions, _key: WorkspaceKey, _transport: GitHubTransport
    ) -> workflow.RepositoryResult:
        calls.append(repository)
        blocked = repository == "example/blocked"
        return workflow.RepositoryResult(
            repository,
            workflow._repo_slug(repository),
            "blocked" if blocked else "simulated",
            "collection" if blocked else "complete",
            "source collection incomplete" if blocked else None,
        )

    output = tmp_path / "out"
    monkeypatch.setattr(workflow, "_run_repository", run_repository)

    exit_code = workflow.main(
        [
            "--repo",
            "example/blocked",
            "--repo",
            "example/complete",
            "--horizon-days",
            "14",
            "--out",
            str(output),
            "--workspace",
            str(tmp_path / "private"),
        ]
    )

    assert exit_code == 3
    assert calls == ["example/blocked", "example/complete"]
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    repositories = cast(list[dict[str, object]], summary["repositories"])
    assert [item["status"] for item in repositories] == ["blocked", "simulated"]
    scenario = load_scenario_config(output / "default-scenarios.yaml")
    assert scenario.execution is not None
    assert scenario.execution.horizon_days == 14
    assert scenario.execution.warmup_days == 14


class _DefaultScenarios:
    """A run that has generated its scenario file for a cutoff of 2026-06-16, UTC and 7 days."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.collected = 0
        self.root = tmp_path
        self.path = tmp_path / "out" / "default-scenarios.yaml"
        monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
        monkeypatch.setattr(workflow, "_run_repository", self._run_repository)
        assert self.run() == 0
        # A run that stops must not create the key again.
        shutil.rmtree(tmp_path / "private")
        self.collected = 0

    def _run_repository(self, repository: str, *_: object) -> workflow.RepositoryResult:
        self.collected += 1
        return workflow.RepositoryResult(repository, workflow._repo_slug(repository), "simulated", "complete")

    def run(self, *more: str) -> int:
        return workflow.main(
            [
                "--repo", "example/repo", "--out", str(self.path.parent), "--workspace", str(self.root / "private"),
                # The file holds whole seconds only.
                "--cutoff", "2026-06-16T00:00:00.5Z", "--timezone", "UTC", *more,
            ]
        )  # fmt: skip

    def edit(self, old: str, new: str) -> None:
        text = self.path.read_text(encoding="utf-8")
        assert old in text
        self.path.write_text(text.replace(old, new), encoding="utf-8")

    def tree(self) -> dict[Path, bytes | None]:
        return {path: path.read_bytes() if path.is_file() else None for path in self.root.rglob("*")}


@pytest.fixture
def generated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _DefaultScenarios:
    return _DefaultScenarios(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("options", "edits", "named", "repeat"),
    [
        (
            ["--cutoff", "2026-08-01T00:00:00Z"],
            {},
            {"--cutoff"},
            "--cutoff 2026-06-16T00:00:00Z",
        ),
        # The start moves by two hours, but only because of the time zone.
        (["--timezone", "Europe/Berlin"], {}, {"--timezone"}, "--timezone 'UTC'"),
        (["--horizon-days", "14"], {}, {"--horizon-days"}, "--horizon-days 7"),
        (
            # The longest values must not push the advice out of the diagnostic.
            [
                *("--cutoff", "2026-08-01T00:00:00Z"),
                *("--timezone", "America/North_Dakota/New_Salem"),
                *("--horizon-days", "1000"),
            ],
            {"timezone: UTC": "timezone: America/Argentina/Buenos_Aires", "_days: 7": "_days: 1825"},
            {"--cutoff", "--timezone", "--horizon-days"},
            "--timezone 'America/Argentina/Buenos_Aires' --cutoff 2026-06-16T03:00:00Z --horizon-days 1825",
        ),
        # Both 00:30 and 01:30 UTC are 02:30 on the day the clocks go back; either gives this start.
        (
            ["--end", "2026-12-01T00:00:00Z"],
            {"2026-06-17T00:00:00": "2026-10-26T02:30:00", "timezone: UTC": "timezone: Europe/Berlin"},
            {"--cutoff", "--timezone"},
            "--timezone 'Europe/Berlin' --cutoff 2026-10-25T00:30:00Z",
        ),
        # 02:30 does not exist on the day before, when the clocks go forward.
        (
            ["--start", "2026-01-01T00:00:00Z", "--timezone", "Europe/Berlin"],
            {"2026-06-17T00:00:00": "2026-03-30T02:30:00", "timezone: UTC": "timezone: Europe/Berlin"},
            {"--cutoff"},
            None,
        ),
        # The start fits the options of this run, but in the other time zone it needs another cutoff.
        (
            [],
            {"timezone: UTC": "timezone: America/New_York"},
            {"--timezone"},
            "--timezone 'America/New_York' --cutoff 2026-06-16T04:00:00Z",
        ),
        # Of the two zones in the file, only UTC gives its start.
        (
            ["--timezone", "America/New_York"],
            {"  calendars:\n": "  calendars:\n  - {name: us, timezone: America/New_York, windows: []}\n"},
            {"--timezone"},
            "--timezone 'UTC'",
        ),
        ([], {"warmup_days: 7": "warmup_days: 0"}, {"--horizon-days"}, None),
        ([], {"horizon_days: 7": "horizon_days: 14"}, {"--horizon-days"}, None),
        # The script would refuse this option.
        ([], {"_days: 7": "_days: 1826"}, {"--horizon-days"}, None),
        ([], {"  observation_start: '2026-06-17T00:00:00'\n": ""}, {"--cutoff"}, None),
    ],
)
def test_resume_refuses_default_scenarios_of_other_options_and_names_the_matching_ones(
    generated: _DefaultScenarios,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    edits: dict[str, str],
    named: set[str],
    repeat: str | None,
) -> None:
    for old, new in edits.items():
        generated.edit(old, new)
    before = generated.tree()

    assert generated.run(*options, "--resume") == 2

    assert generated.tree() == before
    assert not generated.collected
    error = capsys.readouterr().err
    differences, advice = error.split("). ")
    assert "default-scenarios.yaml" in differences
    assert {name for name in ("--cutoff", "--timezone", "--horizon-days") if name in differences} == named
    assert advice.endswith("move the file away for a new one, or pass it with --scenarios.\n")
    assert ("Repeat with " in advice) == (repeat is not None)
    assert ("and the earlier --start and --end" in advice) == ("--cutoff" in (repeat or ""))
    if repeat is not None:
        assert advice.startswith(f"Repeat with {repeat}")
        assert generated.run(*options, *shlex.split(repeat), "--resume") == 0

    # Another path to the same file is also a deliberate choice.
    same = generated.path.parent / ".." / "out" / generated.path.name
    assert generated.run(*options, "--scenarios", str(same), "--resume") == 0
    assert generated.run(*options, "--scenarios", str(generated.path), "--resume") == 0
    assert generated.path.read_bytes() == before[generated.path]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("'2026-06-17T00:00:00'", "2026-06-17 00:00:00.0  # my start"),
        ("  horizon_days: 7\n  warmup_days: 7\n", ""),  # both default to 7
        ("replications: 50", "replications: 3"),
        # Accra has the same time as UTC, so the start fits both.
        ("  calendars:\n", "  calendars:\n  - {name: gh, timezone: Africa/Accra, windows: []}\n"),
        ("fraction: 0.25", "fraction: 0.5"),
    ],
)
def test_resume_accepts_edits_that_keep_the_dates_of_default_scenarios(
    generated: _DefaultScenarios, old: str, new: str
) -> None:
    generated.edit(old, new)
    edited = generated.path.read_bytes()

    assert generated.run("--resume") == 0
    assert generated.collected == 1
    assert generated.path.read_bytes() == edited


@pytest.mark.parametrize("removed", ["execution", "calendars"])
def test_resume_compares_only_what_is_left_in_default_scenarios(
    generated: _DefaultScenarios, capsys: pytest.CaptureFixture[str], removed: str
) -> None:
    config = yaml.safe_load(generated.path.read_text(encoding="utf-8"))
    if removed == "execution":
        del config["execution"]
    else:
        del config["execution"]["calendars"], config["execution"]["reviewers"]
    generated.path.write_text(yaml.safe_dump(config), encoding="utf-8")

    assert generated.run("--resume") == 0
    if removed == "execution":
        # It starts at midnight of the cutoff, so it ends before a new default file would, but not always early enough.
        for cutoff, code in (("9999-12-24T12:00:00Z", 0), ("9999-12-26T00:00:00Z", 2)):
            generated.collected = 0
            assert generated.run("--end", "9999-12-31T00:00:00Z", "--cutoff", cutoff, "--resume") == code
            assert generated.collected == (code == 0)
    # Without `execution`, the simulation takes its start from the cutoff of the run.
    assert generated.run("--cutoff", "2026-08-01T00:00:00Z", "--resume") == (0 if removed == "execution" else 2)
    assert generated.run("--horizon-days", "14", "--resume") == 2
    if removed == "calendars":
        # The time zone still moves the start, and nothing in the file tells it from another cutoff.
        capsys.readouterr()
        assert generated.run("--timezone", "Europe/Berlin", "--resume") == 2
        assert "(--cutoff, --timezone, or --start and --end)" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("obstacle", "message"),
    [
        ("invalid", "invalid configuration default-scenarios.yaml"),
        ("directory", "invalid configuration default-scenarios.yaml: cannot read the file"),
        ("symlink", "output paths must not contain symlinks"),
    ],
)
def test_resume_refuses_unusable_default_scenarios_before_it_collects(
    generated: _DefaultScenarios, capsys: pytest.CaptureFixture[str], obstacle: str, message: str
) -> None:
    if obstacle == "invalid":
        generated.edit("schema_version: 1", 'schema_version: 1\n"\\e[31m": 1')
    else:
        generated.path.rename(generated.root / "elsewhere.yaml")
        if obstacle == "directory":
            generated.path.mkdir()
        else:
            generated.path.symlink_to(generated.root / "elsewhere.yaml")
    before = generated.tree()

    assert generated.run("--resume") == 2

    assert generated.tree() == before
    assert not generated.collected
    error = capsys.readouterr().err
    assert "\x1b" not in error
    assert message in error


@pytest.mark.parametrize(
    ("option", "text", "problem"),
    [
        ("--attribution-config", "actor_origins: " + "[" * 3_000, "configuration input: nested too deeply"),
        ("--human-reviewers", "[" * 200_000 + "]" * 200_000, "human reviewers input: nested too deeply"),
        (
            "--assumptions",
            '{"review_effort": {"human": 1, "human": 987654}}',
            "calibration assumptions input: the key human is set twice in one object; delete one",
        ),
    ],
    ids=["attribution", "reviewers", "assumptions"],
)
def test_runner_refuses_a_bad_input_file_before_it_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    text: str,
    problem: str,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: pytest.fail("started to collect"))
    config = tmp_path / "input"
    config.write_text(text, encoding="utf-8")
    paths = ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]

    assert workflow.main([*paths, option, str(config)]) == 2

    assert capsys.readouterr().err == f"ERROR: invalid {problem}\n"
    assert list(tmp_path.iterdir()) == [config]


_GIVEN = ("--scenarios", "scenarios.yaml")


@pytest.mark.parametrize(
    ("options", "named"),
    [
        (["--start", "0001-01-01T00:00:00+14:00"], "--start"),
        (["--end", "9999-12-31T23:59:59-14:00"], "--end"),
        (["--cutoff", "9999-12-31T23:59:59-14:00"], "--cutoff"),
        # New York is behind UTC, so its local time would be in the year 0.
        (["--start", "0001-01-01T00:00:00Z", "--timezone", "America/New_York", *_GIVEN], "--start"),
        # The training weeks need the end of the week of the cutoff.
        (["--end", "9999-12-30T00:00:00Z", "--cutoff", "9999-12-27T00:00:00Z", *_GIVEN], "--cutoff"),
        # The default simulation starts a day after the cutoff and lasts for the horizon, after as long a warm-up.
        (["--end", "9999-12-30T00:00:00Z", "--cutoff", "9999-12-26T00:00:00Z", "--horizon-days", "5"], "--cutoff"),
        (["--start", "0001-01-01T00:00:00Z", "--cutoff", "0001-01-02T00:00:00Z", "--horizon-days", "3"], "--cutoff"),
        (["--horizon-days", "3000000"], "--horizon-days"),
        # The warm-up is as long, and both together may last 3650 days.
        (["--horizon-days", "1826"], "at most 1825"),
        (["--horizon-days", "10000000000", *_GIVEN], "--horizon-days"),
    ],
)
def test_runner_refuses_dates_that_are_sure_to_fail_before_it_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    named: str,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: pytest.fail("started to collect"))
    paths = ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]

    assert workflow.main([*paths, *options]) == 2

    error = capsys.readouterr().err
    assert error.startswith("ERROR: ") and named in error
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "options",
    [
        ["--horizon-days", "1825"],
        ["--horizon-days", "3000000", *_GIVEN],
        ["--end", "9999-12-30T00:00:00Z", "--cutoff", "9999-12-26T00:00:00Z", "--horizon-days", "4"],
        ["--start", "0001-01-01T00:00:00Z", "--cutoff", "0001-01-02T00:00:00Z", "--horizon-days", "2"],
        ["--end", "9999-12-31T23:59:59Z", "--cutoff", "9999-12-26T23:59:59Z", *_GIVEN],
    ],
)
def test_runner_accepts_dates_next_to_the_limits(options: list[str]) -> None:
    workflow._options(workflow._parser().parse_args(["--timezone", "UTC", *options]))


def test_runner_uses_the_declared_assumptions_and_every_declared_reviewer(tmp_path: Path) -> None:
    effort = {"kind": "constant", "seconds": 60}
    declared = {"review_effort": dict.fromkeys(("human", "ai", "non_ai_automation", "unknown"), effort)}
    assumptions, roster = tmp_path / "effort.json", tmp_path / "roster.json"
    assumptions.write_text(json.dumps(declared), encoding="utf-8")
    roster.write_text(json.dumps(["a" * 64]), encoding="utf-8")
    args = ["--out", str(tmp_path / "out"), "--assumptions", str(assumptions)]

    options = workflow._options(
        workflow._parser().parse_args([*args, "--human-reviewers", str(roster), "--human-reviewer", "b" * 64])
    )

    assert options.assumptions == load_assumptions(declared)
    assert options.reviewers == {"a" * 64, "b" * 64}


@pytest.mark.usefixtures("no_network")
@pytest.mark.parametrize("entry", ["octo-login", "4242424242", "", "A" * 64, "a" * 65, "a" * 64 + "\n"])
def test_runner_refuses_a_reviewer_that_is_no_pseudonym_before_it_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], entry: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    roster = tmp_path / "roster.json"
    # An empty string in the file has its own message, so the file gets a login instead.
    roster.write_text(json.dumps(["a" * 64, entry or "octo-login"]), encoding="utf-8")
    paths = ["--out", str(tmp_path / "out"), "--workspace", str(tmp_path / "private")]

    for options in (["--human-reviewer", "a" * 64, "--human-reviewer", entry], ["--human-reviewers", str(roster)]):
        assert workflow.main([*paths, *options]) == 2
        # The whole output, so that it cannot repeat the entry.
        printed = capsys.readouterr()
        assert (printed.out, printed.err) == (
            "",
            "ERROR: human reviewers must be dataset pseudonyms of 64 lowercase hexadecimal characters, not logins or "
            "account IDs. Entries in another form: 1 of 2. Copy pseudonyms from inputs/reviewer-candidates.json of an "
            "earlier run, or make them with the command in docs/calibration.md#human-reviewers\n",
        )
    assert list(tmp_path.iterdir()) == [roster]


def test_runner_counts_the_declared_reviewers_missing_from_each_complete_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created = "2026-04-05T00:00:00Z"
    pull = {"id": 1, "number": 1, "state": "open", "created_at": created, "updated_at": created}
    reviewers = {"first": (21, 22), "second": (21,)}

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        owner = path.split("/")[2]
        if path.count("/") == 3:
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/reviews"):
            if owner == "partial":
                return httpx.Response(404)
            reviews = [
                {"id": account, "state": "APPROVED", "submitted_at": created, "user": {"id": account, "type": "User"}}
                for account in reviewers[owner]
            ]
            return httpx.Response(200, json=reviews)
        return httpx.Response(200, json=[pull] if path.endswith("/pulls") else [])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    key = WorkspaceKey.create(tmp_path / "private")
    roster = [key.actor(21), key.actor(22)]
    declared = [item for pseudonym in roster for item in ("--human-reviewer", pseudonym)]

    def run(output: str, *more: str) -> list[str]:
        repositories = [item for owner in ("first", "second", "partial") for item in ("--repo", f"{owner}/repo")]
        paths = ["--out", str(tmp_path / output), "--workspace", str(tmp_path / "private")]
        assert workflow.main([*repositories, *paths, *more]) == 3
        printed = capsys.readouterr().out
        assert not any(pseudonym in printed for pseudonym in roster)
        return [line for line in printed.splitlines() if "Declared human reviewers" in line]

    # Reviews that were not collected say nothing about a reviewer, so the third repository has no line.
    (line,) = run("declared", *declared)
    assert line.startswith("second/repo: Declared human reviewers who submitted no review in this dataset: 1 of 2. ")
    assert not run("undeclared")


def test_runner_rejects_symlinked_repository_output_and_workspace_inside_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out"
    outside = tmp_path / "outside"
    options = _options(tmp_path)
    (output / "example__repo").symlink_to(outside, target_is_directory=True)
    key = WorkspaceKey.create(tmp_path / "private")

    result = workflow._run_repository("example/repo", options, key, GitHubTransport())

    assert result.status == "blocked"
    assert result.stage == "input"
    assert not outside.exists()

    monkeypatch.setenv("GITHUB_TOKEN", "local-secret-token")
    assert (
        workflow.main(
            [
                "--repo",
                "example/repo",
                "--out",
                str(tmp_path / "new-out"),
                "--workspace",
                str(tmp_path / "new-out" / "private"),
            ]
        )
        == 2
    )

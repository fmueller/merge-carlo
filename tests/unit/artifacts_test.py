"""Artifact publication and artifact-only reporting contracts."""

import csv
import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from importlib.metadata import version
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from merge_carlo.artifacts import (
    Evidence,
    _summary_bound,
    rewrite_report_in_bundle,
    spreadsheet,
    write_experiment,
)
from merge_carlo.reporting import (
    BATCH_MEASURES,
    FRICTION_MEASURES,
    PIPELINE_MEASURES,
    Comparison,
    Summary,
    check_summary_size,
    json_values,
    render_report,
    wilson,
    write_report,
)
from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI, TemplateArrival, WeekTemplate
from merge_carlo.simulation.calendars import (
    DutyCalendar,
    LocalAbsence,
    WeeklySchedule,
    WeeklyTime,
    WeeklyWindow,
    materialize_run_bounds,
)
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.engine import OriginOverride, ReviewBypass, RevisionLoops
from merge_carlo.simulation.friction import (
    Conflicts,
    ConflictsBasis,
    CurvePoint,
    FlakyVerification,
    Friction,
    ResponseCurve,
    RetriesBasis,
)
from merge_carlo.simulation.integration import IntegrationWorkflow
from merge_carlo.simulation.merge_queue import MergeQueuePolicy
from merge_carlo.simulation.packaging import BoundedPackaging, OneIncrementPerBatch, PackagingBasis
from merge_carlo.simulation.pipeline import PipelineBasis, PipelinePolicy
from merge_carlo.simulation.randomness import random_stream
from merge_carlo.simulation.runner import (
    AssumptionSet,
    Experiment,
    PairedRuns,
    RunName,
    Scenario,
    run_experiment,
)
from tests.unit.simulation.runner_test import experiment

pytestmark = pytest.mark.unit


SINGLE = IntegrationWorkflow(
    "short_lived_pull_request", OneIncrementPerBatch(), "direct_verification", "blocking_review"
)
CURVE = ResponseCurve("intervening_integrations", (CurvePoint(1 / 3, 1 / 7), CurvePoint(1e300 / 3, 1 / 3)))
FULL_WORKFLOW = replace(
    SINGLE,
    gate="merge_queue",
    bypass=ReviewBypass(1 / 3, 1 / 7),
    friction=Friction(
        FlakyVerification(CURVE, 10**40, RetriesBasis("assumed", "assumed")),
        Conflicts(CURVE, CURVE, ConflictsBasis("assumed", "assumed")),
    ),
    pipeline=PipelinePolicy(
        "per_integration", (1 / 3,), 1 / 3, 1 / 7, 10**40, 1e300 / 7, PipelineBasis(*("assumed",) * 9)
    ),
    merge_queue=MergeQueuePolicy((700, 900), max_group_size=10**40),
)


def evidence() -> Evidence:
    return Evidence(synthetic=True, training_cutoff="2026-09-07T00:00:00Z")


def single_run() -> Experiment:
    """Return the smallest experiment, for tests of what happens around the simulation."""
    return replace(experiment(1), assumptions=(AssumptionSet("fast", 10),), scenarios=())


def test_publish_complete_reproducible_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = replace(experiment(), trace_replications=(1,), scenarios=(Scenario("replacement", ReplacementAI(1)),))
    out = tmp_path / "result"
    write_experiment(config, evidence(), out)
    expected = {
        "manifest.json",
        "resolved-scenarios.json",
        "model-card.json",
        "summary.json",
        "summary.csv",
        "paired-deltas.jsonl",
        "replications.jsonl",
        "report.md",
        "traces.jsonl",
    }
    assert {p.name for p in out.iterdir()} == expected
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["schema_version"] == 1
    assert manifest["synthetic"] is True
    assert manifest["root_seed"] == 42
    assert manifest["timezone"] == "UTC"
    assert manifest["training_cutoff"] == "2026-09-07T00:00:00Z"
    assert manifest["validation_status"] == "not_performed"
    assert manifest["application_version"] == version("merge-carlo")
    assert manifest["model_version"] == "fifo-v0.1"
    assert "PCG64" in manifest["rng_scheme"]
    assert "numpy" in manifest["dependency_versions"]
    for name, digest in manifest["content_hashes"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    resolved = json.loads((out / "resolved-scenarios.json").read_text())
    assert resolved["demand_kinds"] == {"replacement": "replacement"}
    traces = [json.loads(line) for line in (out / "traces.jsonl").read_text().splitlines()]
    assert len(traces) == 2
    assert {row["replication"] for row in traces} == {1}

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("reporting must not execute simulation or network")

    monkeypatch.setattr("merge_carlo.simulation.runner.run_fifo", forbidden)
    monkeypatch.setattr("socket.socket", forbidden)
    report = render_report(out)
    assert report == (out / "report.md").read_text()
    assert "Comparison incomplete: false. No policy ranking is produced.\n\n" in report
    assert "| fast | replacement | 2 | 2 | 0 |" in report
    assert "Policy ranking disabled" not in report


def released_bundle(out: Path) -> dict[str, bytes]:
    """Create the files that v0.1.1 published, by the names in its saved manifest, and return the whole tree."""
    frozen = json.loads((Path(__file__).parent / "fixtures" / "bundle-v0.1.1.json").read_text())
    out.mkdir()
    for name in ("manifest.json", *json.loads(frozen["manifest.json"])["content_hashes"]):
        (out / name).write_text(frozen.get(name, "old"), encoding="utf-8")
    return tree(out)


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): b"link" if path.is_symlink() else b"dir" if path.is_dir() else path.read_bytes()
        for path in root.rglob("*")
    }


def test_overwrite_replaces_only_a_complete_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("started a simulation")

    outs = {name: tmp_path / name for name in ("foreign", "extra", "nested", "linked", "partial", "bundle")}
    for name, out in outs.items():
        if name != "foreign":
            released_bundle(out)
    (outs["foreign"] / "drafts").mkdir(parents=True)
    (outs["foreign"] / "drafts/idea.txt").write_text("keep")
    for name in ("a\x1b.txt", "b.txt", "c.txt"):
        (outs["foreign"] / name).write_text("keep")
    (outs["extra"] / "notes.txt").write_text("keep")
    for name in ("nested", "linked", "partial"):
        (outs[name] / "report.md").unlink()
    (outs["nested"] / "report.md").mkdir()
    (outs["linked"] / "report.md").symlink_to(outs["bundle"] / "report.md")
    before = tree(tmp_path)

    refusals = {
        "foreign": r"does not write: 'a\x1b.txt', 'b.txt', 'c.txt' and 1 more; choose another directory, or move",
        "extra": "does not write: 'notes.txt'; choose another directory, or move",
        "nested": "does not write: 'report.md' (not a regular file); choose another directory, or move",
        "linked": "does not write: 'report.md' (not a regular file); choose another directory, or move",
        "partial": "only part of a bundle: 'manifest.json', 'model-card.json', 'paired-deltas.jsonl' and 5 more, "
        "but not 'report.md'; choose another directory, or move",
    }
    monkeypatch.setattr("merge_carlo.artifacts.run_experiment", fail)
    for name, message in refusals.items():
        for overwrite in (False, True):
            with pytest.raises(FileExistsError, match=re.escape(message)):
                write_experiment(single_run(), evidence(), outs[name], overwrite=overwrite)
    with pytest.raises(FileExistsError, match="already holds an experiment bundle; choose another directory"):
        write_experiment(single_run(), evidence(), outs["bundle"])
    with pytest.raises(RuntimeError, match="started a simulation"):
        write_experiment(single_run(), evidence(), outs["bundle"], overwrite=True)
    assert tree(tmp_path) == before

    monkeypatch.undo()
    write_experiment(single_run(), evidence(), outs["bundle"], overwrite=True)
    after = tree(outs["bundle"])
    assert after.keys() == {name.removeprefix("bundle/") for name in before if name.startswith("bundle/")}
    assert after["summary.csv"] != b"old"
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(outs)


def add_file(out: Path) -> None:
    out.mkdir(exist_ok=True)
    (out / "late.txt").write_text("keep")


def link_to_a_bundle(out: Path) -> None:
    released_bundle(out.with_name("other"))
    out.symlink_to(out.with_name("other"))


@pytest.mark.parametrize(
    ("appear", "overwrite", "message"),
    [
        (add_file, False, "'late.txt'; choose another directory"),
        (add_file, True, "'late.txt'; choose another directory"),
        (released_bundle, False, "already holds an experiment bundle"),
        (link_to_a_bundle, True, "not a file or symlink"),
    ],
)
def test_what_appears_during_the_simulation_is_not_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appear: Callable[[Path], object], overwrite: bool, message: str
) -> None:
    out = tmp_path / "out"
    if appear is add_file and overwrite:
        released_bundle(out)
    before = {}

    def run(*args: Any, **kwargs: Any) -> Any:
        appear(out)
        before.update({name: data for name, data in tree(tmp_path).items() if not name.startswith(".")})
        return run_experiment(*args, **kwargs)

    monkeypatch.setattr("merge_carlo.artifacts.run_experiment", run)
    with pytest.raises((OSError, ValueError), match=message):
        write_experiment(single_run(), evidence(), out, overwrite=overwrite)
    assert tree(tmp_path) == before


def test_a_file_that_appears_during_the_cleanup_is_not_deleted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out"
    released_bundle(out)
    rename = Path.rename

    def publish(path: Path, target: Path) -> Path:
        if target == out:
            add_file(path.with_name(path.name + "-previous"))
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", publish)
    with pytest.raises(OSError, match="-previous"):
        write_experiment(single_run(), evidence(), out, overwrite=True)
    assert [path.read_text() for path in tmp_path.glob(".out-*-previous/*")] == ["keep"]
    assert (out / "summary.csv").read_text() != "old"


def test_wilson_finite_sample_not_certainty() -> None:
    assert wilson(0, 0).estimate.value is None
    assert wilson(0, 0).estimate.reason == "no_defined_replications"
    zero = wilson(0, 10)
    assert zero.estimate.value == 0
    assert zero.low == 0
    assert zero.high == pytest.approx(0.2775328)
    mixed = wilson(3, 10)
    assert mixed.estimate.value == 0.3
    assert mixed.low == pytest.approx(0.1077913)
    assert mixed.high == pytest.approx(0.6032219)
    assert wilson(10, 10).high == pytest.approx(1)


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r", "\n"])
def test_spreadsheet_control_text(prefix: str) -> None:
    assert spreadsheet(prefix + "SUM(1,2)") == "'" + prefix + "SUM(1,2)"
    assert spreadsheet("ordinary") == "ordinary"
    assert spreadsheet("") == ""


def test_aggregate_levels_pairs_and_truncation(tmp_path: Path) -> None:
    config = replace(
        experiment(),
        fixed_horizon_seconds=60,
        assumptions=(
            *experiment().assumptions,
            AssumptionSet("truncated", 10, RevisionLoops(max_review_visits=1, first_change_probability=1)),
        ),
    )
    write_experiment(config, evidence(), tmp_path / "out")
    out = tmp_path / "out"
    summary = Summary.model_validate_json((out / "summary.json").read_bytes())
    rows = {(r.assumption, r.scenario, r.metric): r.summary for r in summary.rows}
    reasons = {(r.assumption, r.scenario, r.metric): r.undefined_reasons for r in summary.rows}
    assert reasons["fast", "baseline", "all_work.reviewed_merge_median"] == {}
    assert reasons["fast", "bypass", "all_work.reviewed_merge_median"] == {"no_reviewed_merges": 2}
    assert reasons["truncated", "baseline", "all_work.reviewed_merge_median"] == {"engine_truncated": 2}
    assert summary.requested_replications == 2
    assert summary.comparison_incomplete
    assert summary.limitations == ["engine_truncated", "exploratory_only"]
    assert rows["fast", "baseline", "all_work.merges"].median.value == 2
    assert rows["fast", "baseline", "new_ready.merges"].median.value == 1
    assert rows["fast", "baseline", "all_work.merges"].total == 2  # not twice per scenario
    assert rows["fast", "baseline", "all_work.reviewed.total"].median.value == 2
    assert rows["fast", "baseline", "all_work.reviewed.eligible"].median.value == 2
    assert rows["fast", "baseline", "all_work.reviewed.excluded"].median.value == 0
    assert rows["truncated", "baseline", "all_work.merges"].median.reason == "no_defined_replications"
    assert rows["truncated", "baseline", "all_work.merges"].excluded == 2
    assert rows["truncated", "baseline", "all_work.reviewed.eligible"].median.value is None
    comparisons = {(r.assumption, r.scenario): r for r in summary.comparisons}
    assert comparisons["fast", "bypass"].absolute.median.value == -1
    assert comparisons["fast", "bypass"].relative.median.value == -0.5
    assert comparisons["fast", "bypass"].more_merges.successes == 0
    assert comparisons["slow", "bypass"].absolute.median.value == 1
    assert comparisons["slow", "bypass"].more_merges.successes == 2
    assert comparisons["slow", "bypass"].relative.defined == 0
    assert comparisons["truncated", "bypass"].absolute.defined == 0
    pairs = [json.loads(line) for line in (out / "paired-deltas.jsonl").read_text().splitlines()]
    assert len(pairs) == 12
    assert pairs[0]["absolute"] == {"value": -1, "reason": None}
    assert pairs[0]["relative"] == {"value": -0.5, "reason": None}
    assert next(p for p in pairs if p["assumption"] == "slow")["relative"]["reason"] == "zero_baseline"
    assert next(p for p in pairs if p["assumption"] == "truncated")["absolute"]["reason"] == "engine_truncated"
    assert (out / "traces.jsonl").read_bytes() == b""
    counts = {(c.assumption, c.scenario): (c.usable, c.engine_truncated) for c in summary.replication_counts}
    assert counts["fast", "bypass"] == (2, 0)
    assert counts["truncated", "baseline"] == (0, 2)
    assert counts["truncated", "bypass"] == (2, 0)  # bypass skips the looping review
    report = render_report(out)
    assert "Comparison incomplete: true" in report
    assert "| truncated | baseline | 2 | 0 | 2 |" in report
    assert "| fast | baseline | 2 | 2 | 0 |" in report


def test_overwrite_empty_baseline_only_and_escaped_exports(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    name = "=evil|<script>\n# injected"
    config = replace(experiment(1), assumptions=(AssumptionSet(name, 10),), scenarios=())
    write_experiment(config, evidence(), out)
    first = {p.name: p.read_bytes() for p in out.iterdir()}
    write_experiment(config, evidence(), out, overwrite=True)
    assert first == {p.name: p.read_bytes() for p in out.iterdir()}
    assert list(tmp_path.iterdir()) == [out]
    summary = Summary.model_validate_json(first["summary.json"])
    assert {row.scenario for row in summary.rows} == {"baseline"}
    assert all(row.summary.total == 1 for row in summary.rows)
    assert summary.comparisons[0].absolute.median.value == 0
    with (out / "summary.csv").open(newline="") as source:
        records = list(csv.DictReader(source))
    assert records[0]["assumption"] == "'" + name
    assert "<script>" not in render_report(out)
    assert "\n# injected" not in render_report(out)
    assert "&#124;&#60;script&#62;&#10;&#35; injected" in render_report(out)


@pytest.mark.parametrize(
    ("failure", "moved_aside"), [(OSError, False), (KeyboardInterrupt, False), (KeyboardInterrupt, True)]
)
def test_publication_rename_failure_restores_previous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[BaseException], moved_aside: bool
) -> None:
    out = tmp_path / "out"
    before = released_bundle(out)
    rename = Path.rename

    def fail_stage(path: Path, target: Path) -> Path:
        if moved_aside and path == out:
            rename(path, target)
            raise failure("publication failed")
        if path.name.startswith(".out-") and not path.name.endswith("-previous"):
            raise failure("publication failed")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_stage)
    with pytest.raises(failure, match="publication failed"):
        write_experiment(single_run(), evidence(), out, overwrite=True)
    assert tree(out) == before
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize(
    "add",
    [
        lambda path: None,
        lambda path: path.symlink_to("../outside/file"),
        lambda path: path.symlink_to(path.parent.parent / "outside"),
        lambda path: path.symlink_to("nowhere"),
        os.mkfifo,
    ],
    ids=["late file only", "relative link", "link to a directory", "dangling link", "fifo"],
)
def test_report_rewrite_leaves_every_other_entry_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, add: Callable[[Path], object]
) -> None:
    out = tmp_path / "out"
    released_bundle(out)
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "file").write_text("outside")
    (out / "notes").mkdir()
    add(out / "notes" / "mine")
    (out / "manifest.json").chmod(0o640)

    def entries() -> dict[Path, tuple[int, int, int]]:
        ours = {out, out / "report.md", out / "manifest.json"}
        found = {path: path.lstat() for path in tmp_path.rglob("*") if path not in ours}
        return {path: (stat.st_ino, stat.st_mode, stat.st_mtime_ns) for path, stat in found.items()}

    def write(text: str, stage: Path, *, overwrite: bool) -> None:
        write_report(text, stage, overwrite=overwrite)
        add_file(out)

    before = entries()
    monkeypatch.setattr("merge_carlo.artifacts.write_report", write)
    rewrite_report_in_bundle(out, "new", overwrite=True, validation_status="pass")
    after = entries()
    assert after.pop(out / "late.txt")
    assert after == before
    manifest = json.loads((out / "manifest.json").read_text())
    assert (out / "report.md").read_text() == "new"
    assert manifest["content_hashes"]["report.md"] == hashlib.sha256(b"new").hexdigest()
    assert manifest["validation_status"] == "pass"
    assert (out / "manifest.json").stat().st_mode & 0o777 == 0o640


def test_report_rewrite_keeps_a_report_that_appears_without_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    before = released_bundle(out)
    (out / "report.md").unlink()
    link = os.link

    def link_after_the_last_check(source: Path, target: Path) -> None:
        target.write_text("late")
        link(source, target)

    monkeypatch.setattr(os, "link", link_after_the_last_check)
    with pytest.raises(FileExistsError, match="explicitly request overwrite"):
        rewrite_report_in_bundle(out, "new")
    assert tree(tmp_path) == {"out": b"dir"} | {f"out/{name}": data for name, data in before.items()} | {
        "out/report.md": b"late"
    }


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize(
    ("had_report", "overwrite", "step"),
    [(True, True, 1), (True, True, 2), (True, True, 3)]
    + [(False, True, 1), (False, True, 2), (False, False, 1), (False, False, 2)],
)
def test_stopped_report_rewrite_leaves_the_old_or_the_new_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, had_report: bool, overwrite: bool, step: int, moved: bool
) -> None:
    out = tmp_path / "out"
    released_bundle(out)
    if not had_report:
        (out / "report.md").unlink()
    before = tree(tmp_path)
    stops = iter(range(1, 10))

    def stop(move: Callable[[Path, Path], object]) -> Callable[[Path, Path], None]:
        def moving(path: Path, target: Path) -> None:
            # write_report moves its own temporary file inside the staging directory.
            now = out in (path.parent, target.parent) and next(stops) == step
            if now and not moved:
                raise OSError("stopped")
            move(path, target)
            if now:
                raise KeyboardInterrupt("stopped")

        return moving

    monkeypatch.setattr(Path, "rename", stop(Path.rename))
    monkeypatch.setattr(Path, "replace", stop(Path.replace))
    monkeypatch.setattr(os, "link", stop(os.link))
    with pytest.raises((OSError, KeyboardInterrupt), match="stopped"):
        rewrite_report_in_bundle(out, "new", overwrite=overwrite)
    if moved and step == (3 if had_report else 2):
        hashes = json.loads((out / "manifest.json").read_text())["content_hashes"]
        assert (out / "report.md").read_text() == "new"
        assert hashes["report.md"] == hashlib.sha256(b"new").hexdigest()
        assert list(tmp_path.iterdir()) == [out]
    else:
        assert tree(tmp_path) == before


def test_report_rewrite_keeps_the_old_report_when_it_cannot_be_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    released_bundle(out)
    replace = Path.replace

    def fail(path: Path, target: Path) -> Path:
        if target.parent == out:
            raise PermissionError("no access")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail)
    monkeypatch.chdir(out)
    with pytest.raises(PermissionError, match="no access"):
        rewrite_report_in_bundle(Path("."), "new", overwrite=True)
    assert [path.read_text() for path in tmp_path.glob(".out-report-*/previous-report.md")] == ["old"]


@pytest.mark.parametrize(
    ("name", "replacement"),
    [("report.md", Path.symlink_to), ("manifest.json", Path.symlink_to), ("report.md", lambda path, _: path.mkdir())],
)
def test_report_rewrite_refuses_a_link_or_directory_in_place_of_its_files(
    tmp_path: Path, name: str, replacement: Callable[[Path, Path], object]
) -> None:
    out = tmp_path / "out"
    released_bundle(out)
    (out / name).rename(tmp_path / name)
    replacement(out / name, tmp_path / name)
    before = tree(tmp_path)
    with pytest.raises(ValueError, match=f"{name} in the results directory is not a regular file"):
        rewrite_report_in_bundle(out, "new", overwrite=True)
    assert tree(tmp_path) == before


def test_refuse_a_summary_that_could_exceed_its_limit_before_simulating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Escaped names, truncated runs and undefined measures are what make saved rows long.
    looping = RevisionLoops(verification_failure_probability=0.3, max_verification_attempts=1)
    sets = (AssumptionSet("\u00fc\U0001f600" * 20, 10, looping), AssumptionSet("slow", 10000))
    queued = Scenario("queue\U0001f600" * 20, merge_queue=MergeQueuePolicy((700, 900), max_group_size=10**40))
    basis = PackagingBasis("assumed", "assumed", "assumed", "assumed", "assumed")
    limits = BoundedPackaging((1, 10**40), 10**41, (1 / 3, 1e300 / 3), 1e301 / 3, 10**40, basis)
    batched = Scenario(
        "batches\U0001f600" * 20,
        integration=replace(FULL_WORKFLOW, packaging=limits, pipeline=None),
    )
    direct = replace(SINGLE, policy="direct_to_trunk", review="continuous_post_integration_review")
    calendar = WeeklySchedule("America/Argentina/Buenos_Aires", (WeeklyTime(0, time(0)),))
    sources = PipelineBasis(*("assumed",) * 9)
    pipeline = PipelinePolicy(
        "scheduled", (1 / 3, 1e300 / 3), 1 / 3, 1 / 7, 10**40, 1e300 / 7, sources, calendar=calendar
    )
    after = Scenario("after\U0001f600" * 20, integration=replace(direct, pipeline=pipeline))
    scenarios = (*experiment().scenarios, queued, batched, after)
    names = [RunName(item.name, scenario) for item in sets for scenario in ("baseline", *(s.name for s in scenarios))]
    pairs = tuple(PairedRuns(*sides) for sides in permutations(names, 2))
    config = replace(experiment(), assumptions=sets, scenarios=scenarios, replications=2, comparisons=pairs)
    write_experiment(config, evidence(), tmp_path / "fits")
    size = (tmp_path / "fits" / "summary.json").stat().st_size
    # With every run truncated, the reasons and overrides take up most of the estimate's slack.
    failing = RevisionLoops(verification_failure_probability=1, max_verification_attempts=1)
    overrides = tuple(OriginOverride(origin, 1 / 3, 2 / 3, 1 + 1e-15) for origin in WorkOrigin)
    truncated = replace(
        experiment(1),
        scenarios=(),
        assumptions=tuple(
            AssumptionSet(str(index) + "\U0001f600" * 200, 10, failing, origin_overrides=overrides)
            for index in range(6)
        ),
    )
    write_experiment(truncated, evidence(), tmp_path / "truncated")
    truncated_size = (tmp_path / "truncated" / "summary.json").stat().st_size

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("must refuse before simulating")

    monkeypatch.setattr("merge_carlo.artifacts.run_experiment", forbidden)
    # A long name of commas looks like many values to the reader, which counts them before it parses.
    for number, suffix, limit in ((400, "", "96 MiB"), (100, "," * 1000, "6000000 values")):
        many = tuple(AssumptionSet(f"{index}{suffix}", 10) for index in range(number))
        refused = rf"{3 * number} runs and {2 * number} comparisons could .*exceeds {limit}"
        with pytest.raises(ValueError, match=refused):
            write_experiment(replace(experiment(), assumptions=many), evidence(), tmp_path / "new" / "out")
    monkeypatch.setattr("merge_carlo.reporting.MAX_SUMMARY_BYTES", size - 1)
    with pytest.raises(ValueError, match="12 runs and 132 comparisons could become too large"):
        write_experiment(config, evidence(), tmp_path / "new" / "out")
    monkeypatch.setattr("merge_carlo.reporting.MAX_SUMMARY_BYTES", truncated_size - 1)
    with pytest.raises(ValueError, match="6 runs and 6 comparisons could become too large"):
        write_experiment(truncated, evidence(), tmp_path / "new" / "out")
    assert not (tmp_path / "new").exists()


def longest(saved: dict[str, Any], count: int) -> dict[str, Any]:
    """Give every value of a saved summary the longest text that its contract allows, in `count` replications."""
    third, number = count // 3, 2.2250738585072014e-308
    limited = third // 2
    batched = {item["scenario"] for item in saved["integration_policies"]}

    def stats(defined: int) -> dict[str, Any]:
        metric = {"value": -number, "reason": None} if defined else {"value": None, "reason": "no_defined_replications"}
        counts = {"total": count, "defined": defined, "excluded": count - defined}
        return counts | dict.fromkeys(("low", "median", "high"), metric)

    def measured(measure: str, *scenarios: str) -> dict[str, Any]:
        batches, paired = batched.issuperset(scenarios), len(scenarios) == 2
        # A run without a pipeline has no such measure. Counts of batches and pull requests, and queued batches of two
        # runs, are never subtracted.
        impossible = not batches and (paired or measure.startswith("pipeline."))
        summary = stats(0 if impossible or (paired and measure.startswith("merge_queue.")) else third)
        reasons = {"engine_truncated": limited}
        if batches and measure.startswith("pipeline."):
            reasons["deployment_limit_reached"] = limited
        reasons["no_declared_review_capacity"] = summary["excluded"] - sum(reasons.values())
        return {"summary": summary, "undefined_reasons": reasons}

    probability = {
        "schema_version": 1,
        "successes": third // 3,
        "trials": third,
        "estimate": {"value": 0.33333333333333337, "reason": None},
        "low": number,
        "high": 0.33333333333333343,
    }
    counts = [
        item
        | {"requested": count, "usable": count - limited, "engine_truncated": limited}
        | {"deployment_limit_reached": limited if item["scenario"] in batched else 0}
        for item in saved["replication_counts"]
    ]
    rows = [
        row | measured(row["metric"], row["scenario"]) | {"event_probability": row["event_probability"] and probability}
        for row in saved["rows"]
    ]
    comparisons = []
    for pair in saved["comparisons"]:
        found = {
            name: measured(name, pair["scenario"], pair["compared_with"]["scenario"])
            for name in ("all_work.merges", *pair["other_measures"])
        }
        merges = found["all_work.merges"]["summary"]
        reasons = {name: item["undefined_reasons"] for name, item in found.items()}
        reasons["merges_per_added_arrival"] = {"engine_truncated": limited, "no_added_arrivals": limited}
        reasons["merges_per_added_arrival"]["unmatched_runs"] = merges["excluded"] - 2 * limited
        comparisons.append(
            pair
            | dict.fromkeys(("absolute", "relative", "merges_per_added_arrival"), merges)
            | {"more_merges": probability if merges["defined"] else pair["more_merges"]}
            | {"other_measures": {name: found[name]["summary"] for name in pair["other_measures"]}}
            | {"undefined_reasons": reasons}
        )
    use = {"values": 10**18 * count, "extrapolated": 10**18 * count, "extrapolated_replications": third}
    return saved | {
        "requested_replications": count,
        "comparison_incomplete": True,
        "replication_counts": counts,
        "rows": rows,
        "comparisons": comparisons,
        "curve_uses": [item | use for item in saved["curve_uses"]],
    }


def test_no_summary_outgrows_its_computed_bound(tmp_path: Path) -> None:
    """Check what each further run and comparison adds, so that slack elsewhere cannot hide a part left out."""
    one, two = Scenario("one", integration=FULL_WORKFLOW), Scenario("two", integration=FULL_WORKFLOW)
    pairs = tuple(PairedRuns(RunName("fast", "one"), RunName("fast", other)) for other in ("baseline", "two"))
    config = replace(experiment(), assumptions=(AssumptionSet("fast", 10),), scenarios=(one, two), comparisons=pairs)
    write_experiment(config, evidence(), tmp_path / "out")
    saved = json.loads((tmp_path / "out" / "summary.json").read_text())
    # The contract has no largest count. A long one shows when the bound leaves out a single number.
    count = 9 * 10**1000
    full = longest(saved, count)
    parts = []
    for scenarios, comparisons in (((one,), pairs[:1]), ((one, two), pairs[:1]), ((one, two), pairs)):
        part = replace(config, scenarios=scenarios, comparisons=comparisons)
        object.__setattr__(part, "replications", count)
        summary = full | {"comparisons": full["comparisons"][: len(comparisons)]}
        names = {"baseline", *(scenario.name for scenario in scenarios)}
        for key in ("replication_counts", "rows", "merge_queues", "integration_policies", "curve_uses"):
            summary[key] = [item for item in summary[key] if item["scenario"] in names]
        Summary.model_validate(summary)
        parts.append((part, json.dumps(summary, separators=(",", ":")).encode()))
    for measure in (len, json_values):
        slack = [_summary_bound(part, evidence(), measure) - measure(payload) for part, payload in parts]
        # Slack shrinks when a run or comparison adds more to the summary than to its bound.
        assert 0 <= slack[0] <= slack[1] <= slack[2]


def test_a_baseline_and_1000_scenarios_fit_into_a_summary() -> None:
    config = replace(
        experiment(1000),
        assumptions=(AssumptionSet("a" * 10, 10),),
        scenarios=tuple(Scenario(f"{index:010}", integration=FULL_WORKFLOW) for index in range(1000)),
    )
    check_summary_size(*(_summary_bound(config, evidence(), measure) for measure in (len, json_values)))


WINDOW_HOUR = DutyCalendar("UTC", (WeeklyWindow("tue", 1, time(0), time(1)),))


def one_hour(origin: WorkOrigin, arrivals: int, *assumptions: AssumptionSet) -> Experiment:
    """Return a run whose pull requests all arrive when its window and its only hour of duty start."""
    return replace(
        experiment(),
        templates=(WeekTemplate(date(2026, 9, 7), (TemplateArrival(timedelta(days=1), "a", origin),) * arrivals),),
        calendars=(("duty", WINDOW_HOUR),),
        assumptions=assumptions,
        scenarios=(),
    )


def saved_pairs(out: Path) -> dict[tuple[tuple[str, str], tuple[str, str]], Comparison]:
    return {pair.sides: pair for pair in Summary.model_validate_json((out / "summary.json").read_bytes()).comparisons}


def test_added_arrivals_cross_with_reduced_effort(tmp_path: Path) -> None:
    """Four arrivals, or eight with added demand, share 3600 s of duty at 600 s or 300 s per visit."""
    longer = DutyCalendar("UTC", (WeeklyWindow("tue", 1, time(0), time(2)),))
    absence = LocalAbsence(datetime(2026, 9, 8), datetime(2026, 9, 8, 0, 30))
    heavy = OriginOverride(WorkOrigin.AI, 0, 0, effort_factor=3)
    looping = RevisionLoops(first_change_probability=1, max_review_visits=1)
    added_demand = Scenario("added", demand=AdditiveAI(1))
    replaced = Scenario("replaced", demand=ReplacementAI(1))
    config = replace(
        one_hour(
            WorkOrigin.HUMAN,
            4,
            AssumptionSet("full", 600),
            AssumptionSet("reduced", 600, effort_multiplier=0.5),
        ),
        scenarios=(
            added_demand,
            Scenario("added-same-duty", demand=AdditiveAI(1), calendars=(("duty", WINDOW_HOUR),)),
            Scenario("added-longer-duty", demand=AdditiveAI(1), calendars=(("duty", longer),)),
            Scenario("added-absence", demand=AdditiveAI(1), absences=(("r", (absence,)),)),
            Scenario("added-bypass", demand=AdditiveAI(1), bypass=ReviewBypass(1, 0)),
            replaced,
        ),
    )
    write_experiment(config, evidence(), tmp_path / "default")
    others = (
        AssumptionSet("heavy-ai", 600, origin_overrides=(heavy,)),
        AssumptionSet("looping", 600, looping),
    )
    write_experiment(
        replace(config, assumptions=others, scenarios=(added_demand,)), evidence(), tmp_path / "other-sets"
    )
    rows = {
        (row.assumption, row.scenario, row.metric): row.summary.median.value
        for row in Summary.model_validate_json((tmp_path / "default" / "summary.json").read_bytes()).rows
    }

    def measured(assumption: str, scenario: str) -> list[float | None]:
        names = ("all_work.arrivals", "all_work.merges", "all_work.wip_end")
        service = ("review_service.demanded_seconds", "review_service.consumed_seconds")
        return [rows[assumption, scenario, name] for name in (*names, *service)]

    assert measured("full", "baseline") == measured("full", "replaced") == [4, 4, 0, 2400, 2400]
    assert measured("full", "added") == [8, 6, 2, 4800, 3600]
    assert measured("reduced", "baseline") == measured("reduced", "replaced") == [4, 4, 0, 1200, 1200]
    assert measured("reduced", "added") == [8, 8, 0, 2400, 2400]

    pairs = saved_pairs(tmp_path / "default") | saved_pairs(tmp_path / "other-sets")

    def ratio(run: tuple[str, str], other: tuple[str, str]) -> tuple[float | None, dict[str, int] | None]:
        pair = pairs[run, other]
        assert pair.merges_per_added_arrival is not None
        reasons = pair.undefined_reasons.get("merges_per_added_arrival")
        return pair.merges_per_added_arrival.median.value, reasons

    for scenario in ("added", "added-same-duty"):
        assert ratio(("full", scenario), ("full", "baseline")) == (0.5, None)
        assert ratio(("reduced", scenario), ("reduced", "baseline")) == (1, None)
    # Two AI reviews of 1800 s fill the hour before any human pull request gets a turn.
    assert ratio(("heavy-ai", "added"), ("heavy-ai", "baseline")) == (-0.5, None)
    for scenario in ("added-longer-duty", "added-absence", "added-bypass"):
        assert ratio(("full", scenario), ("full", "baseline")) == (None, {"unmatched_runs": 2})
    assert ratio(("full", "replaced"), ("full", "baseline")) == (None, {"no_added_arrivals": 2})
    assert ratio(("looping", "added"), ("looping", "baseline")) == (None, {"engine_truncated": 2})
    report = (tmp_path / "default" / "report.md").read_text().replace("&#95;", "_").replace("&#45;", "-")
    differences = "2 [2, 2]; 2/2 defined | 4 [4, 4]; 2/2 defined | 0.5 [0.5, 0.5]; 2/2 defined"
    assert f"| full | added | full / baseline | {differences} | - |" in report
    assert "| full | added | 0 [0, 0] | 8 [8, 8] | 6 [6, 6] | 0 [0, 0] | 2 [2, 2] |" in report
    assert "null [null, null]; 0/2 defined | unmatched_runs: 2 |" in report

    # Both single changes and their combination, against the same unchanged run.
    unchanged = RunName("full", "baseline")
    added = RunName("full", "added")
    declared = (
        PairedRuns(RunName("reduced", "baseline"), unchanged),
        PairedRuns(RunName("reduced", "added"), unchanged),
        PairedRuns(added, RunName("full", "replaced")),
        PairedRuns(unchanged, added),
    )
    crossed = replace(config, scenarios=(added_demand, replaced), comparisons=declared)
    write_experiment(crossed, evidence(), tmp_path / "declared")
    pairs = saved_pairs(tmp_path / "declared")
    combined = pairs[("reduced", "added"), ("full", "baseline")]
    assert combined.absolute.median.value == 4
    assert combined.other_measures["all_work.arrivals"].median.value == 4
    assert combined.other_measures["review_service.demanded_seconds"].median.value == 0
    assert ratio(("reduced", "added"), ("full", "baseline")) == (None, {"unmatched_runs": 2})
    assert ratio(("full", "added"), ("full", "replaced")) == (None, {"unmatched_runs": 2})
    assert ratio(("reduced", "baseline"), ("full", "baseline")) == (None, {"no_added_arrivals": 2})
    assert ratio(("full", "baseline"), ("full", "added")) == (None, {"no_added_arrivals": 2})


def test_merges_per_added_arrival_can_exceed_one_when_older_work_moves_into_the_window(tmp_path: Path) -> None:
    """One pull request a day fills Monday's hour; Tuesday, the window, has time for all work.

    Every pull request added on Monday pushes one more merge into Tuesday without an arrival there.
    """
    config = replace(
        one_hour(WorkOrigin.HUMAN, 1, AssumptionSet("full", 3600)),
        templates=(
            WeekTemplate(
                date(2026, 9, 7),
                tuple(TemplateArrival(timedelta(days=day), "a", WorkOrigin.HUMAN) for day in (0, 1)),
            ),
        ),
        calendars=(
            (
                "duty",
                DutyCalendar(
                    "UTC", (WeeklyWindow("mon", 0, time(0), time(1)), WeeklyWindow("tue", 1, time(0), time(9)))
                ),
            ),
        ),
        scenarios=(Scenario("added", demand=AdditiveAI(1)),),
        replications=12,
    )
    write_experiment(config, evidence(), tmp_path / "out")
    rows = [json.loads(line) for line in (tmp_path / "out" / "paired-deltas.jsonl").read_text().splitlines()]
    assert {row["absolute"]["value"] for row in rows} == {2}
    ratios = {
        row["other_measures"]["all_work.arrivals"]["value"]: (
            row["merges_per_added_arrival"]["value"],
            row["merges_per_added_arrival"]["reason"],
        )
        for row in rows
    }
    assert ratios == {0: (None, "no_added_arrivals"), 1: (2, None), 2: (1, None)}


def test_effort_and_extra_rounds_are_separate_at_fixed_demand(tmp_path: Path) -> None:
    """Two AI pull requests share 3600 s of duty; a visit takes 300 s and the first one requests changes.

    Neutral: 4 visits. Double effort: 4 visits of 600 s. When every repeat visit requests changes, 12 visits fill
    the hour and 14 entered the queue; at double effort, 6 visits and 8 entries.
    """
    loops = RevisionLoops(first_change_probability=1)
    config = one_hour(
        WorkOrigin.AI,
        2,
        *(
            AssumptionSet(
                name,
                300,
                loops,
                origin_overrides=(
                    OriginOverride(WorkOrigin.AI, 1, repeat, factor),
                    # No pull request is human, so this changes no result.
                    OriginOverride(WorkOrigin.HUMAN, 0.5 if name == "effort" else 1, 0),
                ),
            )
            for name, repeat, factor in (("neutral", 0, 1), ("effort", 0, 2), ("rounds", 1, 1), ("both", 1, 2))
        ),
    )
    neutral = RunName("neutral", "baseline")
    config = replace(
        config,
        comparisons=tuple(PairedRuns(RunName(name, "baseline"), neutral) for name in ("effort", "rounds", "both")),
    )
    write_experiment(config, evidence(), tmp_path / "out")
    summary = Summary.model_validate_json((tmp_path / "out" / "summary.json").read_bytes())
    rows = {(row.assumption, row.metric): row.summary.median.value for row in summary.rows}
    service = {
        name: tuple(
            rows[name, f"review_service.{metric}_seconds"] for metric in ("demanded", "consumed", "repeat_visit")
        )
        for name in ("neutral", "effort", "rounds", "both")
    }
    assert service == {
        "neutral": (1200, 1200, 600),
        "effort": (2400, 2400, 1200),
        "rounds": (4200, 3600, 3000),
        "both": (4800, 3600, 2400),
    }
    deltas = {
        pair.assumption: (
            pair.absolute.median.value,
            pair.other_measures["all_work.arrivals"].median.value,
            pair.other_measures["review_service.demanded_seconds"].median.value,
            pair.other_measures["review_service.consumed_seconds"].median.value,
        )
        for pair in summary.comparisons
    }
    assert deltas == {"effort": (0, 0, 1200, 1200), "rounds": (-2, 0, 3000, 2400), "both": (-2, 0, 3600, 2400)}

    report = (tmp_path / "out" / "report.md").read_text().replace("&#46;", ".")
    assert "| 4200 [4200, 4200] | 3600 [3600, 3600] | 3000 [3000, 3000] |" in report
    overrides = report.split("These assumption sets")[1].split("\n## ")[0]
    assert [line for line in overrides.splitlines() if line.startswith("- ")] == [
        "- both, ai: active effort per visit x 2, repeat requested-change probability 1",
        "- effort, ai: active effort per visit x 2",
        "- effort, human: first requested-change probability 0.5",
        "- rounds, ai: repeat requested-change probability 1",
    ]


def test_effort_too_large_to_compare_still_runs_as_in_released_versions(tmp_path: Path) -> None:
    config = one_hour(WorkOrigin.HUMAN, 1, AssumptionSet("base", 600), AssumptionSet("vast", 1e308))
    pair = PairedRuns(RunName("vast", "baseline"), RunName("base", "baseline"))
    write_experiment(replace(config, comparisons=(pair,)), evidence(), tmp_path / "out")
    summary = Summary.model_validate_json((tmp_path / "out" / "summary.json").read_bytes())
    rows = {row.metric: row for row in summary.rows if row.assumption == "vast"}
    undefined = {"exceeds_number_range": 2}
    assert rows["review_service.demanded_seconds"].undefined_reasons == undefined
    assert rows["review_service.consumed_seconds"].summary.median.value == 3600
    assert summary.comparisons[0].undefined_reasons["review_service.demanded_seconds"] == undefined


def test_unusable_sides_give_each_measure_its_reason(tmp_path: Path) -> None:
    conflicts = Friction(conflicts=Conflicts(0, None, ConflictsBasis("assumed", "assumed")))
    config = replace(
        experiment(),
        scenarios=(
            Scenario("plain", integration=SINGLE),
            Scenario("conflicts", integration=replace(SINGLE, friction=conflicts)),
        ),
        assumptions=(
            *experiment().assumptions,
            AssumptionSet("truncated", 10, RevisionLoops(max_review_visits=1, first_change_probability=1)),
        ),
        comparisons=(
            PairedRuns(RunName("truncated", "baseline"), RunName("fast", "baseline")),
            PairedRuns(RunName("slow", "baseline"), RunName("truncated", "baseline")),
            PairedRuns(RunName("fast", "baseline"), RunName("slow", "baseline")),
            PairedRuns(RunName("slow", "conflicts"), RunName("slow", "plain")),
        ),
    )
    write_experiment(config, evidence(), tmp_path / "out")
    summary = Summary.model_validate_json((tmp_path / "out" / "summary.json").read_bytes())
    slow, first, batches, second = summary.comparisons
    for pair in (first, second):
        assert pair.absolute.defined == 0
        assert {stats.defined for stats in pair.other_measures.values()} == {0}
        assert set(pair.undefined_reasons) == {"all_work.merges", "merges_per_added_arrival", *pair.other_measures}
        assert all(reasons == {"engine_truncated": 2} for reasons in pair.undefined_reasons.values())
    # The slow set finishes no review in the window, so only its latencies are undefined.
    assert slow.absolute.median.value == 2
    assert slow.undefined_reasons == {
        "all_work.first_review_median": {"no_completed_reviews": 2},
        "all_work.ready_to_merge_median": {"no_merges": 2},
        "all_work.verification_attempts_per_merge": {"no_merges": 2},
        "merge_queue.enqueue_to_merge_median": {"no_merge_queue": 2},
        "merge_queue.builds_per_merge": {"no_merge_queue": 2},
        "integration.ready_to_integration_median": {"no_integrated_increments": 2},
        "integration.branch_lifetime_median": {"no_integration_policy": 2},
        "friction.attempts_per_integrated_increment": {"no_integrated_increments": 2},
        "friction.conflict_delay_per_integrated_increment": {"no_integration_policy": 2},
        **dict.fromkeys(PIPELINE_MEASURES, {"no_pipeline": 2}),
        "merges_per_added_arrival": {"no_added_arrivals": 2},
    }
    # Neither run integrates anything, but what one of them does not model comes first.
    attempts, delay = FRICTION_MEASURES
    assert batches.undefined_reasons[attempts] == {"no_integrated_increments": 2}
    assert batches.undefined_reasons[delay] == {"no_declared_conflicts": 2}
    report = (tmp_path / "out" / "report.md").read_text()
    assert "0/2 defined | no&#95;merges: 2 |" in report
    assert "| relative delta: zero&#95;baseline: 2 |" in report


def test_the_deployment_limit_leaves_only_the_pipeline_undefined(tmp_path: Path) -> None:
    def deploying(limit: int) -> IntegrationWorkflow:
        sources = PipelineBasis(*("assumed",) * 9)
        policy = PipelinePolicy("per_integration", (1,), 0.3, 0, 1, 0, sources, max_deployment_attempts=limit)
        return replace(SINGLE, pipeline=policy)

    def pair(run: tuple[str, str], other: tuple[str, str]) -> PairedRuns:
        return PairedRuns(RunName(*run), RunName(*other))

    limited, free, plain = ("fast", "limited"), ("fast", "free"), ("fast", "plain")
    config = replace(
        experiment(4),
        scenarios=(
            Scenario("plain", integration=SINGLE),
            Scenario("free", integration=deploying(100)),
            Scenario("limited", integration=deploying(1)),
        ),
        assumptions=(
            AssumptionSet("fast", 10),
            AssumptionSet("looping", 10, RevisionLoops(max_review_visits=1, first_change_probability=1)),
        ),
        comparisons=(
            pair(limited, free),
            pair(limited, plain),
            pair(limited, ("looping", "limited")),
            pair(free, limited),
        ),
        trace_replications=tuple(range(4)),
    )
    out = tmp_path / "out"
    write_experiment(config, evidence(), out)
    traces = [json.loads(line) for line in (out / "traces.jsonl").open()]
    # With one attempt allowed, the limit is reached when the first draw of either increment fails.
    reached = {
        trace["replication"]: any(
            random_stream(42, trace["replication"], item["increment_id"], 1, "deployment-failure").random() < 0.3
            for batch in trace["diagnostics"][1]["batches"]
            for item in batch["increments"]
        )
        for trace in traces
        if (trace["assumption"], trace["scenario"]) == limited
    }
    count = sum(reached.values())
    assert 0 < count < 4

    summary = Summary.model_validate_json((out / "summary.json").read_bytes())
    counts = {
        (c.assumption, c.scenario): (c.usable, c.engine_truncated, c.deployment_limit_reached)
        for c in summary.replication_counts
    }
    assert counts[limited] == (4, 0, count)
    assert counts[free] == counts[plain] == counts["fast", "baseline"] == (4, 0, 0)
    # A limit of the integration itself leaves nothing to deploy.
    assert counts["looping", "limited"] == (0, 4, 0)
    assert {"engine_truncated", "deployment_limit_reached"} <= set(summary.limitations)
    rows = {((row.assumption, row.scenario), row.metric): row for row in summary.rows}
    deployed = rows[limited, "pipeline.deployed_increments"]
    assert deployed.undefined_reasons == {"deployment_limit_reached": count}
    assert (deployed.summary.defined, deployed.summary.median.value) == (4 - count, 2)
    assert rows[limited, "integration.integrated_increments"].summary.defined == 4

    pairs = {comparison.sides: comparison for comparison in summary.comparisons}
    for sides, reasons in (
        ((limited, free), {"deployment_limit_reached": count}),
        ((free, limited), {"deployment_limit_reached": count}),
        ((limited, plain), {"deployment_limit_reached": count, "no_pipeline": 4 - count}),
        # The other side has no result at all, so its reason comes first.
        ((limited, ("looping", "limited")), {"engine_truncated": 4}),
    ):
        for measure in PIPELINE_MEASURES:
            assert pairs[sides].undefined_reasons[measure] == reasons
    for measure in BATCH_MEASURES:
        stats = pairs[limited, free].other_measures[measure]
        assert (stats.defined, stats.low.value, stats.high.value) == (4, 0, 0)

    for line in (out / "replications.jsonl").open():
        row = json.loads(line)
        if (row["assumption"], row["scenario"]) == limited:
            result, at_limit = row["result"], reached[row["replication"]]
            assert result["engine_truncated"] is False
            assert result["batch_metrics"]["deployment_limit_reached"] is at_limit
            assert (result["batch_metrics"]["pipeline"] is None) is at_limit
    # Without any truncated run, a limit that some replications reach marks the comparison incomplete.
    alone = replace(config, assumptions=config.assumptions[:1], scenarios=config.scenarios[2:], comparisons=())
    write_experiment(alone, evidence(), out, overwrite=True)
    summary = Summary.model_validate_json((out / "summary.json").read_bytes())
    assert summary.comparison_incomplete and "engine_truncated" not in summary.limitations


def test_runs_that_count_different_units_are_never_subtracted(tmp_path: Path) -> None:
    scenarios = (Scenario("batches", integration=SINGLE), Scenario("load", demand=AdditiveAI(1)))
    config = replace(experiment(), assumptions=(AssumptionSet("fast", 10),), scenarios=scenarios)
    write_experiment(config, evidence(), tmp_path / "out")
    data = json.loads((tmp_path / "out" / "summary.json").read_text())
    batches, load = data["comparisons"]
    assert {name for name, reasons in batches["undefined_reasons"].items() if "different_units" in reasons} == {
        "all_work.merges",
        "all_work.arrivals",
        "all_work.wip_end",
        "all_work.queue_time_average",
        "all_work.verification_attempts_per_merge",
        "merge_queue.builds_per_merge",
        "merges_per_added_arrival",
    }
    assert batches["absolute"]["defined"] == batches["relative"]["defined"] == batches["more_merges"]["trials"] == 0
    # One increment per batch behaves like the baseline, so whatever does compare shows no difference.
    alike = {name: stats["median"]["value"] for name, stats in batches["other_measures"].items() if stats["defined"]}
    assert alike == dict.fromkeys((*BATCH_MEASURES[:3], *BATCH_MEASURES[4:], FRICTION_MEASURES[0]), 0)
    assert load["absolute"]["defined"] == 2

    # The reader refuses a count difference between units, whoever wrote it.
    arrivals = {"all_work.arrivals": load["other_measures"]["all_work.arrivals"]}
    entries = {"merge_queue.enqueue_to_merge_median": load["other_measures"]["all_work.arrivals"]}
    for forgery, message in (
        ({"absolute": load["absolute"], "more_merges": load["more_merges"]}, "count different units"),
        ({"other_measures": {**batches["other_measures"], **arrivals}}, "count different units"),
        ({"other_measures": {**batches["other_measures"], **entries}}, "entries that are batches cannot be compared"),
    ):
        forged = {**data, "comparisons": [{**batches, "undefined_reasons": {}, **forgery}, load]}
        with pytest.raises(ValidationError, match=message):
            Summary.model_validate(forged)


@pytest.mark.parametrize("outside", [{"bypass": ReviewBypass(1, 0)}, {"merge_queue": MergeQueuePolicy((600,))}])
def test_a_bypass_or_queue_beside_an_integration_policy_is_not_ignored(outside: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="scenario 'batches' declares a bypass or merge queue outside"):
        replace(experiment(), scenarios=(Scenario("batches", integration=SINGLE, **outside),))


def test_batches_stay_out_of_the_merge_directions_and_backlog(tmp_path: Path) -> None:
    def pair(assumption: str, scenario: str, other_assumption: str, other: str) -> PairedRuns:
        return PairedRuns(RunName(assumption, scenario), RunName(other_assumption, other))

    config = replace(
        experiment(),
        scenarios=(Scenario("batches", integration=SINGLE), Scenario("load", demand=AdditiveAI(1))),
        comparisons=(
            *(pair(name, scenario, name, "baseline") for name in ("fast", "slow") for scenario in ("batches", "load")),
            pair("slow", "baseline", "fast", "batches"),
        ),
    )
    write_experiment(config, evidence(), tmp_path / "out")
    summary = Summary.model_validate_json((tmp_path / "out" / "summary.json").read_bytes())
    reasons = {item.sides: item.undefined_reasons for item in summary.comparisons}
    # The slow set finishes no review. A measure that the other kind of run lacks still names that first.
    slow = reasons[("slow", "batches"), ("slow", "baseline")]
    assert slow["integration.ready_to_integration_median"] == {"no_integrated_increments": 2}
    assert slow["integration.branch_lifetime_median"] == {"no_integration_policy": 2}
    crossed = reasons[("slow", "baseline"), ("fast", "batches")]
    assert crossed["all_work.first_review_median"] == {"not_a_pull_request_run": 2}

    report = (tmp_path / "out" / "report.md").read_text()
    directions = report.split("### Direction across assumption sets")[1].split("\n#")[0]
    assert "| load vs. baseline |" in directions and "batches" not in directions
    assert "Comparisons with an integration policy are not in this table." in directions
    assert "- slow / load / " in report and "- slow / batches / " not in report
    compared = report.split("### Comparisons with an integration policy")[1].split("\n#")[0]
    assert "shows how much the result depends on the assumptions, not the effect of a change" in compared


def test_reject_file_and_symlink(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "missing")
    for out in (file, link):
        with pytest.raises(ValueError, match="directory"):
            write_experiment(experiment(), evidence(), out, overwrite=True)
    assert file.read_text() == "keep"
    assert link.is_symlink()


@pytest.mark.parametrize("basis", ["derived", "proxy", "observed", "assumed"])
def test_declared_template_provenance(tmp_path: Path, basis: str) -> None:
    declared = Evidence.model_validate({"synthetic": False, "training_cutoff": None, "template_basis": basis})
    write_experiment(single_run(), declared, tmp_path / "out")
    card = json.loads((tmp_path / "out" / "model-card.json").read_text())
    assert card["parameter_basis"]["templates"] == basis


def golden_experiment() -> Experiment:
    return replace(
        experiment(),
        assumptions=(AssumptionSet("fast", 10),),
        scenarios=(Scenario("bypass", bypass=ReviewBypass(1, 0)),),
        trace_replications=(1,),
        fixed_horizon_seconds=60,
    )


def test_golden_bundle_contract(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_experiment(golden_experiment(), evidence(), out)
    expected = json.loads((Path(__file__).parent / "fixtures" / "experiment-bundle.json").read_text())
    for name, content in expected.items():
        assert (out / name).read_text() == content, name
    manifest = json.loads((out / "manifest.json").read_text())
    assert set(manifest["content_hashes"]) == set(expected) | {"report.md"}
    assert set(manifest["dependency_versions"]) == {"numpy", "simpy", "pydantic", "httpx", "pyyaml", "typer"}
    assert all(manifest["dependency_versions"].values())
    assert manifest["python_version"]
    assert manifest["rng_scheme"] == (
        "SHA-256 canonical ASCII JSON string keys / SeedSequence / PCG64; scenario-independent latent keys"
    )
    templates = json.loads(expected["resolved-scenarios.json"])["experiment"]["templates"]
    canonical = json.dumps(templates, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n"
    assert manifest["dataset_content_hash"] == hashlib.sha256(canonical.encode()).hexdigest()


def test_a_second_save_builds_no_serialization_adapter_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = replace(single_run(), trace_replications=(0,))
    write_experiment(config, evidence(), tmp_path / "first")

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("building an adapter costs far more than using it")

    monkeypatch.setattr(TypeAdapter, "__init__", forbidden)
    write_experiment(config, evidence(), tmp_path / "second")


def truncated_scenario_experiment() -> Experiment:
    # Seed 42: only the load scenario's second replication exhausts verification attempts.
    loops = RevisionLoops(
        author_response_seconds=60, verification_failure_probability=0.05, max_verification_attempts=1
    )
    return replace(experiment(), assumptions=(AssumptionSet("fragile", 10, loops),), trace_replications=(1,))


def test_scenario_only_truncation_gates_comparison_and_keeps_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    write_experiment(truncated_scenario_experiment(), evidence(), out)
    summary = Summary.model_validate_json((out / "summary.json").read_bytes())
    counts = {c.scenario: (c.assumption, c.requested, c.usable, c.engine_truncated) for c in summary.replication_counts}
    assert counts == {
        "baseline": ("fragile", 2, 2, 0),
        "bypass": ("fragile", 2, 2, 0),
        "load": ("fragile", 2, 1, 1),
    }
    assert summary.comparison_incomplete
    rows = {(r.assumption, r.scenario, r.metric): r.summary for r in summary.rows}
    assert rows["fragile", "load", "all_work.merges"].defined == 1
    assert rows["fragile", "bypass", "all_work.merges"].defined == 2
    comparisons = {r.scenario: r for r in summary.comparisons}
    assert comparisons["load"].absolute.defined == 1
    assert comparisons["load"].more_merges.trials == 1
    assert comparisons["bypass"].absolute.defined == 2
    replications = [json.loads(line) for line in (out / "replications.jsonl").read_text().splitlines()]
    truncated = next(r for r in replications if r["scenario"] == "load" and r["replication"] == 1)
    assert truncated["result"] == {
        "merges": None,
        "engine_truncated": True,
        "metrics": None,
        "batch_metrics": None,
    }
    traces = [json.loads(line) for line in (out / "traces.jsonl").read_text().splitlines()]
    diagnostic = next(t for t in traces if t["scenario"] == "load")["diagnostics"][1]
    assert diagnostic["engine_truncated"] is True
    assert diagnostic["metrics"] is None
    assert sum(p["state"] == "merged" for p in diagnostic["pull_requests"]) == 3  # earlier merges stay diagnostic
    assert sum(r["active_seconds"] for r in diagnostic["reviewers"]) > 0
    report = (out / "report.md").read_text()
    assert report == (Path(__file__).parent / "fixtures" / "experiment-truncated-report.md").read_text()

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("reporting must not execute simulation or network")

    monkeypatch.setattr("merge_carlo.simulation.runner.run_fifo", forbidden)
    monkeypatch.setattr("socket.socket", forbidden)
    assert render_report(out) == report


def test_all_truncated_runs_have_undefined_outcomes(tmp_path: Path) -> None:
    loop = AssumptionSet("loop", 10, RevisionLoops(max_review_visits=1, first_change_probability=1))
    batches = Scenario("batches", integration=SINGLE)
    write_experiment(replace(experiment(), assumptions=(loop,), scenarios=(batches,)), evidence(), tmp_path / "out")
    summary = Summary.model_validate_json((tmp_path / "out" / "summary.json").read_bytes())
    assert [(c.scenario, c.usable, c.engine_truncated) for c in summary.replication_counts] == [
        ("baseline", 0, 2),
        ("batches", 0, 2),
    ]
    assert all(row.undefined_reasons == {"engine_truncated": 2} for row in summary.rows)
    assert summary.comparison_incomplete
    assert all(row.summary.defined == 0 and row.summary.median.value is None for row in summary.rows)
    assert all(row.event_probability is None or row.event_probability.trials == 0 for row in summary.rows)
    assert summary.comparisons[0].more_merges.estimate.value is None
    report = render_report(tmp_path / "out")
    assert "| loop | baseline | 2 | 0 | 2 |" in report
    assert "Policy ranking disabled: 4 of 4 runs engine-truncated" in report


def test_record_dst_elapsed_bounds(tmp_path: Path) -> None:
    config = replace(
        experiment(1),
        timezone="Europe/Berlin",
        bounds=materialize_run_bounds(datetime(2026, 3, 29), "Europe/Berlin", horizon_days=1, warmup_days=1),
    )
    write_experiment(config, evidence(), tmp_path / "out")
    resolved = json.loads((tmp_path / "out" / "resolved-scenarios.json").read_text())
    assert resolved["elapsed_seconds"] == {"warmup": 86400, "measurement": 82800}

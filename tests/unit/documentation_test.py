import json
import re
import shlex
from datetime import UTC, datetime
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from pkgutil import iter_modules
from typing import Any, get_args
from uuid import uuid4

import httpx
import pytest
import yaml
from pydantic import TypeAdapter
from typer.testing import CliRunner

from merge_carlo import simulation
from merge_carlo.calibration import (
    CalibrationCoverage,
)
from merge_carlo.cli import app
from merge_carlo.configuration import (
    AssumptionConfig,
    ScenarioConfig,
    load_assumption_config,
)
from merge_carlo.experiment import ModelSource, build_experiment
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.friction import CurveInput
from merge_carlo.simulation.integration import IntegrationPolicy
from merge_carlo.simulation.runner import Experiment, PairedRuns, RunName
from merge_carlo.store import Batch, Manifest, ProjectedStore, WorkspaceKey
from merge_carlo.validation import (
    ElapsedDelayObservation,
    FrozenReplayModel,
    ObservedOutcomes,
    ReplayArrival,
    ReplayDuty,
    ValidationInput,
    ValidationThresholds,
)
from tests.unit.experiment_test import model, write_model

ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "docs").is_dir():
    ROOT = ROOT.parent


@pytest.mark.unit
def test_release_status_distinguishes_completed_limited_unsupported_and_remaining_work() -> None:
    status = (ROOT / "docs" / "implementation-status.md").read_text(encoding="utf-8")

    assert "| M1 |" in status and "| Complete |" in status
    assert "## Verification evidence" in status
    assert "## Limited or unverified" in status
    assert "## Unsupported in v0.1.0" in status
    assert "## Remaining v0.1.0 work" in status
    assert "Authorized live GitHub integration has not been completed" in status
    assert "mise run check" in status


@pytest.mark.unit
def test_release_docs_cover_console_contract_and_report_limitations() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    limitations = (ROOT / "docs" / "limitations.md").read_text(encoding="utf-8")
    report = (ROOT / "src" / "merge_carlo" / "reporting.py").read_text(encoding="utf-8")

    for code in ("`0`", "`2`", "`3`", "`4`"):
        assert code in readme
    assert "--json" in readme
    assert "Authorized live GitHub integration has not been completed" in readme
    assert "active review effort" in limitations
    assert "defect_escape_rate: null" in report
    assert "Historical fit is not causal validation" in report


@pytest.mark.unit
def test_documented_comparisons_run_with_the_shipped_examples() -> None:
    section = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8").split("## Compare chosen runs")[1]
    documented = yaml.safe_load(section.split("```yaml")[1].split("```")[0])
    shipped = yaml.safe_load((ROOT / "examples" / "scenarios.yaml").read_text(encoding="utf-8"))
    document = {
        **shipped,
        "scenarios": shipped["scenarios"] + documented["scenarios"],
        "comparisons": documented["comparisons"],
    }
    experiment = build_experiment(
        ModelSource(model(), "c" * 64, ()),
        ScenarioConfig.model_validate(document),
        load_assumption_config(ROOT / "examples" / "assumptions.yaml"),
    )
    assert len(experiment.comparisons) == len(documented["comparisons"]) == 2


def documented_experiment(heading: str) -> Experiment:
    """Build the assumption sets and scenario fields documented under a heading, on top of the shipped scenarios."""
    section = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8").split(heading)[1]
    sets, scenarios = (yaml.safe_load(block.split("```")[0]) for block in section.split("```yaml")[1:3])
    shipped = yaml.safe_load((ROOT / "examples" / "scenarios.yaml").read_text(encoding="utf-8"))
    return build_experiment(
        ModelSource(model(), "c" * 64, ()),
        ScenarioConfig.model_validate({**shipped, **scenarios}),
        AssumptionConfig.model_validate(sets),
    )


@pytest.mark.unit
def test_documented_origin_overrides_give_the_contrasts_they_name() -> None:
    experiment = documented_experiment("## Override assumptions by")
    neutral = RunName("neutral", "additive-ai")
    assert set(experiment.comparisons) == {
        PairedRuns(RunName(name, "additive-ai"), neutral) for name in ("effort-only", "extra-rounds-only", "combined")
    }
    ai = {
        item.name: next(o for o in item.origin_overrides or () if o.origin == "ai") for item in experiment.assumptions
    }
    assert {
        name: (o.first_change_probability, o.repeat_change_probability, o.effort_factor) for name, o in ai.items()
    } == {
        "neutral": (0.3, 0.1, 1),
        "effort-only": (0.3, 0.1, 1.5),
        "extra-rounds-only": (0.3, 0.4, 1),
        "combined": (0.3, 0.4, 1.5),
    }


@pytest.mark.unit
def test_documented_cross_of_demand_and_effort_gives_the_pairs_it_names() -> None:
    experiment = documented_experiment("## Cross added demand")
    unchanged = RunName("current-effort", "baseline")
    assert set(experiment.comparisons) == {
        PairedRuns(RunName("current-effort", "additive-ai"), unchanged),
        PairedRuns(RunName("reduced-effort", "baseline"), unchanged),
        PairedRuns(RunName("reduced-effort", "additive-ai"), unchanged),
        PairedRuns(RunName("current-effort", "replacement-ai"), unchanged),
        PairedRuns(RunName("reduced-effort", "additive-ai"), RunName("reduced-effort", "baseline")),
    }
    effort = {item.name: (item.service_distribution, item.effort_multiplier) for item in experiment.assumptions}
    assert effort["current-effort"][0] == effort["reduced-effort"][0]
    assert (effort["current-effort"][1], effort["reduced-effort"][1]) == (1, 0.8)


def run_shipped_example(tmp_path: Path, heading: str, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the command under a heading once, check its excerpt, and return the shipped file and the saved summary."""
    section = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8").split(heading)[1]
    command, excerpt = (section.split(f"```{kind}\n")[1].split("```")[0] for kind in ("bash", "yaml"))
    text = (ROOT / "examples" / f"{name}.yaml").read_text(encoding="utf-8")
    shipped = yaml.safe_load(text)
    for key, items in yaml.safe_load(excerpt).items():
        assert all(item in shipped[key] for item in items)

    write_model(tmp_path / "model.json")
    once = re.sub(r"replications: \d+", "replications: 1", text)
    (tmp_path / "scenarios.yaml").write_text(once, encoding="utf-8")
    args = shlex.split(command.replace("\\\n", " "))[1:]
    paths = {
        "models/repository/model.json": str(tmp_path / "model.json"),
        f"examples/{name}.yaml": str(tmp_path / "scenarios.yaml"),
        f"out/{name}": str(tmp_path / "out"),
    }
    assumptions = f"examples/{name}-assumptions.yaml"
    if assumptions in args:
        paths[assumptions] = str(ROOT / assumptions)
    result = CliRunner().invoke(app, _replace_cli_paths(args, paths))
    assert result.exit_code == 0, result.output
    return shipped, json.loads((tmp_path / "out" / "summary.json").read_text())


@pytest.mark.unit
def test_documented_merge_queue_scenarios_run_as_shipped(tmp_path: Path) -> None:
    shipped, summary = run_shipped_example(tmp_path, "## Add a merge queue", "merge-queue")
    # Each comparison changes only the queue, whose parts are all covered.
    scenarios = {item["name"]: item for item in shipped["scenarios"]} | {"baseline": {}}
    for pair in summary["comparisons"]:
        run, other = (
            {key: value for key, value in scenarios[name].items() if key not in ("name", "merge_queue")}
            for name in (pair["scenario"], pair["compared_with"]["scenario"])
        )
        assert run == other
    assert {(q["max_group_size"], q["max_concurrent_builds"], q["isolation"]) for q in summary["merge_queues"]} == {
        (1, 1, "oracle_isolation"),
        (4, 1, "oracle_isolation"),
        (4, 2, "oracle_isolation"),
        (4, 1, "bisect"),
    }
    combined = {key for item in shipped["scenarios"] if "merge_queue" in item for key in item}
    assert combined == {"name", "merge_queue", "demand", "calendars", "absences", "bypass"}


@pytest.mark.unit
def test_documented_integration_policies_run_as_shipped(tmp_path: Path) -> None:
    shipped, summary = run_shipped_example(tmp_path, "## Compare integration policies", "integration-policies")
    scenarios = {item["name"]: item for item in shipped["scenarios"]}
    changes: set[str] = set()
    for pair in summary["comparisons"]:
        if pair["compared_with"]["scenario"] == "baseline":
            continue
        # Each comparison of two policies changes only the policy and its packaging.
        run, other = (dict(scenarios[name]) for name in (pair["scenario"], pair["compared_with"]["scenario"]))
        first, second = run.pop("integration"), other.pop("integration")
        assert (first["policy"], second["policy"]) == ("short_lived_pull_request", "long_lived_pull_request")
        assert (first["gate"], first["review"]) == (second["gate"], second["review"])
        assert {**run, "name": ""} == {**other, "name": ""}
        changes |= run.keys()
        assert pair["other_measures"]["integration.open_increments_end"]["defined"] == 1
    assert changes == {"name", "demand", "calendars", "absences"}
    # The section explains that a drawn size of 3 becomes 2.
    limits = {item["scenario"]: item["packaging"] for item in summary["integration_policies"]}
    assert (limits["short-lived"]["smallest_batch_size"], limits["short-lived"]["largest_batch_size"]) == (1, 2)
    largest = max(item["largest_batch_age_seconds"] for item in limits.values() if item)
    warmup = shipped["execution"]["warmup_days"] * 86_400
    assert largest < warmup
    # A boundary at the end of the warm-up would close every open long-lived batch as the window starts.
    assert warmup % limits["long-lived"]["cadence_seconds"] != 0


@pytest.mark.unit
def test_documented_review_policies_run_as_shipped(tmp_path: Path) -> None:
    shipped, summary = run_shipped_example(tmp_path, "## Choose when work is reviewed", "review-policies")
    policies = {item["scenario"]: item for item in summary["integration_policies"]}
    # Every scenario packages the work in the same way, and each pair has the same demand and absences.
    assert len({json.dumps(item["packaging"]) for item in policies.values()}) == 1
    scenarios = {item["name"]: item for item in shipped["scenarios"]}
    seen = set()
    for pair in summary["comparisons"]:
        run, other = pair["scenario"], pair["compared_with"]["scenario"]
        assert all(scenarios[run].get(key) == scenarios[other].get(key) for key in ("demand", "absences"))
        assert (policies[other]["review"], policies[other]["bypass"]) == ("blocking_review", None)
        seen.add((policies[run]["policy"], policies[run]["review"], policies[run]["bypass"] is not None))
    assert seen == {
        ("direct_to_trunk", "continuous_post_integration_review", False),
        ("short_lived_pull_request", "blocking_review", True),
        ("direct_to_trunk", "blocking_review", True),
    }


@pytest.mark.unit
def test_documented_pipelines_run_as_shipped(tmp_path: Path) -> None:
    heading = "## Add a deployment pipeline"
    shipped, summary = run_shipped_example(tmp_path, heading, "deployment-pipeline")
    scenarios = {item["name"]: item for item in shipped["scenarios"]}
    # Every number is invented, so every declared setting says so.
    for scenario in scenarios.values():
        pipeline = scenario["pipeline"]
        assert pipeline["basis"] == dict.fromkeys(pipeline.keys() - {"basis"}, "synthetic")
    # Each comparison changes either the integration or the pipeline.
    changed = set()
    for pair in summary["comparisons"]:
        run, other = scenarios[pair["scenario"]], scenarios[pair["compared_with"]["scenario"]]
        (key,) = (key for key in ("integration", "pipeline") if run[key] != other[key])
        changed.add((key, run["integration"]["policy"], run["pipeline"]["trigger"]))
    assert changed == {
        ("pipeline", "short_lived_pull_request", "scheduled"),
        *(("pipeline", policy, "per_integration") for policy in get_args(IntegrationPolicy)),
        *(("integration", policy, "per_integration") for policy in ("short_lived_pull_request", "direct_to_trunk")),
    }
    section = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8").split(heading)[1]
    schedule = yaml.safe_load(section.split("```yaml")[2].split("```")[0])
    pipeline = scenarios["small-each"]["pipeline"] | schedule
    entry = scenarios["small-each"] | {"pipeline": pipeline}
    ScenarioConfig.model_validate({"schema_version": 1, "scenarios": [entry]})


@pytest.mark.unit
def test_documented_friction_runs_as_shipped(tmp_path: Path) -> None:
    heading = "## Add verification retries and conflicts"
    shipped, summary = run_shipped_example(tmp_path, heading, "verification-friction")
    scenarios = {item["name"]: item for item in shipped["scenarios"]}
    # Every number is invented, so every declared value says so.
    parts = [part for item in scenarios.values() for part in item.get("friction", {}).values()]
    assert all(part["basis"] == dict.fromkeys(part.keys() - {"basis"}, "synthetic") for part in parts)
    # Each comparison changes either the integration or the friction.
    changed = {
        tuple(key for key in ("integration", "friction") if run.get(key) != other.get(key))
        for run, other in (
            (scenarios[pair["scenario"]], scenarios[pair["compared_with"]["scenario"]])
            for pair in summary["comparisons"]
        )
    }
    assert changed == {("integration",), ("friction",)}
    inputs = {part[key]["input"] for part in parts for key in part if isinstance(part[key], dict) and key != "basis"}
    assert inputs == set(get_args(CurveInput))
    # The section says that the branches of one scenario outgrow the curve over their age.
    extrapolated = {item["scenario"]: item["extrapolated"] for item in summary["curve_uses"]}
    assert extrapolated["large-by-age"] > 0 == extrapolated["small-by-age"]
    section = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8").split(heading)[1]
    fitted = yaml.safe_load(section.split("```yaml")[2].split("```")[0])
    conflicts = {"probability": fitted, "basis": {"probability": "derived"}}
    entry = scenarios["small-by-age"] | {"friction": {"conflicts": conflicts}}
    ScenarioConfig.model_validate({"schema_version": 1, "scenarios": [entry]})


@pytest.mark.unit
def test_documented_batch_merge_queue_runs_as_shipped(tmp_path: Path) -> None:
    shipped, summary = run_shipped_example(tmp_path, "## Put batches through a merge queue", "batch-merge-queue")
    scenarios = {item["name"]: item for item in shipped["scenarios"]}
    # Every number is invented, so every declared value says so, and every batch meets the same friction.
    queues = [item["merge_queue"] for item in scenarios.values() if "merge_queue" in item]
    assert all(queue["basis"] == dict.fromkeys(queue.keys() - {"basis"}, "synthetic") for queue in queues)
    assert len({json.dumps(item["friction"]) for item in scenarios.values()}) == 1
    # Each comparison changes the gate, the isolation, or the policy with its review.
    changed = set()
    for pair in summary["comparisons"]:
        run, other = scenarios[pair["scenario"]], scenarios[pair["compared_with"]["scenario"]]
        parts = [{**item["integration"], **item.get("merge_queue", {})} for item in (run, other)]
        shared = parts[0].keys() & parts[1].keys()
        changed.add(tuple(sorted(key for key in shared if parts[0][key] != parts[1][key])))
        assert pair["other_measures"]["integration.ready_to_integration_median"]["defined"] == 1
    assert changed == {("gate",), ("isolation",), ("policy", "review")}


@pytest.mark.unit
def test_mutation_discovery_limitations_are_explicit() -> None:
    policy = (ROOT / "docs" / "mutation-policy.md").read_text(encoding="utf-8")
    limitations = (ROOT / "docs" / "limitations.md").read_text(encoding="utf-8")

    heading = "## Discovery limitations"
    assert heading in policy
    section = policy.split(heading, 1)[1].split("\n## ", 1)[0]
    for undiscovered in ("check_probability", "check_summaries", "@app.command", "@app.callback", "@property"):
        assert undiscovered in section
    assert "boxed/mutmut#387" in section
    # A new release can change what is skipped; recheck the section before naming it there.
    assert f"mutmut {version('mutmut')} still skips" in section
    assert "not mutation-covered" in section
    assert "mutation-policy.md" in limitations
    modules = [import_module(f"{simulation.__name__}.{info.name}") for info in iter_modules(simulation.__path__)]
    omitted = {
        f"{owner.__name__}.{name}"
        for module in modules
        for owner in vars(module).values()
        if isinstance(owner, type) and owner.__module__ == module.__name__
        for name, value in vars(owner).items()
        if isinstance(value, property)
    }
    assert "PullRequest.terminal" in omitted
    assert {name for name in omitted if f"`{name}`" not in section} == set()


@pytest.mark.unit
def test_performance_benchmark_is_recorded_without_a_runtime_promise() -> None:
    performance = (ROOT / "docs" / "performance.md").read_text(encoding="utf-8")
    status = (ROOT / "docs" / "implementation-status.md").read_text(encoding="utf-8")

    assert "uv run python -m merge_carlo.benchmark" in performance
    for field in ("wall_seconds", "peak_rss_bytes", "engine_events", "output_bytes", "dependency_versions"):
        assert f'"{field}"' in performance
    assert "No universal runtime" in performance
    assert "## Profile" in performance
    assert "The performance benchmark is not yet recorded" not in status
    assert "docs/performance.md" in status or "(performance.md)" in status


@pytest.mark.unit
def test_calibration_docs_cover_the_python_api_and_cli_pipeline() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    calibration = (ROOT / "docs" / "calibration.md").read_text(encoding="utf-8")

    for symbol in ("calibrate_model", "load_assumptions", "write_calibration"):
        assert symbol in calibration
    for artifact in ("model.json", "calibration.json", "model-card.md"):
        assert artifact in readme
    for command in (
        "merge-carlo collect",
        "merge-carlo inspect",
        "merge-carlo calibrate",
        "merge-carlo validate",
        "merge-carlo simulate",
        "merge-carlo report",
    ):
        assert command in readme
    assert "authorized" in readme
    assert "Authorized live GitHub integration has not been completed" in readme
    assert "--dataset data/cohort/dataset.sqlite" in readme
    assert "--dataset data/repository.sqlite" not in readme
    assert "https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/calibration.md" in readme
    assert "```python" not in readme


@pytest.mark.unit
def test_readme_resources_resolve_outside_the_repository() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)]+)\)", readme) + re.findall(r'<img[^>]+src="([^"]+)"', readme)
    assert targets
    assert all(target.startswith(("https://", "#")) for target in targets)
    assert "uv tool install merge-carlo==0.1.1" in readme
    assert "merge-carlo demo --out out/demo --seed 42 --replications 200" in readme
    assert "pending publication verification" not in readme
    assert "--until" not in readme


def _documented_python_source(path: Path) -> str:
    matches = re.findall(r"```python\n(.*?)\n```", path.read_text(encoding="utf-8"), re.DOTALL)
    assert len(matches) == 1
    source = matches[0]
    assert isinstance(source, str)
    return source


def _synthetic_projected_dataset(tmp_path: Path) -> tuple[Path, Path, str, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    workspace_path = tmp_path / "workspace"
    key = WorkspaceKey.create(workspace_path)
    manifest = Manifest(
        id=uuid4(),
        repository_id=17,
        api_version="2022-11-28",
        analysis_start=datetime(2026, 8, 3, tzinfo=UTC),
        analysis_end=datetime(2026, 9, 1, tzinfo=UTC),
        retrieved_at=datetime(2026, 9, 2, tzinfo=UTC),
    )
    batches = [
        Batch(
            "pull_requests",
            [
                {
                    "id": 1,
                    "number": 1,
                    "state": "closed",
                    "created_at": "2026-08-04T09:00:00Z",
                    "updated_at": "2026-08-10T12:00:00Z",
                    "observed_at": "2026-08-20T00:00:00Z",
                    "merged_at": "2026-08-05T12:00:00Z",
                    "user": {"id": 101, "type": "User"},
                    "head": {"sha": "a" * 40},
                }
            ],
        ),
        Batch(
            "derived_features",
            [
                {
                    "id": 1,
                    "ready_at": "2026-08-04T09:00:00Z",
                    "readiness_basis": "observed_event",
                    "readiness_policy": "strict",
                    "origin": "human",
                    "origin_basis": "assumed",
                    "fit_eligible": True,
                    "fit_exclusion_reason": None,
                    "basis": "derived",
                }
            ],
            pr_id=1,
        ),
        Batch(
            "reviews",
            [
                {
                    "id": 10,
                    "state": "APPROVED",
                    "submitted_at": "2026-08-04T10:00:00Z",
                    "observed_at": "2026-08-20T00:00:00Z",
                    "user": {"id": 202, "type": "User"},
                }
            ],
            pr_id=1,
        ),
        Batch(
            "lifecycle_events",
            [{"id": 20, "event": "ready_for_review", "created_at": "2026-08-04T09:00:00Z"}],
            pr_id=1,
        ),
        Batch("ci_observations", [], pr_id=1, status="not_requested"),
    ]
    dataset_path = tmp_path / "data" / "dataset.sqlite"
    dataset_path.parent.mkdir()
    with ProjectedStore(dataset_path, key) as store:
        store.save(manifest, batches)
        store.export(manifest.id)
        dataset_hash = store.content_hash(manifest.id)
    return dataset_path, workspace_path, dataset_hash, key.actor(202)


def synthetic_calibration_inputs(tmp_path: Path) -> tuple[dict[str, Path], str]:
    """Write one projected dataset and its calibration inputs, keyed by documented path."""
    dataset_path, workspace_path, dataset_hash, human_reviewer = _synthetic_projected_dataset(tmp_path)
    coverage = CalibrationCoverage(
        dataset_content_hash=dataset_hash,
        repository="example/repository",
        analysis_start=datetime(2026, 8, 3, tzinfo=UTC),
        analysis_end=datetime(2026, 9, 1, tzinfo=UTC),
        retrieved_at=datetime(2026, 9, 2, tzinfo=UTC),
        collection_status={
            "pull_requests": "complete",
            "reviews": "complete",
            "lifecycle_events": "complete",
            "ci_observations": "not_requested",
        },
        readiness_policy="strict",
        readiness_basis_counts={
            "observed_event": 1,
            "supported_reconstruction": 0,
            "created_at_proxy": 0,
            "unknown": 0,
        },
        origin_counts={"human": 1, "ai": 0, "non_ai_automation": 0, "unknown": 0},
        lifecycle_exclusion_counts={"unknown_readiness": 0},
        synthetic_data=True,
    )
    coverage_path = tmp_path / "coverage.json"
    coverage_path.write_text(coverage.model_dump_json(), encoding="utf-8")
    assumptions_data = {
        "review_effort": {
            "human": {"kind": "constant", "seconds": 60},
            "ai": {"kind": "constant", "seconds": 60},
            "non_ai_automation": {"kind": "constant", "seconds": 60},
            "unknown": {"kind": "constant", "seconds": 60},
        }
    }
    assumptions_path = tmp_path / "assumptions.json"
    assumptions_path.write_text(json.dumps(assumptions_data), encoding="utf-8")
    reviewers_path = tmp_path / "reviewers.json"
    reviewers_path.write_text(json.dumps([human_reviewer]), encoding="utf-8")

    paths = {
        "data/cohort/dataset.sqlite": dataset_path,
        "/private/path/merge-carlo-key": workspace_path,
        "data/cohort/calibration-coverage.json": coverage_path,
        "configs/calibration-assumptions.json": assumptions_path,
        "configs/human-reviewers.json": reviewers_path,
        "models/repository": tmp_path / "models" / "repository",
    }
    return paths, dataset_hash


def _run_documented_calibration(paths: dict[str, Path]) -> Path:
    documentation_path = ROOT / "docs" / "calibration.md"
    calibration_source = _documented_python_source(documentation_path)
    replacements = {json.dumps(source): json.dumps(str(path)) for source, path in paths.items()}
    replacements["datetime(2026, 7, 1, tzinfo=UTC)"] = "datetime(2026, 9, 1, tzinfo=UTC)"
    for source, replacement in replacements.items():
        assert source in calibration_source
        calibration_source = calibration_source.replace(source, replacement)
    exec(compile(calibration_source, str(documentation_path), "exec"), {"__name__": "__main__"})
    return paths["models/repository"]


def _write_synthetic_validation_input(path: Path, dataset_hash: str) -> None:
    request = ValidationInput(
        dataset_content_hash=dataset_hash,
        fitting_interval_start=datetime(2026, 8, 1, tzinfo=UTC),
        training_cutoff=datetime(2026, 9, 1, tzinfo=UTC),
        validation_interval_start=datetime(2026, 9, 7, tzinfo=UTC),
        validation_interval_end=datetime(2026, 9, 14, tzinfo=UTC),
        observed=ObservedOutcomes(1, 1, 1, 1, (60.0,), (1,), 0),
        model=FrozenReplayModel(
            model_version="fifo-v0.1",
            timezone="Europe/Berlin",
            service_seconds=60,
        ),
        arrivals=(ReplayArrival("pr-1", "author", WorkOrigin.HUMAN, datetime(2026, 9, 8, tzinfo=UTC)),),
        benchmark_observations=(
            ElapsedDelayObservation(
                ready_at=datetime(2026, 8, 10, tzinfo=UTC),
                observed_until=datetime(2026, 8, 20, tzinfo=UTC),
                first_review_elapsed_seconds=60,
                completion_category="merged",
                completion_elapsed_seconds=3600,
            ),
        ),
        reviewer_duty=(
            ReplayDuty(
                "reviewer",
                datetime(2026, 9, 7, tzinfo=UTC),
                datetime(2026, 9, 14, tzinfo=UTC),
            ),
        ),
        root_seed=42,
        replications=1,
        thresholds=ValidationThresholds(min_mature_pull_requests=1, min_replications=1),
    )
    payload = TypeAdapter(ValidationInput).dump_python(request, mode="json")
    payload["schema_version"] = 1
    path.write_text(json.dumps(payload), encoding="utf-8")


def _documented_cli_args(command: str, documentation_path: Path = ROOT / "README.md") -> list[str]:
    documentation = documentation_path.read_text(encoding="utf-8")
    for block in re.findall(r"```bash\n(.*?)\n```", documentation, re.DOTALL):
        lines = block.splitlines()
        for index, line in enumerate(lines):
            invocation = line.removeprefix("uv run ")
            if invocation != f"merge-carlo {command}" and not invocation.startswith(f"merge-carlo {command} "):
                continue
            command_lines: list[str] = []
            for candidate in lines[index:]:
                if command_lines and candidate.removeprefix("uv run ").startswith("merge-carlo "):
                    break
                command_lines.append(candidate)
            command_text = re.sub(r"\\\s*\n\s*", " ", "\n".join(command_lines))
            tokens = shlex.split(command_text.removeprefix("uv run "))
            assert tokens[0] == "merge-carlo"
            return tokens[1:]
    raise AssertionError(f"documented {command} command not found")


def _replace_cli_paths(args: list[str], replacements: dict[str, str]) -> list[str]:
    result = list(args)
    for source, target in replacements.items():
        assert source in result
        result = [target if value == source else value for value in result]
    return result


@pytest.mark.unit
def test_documented_persisted_pipeline_smoke_uses_synthetic_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    readme_paths, dataset_hash = synthetic_calibration_inputs(tmp_path / "readme-calibration")
    readme_model_dir = _run_documented_calibration(readme_paths)
    docs_paths, docs_dataset_hash = synthetic_calibration_inputs(tmp_path / "docs-calibration")
    docs_model_dir = _run_documented_calibration(docs_paths)
    assert docs_dataset_hash != dataset_hash
    scenarios = tmp_path / "scenarios.yaml"
    scenario_text = (ROOT / "examples" / "scenarios.yaml").read_text(encoding="utf-8")
    scenarios.write_text(
        scenario_text.replace("replications: 200", "replications: 1"),
        encoding="utf-8",
    )
    validation_input = tmp_path / "replay-evidence.json"
    _write_synthetic_validation_input(validation_input, dataset_hash)
    docs_validation_input = tmp_path / "docs-replay-evidence.json"
    _write_synthetic_validation_input(docs_validation_input, docs_dataset_hash)
    runner = CliRunner()

    command_model_dir = tmp_path / "command-model"
    calibrated = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("calibrate", ROOT / "docs" / "calibration.md"),
            {
                **{source: str(path) for source, path in docs_paths.items()},
                "models/repository": str(command_model_dir),
                "2026-07-01T00:00:00Z": "2026-09-01T00:00:00Z",
            },
        ),
    )
    assert calibrated.exit_code == 0, calibrated.output
    names = ["calibration.json", "model-card.md", "model.json"]
    assert sorted(path.name for path in command_model_dir.iterdir()) == names
    for name in names:
        assert (command_model_dir / name).read_bytes() == (docs_model_dir / name).read_bytes()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.count("/") == 3:
            return httpx.Response(200, json={"id": 17})
        return httpx.Response(200, json=[])

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))

    collection = tmp_path / "cohort"
    collected = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("collect"),
            {
                "data/cohort": str(collection),
                "/private/path/merge-carlo-key": str(tmp_path / "collection-workspace"),
            },
        ),
    )
    assert collected.exit_code == 0, collected.output
    assert (collection / "dataset.sqlite").is_file()

    inspection = tmp_path / "inspection"
    inspected = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("inspect"),
            {
                "data/cohort/dataset.sqlite": str(collection / "dataset.sqlite"),
                "out/inspection": str(inspection),
            },
        ),
    )
    assert inspected.exit_code == 0, inspected.output
    assert (inspection / "inspection.json").is_file()
    assert (inspection / "report.md").is_file()

    experiment = tmp_path / "experiment"
    simulated = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("simulate"),
            {
                "models/repository/model.json": str(readme_model_dir / "model.json"),
                "configs/scenarios.yaml": str(scenarios),
                "out/experiment": str(experiment),
            },
        ),
    )
    assert simulated.exit_code == 0, simulated.output

    validated = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("validate"),
            {
                "out/replay-evidence.json": str(validation_input),
                "out/validation": str(tmp_path / "validation"),
            },
        ),
    )
    assert validated.exit_code == 0, validated.output

    reported = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("report"),
            {
                "out/experiment": str(experiment),
                "out/validation/validation.json": str(tmp_path / "validation" / "validation.json"),
                "out/experiment/report.md": str(experiment / "report.md"),
            },
        ),
    )
    assert reported.exit_code == 0, reported.output
    report = (experiment / "report.md").read_text(encoding="utf-8")
    assert report.startswith("# Experiment report — SYNTHETIC")
    assert "Validation:" in report

    docs_validated = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("validate"),
            {
                "out/replay-evidence.json": str(docs_validation_input),
                "out/validation": str(tmp_path / "docs-validation"),
            },
        ),
    )
    assert docs_validated.exit_code == 0, docs_validated.output

    docs_experiment = tmp_path / "docs-experiment"
    docs_simulated = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("simulate", ROOT / "docs" / "calibration.md"),
            {
                "models/repository/model.json": str(command_model_dir / "model.json"),
                "configs/scenarios.yaml": str(scenarios),
                "out/experiment": str(docs_experiment),
            },
        ),
    )
    assert docs_simulated.exit_code == 0, docs_simulated.output

    docs_reported = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("report", ROOT / "docs" / "calibration.md"),
            {
                "out/experiment": str(docs_experiment),
                "out/validation/validation.json": str(tmp_path / "docs-validation" / "validation.json"),
                "out/experiment/report.md": str(docs_experiment / "report.md"),
            },
        ),
    )
    assert docs_reported.exit_code == 0, docs_reported.output
    assert (docs_experiment / "report.md").read_text(encoding="utf-8").startswith("# Experiment report — SYNTHETIC")

    invalid = runner.invoke(
        app,
        _replace_cli_paths(
            _documented_cli_args("simulate"),
            {
                "models/repository/model.json": str(tmp_path / "missing-model.json"),
                "configs/scenarios.yaml": str(scenarios),
                "out/experiment": str(tmp_path / "invalid"),
            },
        ),
    )
    assert invalid.exit_code == 2

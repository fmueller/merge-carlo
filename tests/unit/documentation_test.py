import json
import re
import shlex
import subprocess
import textwrap
import tomllib
from collections.abc import Sequence
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from pkgutil import iter_modules
from typing import Any, get_args
from uuid import uuid4

import httpx
import pytest
import yaml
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
    load_scenario_config,
)
from merge_carlo.experiment import ModelSource, build_experiment
from merge_carlo.holdout import read_human_reviewers
from merge_carlo.simulation.friction import CurveInput
from merge_carlo.simulation.integration import IntegrationPolicy
from merge_carlo.simulation.runner import Experiment, PairedRuns, RunName
from merge_carlo.store import Batch, Manifest, ProjectedStore, WorkspaceKey
from tests.unit.experiment_test import model, write_model

ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "docs").is_dir():
    ROOT = ROOT.parent
CALIBRATION = "docs/calibration.md"
OVERRIDES = "## Override assumptions by declared origin"
CROSS = "## Cross added demand with changed effort"


def _documented_blocks(page: str, heading: str, language: str) -> list[str]:
    """Return the code blocks of one language between a heading and the next heading of any level."""
    section = (ROOT / page).read_text(encoding="utf-8").split(f"\n{heading}\n")[1]
    section = re.split(r"^#{2,} ", section, flags=re.MULTILINE)[0]
    found = re.findall(rf"^ *```{language}\n(.*?)^ *```", section, re.DOTALL | re.MULTILINE)
    assert found, f"{page} has no {language} block under {heading}"
    return [textwrap.dedent(block) for block in found]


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
    assert "The model is not validated for any team." in readme
    assert "tested only with synthetic GitHub answers" in " ".join(readme.split())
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


def documented_sets_and_scenarios(heading: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the assumption sets and the scenario fields under a heading, on top of the shipped scenarios."""
    sets, scenarios = map(yaml.safe_load, _documented_blocks("docs/configuration.md", heading, "yaml")[:2])
    shipped = yaml.safe_load((ROOT / "examples" / "scenarios.yaml").read_text(encoding="utf-8"))
    return sets, {**shipped, **scenarios}


def documented_experiment(heading: str) -> Experiment:
    sets, scenarios = documented_sets_and_scenarios(heading)
    return build_experiment(
        ModelSource(model(), "c" * 64, ()),
        ScenarioConfig.model_validate(scenarios),
        AssumptionConfig.model_validate(sets),
    )


@pytest.mark.unit
def test_documented_origin_overrides_give_the_contrasts_they_name() -> None:
    experiment = documented_experiment(OVERRIDES)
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
    experiment = documented_experiment(CROSS)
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
    scenarios: dict[str, Any] = {item["name"]: item for item in shipped["scenarios"]} | {"baseline": {}}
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
    # The section promises debt that grows in any model with weekly arrivals; this one has a single arrival a week.
    rows = {(row["scenario"], row["metric"]): row["summary"]["median"]["value"] for row in summary["rows"]}

    def debt(scenario: str, name: str) -> float:
        value = rows[scenario, f"post_integration_review.{name}"]
        assert isinstance(value, int | float)
        return value

    away = "away-trunk-then-review"
    assert debt(away, "review_debt_start") == 0 and debt("trunk-then-review", "review_debt_end") == 0
    # At least one item for each of the three weeks without a reviewer, of which the oldest waits longest.
    assert debt(away, "unreviewed_increments_end") >= debt(away, "review_debt_end") >= 3
    assert 7 * 86_400 < debt(away, "review_debt_age_median") < debt(away, "review_debt_age_p95") < 21 * 86_400
    assert rows["away-review-first", "integration.open_increments_end"] >= 3
    text = (ROOT / "examples" / "review-policies.yaml").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    section = guide.split("\n## Choose when work is reviewed\n")[1].split("\n## ")[0]
    assert text.startswith("# Every number in this file is invented.")
    assert "All numbers in both files are invented" in section and f"`{away}`" in section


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
    assert "--dataset data/cohort/dataset.sqlite" in readme
    assert "--dataset data/repository.sqlite" not in readme
    assert "https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/calibration.md" in readme
    assert "```python" not in readme


@pytest.mark.unit
def test_readme_resources_resolve_outside_the_repository() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)]+)\)", readme) + re.findall(r'<img[^>]+src="([^"]+)"', readme)
    assert targets
    assert all(target.startswith(("https://", "#")) for target in targets)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert f"uv tool install merge-carlo=={version}" in readme
    assert "merge-carlo demo --out out/demo --seed 42 --replications 200" in readme
    assert "pending publication verification" not in readme
    assert "--until" not in readme


def _synthetic_projected_dataset(tmp_path: Path, history: Sequence[Batch]) -> tuple[Path, Path, str, str]:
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
        *history,
    ]
    dataset_path = tmp_path / "data" / "dataset.sqlite"
    dataset_path.parent.mkdir()
    with ProjectedStore(dataset_path, key) as store:
        store.save(manifest, batches)
        store.export(manifest.id)
        dataset_hash = store.content_hash(manifest.id)
    return dataset_path, workspace_path, dataset_hash, key.actor(202)


def synthetic_calibration_inputs(tmp_path: Path, history: Sequence[Batch] = ()) -> tuple[dict[str, Path], str]:
    """Write one projected dataset and its calibration inputs, keyed by documented path."""
    dataset_path, workspace_path, dataset_hash, human_reviewer = _synthetic_projected_dataset(tmp_path, history)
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
        "configs/calibration-coverage.json": coverage_path,
        "configs/calibration-assumptions.json": assumptions_path,
        "configs/human-reviewers.json": reviewers_path,
    }
    return paths, dataset_hash


def _replace_cli_paths(args: list[str], replacements: dict[str, str]) -> list[str]:
    result = list(args)
    for source, target in replacements.items():
        assert source in result
        result = [target if value == source else value for value in result]
    return result


REVIEWER = 9000000001  # The ID in the documented command.


def _collected_repository(request: httpx.Request) -> httpx.Response:
    """One reviewed and merged pull request a day; two became ready before the documented start."""
    path = request.url.path
    if path == "/repos/OWNER/REPOSITORY":
        return httpx.Response(200, json={"id": 91})
    first = datetime(2026, 3, 30, 9, tzinfo=UTC)
    if path.endswith("/pulls"):
        rows = []
        for number in range(1, 156):
            created = first + timedelta(days=number - 1)
            merged = (created + timedelta(days=2)).isoformat()
            rows.append(
                {
                    "id": number,
                    "number": number,
                    "state": "closed",
                    "created_at": created.isoformat(),
                    "updated_at": merged,
                    "closed_at": merged,
                    "merged_at": merged,
                    "draft": False,
                    "title": "PRIVATE_TITLE",
                    "user": {"id": 101, "type": "User", "login": "PRIVATE_LOGIN"},
                }
            )
        return httpx.Response(200, json=rows)
    number = int(path.split("/")[-2])
    ready = first + timedelta(days=number - 1, hours=1)
    if path.endswith("/reviews"):
        submitted = (ready + timedelta(hours=2)).isoformat()
        reviewer = {"id": REVIEWER, "type": "User", "login": "PRIVATE_REVIEWER"}
        return httpx.Response(
            200, json=[{"id": number, "state": "APPROVED", "submitted_at": submitted, "user": reviewer}]
        )
    # Every fifth one was opened ready, so it has no dated ready event.
    events = [{"id": number, "event": "ready_for_review", "created_at": ready.isoformat()}] if number % 5 else []
    return httpx.Response(200, json=events)


def _run_documented(page: str, heading: str, key: Path) -> str:
    """Run every bash block under a heading as written, except for the private key path, and return the output."""
    output = ""
    for block in _documented_blocks(page, heading, "bash"):
        pending = ""
        for line in block.replace("/private/path/merge-carlo-key", str(key)).replace("\\\n", " ").splitlines():
            pending += line + "\n"
            if pending.count("'") % 2:
                continue
            args = shlex.split(pending.removeprefix("uv run "))
            pending = ""
            if args[0] == "merge-carlo":
                result = CliRunner().invoke(app, args[1:])
                assert result.exit_code == 0, (args, result.output)
                output += result.output
            elif args[:2] == ["python", "-c"]:
                assert args[-2] == ">"
                with Path(args[-1]).open("w") as target, redirect_stdout(target), pytest.MonkeyPatch.context() as patch:
                    patch.setattr("sys.argv", ["-c", *args[3:-2]])
                    exec(args[2], {})
            else:
                subprocess.run(args, check=True)
        assert not pending, f"unclosed quote in {page} under {heading}"
    return output


def _write_documented_inputs() -> None:
    """Save the example files, and fill in the coverage from the places that the documented table names."""
    (effort,) = _documented_blocks(CALIBRATION, "### Active review effort", "json")
    Path("configs/calibration-assumptions.json").write_text(effort)
    (text,) = _documented_blocks(CALIBRATION, "### Coverage", "json")
    coverage = json.loads(text)
    CalibrationCoverage.model_validate(coverage)
    inspection = json.loads(Path("out/inspection/inspection.json").read_text())
    collection_status = {}
    for family in coverage["collection_status"]:
        units = inspection["endpoint_coverage"][family]
        statuses = units["statuses"]
        if statuses["partial"]:
            collection_status[family] = "partial"
        elif statuses["unavailable"]:
            collection_status[family] = "unavailable"
        elif statuses["not_requested"] == units["collection_units"]:
            collection_status[family] = "not_requested"
        else:
            collection_status[family] = "complete"
    filled = {
        "dataset_content_hash": inspection["dataset_content_hash"],
        **{name: inspection["dataset"][name] for name in ("analysis_start", "analysis_end", "retrieved_at")},
        "collection_status": collection_status,
        "readiness_basis_counts": dict.fromkeys(coverage["readiness_basis_counts"], 0)
        | inspection["readiness_basis"]["counts"],
        "origin_counts": dict.fromkeys(coverage["origin_counts"], 0) | inspection["origin_attribution"]["counts"],
        "lifecycle_exclusion_counts": inspection["lifecycle_exclusions"]["reasons"],
    }
    # The user declares the other three. This dataset is generated.
    assert coverage.keys() - filled.keys() == {"repository", "readiness_policy", "synthetic_data"}
    filled["synthetic_data"] = True
    Path("configs/calibration-coverage.json").write_text(json.dumps(coverage | filled))


@pytest.mark.unit
def test_documented_path_from_a_collected_dataset_to_a_report_runs_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(_collected_repository))
    monkeypatch.setenv("GITHUB_TOKEN", "PRIVATE_TOKEN")
    key, work = tmp_path / "key", tmp_path / "work"
    work.mkdir()
    (work / "examples").symlink_to(ROOT / "examples")
    monkeypatch.chdir(work)
    console = _run_documented("README.md", "### Collect and inspect", key)
    # Set aside, not deleted, so that the last check reads every file.
    Path("out").rename("readme-inspection")

    console += _run_documented(CALIBRATION, "## From a collected dataset to a report", key)
    _run_documented(CALIBRATION, "## Prepare the input files", key)
    scenarios = Path("configs/scenarios.yaml")
    scenarios.write_text(re.sub(r"replications: \d+", "replications: 1", scenarios.read_text()))
    _run_documented(CALIBRATION, "### Human reviewers", key)
    reviewers = Path("configs/human-reviewers.json")
    assert read_human_reviewers(reviewers) == {WorkspaceKey(key).actor(REVIEWER)}
    (roster,) = _documented_blocks(CALIBRATION, "### Human reviewers", "json")
    Path("roster.json").write_text(roster)
    assert len(read_human_reviewers(Path("roster.json"))) == 1
    _write_documented_inputs()
    console += _run_documented(CALIBRATION, "### Without validation", key)
    unvalidated = Path("out/experiment/report.md").read_text()
    assert unvalidated.startswith("# Experiment report — SYNTHETIC")
    assert "Validation: not_performed" in unvalidated
    console += _run_documented(CALIBRATION, "### With held-out validation", key)
    assert "## Fit diagnostics" in Path("out/validated-experiment/report.md").read_text()

    fitted, prepared = (
        json.loads(Path(directory, "calibration.json").read_text())
        for directory in ("models/repository", "out/prepared/model")
    )
    # Only calibrate fits the two that became ready before the analysis start.
    assert fitted["usable_pull_requests"] - prepared["usable_pull_requests"] == 2
    assert fitted["substantive_decisions"] > 0
    separate = CliRunner().invoke(
        app,
        ["report", "--results", "out/experiment", "--validation", "out/validation/validation.json", "--out", "x.md"],
    )
    assert separate.exit_code == 2
    assert "validation and results lineage do not match" in separate.output

    # A calibrated model has an effort for each origin, and named sets replace them all.
    simulate = ["simulate", "--model", "models/repository/model.json", "--scenarios", "baseline.yaml"]
    baseline = yaml.safe_load(scenarios.read_text()) | {"scenarios": []}
    Path("baseline.yaml").write_text(yaml.safe_dump(baseline))
    sets = ["--assumptions", str(ROOT / "examples" / "assumptions.yaml"), "--out", "out/named-sets"]
    named = CliRunner().invoke(app, [*simulate, *sets])
    assert named.exit_code == 0, named.output
    console += named.output

    (example,) = _documented_blocks(CALIBRATION, "## Calibrate from Python", "python")
    from_command = Path("models/repository").rename("models/command")
    exec(example.replace("/private/path/merge-carlo-key", str(key)), {})
    for path in from_command.iterdir():
        assert Path("models/repository", path.name).read_bytes() == path.read_bytes()

    Path("out").rename("guide-out")
    Path("models").rename("guide-models")
    for heading in (
        "### Calibrate and simulate",
        "### Validate against held-out history",
        "### Explore scenarios",
        "### Automation",
    ):
        console += _run_documented("README.md", heading, key)

    written = console.encode() + b"".join(path.read_bytes() for path in work.rglob("*") if path.is_file())
    for private in (b"PRIVATE", str(REVIEWER).encode(), (key / "actor.key").read_bytes(), str(key).encode()):
        assert private not in written


@pytest.mark.unit
@pytest.mark.parametrize(("heading", "name"), [(OVERRIDES, "origin"), (CROSS, "effort")])
def test_documented_assumption_sets_run_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, heading: str, name: str
) -> None:
    """Kept apart from the path above, so that a mutation run does not charge these simulations to the collection."""
    monkeypatch.chdir(tmp_path)
    for directory in ("models/repository", "configs"):
        Path(directory).mkdir(parents=True)
    write_model(Path("models/repository/model.json"))
    sets, document = documented_sets_and_scenarios(heading)
    document["execution"]["replications"] = 1
    Path(f"configs/{name}-sets.yaml").write_text(yaml.safe_dump(sets))
    Path(f"configs/{name}-scenarios.yaml").write_text(yaml.safe_dump(document))
    _run_documented("docs/configuration.md", heading, tmp_path / "key")
    (report,) = Path("out").glob("*/report.md")
    assert all(f"| {item['name']} |" in report.read_text().replace("&#45;", "-") for item in sets["assumptions"])


@pytest.mark.unit
def test_shipped_scenario_names_match_their_duty() -> None:
    shipped = load_scenario_config(ROOT / "examples" / "scenarios.yaml")
    assert shipped.execution is not None
    (usual,) = shipped.execution.calendars[0].windows
    (changed,) = next(item for item in shipped.scenarios if item.name == "short-duty").calendars[0].windows
    assert (changed.weekday, changed.start) == (usual.weekday, usual.start)
    assert changed.end < usual.end

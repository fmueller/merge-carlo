"""Provenance-preserving empirical model construction."""

import hashlib
import json
import platform
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Literal

import pytest

from merge_carlo.calibration import (
    CalibrationCoverage,
    CalibrationResult,
    CalibrationThresholds,
    calibrate_model,
    describe_pipeline,
    describe_pipeline_access,
    load_assumptions,
    render_model_card,
    write_calibration,
)
from merge_carlo.experiment import load_model
from merge_carlo.features import (
    FeatureSet,
    PipelineHistory,
    PullRequestFeatures,
    ReadyToMerge,
    RequestedChangePrevalence,
    TrunkCheck,
)
from merge_carlo.simulation.arrivals import TemplateArrival, WeekTemplate
from merge_carlo.simulation.domain import WorkOrigin

pytestmark = pytest.mark.unit


def features(
    *,
    pulls: int = 4,
    decisions: int = 3,
    weeks: int = 8,
    policy: Literal["strict", "created_at_proxy"] = "strict",
) -> FeatureSet:
    rows = tuple(
        PullRequestFeatures(
            pr_id=index,
            ready_at=datetime(2026, 1, 5, tzinfo=UTC) + timedelta(days=index),
            author_id=f"author-{index}",
            origin=WorkOrigin.HUMAN,
            first_substantive_review_elapsed=timedelta(hours=index + 1) if index < decisions else None,
            first_observed_decision="changes_requested" if index == 0 else "approved" if index < decisions else None,
            comment_only_reviews=0,
            ready_to_merge_elapsed_completion_conditioned=timedelta(days=index + 1) if index % 2 == 0 else None,
            fixed_horizon_eligible=True,
            reviewed_within_horizon=index < decisions,
            merged_within_horizon=index % 2 == 0,
            size_snapshot=None,
        )
        for index in range(pulls)
    )
    templates = tuple(
        WeekTemplate(
            date(2025, 11, 3) + timedelta(weeks=index),
            (TemplateArrival(timedelta(hours=index + 1), f"author-{index}", WorkOrigin.HUMAN),),
        )
        for index in range(weeks)
    )
    return FeatureSet(
        dataset_content_hash="a" * 64,
        readiness_policy=policy,
        training_cutoff=datetime(2026, 1, 19, tzinfo=UTC),
        timezone="Europe/Berlin",
        outcome_horizon=timedelta(days=7),
        week_templates=templates,
        pull_requests=rows,
        requested_change_prevalence=RequestedChangePrevalence(1, decisions, timedelta(days=7)),
        ready_to_merge=ReadyToMerge(
            tuple(
                row.ready_to_merge_elapsed_completion_conditioned
                for row in rows
                if row.ready_to_merge_elapsed_completion_conditioned
            )
        ),
        ci_observations=(),
        ci_coverage=(0, 0),
    )


def coverage(
    *, total: int = 5, unknown: int = 1, policy: Literal["strict", "created_at_proxy"] = "strict"
) -> CalibrationCoverage:
    return CalibrationCoverage(
        dataset_content_hash="a" * 64,
        repository="example/repository",
        analysis_start=datetime(2025, 11, 1, tzinfo=UTC),
        analysis_end=datetime(2026, 2, 1, tzinfo=UTC),
        retrieved_at=datetime(2026, 2, 2, tzinfo=UTC),
        collection_status={
            "pull_requests": "complete",
            "reviews": "complete",
            "lifecycle_events": "complete",
            "ci_observations": "not_requested",
        },
        readiness_policy=policy,
        readiness_basis_counts={
            "observed_event": total - unknown,
            "supported_reconstruction": 0,
            "created_at_proxy": 0,
            "unknown": unknown,
        },
        origin_counts={"human": total, "ai": 0, "non_ai_automation": 0, "unknown": 0},
        lifecycle_exclusion_counts={"unknown_readiness": unknown},
    )


def assumptions() -> dict[str, object]:
    return {
        "review_effort": {
            "human": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
            "ai": {"kind": "constant", "seconds": 1200},
            "non_ai_automation": {"kind": "constant", "seconds": 600},
            "unknown": {"kind": "empirical", "seconds": [600, 900, 1800]},
        }
    }


def test_missing_required_assumptions_and_ambiguous_lognormal_fail_usefully() -> None:
    with pytest.raises(ValueError, match="required calibration assumptions.*review_effort"):
        load_assumptions({})

    ambiguous = assumptions()
    review_effort = ambiguous["review_effort"]
    assert isinstance(review_effort, dict)
    review_effort["human"] = {"kind": "lognormal", "mean_seconds": 900, "sigma": 0.4}
    with pytest.raises(ValueError, match="lognormal.*median_seconds.*log-space sigma"):
        load_assumptions(ambiguous)


@pytest.mark.parametrize("cohort", ["human", "ai", "non_ai_automation", "unknown"])
def test_missing_required_cohort_names_the_assumption_path(cohort: str) -> None:
    incomplete = assumptions()
    review_effort = incomplete["review_effort"]
    assert isinstance(review_effort, dict)
    del review_effort[cohort]

    with pytest.raises(ValueError, match=rf"required calibration assumptions missing: review_effort\.{cohort}"):
        load_assumptions(incomplete)


def test_calibration_rejects_coverage_from_another_dataset() -> None:
    other = coverage().model_copy(update={"dataset_content_hash": "b" * 64})

    with pytest.raises(ValueError, match="coverage does not match frozen feature source"):
        calibrate_model(features(), load_assumptions(assumptions()), other)


@pytest.mark.parametrize(
    "change",
    [
        {"repository": "private@example.com"},
        {"repository": "example/repo\n## Evidence status"},
        {"lifecycle_exclusion_counts": {"private@example.com": 1}},
    ],
)
def test_coverage_rejects_text_that_the_artifacts_must_not_repeat(change: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"repository|unknown lifecycle exclusion"):
        CalibrationCoverage.model_validate({**coverage().model_dump(), **change})


def test_model_preserves_parameter_provenance_and_readiness_policy() -> None:
    result = calibrate_model(
        features(policy="created_at_proxy"),
        load_assumptions(assumptions()),
        coverage(policy="created_at_proxy"),
        thresholds=CalibrationThresholds(min_usable_pull_requests=4, min_substantive_decisions=3),
    )

    assert result.model.readiness_policy == "created_at_proxy"
    assert result.calibration.readiness_policy == "created_at_proxy"
    assert result.model.evidence_status == "empirically_informed"
    assert result.model.arrival_templates == features().week_templates

    parameters = {parameter.name: parameter for parameter in result.model.parameters}
    assert parameters["arrival_week_templates"].basis == "derived"
    assert parameters["arrival_week_templates"].sample_count == 8
    assert parameters["first_substantive_review_elapsed"].basis == "derived"
    assert parameters["first_substantive_review_elapsed"].unit == "seconds"
    assert parameters["ready_to_merge_elapsed"].missingness_treatment == "completion_conditioned"
    assert parameters["review_effort.human"].basis == "assumed"
    assert parameters["review_effort.human"].value_specification == {
        "kind": "lognormal",
        "median_seconds": 900.0,
        "sigma": 0.4,
    }
    assert parameters["review_effort.human"].confidence_interval.value is None
    assert parameters["review_effort.human"].confidence_interval.reason == "not_declared"
    for parameter in parameters.values():
        assert parameter.unit
        assert parameter.sample_count >= 0
        assert parameter.missingness_treatment
        assert parameter.grouping_rule
        assert parameter.fallback_rule
        assert parameter.evidence_references


@pytest.mark.parametrize(
    "feature_kwargs,coverage_kwargs,expected",
    [
        ({"pulls": 3}, {}, "too_few_usable_pull_requests"),
        ({"decisions": 2}, {}, "too_few_substantive_decisions"),
        ({"weeks": 7}, {}, "insufficient_complete_weeks"),
        ({}, {"total": 5, "unknown": 2}, "excessive_unknown_readiness"),
    ],
)
def test_each_evidence_threshold_triggers_exploratory_only(
    feature_kwargs: dict[str, int], coverage_kwargs: dict[str, int], expected: str
) -> None:
    result = calibrate_model(
        features(
            pulls=feature_kwargs.get("pulls", 4),
            decisions=feature_kwargs.get("decisions", 3),
            weeks=feature_kwargs.get("weeks", 8),
        ),
        load_assumptions(assumptions()),
        coverage(total=coverage_kwargs.get("total", 5), unknown=coverage_kwargs.get("unknown", 1)),
        thresholds=CalibrationThresholds(
            min_usable_pull_requests=4,
            min_substantive_decisions=3,
            min_complete_weeks=8,
            max_unknown_readiness_fraction=0.25,
        ),
    )

    assert expected in result.model.evidence_flags
    assert result.model.evidence_status == "exploratory_only"


def test_decision_threshold_uses_the_mature_prevalence_denominator() -> None:
    many_recent_decisions = replace(
        features(pulls=30, decisions=30),
        requested_change_prevalence=RequestedChangePrevalence(0, 0, timedelta(days=7)),
    )

    result = calibrate_model(many_recent_decisions, load_assumptions(assumptions()), coverage(total=30, unknown=0))

    assert result.calibration.substantive_decisions == 0
    assert "too_few_substantive_decisions" in result.model.evidence_flags
    assert result.model.evidence_status == "exploratory_only"


def test_synthetic_and_incomplete_evidence_cannot_be_unqualified() -> None:
    synthetic = calibrate_model(
        features(pulls=30, decisions=20),
        load_assumptions(assumptions()),
        coverage(total=30, unknown=0).model_copy(update={"synthetic_data": True}),
    )
    assert synthetic.model.evidence_status == "synthetic_demonstration"
    assert "This calibration is empirically informed" not in render_model_card(synthetic)
    assert "This synthetic demonstration is not empirical evidence" in render_model_card(synthetic)

    incomplete_coverage = coverage(total=30, unknown=0)
    incomplete_coverage = incomplete_coverage.model_copy(
        update={"collection_status": {**incomplete_coverage.collection_status, "reviews": "partial"}}
    )
    incomplete = calibrate_model(features(pulls=30, decisions=20), load_assumptions(assumptions()), incomplete_coverage)
    assert "incomplete_source_collections" in incomplete.model.evidence_flags
    assert incomplete.model.evidence_status == "exploratory_only"


def test_model_card_renders_all_unavailable_quantities_as_null_with_reason() -> None:
    result = calibrate_model(
        features(),
        load_assumptions(assumptions()),
        coverage(),
        thresholds=CalibrationThresholds(min_usable_pull_requests=4, min_substantive_decisions=3),
    )

    card = render_model_card(result)

    assert "Readiness policy: `strict`" in card
    assert f"- Application version: `{version('merge-carlo')}`" in card
    assert f"- Python version: `{platform.python_version()}`" in card
    dependencies = {name: version(name) for name in ("numpy", "simpy", "pydantic", "httpx", "pyyaml", "typer")}
    assert f"- Dependency versions: `{json.dumps(dependencies, sort_keys=True)}`" in card
    assert "Seed: `null` (reason: `not_applicable_to_calibration`)" in card
    assert "RNG scheme: `null` (reason: `not_applicable_to_calibration`)" in card
    assert "Reviewer roster: `null` (reason: `downstream_simulation_input`)" in card
    assert "Initialization scheme: `null` (reason: `downstream_simulation_input`)" in card
    for name in ("defect_escape_rate", "security_risk_change", "policy_safety"):
        assert f"- `{name}`: `null` (reason: `unsupported_in_v0_1`)" in card
    assert "confidence interval: `null` (reason: `not_declared`)" in card
    # Pinned before the card had a section about the pipeline.
    before, section = card.split("## Deployment pipeline\n")
    normalized = f"{before}## Workflow assumptions\n" + section.split("## Workflow assumptions\n")[1]
    for label in ("Application version", "Python version", "Dependency versions"):
        normalized = re.sub(rf"^- {label}: `[^`]+`", f"- {label}: `<runtime>`", normalized, flags=re.MULTILINE)
    assert hashlib.sha256(normalized.encode()).hexdigest() == (
        "31749c0f5c058309a876f5b7784ba83a3ae66926bc89f2447287783ab05c183b"
    )


def test_calibration_emits_model_record_and_model_card(tmp_path: Path) -> None:
    result = calibrate_model(
        features(),
        load_assumptions(assumptions()),
        coverage(),
        thresholds=CalibrationThresholds(min_usable_pull_requests=4, min_substantive_decisions=3),
    )

    write_calibration(result, tmp_path / "model")

    assert sorted(path.name for path in (tmp_path / "model").iterdir()) == [
        "calibration.json",
        "model-card.md",
        "model.json",
    ]
    model = json.loads((tmp_path / "model" / "model.json").read_text())
    record = json.loads((tmp_path / "model" / "calibration.json").read_text())
    assert model["readiness_policy"] == record["readiness_policy"] == "strict"
    assert "history_rebuilt_at_cutoff" not in record
    assert record["thresholds"]["min_pipeline_attempts"] == 20
    assert model["parameters"][4]["confidence_interval"] == {"reason": "not_declared", "value": None}
    assert (tmp_path / "model" / "model-card.md").read_text() == render_model_card(result)

    published = {path.name: path.read_bytes() for path in (tmp_path / "model").iterdir()}
    (tmp_path / "model/model.json").write_text("old", encoding="utf-8")
    with pytest.raises(ValueError, match="output directory must be empty or absent"):
        write_calibration(result, tmp_path / "model")
    write_calibration(result, tmp_path / "model", overwrite=True)
    assert {path.name: path.read_bytes() for path in (tmp_path / "model").iterdir()} == published

    # Neither a foreign file, a lone namesake, a directory nor a link with a bundle name may be deleted.
    for name in ("extra", "nested", "linked"):
        write_calibration(result, tmp_path / name)
    (tmp_path / "extra/notes.txt").write_text("keep", encoding="utf-8")
    (tmp_path / "nested/model.json").unlink()
    (tmp_path / "nested/model.json").mkdir()
    (tmp_path / "linked/model.json").unlink()
    (tmp_path / "linked/model.json").symlink_to(tmp_path / "model/model.json")
    (tmp_path / "partial").mkdir()
    (tmp_path / "partial/model.json").write_text("keep", encoding="utf-8")
    for name in ("extra", "nested", "linked", "partial"):
        with pytest.raises(ValueError, match="other than a calibration bundle"):
            write_calibration(result, tmp_path / name, overwrite=True)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["extra", "linked", "model", "nested", "partial"]


@pytest.mark.parametrize(
    ("limit", "count", "what"),
    [
        ("MAX_TEMPLATES", 8, "training weeks"),
        ("MAX_PARAMETER_VALUES", 4, "values in ready_to_merge_elapsed"),
        ("MAX_JSON_BYTES", None, "bytes"),
    ],
)
def test_a_model_is_written_only_if_simulate_can_read_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, count: int | None, what: str
) -> None:
    result = calibrate_model(features(pulls=8), load_assumptions(assumptions()), coverage())
    out = tmp_path / "model"
    write_calibration(result, out)
    bundle = {path.name: path.read_bytes() for path in out.iterdir()}
    count = count or len(bundle["model.json"])

    def allow(value: int) -> None:
        for module in ("calibration", "experiment"):
            monkeypatch.setattr(f"merge_carlo.{module}.{limit}", value)

    allow(count)
    write_calibration(result, out, overwrite=True)
    load_model(out / "model.json")

    allow(count - 1)
    with pytest.raises(ValueError):
        load_model(out / "model.json")
    for target in (out, tmp_path / "missing" / "model"):
        with pytest.raises(ValueError) as refused:
            write_calibration(result, target, overwrite=True)
        assert str(refused.value) == (
            f"the model would hold {count:,} {what}, but simulate reads at most {count - 1:,}; choose an earlier "
            "training cutoff or collect a shorter interval"
        )
    assert {path.name: path.read_bytes() for path in out.iterdir()} == bundle
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("replaces", [False, True])
def test_a_file_that_appears_during_calibration_is_not_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replaces: bool
) -> None:
    result = calibrate_model(features(), load_assumptions(assumptions()), coverage())
    out = tmp_path / "model"
    if replaces:
        write_calibration(result, out)
    before = {path.name for path in tmp_path.rglob("*")} | {"model", "other.txt"}

    def render(result: CalibrationResult) -> str:
        out.mkdir(exist_ok=True)
        (out / "other.txt").write_text("keep", encoding="utf-8")
        return ""

    monkeypatch.setattr("merge_carlo.calibration.render_model_card", render)

    with pytest.raises(OSError):
        write_calibration(result, out, overwrite=True)
    assert {path.name for path in tmp_path.rglob("*")} == before


def test_only_a_late_dataset_needs_a_usable_pull_request() -> None:
    late = replace(features(), observed_after_cutoff=1)
    assert calibrate_model(late, load_assumptions(assumptions()), coverage()).calibration.usable_pull_requests == 4

    none_usable = features(pulls=0, decisions=0)
    early = calibrate_model(none_usable, load_assumptions(assumptions()), coverage())
    assert "too_few_usable_pull_requests" in early.model.evidence_flags
    with pytest.raises(ValueError, match="no usable pull request"):
        calibrate_model(replace(none_usable, observed_after_cutoff=1), load_assumptions(assumptions()), coverage())


@pytest.mark.parametrize(
    ("unobserved", "observed_at", "message"),
    [
        (0, datetime(2026, 1, 13, tzinfo=UTC), "between the analysis start and the training cutoff.*later cutoff"),
        (
            3,
            datetime(2026, 1, 13, tzinfo=UTC),
            "observed only up to 2026-01-13T00:00:00.*first whole week.*collect the dataset again",
        ),
        (3, None, "holds no pull request.*collect an interval"),
    ],
)
def test_no_complete_week_names_the_cause_and_the_remedy(
    unobserved: int, observed_at: datetime | None, message: str
) -> None:
    empty = replace(features(weeks=0), unobserved_weeks=unobserved, pull_requests_observed_at=observed_at)

    with pytest.raises(ValueError, match=f"^at least one complete training week is required.*{message}"):
        calibrate_model(empty, load_assumptions(assumptions()), coverage())


def deployments(measured: int, incomplete: int = 0, **fields: object) -> PipelineHistory:
    history = PipelineHistory(
        "partial",
        tuple(timedelta(seconds=60 + index) for index in range(measured)),
        {"measured": measured, "unfinished": 2, "failed": 5, "incomplete_statuses": incomplete},
        environments=1,
        tasks=1,
    )
    return replace(history, **fields)  # type: ignore[arg-type]


def calibrated(history: PipelineHistory, minimum: int = 20) -> CalibrationResult:
    return calibrate_model(
        replace(features(), pipeline=history),
        load_assumptions(assumptions()),
        coverage(),
        thresholds=CalibrationThresholds(min_pipeline_attempts=minimum),
    )


def test_enough_measured_deployments_give_a_duration_and_nothing_else() -> None:
    result = calibrated(deployments(20))
    (duration,) = [row for row in result.model.parameters if row.name.startswith("pipeline.")]
    assert duration.value_specification == {
        "kind": "empirical_elapsed",
        "seconds": tuple(float(60 + index) for index in range(20)),
        "collection_status": "partial",
    }
    assert (duration.basis, duration.unit, duration.sample_count) == ("derived", "elapsed_seconds", 20)
    assert "unfinished" in duration.missingness_treatment
    pipeline = result.model.pipeline
    assert pipeline is not None
    assert (pipeline.deployment_status, pipeline.attempts["failed"]) == ("partial", 5)
    # Failures were observed, but no value may be made of them.
    assert {name: value.reason for name, value in pipeline.unavailable.items()} == {
        "trigger": "start_cause_not_stated",
        "cadence_seconds": "start_cause_not_stated",
        "calendar": "start_cause_not_stated",
        "increment_failure_probability": "failures_reported_per_deployment",
        "flake_probability": "flakes_not_identified",
        "max_run_attempts": "retry_limit_not_stated",
        "fix_forward_seconds": "delay_includes_other_waiting",
        "max_deployment_attempts": "safety_limit_of_the_model",
        "trunk_check_elapsed": "delivery_history_not_requested",
    }
    # The pipeline says nothing about how well reviews are known.
    assert result.model.evidence_flags == calibrated(PipelineHistory()).model.evidence_flags
    card = render_model_card(result)
    assert "- `flake_probability`: `null` (reason: `flakes_not_identified`)" in card
    assert "never active effort" in card and "not a defect" in card
    assert "does not show what caused faster or slower delivery" in card
    assert "- Production deployments known before the cutoff: `partial`" in card
    assert '`{"failed": 5, "incomplete_statuses": 0, "measured": 20, "unfinished": 2}`' in card
    assert describe_pipeline(result.model) == [
        "Pipeline duration: from 20 successful attempts. Deployment history before the cutoff: partial. Attempts "
        "without a result, left out: 2. Other pipeline values must be declared."
    ]


@pytest.mark.parametrize(
    ("history", "reason"),
    [
        (PipelineHistory(), "delivery_history_not_requested"),
        (deployments(0, deployment_status="unavailable"), "no_production_deployment"),
        (
            deployments(0, deployment_status="unavailable", deployment_refusal="authentication"),
            "deployment_history_token_rejected",
        ),
        (
            deployments(0, deployment_status="unavailable", deployment_refusal="unavailable"),
            "deployment_history_not_returned",
        ),
        # The refused rest might have been enough ...
        (deployments(1, deployment_refusal="permission"), "deployment_history_access_denied"),
        (deployments(18, status_refusal="permission", incomplete=2), "deployment_history_access_denied"),
        # ... or not. And no status could help without a production deployment.
        (deployments(18, status_refusal="permission", incomplete=1), "too_few_measured_attempts"),
        (deployments(0, deployment_status="unavailable", status_refusal="permission"), "no_production_deployment"),
        (deployments(19), "too_few_measured_attempts"),
        (deployments(40, environments=2), "several_production_environments"),
        (deployments(40, tasks=2), "several_deployment_tasks"),
    ],
)
def test_missing_small_or_mixed_deployments_give_a_reason_and_no_duration(
    history: PipelineHistory, reason: str
) -> None:
    result = calibrated(history)
    assert not any(row.name.startswith("pipeline.") for row in result.model.parameters)
    assert result.model.pipeline is not None
    assert result.model.pipeline.unavailable["duration_seconds"].reason == reason
    assert f"- `duration_seconds`: `null` (reason: `{reason}`)" in render_model_card(result)
    lines = describe_pipeline(result.model)
    refused = reason.startswith("deployment_history_")
    assert len(lines) == (0 if reason == "delivery_history_not_requested" else 3 if refused else 1)
    assert all(line.startswith(f"Pipeline duration: unavailable ({reason}).") for line in lines[:1])
    assert ("deployments (Deployments)" in "".join(lines)) == refused


def test_trunk_checks_are_described_per_check_apart_from_the_pipeline() -> None:
    def check(code: str, *minutes: int) -> TrunkCheck:
        return TrunkCheck(code, tuple(timedelta(minutes=value) for value in minutes), failed=3, repeated=1)

    history = PipelineHistory(
        check_status="partial",
        checks=(check("build", 1, 2, 9), check("deploy", 20, 40, 90), check("rare", 5, 5)),
        unfinished_checks=4,
        unmeasured_checks=6,
    )
    result = calibrated(history, minimum=3)
    parameter = result.model.parameters[-1]
    assert (parameter.name, parameter.sample_count, parameter.basis) == ("trunk_check_elapsed", 6, "derived")
    assert parameter.unit == "elapsed_seconds"
    counts = {"successful_runs": 3, "failed_runs": 3, "commits_with_repeats": 1}
    assert parameter.value_specification == {
        "kind": "median_elapsed_by_check",
        "checks": (
            {"check": "build", "median_seconds": 120.0, **counts},
            {"check": "deploy", "median_seconds": 2400.0, **counts},
        ),
        "checks_with_too_few_runs": 1,
        "unfinished_runs": 4,
        "unmeasured_runs": 6,
        "collection_status": "partial",
    }
    # A slow check on trunk is no deployment.
    assert result.model.pipeline is not None
    assert result.model.pipeline.unavailable["duration_seconds"].reason == "delivery_history_not_requested"
    assert "trunk_check_elapsed" not in result.model.pipeline.unavailable
    few = calibrated(history, minimum=4).model
    assert few.pipeline is not None
    assert few.pipeline.unavailable["trunk_check_elapsed"].reason == "too_few_measured_runs"
    none = calibrated(replace(history, checks=())).model
    assert none.pipeline is not None
    assert none.pipeline.unavailable["trunk_check_elapsed"].reason == "no_measured_trunk_check"
    for refusal, reason in (("permission", "access_denied"), ("unavailable", "not_returned")):
        refused = calibrated(replace(history, check_refusal=refusal)).model  # type: ignore[arg-type]
        assert refused.pipeline is not None
        assert refused.pipeline.unavailable["trunk_check_elapsed"].reason == f"trunk_checks_{reason}"
        assert (
            "trunk updates (Contents), trunk checks (Actions, Checks)" in describe_pipeline_access(refused.pipeline)[0]
        )

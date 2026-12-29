"""Held-out descriptive validation and evidence gates."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from typer.testing import CliRunner

from merge_carlo.calibration import ConstantDuration, EmpiricalDuration, LognormalDuration
from merge_carlo.cli import app
from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import PullRequest, PullRequestState, TerminalReason, WorkOrigin
from merge_carlo.simulation.engine import FIFOResult, Reviewer
from merge_carlo.simulation.runner import ServiceDistribution
from merge_carlo.validation import (
    CompletionCategoryCounts,
    DelayBenchmark,
    DelayBenchmarkReplication,
    ElapsedDelayObservation,
    Estimate,
    FrozenReplayModel,
    HeldOutEvidence,
    ObservedOutcomes,
    ReplayArrival,
    ReplayDuty,
    ReplayOutcomes,
    ValidationInput,
    ValidationResult,
    ValidationThresholds,
    load_validation_evidence,
    load_validation_input,
    render_validation_report,
    replay_content_hashes,
    replay_elapsed_delay_benchmark,
    replay_held_out,
    run_validation,
    write_validation,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("field", ["min_mature_pull_requests", "min_replications"])
def test_validation_minimum_cohorts_are_positive(field: str) -> None:
    with pytest.raises(ValueError):
        replace(ValidationThresholds(), **{field: 0})
    assert getattr(replace(ValidationThresholds(), **{field: 1}), field) == 1


@pytest.mark.parametrize(
    "build",
    [
        lambda value: ValidationThresholds(reviewed_share_tolerance=value),
        lambda value: ValidationThresholds(merged_share_tolerance=value),
    ],
)
@pytest.mark.parametrize("value", [-0.01, 1.01, float("nan"), float("inf"), -float("inf")])
def test_share_tolerances_reject_values_outside_finite_unit_interval(
    build: Callable[[float], ValidationThresholds], value: float
) -> None:
    with pytest.raises(ValueError):
        build(value)


@pytest.mark.parametrize("value", [0.0, 1.0])
def test_share_tolerances_accept_both_closed_interval_boundaries(value: float) -> None:
    thresholds = ValidationThresholds(reviewed_share_tolerance=value, merged_share_tolerance=value)
    assert thresholds.reviewed_share_tolerance == thresholds.merged_share_tolerance == value


@pytest.mark.parametrize(
    "build",
    [
        lambda value: ValidationThresholds(first_review_median_tolerance_seconds=value),
        lambda value: ValidationThresholds(weekly_merges_tolerance=value),
        lambda value: ValidationThresholds(initialization_backlog_tolerance=value),
    ],
)
@pytest.mark.parametrize("value", [-0.01, float("nan"), float("inf"), -float("inf")])
def test_absolute_tolerances_reject_negative_and_nonfinite_values(
    build: Callable[[float], ValidationThresholds], value: float
) -> None:
    with pytest.raises(ValueError):
        build(value)


def test_zero_absolute_tolerances_support_exact_fit_gates() -> None:
    thresholds = ValidationThresholds(
        first_review_median_tolerance_seconds=0, weekly_merges_tolerance=0, initialization_backlog_tolerance=0
    )
    assert thresholds.first_review_median_tolerance_seconds == 0
    assert thresholds.weekly_merges_tolerance == 0
    assert thresholds.initialization_backlog_tolerance == 0


@pytest.mark.parametrize("replayed", [False, True])
@pytest.mark.parametrize(("reviewed", "successes"), [(True, -1), (True, 4), (False, -1), (False, 6)])
def test_horizon_successes_cannot_exceed_their_own_cohort(replayed: bool, reviewed: bool, successes: int) -> None:
    review_successes, merge_successes = (successes, 1) if reviewed else (1, successes)
    with pytest.raises(ValueError):
        if replayed:
            ReplayOutcomes(review_successes, 3, merge_successes, 5, 0.0, 1, (0,), 0)
        else:
            ObservedOutcomes(review_successes, 3, merge_successes, 5, (), (0,), 0)


def test_observed_zero_successes_are_defined_for_nonempty_cohorts() -> None:
    result = run_validation(replace(evidence(), observed=ObservedOutcomes(0, 40, 0, 30, (0.0,), (0,), 0)))
    assert result.gates[0].observed.value == 0
    assert result.gates[0].observed.sample_size == 40
    assert result.gates[1].observed.value == 0
    assert result.gates[1].observed.sample_size == 30


@pytest.mark.parametrize("value", [-0.01, float("nan"), float("inf"), -float("inf")])
def test_replay_first_review_median_must_be_finite_and_nonnegative(value: float) -> None:
    with pytest.raises(ValueError):
        ReplayOutcomes(1, 3, 1, 2, value, 1, (1,), 0)


def evidence(*, observed_count: int = 40, reviewed: float = 0.75, merged: float = 0.6) -> HeldOutEvidence:
    thresholds = ValidationThresholds(
        min_mature_pull_requests=20,
        min_replications=3,
        reviewed_share_tolerance=0.1,
        merged_share_tolerance=0.1,
        first_review_median_tolerance_seconds=1800,
        weekly_merges_tolerance=1.0,
        initialization_backlog_tolerance=2.0,
    )
    observed = ObservedOutcomes(
        reviewed_within_48_hours_successes=round(reviewed * observed_count),
        reviewed_mature_pull_requests=observed_count,
        merged_within_7_days_successes=round(merged * observed_count),
        merged_mature_pull_requests=observed_count,
        first_review_elapsed_seconds=(3200.0, 3600.0, 4000.0),
        weekly_merge_counts=(6, 8, 7, 7),
        initial_backlog=4,
    )
    replications = tuple(
        ReplayOutcomes(
            reviewed_within_48_hours_successes=round(value * observed_count),
            reviewed_mature_pull_requests=observed_count,
            merged_within_7_days_successes=round((value - 0.15) * observed_count),
            merged_mature_pull_requests=observed_count,
            first_review_median_seconds=latency,
            first_review_completions=30,
            weekly_merge_counts=(6, 7, 8, 7),
            initial_backlog=backlog,
        )
        for value, latency, backlog in ((0.725, 3500.0, 4), (0.775, 3700.0, 5), (0.75, 3600.0, 4))
    )
    benchmark = DelayBenchmark(
        tuple(DelayBenchmarkReplication(row, CompletionCategoryCounts(24, 8, 8)) for row in replications),
        "b" * 64,
    )
    return HeldOutEvidence(
        model_version="fifo-v0.1",
        dataset_content_hash="a" * 64,
        fitting_interval_start=datetime(2025, 10, 1, tzinfo=UTC),
        training_cutoff=datetime(2026, 1, 1, tzinfo=UTC),
        validation_interval_start=datetime(2026, 1, 1, tzinfo=UTC),
        validation_interval_end=datetime(2026, 2, 1, tzinfo=UTC),
        observed=observed,
        replay_replications=replications,
        delay_benchmark=benchmark,
        thresholds=thresholds,
    )


def replay_input() -> ValidationInput:
    return ValidationInput(
        dataset_content_hash="a" * 64,
        fitting_interval_start=datetime(2025, 10, 1, tzinfo=UTC),
        training_cutoff=datetime(2026, 1, 1, tzinfo=UTC),
        validation_interval_start=datetime(2026, 1, 1, tzinfo=UTC),
        validation_interval_end=datetime(2026, 2, 1, tzinfo=UTC),
        observed=ObservedOutcomes(1, 1, 1, 1, (1.0,), (1, 0, 0, 0, 0), 0),
        model=FrozenReplayModel("fifo-v0.1", "UTC", 1.0),
        arrivals=(ReplayArrival("pr-1", "author", WorkOrigin.HUMAN, datetime(2026, 1, 2, tzinfo=UTC)),),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 8, tzinfo=UTC),
                1.0,
                "merged",
                2.0,
            ),
        ),
        reviewer_duty=(ReplayDuty("reviewer", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)),),
        root_seed=7,
        replications=3,
        thresholds=ValidationThresholds(min_mature_pull_requests=1, min_replications=3),
    )


@pytest.mark.parametrize(
    ("service", "successes", "latency", "completions", "merges"),
    [
        (48 * 3600 - 1, 1, 172799.0, 1, 1),
        (48 * 3600, 1, 172800.0, 1, 1),
        (49 * 3600, 0, 176400.0, 1, 1),
        (30 * 86400 - 1, 0, 2591999.0, 1, 0),
        (30 * 86400, 0, None, 0, 0),
        (40 * 86400, 0, None, 0, 0),
    ],
)
def test_replay_counts_completed_decisions_not_started_visits(
    service: int, successes: int, latency: float | None, completions: int, merges: int
) -> None:
    # Ready Jan 2: the half-open February 1 horizon is exactly 30 days later.
    request = replace(replay_input(), model=FrozenReplayModel("fifo-v0.1", "UTC", service))

    evidence = replay_held_out(request)

    for row in evidence.replay_replications:
        assert row.reviewed_within_48_hours_successes == successes
        assert row.first_review_median_seconds == latency
        assert row.first_review_completions == completions
        assert row.merged_within_7_days_successes == merges
    if completions == 0:
        result = run_validation(evidence)
        assert result.status == "insufficient_evidence"
        assert "no_simulated_first_review_completions" in result.evidence_flags


def test_matching_49_hour_completed_review_passes_strict_validation(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from merge_carlo.cli import app

    request = replace(
        replay_input(),
        model=FrozenReplayModel("fifo-v0.1", "UTC", 49 * 3600),
        observed=ObservedOutcomes(0, 1, 1, 1, (176400.0,), (1, 0, 0, 0, 0), 0),
    )
    payload = TypeAdapter(ValidationInput).dump_python(request, mode="json")
    payload["schema_version"] = 1
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    result = CliRunner().invoke(
        app, ["--json", "validate", "--input", str(source), "--out", str(tmp_path / "out"), "--strict"]
    )

    assert result.exit_code == 0, result.output
    assert json.loads((tmp_path / "out" / "validation.json").read_text())["status"] == "pass"


@pytest.mark.parametrize(
    ("changes", "exit_code"),
    [
        # The replay counts merges by local day, so a day must follow the interval.
        ({"validation_interval_end": "9999-12-31T23:59:59Z"}, 2),
        ({"arrivals": [{"pr_id": "1", "author_id": "a", "origin": "human", "ready_at": "0001-01-01T00:00+01:00"}]}, 2),
        (
            {
                "validation_interval_start": "9999-12-01T00:00:00Z",
                "validation_interval_end": "9999-12-31T00:00:00Z",
                "arrivals": [
                    {"pr_id": "1", "author_id": "a", "origin": "human", "ready_at": "9999-12-02T00:00:00Z"},
                ],
            },
            0,
        ),
    ],
)
def test_validate_says_where_a_date_out_of_range_can_be(
    runner: CliRunner, tmp_path: Path, changes: dict[str, object], exit_code: int
) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    source, out = tmp_path / "evidence.json", tmp_path / "out"
    source.write_text(json.dumps({**payload, "schema_version": 1, **changes}), encoding="utf-8")

    result = runner.invoke(app, ["validate", "--input", str(source), "--out", str(out)])

    assert result.exit_code == exit_code, result.output
    assert out.exists() == (exit_code == 0)
    if exit_code:
        assert "; in the evidence, check validation_interval_end first" in result.stderr
        assert "the other interval times" in result.stderr


@pytest.mark.parametrize(
    ("changes", "source", "out", "message"),
    [
        ({}, "evidence.json", ".", "the --out output directory must be empty or absent, not a file or symlink"),
        ({}, "evidence.json", "evidence.json/out", "--out could not be written (File exists)"),
        ({}, "missing.json", "out", "--input: validation evidence could not be read (No such file or directory)"),
        ({"PRIVATE": 1}, "evidence.json", "out", "--input: invalid validation evidence"),
        ({"schema_version": 2}, "evidence.json", "out", "--input: unsupported validation evidence schema"),
        # Only the replay finds this. Its messages can repeat values of the evidence.
        ({"model": "PRIVATE/Zone"}, "evidence.json", "out", "the evidence in --input holds values that cannot be used"),
    ],
)
def test_validate_tells_its_evidence_from_its_output(
    runner: CliRunner, tmp_path: Path, changes: dict[str, object], source: str, out: str, message: str
) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    if "model" in changes:
        changes = {"model": {**payload["model"], "timezone": changes["model"]}}
    evidence_file = tmp_path / "evidence.json"
    evidence_file.write_text(json.dumps({**payload, "schema_version": 1, **changes}), encoding="utf-8")

    result = runner.invoke(app, ["validate", "--input", str(tmp_path / source), "--out", str(tmp_path / out)])

    assert (result.exit_code, result.output) == (2, f"Cannot validate: {message}.\n")
    assert list(tmp_path.iterdir()) == [evidence_file]


@pytest.mark.parametrize(
    ("before", "insert", "name"),
    [
        ('"thresholds"', '"thresholds": {"min_replications": 1}, ', "the key thresholds"),
        ('"schema_version"', '"schema_version": 1, ', "the key schema_version"),
        ('"pr_id"', '"\\u0070r_id": "PRIVATE", ', "the key pr_id"),
        ('"service_seconds"', '"review_effort": {"sigma": 1, "sigma": 1}, ', "the key sigma"),
        ('"pr_id"', '"PRIVATE": 1, "PRIVATE": 1, ', "a key"),
    ],
)
def test_validate_refuses_a_repeated_key_without_repeating_the_evidence(
    runner: CliRunner, tmp_path: Path, before: str, insert: str, name: str
) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    text = json.dumps({**payload, "schema_version": 1})
    assert before in text
    source = tmp_path / "\x1b.json"
    source.write_text(text.replace(before, insert + before, 1), encoding="utf-8")

    result = runner.invoke(app, ["validate", "--input", str(source), "--out", str(tmp_path / "out")])

    problem = f"{name} is set twice in one object; delete one"
    message = f"Cannot validate: --input: invalid validation evidence \\x1b.json: {problem}.\n"
    assert (result.exit_code, result.output) == (2, message)
    assert list(tmp_path.iterdir()) == [source]


def test_replay_first_changes_requested_completion_includes_off_duty_but_not_later_merge() -> None:
    request = replace(
        replay_input(),
        model=FrozenReplayModel(
            "fifo-v0.1",
            "UTC",
            3 * 3600,
            first_change_probability=1,
            author_response_seconds=3600,
            coordination_seconds=2 * 3600,
        ),
        reviewer_duty=(
            ReplayDuty("reviewer", datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 2, 2, tzinfo=UTC)),
            ReplayDuty("reviewer", datetime(2026, 1, 4, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)),
        ),
    )
    # Two active hours Jan 2, one Jan 4: first changes-requested at Jan 4 01:00.
    # A one-hour response, three-hour second visit and two-hour coordination merge later.
    for row in replay_held_out(request).replay_replications:
        assert row.first_review_median_seconds == 176400.0
        assert row.first_review_completions == 1
        assert row.reviewed_within_48_hours_successes == 0
        assert row.merged_within_7_days_successes == 1


def test_elapsed_delay_benchmark_has_no_capacity_queue_and_preserves_non_completion_categories() -> None:
    request = replace(
        replay_input(),
        validation_interval_end=datetime(2026, 1, 20, tzinfo=UTC),
        arrivals=tuple(
            ReplayArrival(f"pr-{index}", f"author-{index}", WorkOrigin.HUMAN, datetime(2026, 1, 2, tzinfo=UTC))
            for index in range(3)
        ),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 8, tzinfo=UTC),
                10.0,
                "closed_without_merge",
                20.0,
            ),
            ElapsedDelayObservation(
                datetime(2025, 10, 8, tzinfo=UTC),
                datetime(2025, 10, 15, tzinfo=UTC),
                None,
                "not_completed",
                None,
            ),
        ),
        root_seed=11,
        replications=4,
    )

    benchmark = replay_elapsed_delay_benchmark(request)

    assert benchmark.capacity_queue is False
    assert benchmark.label == "descriptive_reference_not_intervention_model"
    assert all(row.outcomes.first_review_median_seconds in (10.0, None) for row in benchmark.replications)
    assert all(row.outcomes.first_review_completions <= 3 for row in benchmark.replications)
    assert (
        sum(
            row.completion_categories.closed_without_merge + row.completion_categories.not_completed
            for row in benchmark.replications
        )
        == 12
    )
    assert all(row.completion_categories.merged == 0 for row in benchmark.replications)


def test_elapsed_delay_benchmark_uses_the_mechanistic_horizon_boundaries_and_local_weeks() -> None:
    request = replace(
        replay_input(),
        arrivals=(
            ReplayArrival("seven-day-boundary", "a", WorkOrigin.HUMAN, datetime(2026, 1, 25, tzinfo=UTC)),
            ReplayArrival("48-hour-boundary", "b", WorkOrigin.HUMAN, datetime(2026, 1, 30, tzinfo=UTC)),
        ),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 8, tzinfo=UTC),
                48 * 3600.0,
                "merged",
                7 * 86400.0,
            ),
        ),
        replications=1,
    )

    benchmark = replay_elapsed_delay_benchmark(request)

    assert benchmark.replications[0] == DelayBenchmarkReplication(
        ReplayOutcomes(1, 2, 0, 1, 48 * 3600.0, 1, (0, 0, 0, 0, 0), 0),
        CompletionCategoryCounts(2, 0, 0),
    )


@pytest.mark.parametrize("event", ["review", "merge"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("interior_deadline", [False, True])
def test_benchmark_censors_half_open_completions_like_fifo_and_cli(
    event: str, offset: int, interior_deadline: bool, tmp_path: Path
) -> None:
    from typer.testing import CliRunner

    from merge_carlo.cli import app

    deadline = (2 if event == "review" else 7) * 86400
    delay = deadline + offset
    review_delay = delay if event == "review" else 1
    ready_at = datetime(2026, 1, 30 if event == "review" else 25, tzinfo=UTC)
    # Jan 30 / Jan 25 readiness: the SLA deadline is Feb 1. Extending
    # observation by a day puts that deadline strictly inside the window.
    request = replace(
        replay_input(),
        validation_interval_end=datetime(2026, 2, 2 if interior_deadline else 1, tzinfo=UTC),
        thresholds=ValidationThresholds(min_mature_pull_requests=1, min_replications=4),
        model=FrozenReplayModel("fifo-v0.1", "UTC", review_delay, coordination_seconds=delay - review_delay),
        arrivals=(ReplayArrival("p", "author", WorkOrigin.HUMAN, ready_at),),
        reviewer_duty=(ReplayDuty("reviewer", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 2, tzinfo=UTC)),),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 15, tzinfo=UTC),
                review_delay,
                "merged",
                delay,
            ),
        ),
    )
    in_window = interior_deadline or offset < 0
    review_visible = event == "merge" or in_window
    review_success = int(event == "merge" or (in_window and offset <= 0))
    merge_mature = int(event == "merge")
    merge_success = int(event == "merge" and in_window and offset <= 0)
    expected = ReplayOutcomes(
        review_success,
        1,
        merge_success,
        merge_mature,
        float(review_delay) if review_visible else None,
        int(review_visible),
        (0, 0, 0, 0, int(in_window)),
        0,
    )

    evidence = replay_held_out(request)

    assert evidence.replay_replications == (expected,) * 3
    assert tuple(row.outcomes for row in evidence.delay_benchmark.replications) == (expected,) * 3
    assert all(
        row.completion_categories == CompletionCategoryCounts(1, 0, 0) for row in evidence.delay_benchmark.replications
    )
    payload = TypeAdapter(ValidationInput).dump_python(request, mode="json")
    payload["schema_version"] = 1
    source = tmp_path / "input.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp_path / "out"
    result = CliRunner().invoke(app, ["--json", "validate", "--input", str(source), "--out", str(out), "--strict"])
    assert result.exit_code == 0, result.output
    persisted = json.loads((out / "validation.json").read_text())
    assert persisted["status"] == "insufficient_evidence"
    assert persisted["benchmark_label"] == "descriptive_reference_not_intervention_model"
    assert persisted["benchmark_capacity_queue"] is False
    assert (
        persisted["benchmark_completion_categories"]
        == [{"merged": 1, "closed_without_merge": 0, "not_completed": 0}] * 3
    )
    values = {
        "reviewed_within_48_hours_share": float(review_success),
        "merged_within_7_days_share": float(merge_success) if merge_mature else None,
        "first_review_median_seconds": float(review_delay) if review_visible else None,
        "weekly_merge_count": 0.0,
    }
    for comparison in persisted["benchmark_comparison"]:
        metric = comparison["metric"]
        assert comparison["elapsed_delay_benchmark"]["value"] == values[metric]
        gate = next(row for row in persisted["gates"] if row["metric"] == metric)
        assert gate["simulated"]["value"] == values[metric]
        if values[metric] is None:
            assert comparison["elapsed_delay_benchmark"]["reason"] is not None
            assert comparison["benchmark_absolute_error"] is None


def test_report_compares_mechanistic_and_elapsed_delay_descriptions_even_when_mechanistic_is_worse() -> None:
    request = replace(
        replay_input(),
        observed=ObservedOutcomes(1, 1, 1, 1, (100.0,), (1, 0, 0, 0, 0), 0),
        model=FrozenReplayModel("slow-fifo", "UTC", 10_000.0),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 8, tzinfo=UTC),
                100.0,
                "merged",
                200.0,
            ),
        ),
    )

    result = run_validation(replay_held_out(request))
    report = render_validation_report(result)

    review = next(row for row in result.benchmark_comparison if row.metric == "first_review_median_seconds")
    assert review.better_description == "elapsed_delay_benchmark"
    assert review.benchmark_absolute_error == 0
    assert review.mechanistic_absolute_error is not None and review.mechanistic_absolute_error > 0
    assert "Elapsed-delay resampling benchmark" in report
    assert "descriptive reference, not an intervention model" in report
    assert "No capacity queue is added" in report
    assert "elapsed_delay_benchmark" in report


def test_benchmark_rejects_source_evidence_not_frozen_before_the_training_cutoff(tmp_path: Path) -> None:
    request = replace(
        replay_input(),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 12, 26, tzinfo=UTC),
                datetime(2026, 1, 2, tzinfo=UTC),
                None,
                "not_completed",
                None,
            ),
        ),
    )
    payload = TypeAdapter(ValidationInput).dump_python(request, mode="json")
    payload["schema_version"] = 1
    source = tmp_path / "leaking-evidence.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="benchmark observations must be frozen within the fitting interval"):
        load_validation_evidence(source)


def test_benchmark_rejects_source_records_without_seven_day_follow_up() -> None:
    request = replace(
        replay_input(),
        benchmark_observations=(
            ElapsedDelayObservation(
                datetime(2025, 10, 1, tzinfo=UTC),
                datetime(2025, 10, 2, tzinfo=UTC),
                None,
                "not_completed",
                None,
            ),
        ),
    )

    with pytest.raises(ValueError, match="benchmark observations require seven-day follow-up"):
        replay_held_out(request)


def test_elapsed_delay_observation_rejects_review_after_completion_but_accepts_equality() -> None:
    start = datetime(2025, 10, 1, tzinfo=UTC)
    observed_until = datetime(2025, 10, 8, tzinfo=UTC)

    with pytest.raises(ValueError, match="first review cannot occur after completion"):
        ElapsedDelayObservation(start, observed_until, 2.0, "merged", 1.0)

    assert ElapsedDelayObservation(start, observed_until, 1.0, "merged", 1.0).first_review_elapsed_seconds == 1.0


def test_pass_outputs_exact_values_cohorts_variability_and_cautions(tmp_path: Path) -> None:
    result = run_validation(evidence())

    assert result.status == "pass"
    reviewed = next(gate for gate in result.gates if gate.metric == "reviewed_within_48_hours_share")
    assert reviewed.observed.value == 0.75
    assert reviewed.observed.sample_size == 40
    assert reviewed.observed.low is not None and reviewed.observed.high is not None
    assert reviewed.simulated.value == 0.75
    assert reviewed.simulated.sample_size == 3
    assert reviewed.observed_cohort_size == 40
    assert reviewed.simulated_cohort_sizes == (40, 40, 40)
    assert (reviewed.simulated.low, reviewed.simulated.high) == pytest.approx((0.7275, 0.7725))
    assert reviewed.passed is True
    assert result.absolute_backlog_forecast_supported is True
    assert result.unsupported["policy_safety"].value is None

    report = render_validation_report(result)
    assert "held-out descriptive pass" in report
    assert "0.75 [0.7275, 0.7725]; n=3" in report
    assert "cohorts=40,40,40" in report
    assert "does not establish causal validation" in report
    assert "does not establish that auto-approval is safe" in report

    write_validation(result, tmp_path / "validation")
    payload = json.loads((tmp_path / "validation" / "validation.json").read_text())
    assert payload["gates"][0]["observed"]["sample_size"] > 0
    assert (tmp_path / "validation" / "report.md").read_text() == report


def test_failed_tolerance_and_material_initialization_discrepancy_fail_declared_gates() -> None:
    sample = evidence(reviewed=0.95, merged=0.85)
    replications = tuple(replace(row, initial_backlog=10) for row in sample.replay_replications)

    result = run_validation(replace(sample, replay_replications=replications))

    assert result.status == "fail"
    failed = {gate.metric for gate in result.gates if gate.passed is False}
    assert failed == {
        "reviewed_within_48_hours_share",
        "merged_within_7_days_share",
        "initialization_backlog",
    }
    assert result.initialization_discrepancy.value == 6.0
    assert result.absolute_backlog_forecast_supported is False
    assert "Absolute backlog forecasting: not supported" in render_validation_report(result)


def test_failed_mechanistic_fit_exposes_structural_limits_without_causal_claims() -> None:
    sample = evidence(reviewed=0.95, merged=0.85)
    result = run_validation(
        replace(
            sample, replay_replications=tuple(replace(row, initial_backlog=10) for row in sample.replay_replications)
        )
    )

    report = render_validation_report(result)

    assert "## Fit diagnostics" in report
    assert "Protocol: `held_out`" in report
    assert "Evidence flags: none" in report
    assert "| reviewed_within_48_hours_share | 0.95" in report
    assert "| merged_within_7_days_share | 0.85" in report
    assert "### Benchmark comparison" in report
    assert "### Initialization discrepancy" in report
    assert "Observed: 4 [4, 4]; n=1" in report
    assert "simulated: 10 [10, 10]; n=3" in report
    for limitation in (
        "multiple required approvals",
        "reviewer routing",
        "merge queues, which a scenario can add; never part of the validation replay",
        "full branch protection",
    ):
        assert limitation in report
    assert "structural-fit limitations to investigate, not measured causes" in report
    assert "does not establish causal validation, productivity, safety, defect, or policy conclusions" in report


def test_small_mature_cohort_is_insufficient_evidence_not_fail() -> None:
    result = run_validation(evidence(observed_count=10))

    assert result.status == "insufficient_evidence"
    assert result.evidence_flags == ("too_few_mature_pull_requests",)
    assert all(gate.passed is None for gate in result.gates)
    assert "insufficient_evidence" in render_validation_report(result)


def test_undefined_simulated_completion_metric_is_insufficient_evidence() -> None:
    sample = evidence()
    replications = tuple(
        replace(row, first_review_median_seconds=None, first_review_completions=0) for row in sample.replay_replications
    )

    result = run_validation(replace(sample, replay_replications=replications))

    assert result.status == "insufficient_evidence"
    assert "no_simulated_first_review_completions" in result.evidence_flags
    assert all(gate.passed is None for gate in result.gates)


def test_one_defined_completion_replication_is_insufficient_evidence() -> None:
    sample = evidence()
    replications = tuple(
        row if index == 0 else replace(row, first_review_median_seconds=None, first_review_completions=0)
        for index, row in enumerate(sample.replay_replications)
    )

    result = run_validation(replace(sample, replay_replications=replications))

    assert result.status == "insufficient_evidence"
    assert "too_few_defined_first_review_replications" in result.evidence_flags


def test_empty_observed_completion_cohort_is_insufficient_evidence() -> None:
    sample = evidence()
    observed = replace(sample.observed, first_review_elapsed_seconds=())

    result = run_validation(replace(sample, observed=observed))

    assert result.status == "insufficient_evidence"
    assert "no_observed_first_review_completions" in result.evidence_flags


def test_distinct_horizon_cohorts_and_skewed_weekly_counts_use_declared_denominators() -> None:
    sample = evidence()
    observed = replace(
        sample.observed,
        reviewed_within_48_hours_successes=30,
        reviewed_mature_pull_requests=40,
        merged_within_7_days_successes=15,
        merged_mature_pull_requests=30,
        weekly_merge_counts=(0, 0, 100),
    )
    replications = tuple(replace(row, weekly_merge_counts=(0, 0, 100)) for row in sample.replay_replications)

    result = run_validation(replace(sample, observed=observed, replay_replications=replications))

    reviewed, merged, _, weekly, _ = result.gates
    assert reviewed.observed.value == 0.75
    assert merged.observed.value == 0.5
    assert (reviewed.observed_cohort_size, merged.observed_cohort_size) == (40, 30)
    assert weekly.absolute_error == 0


def test_overlap_is_rejected_unless_explicitly_in_sample() -> None:
    sample = evidence()
    overlapping = replace(sample, validation_interval_start=datetime(2025, 12, 15, tzinfo=UTC))

    with pytest.raises(ValueError, match="overlaps parameter fitting"):
        run_validation(overlapping)

    diagnostic = run_validation(replace(overlapping, in_sample_diagnostic=True))
    assert diagnostic.protocol == "in_sample_diagnostic"
    report = render_validation_report(diagnostic)
    assert "status: `in-sample diagnostic pass`" in report
    assert "not held-out evidence" in report
    assert "same validation arrivals" in report
    assert "same held-out arrivals" not in report


def test_fit_diagnostics_preserves_persisted_initialization_discrepancy_without_gate() -> None:
    result = run_validation(evidence()).model_copy(
        update={
            "gates": (),
            "initialization_discrepancy": Estimate(value=6, low=6, high=6, sample_size=1),
            "absolute_backlog_forecast_supported": False,
        }
    )

    report = render_validation_report(result)

    assert "Persisted discrepancy: 6 [6, 6]; n=1" in report
    assert "No initialization discrepancy is available" not in report


def test_validation_result_requires_all_structural_fit_limitations() -> None:
    payload = run_validation(evidence()).model_dump(mode="json")
    payload["structural_fit_limitations"] = ["reviewer_routing"]

    with pytest.raises(ValueError, match="must list exactly the supported v0.1 structural-fit limitations"):
        ValidationResult.model_validate(payload)

    payload.pop("structural_fit_limitations")
    with pytest.raises(ValueError, match="structural_fit_limitations"):
        ValidationResult.model_validate(payload)


def test_versioned_input_rejects_unknown_keys(tmp_path: Path) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    payload.update(schema_version=1, unexpected="ignored would weaken the evidence contract")
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid validation evidence"):
        load_validation_evidence(source)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("thresholds", "min_replications"), "3"),
        (("observed", "reviewed_mature_pull_requests"), "40"),
        (("replications",), "3"),
        (("in_sample_diagnostic",), "false"),
        (("validation_interval_start",), 1_767_225_600),
        # The same instants as in the valid evidence, as seconds since 1970.
        (("fitting_interval_start",), "1759276800"),
        (("training_cutoff",), "1767225600"),
        (("validation_interval_start",), "1767225600"),
        (("validation_interval_end",), "1769904000"),
        (("arrivals", 0, "ready_at"), "1767312000"),
        (("benchmark_observations", 0, "ready_at"), "1759276800"),
        (("benchmark_observations", 0, "observed_until"), "1759881600"),
        (("reviewer_duty", 0, "start"), "1767225600"),
        (("reviewer_duty", 0, "end"), "1769904000"),
    ],
)
def test_versioned_input_rejects_scalar_type_coercion(
    tmp_path: Path, path: tuple[str | int, ...], value: object
) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    payload["schema_version"] = 1
    target: object = payload
    for part in path[:-1]:
        assert isinstance(target, (dict, list))
        target = target[part]  # type: ignore[index]
    assert isinstance(target, (dict, list))
    target[path[-1]] = value  # type: ignore[index]
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid validation evidence"):
        load_validation_evidence(source)


def test_report_escapes_untrusted_model_version() -> None:
    poison = "bad`\n# forged [link](https://example.com) |"
    result = run_validation(replace(evidence(), model_version=poison)).model_copy(
        update={"evidence_flags": (poison,), "benchmark_observations_content_hash": poison}
    )

    report = render_validation_report(result)

    assert "\n# forged" not in report
    assert "[link](" not in report
    assert "bad&#96;&#10;&#35; forged &#91;link&#93;&#40;https://example&#46;com&#41; &#124;" in report


def test_loader_replays_exact_arrivals_and_binds_model_and_arrival_content(tmp_path: Path) -> None:
    payload = TypeAdapter(ValidationInput).dump_python(replay_input(), mode="json")
    payload["schema_version"] = 1
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    replayed = load_validation_evidence(source)
    result = run_validation(replayed)

    assert replayed.replay_replications[0].reviewed_within_48_hours_successes == 1
    assert replayed.replay_replications[0].merged_within_7_days_successes == 1
    assert result.status == "pass"
    assert result.model_content_hash != result.replay_arrivals_content_hash
    assert result.model_content_hash in render_validation_report(result)

    # Evidence written before effort distributions existed must keep its identity.
    assert replayed.model_content_hash == "9c528c9cbfa9a155efc7af5dcc7f881559c06c35874c183b25f8c8594aa93077"

    changed = replace(
        replay_input(),
        arrivals=(ReplayArrival("pr-1", "author", WorkOrigin.HUMAN, datetime(2026, 1, 3, microsecond=1, tzinfo=UTC)),),
    )
    changed_payload = TypeAdapter(ValidationInput).dump_python(changed, mode="json")
    changed_payload["schema_version"] = 1
    changed_source = tmp_path / "changed.json"
    changed_source.write_text(json.dumps(changed_payload), encoding="utf-8")
    assert load_validation_input(changed_source) == changed
    changed_replay = load_validation_evidence(changed_source)
    assert changed_replay.model_content_hash == replayed.model_content_hash
    assert changed_replay.replay_arrivals_content_hash != replayed.replay_arrivals_content_hash


def test_replay_rejects_content_that_differs_from_its_declared_hashes() -> None:
    request = replay_input()
    model_hash, arrivals_hash = replay_content_hashes(request.model, request.reviewer_duty, request.arrivals)
    bound = replace(
        request,
        model_content_hash=model_hash,
        replay_arrivals_content_hash=arrivals_hash,
        source_model_content_hash="d" * 64,
    )
    assert replay_held_out(bound).source_model_content_hash == "d" * 64
    for tampered in (
        replace(bound, model=replace(request.model, service_seconds=2.0)),
        replace(bound, reviewer_duty=(replace(request.reviewer_duty[0], reviewer_id="other"),)),
        replace(bound, arrivals=(replace(request.arrivals[0], origin=WorkOrigin.AI),)),
    ):
        with pytest.raises(ValueError, match="replay content does not match its declared hashes"):
            replay_held_out(tampered)
    with pytest.raises(ValueError, match="invalid source model content hash"):
        replay_held_out(replace(bound, source_model_content_hash="short"))


def test_declared_effort_is_sampled_per_arrival_and_replication() -> None:
    base = replay_input()
    arrivals = tuple(
        ReplayArrival(f"pr-{index}", "author", WorkOrigin.HUMAN, datetime(2026, 1, 2 + index, tzinfo=UTC))
        for index in range(3)
    )
    effort = EmpiricalDuration(kind="empirical", seconds=(60.0, 7200.0))
    request = replace(
        base, arrivals=arrivals, model=replace(base.model, service_seconds=None, review_effort=effort), replications=20
    )
    medians = [row.first_review_median_seconds for row in replay_held_out(request).replay_replications]
    # Arrivals a day apart never queue, so every median is one of the two declared efforts.
    assert set(medians) == {60.0, 7200.0}
    expected = ServiceDistribution("empirical", (60.0, 7200.0))
    assert medians == [
        sorted(expected.sample(base.root_seed, replication, row.pr_id) for row in arrivals)[1]
        for replication in range(20)
    ]
    for other, same in (
        (ConstantDuration(kind="constant", seconds=61.0), ServiceDistribution("constant", (61.0,))),
        (
            LognormalDuration(kind="lognormal", median_seconds=900.0, sigma=0.4),
            ServiceDistribution("lognormal", (900.0, 0.4)),
        ),
    ):
        single = replace(request, arrivals=arrivals[:1], model=replace(request.model, review_effort=other))
        median = replay_held_out(single).replay_replications[0].first_review_median_seconds
        assert median == pytest.approx(same.sample(base.root_seed, 0, "pr-0"))
    for service_seconds, review_effort in ((None, None), (1.0, effort)):
        with pytest.raises(ValueError, match="exactly one of service seconds and review effort"):
            replay_held_out(
                replace(
                    request,
                    model=replace(request.model, service_seconds=service_seconds, review_effort=review_effort),
                )
            )


@pytest.mark.parametrize(
    ("known", "unknown", "status", "supported", "flags"),
    [
        (4, 0, "pass", True, ()),
        (4, 2, "pass", True, ()),
        (4, 3, "insufficient_evidence", False, ("undetermined_initial_backlog",)),
        (7, 3, "fail", False, ()),
        (0, 8, "insufficient_evidence", False, ("undetermined_initial_backlog",)),
    ],
)
def test_unknown_open_work_cannot_support_a_backlog_forecast(
    known: int, unknown: int, status: str, supported: bool, flags: tuple[str, ...]
) -> None:
    """Simulated backlog is 4 with tolerance 2, so 6 is the last supported count."""
    base = evidence()
    observed = replace(base.observed, initial_backlog=known, initial_backlog_unknown=unknown)
    result = run_validation(replace(base, observed=observed))
    assert (result.status, result.absolute_backlog_forecast_supported, result.evidence_flags) == (
        status,
        supported,
        flags,
    )
    assert [gate.passed for gate in result.gates[:4]] == [True] * 4
    # A definite failure elsewhere is not hidden by the uncertain backlog.
    failed = run_validation(
        replace(
            evidence(reviewed=0.1),
            observed=replace(evidence(reviewed=0.1).observed, initial_backlog=known, initial_backlog_unknown=unknown),
        )
    )
    assert (failed.status, failed.evidence_flags) == ("fail", flags)
    assert (f"{unknown} more were open" in render_validation_report(result)) is (unknown > 0)


@pytest.mark.parametrize(("unknown", "flags"), [(10, ()), (11, ("excessive_unplaced_arrivals",))])
def test_a_mostly_unplaced_holdout_is_insufficient_evidence(unknown: int, flags: tuple[str, ...]) -> None:
    """Ten of fifty is the last tolerated share at the default maximum of one fifth."""
    base = replace(evidence(), replay_arrivals=40)
    result = run_validation(replace(base, observed=replace(base.observed, arrivals_unplaced=unknown)))
    assert result.evidence_flags == flags
    assert result.status == ("insufficient_evidence" if flags else "pass")
    assert f"{unknown} arrivals could not be replayed" in render_validation_report(result)


def test_replay_passes_the_frozen_contract_and_derives_fixed_horizon_outcomes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = replace(
        replay_input(),
        model=FrozenReplayModel(
            "fifo-v0.1",
            "UTC",
            17.0,
            verification_seconds=2.0,
            author_response_seconds=3.0,
            verification_failure_probability=0.1,
            first_change_probability=0.2,
            repeat_change_probability=0.3,
            max_review_visits=4,
            max_verification_attempts=5,
            coordination_seconds=6.0,
        ),
        arrivals=(
            ReplayArrival("pr-2", "author-2", WorkOrigin.AI, datetime(2026, 1, 30, tzinfo=UTC)),
            ReplayArrival("pr-1", "author-1", WorkOrigin.HUMAN, datetime(2026, 1, 1, tzinfo=UTC)),
        ),
        reviewer_duty=(
            ReplayDuty("z-reviewer", datetime(2026, 1, 8, tzinfo=UTC), datetime(2026, 1, 9, tzinfo=UTC)),
            ReplayDuty("a-reviewer", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)),
            ReplayDuty("z-reviewer", datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 3, tzinfo=UTC)),
        ),
        root_seed=0,
        replications=3,
    )
    span_seconds = 31 * 86400
    pulls = (
        PullRequest(
            "within-both",
            "author",
            WorkOrigin.HUMAN,
            0,
            state=PullRequestState.MERGED,
            first_review_at=1,
            first_review_completed_at=48 * 3600,
            terminal_at=7 * 86400,
            terminal_reason=TerminalReason.MERGED,
            review_visit_count=1,
            verification_count=1,
            verified_revision=1,
            approved_revision=1,
        ),
        PullRequest(
            "review-boundary",
            "author",
            WorkOrigin.AI,
            span_seconds - 48 * 3600,
            first_review_at=span_seconds - 48 * 3600,
            first_review_completed_at=span_seconds - 1,
            _last_transition_at=span_seconds - 1,
        ),
        PullRequest(
            "review-immature",
            "author",
            WorkOrigin.UNKNOWN,
            span_seconds - 48 * 3600 + 1,
        ),
        PullRequest(
            "merge-boundary",
            "author",
            WorkOrigin.NON_AI_AUTOMATION,
            span_seconds - 7 * 86400 - 1,
            state=PullRequestState.MERGED,
            first_review_at=span_seconds - 7 * 86400 + 10,
            first_review_completed_at=span_seconds - 7 * 86400 + 20,
            terminal_at=span_seconds - 1,
            terminal_reason=TerminalReason.MERGED,
            review_visit_count=1,
            verification_count=1,
            verified_revision=1,
            approved_revision=1,
        ),
        PullRequest(
            "merge-immature",
            "author",
            WorkOrigin.HUMAN,
            span_seconds - 7 * 86400 + 1,
        ),
    )
    calls: list[tuple[tuple[PullRequest, ...], tuple[Reviewer, ...], dict[str, object]]] = []

    def fake_run_fifo(
        proposals: tuple[PullRequest, ...], reviewers: tuple[Reviewer, ...], **kwargs: object
    ) -> FIFOResult:
        calls.append((proposals, reviewers, kwargs))
        return FIFOResult(pulls, (), (), (), engine_truncated=kwargs["replication"] == 0)

    monkeypatch.setattr("merge_carlo.validation.run_fifo", fake_run_fifo)

    replayed = replay_held_out(request)

    assert len(calls) == 3
    proposals, reviewers, options = calls[2]
    assert [(pull.pr_id, pull.author_id, pull.origin, pull.ready_at) for pull in proposals] == [
        ("pr-2", "author-2", WorkOrigin.AI, 29 * 86400.0),
        ("pr-1", "author-1", WorkOrigin.HUMAN, 0.0),
    ]
    assert [(reviewer.reviewer_id, [(d.start, d.end) for d in reviewer.duty]) for reviewer in reviewers] == [
        (
            "a-reviewer",
            [(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))],
        ),
        (
            "z-reviewer",
            [
                (datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 3, tzinfo=UTC)),
                (datetime(2026, 1, 8, tzinfo=UTC), datetime(2026, 1, 9, tzinfo=UTC)),
            ],
        ),
    ]
    span = options["span"]
    assert isinstance(span, UTCInterval)
    assert span.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert span.end == datetime(2026, 2, 1, tzinfo=UTC)
    assert options["service_seconds"] == 17.0
    assert options["loops"] == request.model.loops()
    assert options["coordination_seconds"] == 6.0
    assert options["root_seed"] == 0
    assert [call[2]["replication"] for call in calls] == [0, 1, 2]
    assert replayed.replay_replications == (
        ReplayOutcomes(3, 4, 2, 2, 172799.0, 3, (0, 1, 0, 0, 1), 0),
        ReplayOutcomes(3, 4, 2, 2, 172799.0, 3, (0, 1, 0, 0, 1), 0),
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda value: replace(value, model=FrozenReplayModel("", "UTC", 1.0)), "model version must be nonempty"),
        (lambda value: replace(value, dataset_content_hash="g" * 64), "invalid dataset content hash"),
        (lambda value: replace(value, root_seed=-1), "root seed must be a nonnegative integer"),
        (lambda value: replace(value, replications=0), "replications must be between one and 10000"),
        (lambda value: replace(value, replications=10_001), "replications must be between one and 10000"),
        (lambda value: replace(value, arrivals=()), "replay arrivals must be nonempty with unique identifiers"),
        (
            lambda value: replace(
                value,
                arrivals=(
                    ReplayArrival("pr-1", "a", WorkOrigin.HUMAN, datetime(2026, 1, 1, tzinfo=UTC)),
                    ReplayArrival("pr-1", "b", WorkOrigin.AI, datetime(2026, 1, 2, tzinfo=UTC)),
                ),
            ),
            "replay arrivals must be nonempty with unique identifiers",
        ),
        (
            lambda value: replace(
                value,
                arrivals=(ReplayArrival("pr-1", "a", WorkOrigin.HUMAN, datetime(2026, 2, 1, tzinfo=UTC)),),
            ),
            "replay arrivals must fall within the validation interval",
        ),
        (
            lambda value: replace(
                value,
                reviewer_duty=(ReplayDuty("reviewer", datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=UTC)),),
            ),
            "reviewer duty must be timezone aware",
        ),
    ],
)
def test_replay_rejects_invalid_frozen_inputs(
    change: Callable[[ValidationInput], ValidationInput], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        replay_held_out(change(replay_input()))


def test_replay_accepts_boundaries_and_normalizes_timezone() -> None:
    offset = timezone(timedelta(hours=5))
    request = replace(
        replay_input(),
        validation_interval_start=datetime(2026, 1, 1, 5, tzinfo=offset),
        validation_interval_end=datetime(2026, 2, 1, 5, tzinfo=offset),
        arrivals=(ReplayArrival("pr-1", "author", WorkOrigin.HUMAN, datetime(2026, 1, 1, 5, tzinfo=offset)),),
        root_seed=0,
        replications=1,
    )

    result = replay_held_out(request)

    assert len(result.replay_replications) == 1
    assert result.in_sample_diagnostic is False


def test_replay_normalizes_all_utc_boundaries_under_a_pinned_host_timezone(
    pin_host_timezone: Callable[[str], None],
) -> None:
    pin_host_timezone("Europe/Berlin")

    result = replay_held_out(replay_input())

    assert len(result.replay_replications) == 3


def test_report_is_the_complete_deterministic_evidence_record() -> None:
    result = run_validation(evidence())

    report = render_validation_report(result)

    assert (
        hashlib.sha256(report.encode()).hexdigest()
        == "bc85726f4767d7cb28abd7b99f2eb0297971fab15f967a1a5a9184e6b9a88edf"
    )


def test_write_validation_rejects_unsafe_destinations_and_replaces_empty_directory(tmp_path: Path) -> None:
    result = run_validation(evidence())
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep").write_text("existing", encoding="utf-8")
    plain_file = tmp_path / "plain-file"
    plain_file.write_text("existing", encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()
    symlink = tmp_path / "link"
    symlink.symlink_to(target, target_is_directory=True)

    for invalid in (occupied, plain_file, symlink):
        with pytest.raises(ValueError, match="output directory must be empty or absent"):
            write_validation(result, invalid)

    nested = tmp_path / "new" / "empty"
    nested.mkdir(parents=True)
    write_validation(result, nested)

    assert sorted(path.name for path in nested.iterdir()) == ["report.md", "validation.json"]

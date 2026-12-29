"""Chronological split, leakage and lineage of prepared held-out evidence."""

import json
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from merge_carlo.calibration import CalibrationCoverage, calibrate_model, load_assumptions, write_calibration
from merge_carlo.configuration import ScenarioConfig
from merge_carlo.experiment import load_model
from merge_carlo.features import IncompleteCollectionError, build_features
from merge_carlo.holdout import (
    PreparationRecord,
    prepare_holdout,
    read_assumptions,
    read_coverage,
    read_human_reviewers,
)
from merge_carlo.validation import EvidenceError, load_validation_evidence, load_validation_input, run_validation
from tests.unit.calibration_test import coverage

pytestmark = pytest.mark.unit

CUTOFF = "2026-02-02T00:00:00Z"
END = "2026-03-02T00:00:00Z"
OBSERVED = "2026-03-20T00:00:00Z"
type Row = dict[str, Any]


class Dataset:
    """A complete collection made once, after every interval ended."""

    def __init__(self, policy: str = "created_at_proxy") -> None:
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "manifest": {
                "repository_id": 17,
                "api_version": "2022-11-28",
                "analysis_start": "2026-01-05T00:00:00Z",
                "analysis_end": END,
            },
            "pull_requests": [],
            "reviews": [],
            "lifecycle_events": [],
            "ci_observations": [],
            "derived_features": [],
            "collection_status": [{"kind": "pull_requests", "pr_id": None, "status": "complete", "reason": None}],
        }
        self.policy = policy

    def pull(self, pr_id: int, created: str, *, origin: str = "unknown", **fields: object) -> Row:
        row: Row = {
            "id": pr_id,
            "number": pr_id,
            "state": "open",
            "created_at": created,
            "updated_at": created,
            "observed_at": OBSERVED,
            "closed_at": None,
            "merged_at": None,
            "draft": False,
            "user": {"id": f"author-{pr_id}", "type": "User"},
            "head": {"sha": "a" * 40},
            **fields,
        }
        self.data["pull_requests"].append(row)
        # What the collector stores from the final history; the split must not trust it.
        self.data["derived_features"].append(
            {
                "id": pr_id,
                "pr_id": pr_id,
                "ready_at": created,
                "readiness_basis": "supported_reconstruction",
                "readiness_policy": self.policy,
                "origin": origin,
                "origin_basis": "unmapped" if origin == "unknown" else "assumed",
                "fit_eligible": True,
                "fit_exclusion_reason": None,
                "basis": "derived",
            }
        )
        self.data["collection_status"] += [
            {"kind": kind, "pr_id": pr_id, "status": "complete", "reason": None}
            for kind in ("reviews", "lifecycle_events")
        ]
        return row

    def review(self, pr_id: int, at: str, state: str = "APPROVED", user: str = "human-1") -> None:
        self.data["reviews"].append(
            {
                "id": len(self.data["reviews"]) + 1,
                "pr_id": pr_id,
                "state": state,
                "submitted_at": at,
                "observed_at": OBSERVED,
                "user": {"id": user, "type": "User"},
            }
        )

    def event(self, pr_id: int, name: str, at: str, **fields: object) -> None:
        self.data["lifecycle_events"].append(
            {"id": len(self.data["lifecycle_events"]) + 1, "pr_id": pr_id, "event": name, "created_at": at, **fields}
        )

    def prepare(
        self,
        out: Path,
        *,
        cutoff: str = CUTOFF,
        timezone: str = "UTC",
        human_effort: Row | None = None,
        scenarios: Row | None = None,
    ) -> PreparationRecord:
        effort = {"kind": "constant", "seconds": 600}
        return prepare_holdout(
            self.data,
            dataset_content_hash="a" * 64,
            retrieved_at=datetime.fromisoformat(OBSERVED),
            cutoff=datetime.fromisoformat(cutoff),
            timezone=timezone,
            human_reviewers=frozenset({"human-1", "human-2", "author-10"}),
            assumptions=load_assumptions(
                {
                    "review_effort": {
                        **dict.fromkeys(("ai", "non_ai_automation", "unknown"), effort),
                        "human": human_effort or effort,
                    }
                }
            ),
            scenarios=ScenarioConfig.model_validate(scenarios or scenario()),
            out=out,
        )


def calibrate(value: Dataset, out: Path) -> None:
    """Calibrate the whole dataset through the Python API, with coverage of its final state."""
    rows = value.data["derived_features"]
    policy = rows[0]["readiness_policy"]
    features = build_features(
        value.data,
        dataset_content_hash="a" * 64,
        readiness_policy=policy,
        cutoff=datetime.fromisoformat(CUTOFF),
        timezone="UTC",
        outcome_horizon=timedelta(days=7),
        declared_human_reviewers=frozenset({"human-1"}),
    )
    coverage = CalibrationCoverage(
        dataset_content_hash="a" * 64,
        repository="example/repo",
        analysis_start=datetime.fromisoformat("2026-01-05T00:00:00Z"),
        analysis_end=datetime.fromisoformat(END),
        retrieved_at=datetime.fromisoformat(OBSERVED),
        collection_status={
            **dict.fromkeys(("pull_requests", "reviews", "lifecycle_events"), "complete"),
            "ci_observations": "not_requested",
        },
        readiness_policy=policy,
        readiness_basis_counts={
            name: sum(row["readiness_basis"] == name for row in rows)
            for name in ("observed_event", "supported_reconstruction", "created_at_proxy", "unknown")
        },
        origin_counts={
            name: sum(row["origin"] == name for row in rows) for name in ("human", "ai", "non_ai_automation", "unknown")
        },
        lifecycle_exclusion_counts={"reopened": len(rows)},
    )
    effort = {"kind": "constant", "seconds": 600}
    assumptions = load_assumptions(
        {"review_effort": dict.fromkeys(("human", "ai", "non_ai_automation", "unknown"), effort)}
    )
    write_calibration(calibrate_model(features, assumptions, coverage), out)


def scenario(*, absences: tuple[Row, ...] = (), timezone: str = "UTC") -> Row:
    windows = [{"name": "mon", "weekday": 0, "start": "09:00", "end": "17:00"}]
    return {
        "schema_version": 1,
        "execution": {
            "observation_start": "2026-02-02T00:00:00",
            "root_seed": 9,
            "replications": 2,
            "calendars": [{"name": "weekday", "timezone": timezone, "windows": windows, "absences": absences}],
            "reviewers": [{"name": "reviewer", "calendar": "weekday"}],
        },
        "scenarios": [],
    }


def dataset(policy: str = "created_at_proxy") -> Dataset:
    value = Dataset(policy)
    # Fitting interval [2026-01-05, 2026-02-02).
    value.pull(1, "2026-01-06T00:00:00Z", merged_at="2026-01-08T00:00:00Z", closed_at="2026-01-08T00:00:00Z")
    value.review(1, "2026-01-07T00:00:00Z")
    value.pull(2, "2026-01-12T00:00:00Z")
    value.pull(3, "2026-01-01T00:00:00Z")
    value.event(3, "ready_for_review", "2026-01-13T00:00:00Z")
    # Validation interval [2026-02-02, 2026-03-02).
    value.pull(10, "2026-02-03T00:00:00Z", merged_at="2026-02-06T00:00:00Z", closed_at="2026-02-06T00:00:00Z")
    value.event(10, "ready_for_review", "2026-02-03T00:00:00Z")
    value.review(10, "2026-02-04T00:00:00Z")
    return value


def evidence(out: Path) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((out / "replay-evidence.json").read_text()))


@pytest.mark.parametrize(("policy", "usable"), [("created_at_proxy", 3), ("strict", 1)])
def test_history_after_the_cutoff_cannot_change_the_fitted_model(tmp_path: Path, policy: str, usable: int) -> None:
    before = dataset(policy)
    before.prepare(tmp_path / "before")
    calibrate(before, tmp_path / "before/plain")

    after = deepcopy(before)
    pulls = {row["id"]: row for row in after.data["pull_requests"]}
    # The formerly untouched PR 2 gets every kind of later activity.
    pulls[2].update(merged_at="2026-02-05T00:00:00Z", closed_at="2026-02-05T00:00:00Z", draft=True)
    for pr_id in (1, 2, 3):
        pulls[pr_id].update(updated_at="2026-02-20T00:00:00Z", additions=500, head={"sha": "b" * 40})
        after.review(pr_id, "2026-02-03T00:00:00Z", "CHANGES_REQUESTED")
    after.data["reviews"][0]["state"] = "DISMISSED"
    after.event(1, "review_dismissed", CUTOFF, dismissed_review={"review_id": 1, "state": "approved"})
    after.review(2, CUTOFF)
    after.event(2, "ready_for_review", CUTOFF)
    after.event(3, "reopened", "2026-02-10T00:00:00Z")
    after.pull(11, CUTOFF, origin="ai", merged_at="2026-02-03T00:00:00Z")
    after.pull(12, "2026-02-09T00:00:00Z", user=None)
    # Closed before the interval, so only its later reopening made the collector keep it.
    for pr_id, ready in ((13, "2025-12-02"), (14, "2026-01-13")):
        after.pull(pr_id, "2025-12-01T00:00:00Z", origin="ai")
        after.review(pr_id, "2025-12-03T00:00:00Z")
        for name, at in (("ready_for_review", ready), ("closed", "2025-12-04"), ("reopened", "2026-02-10")):
            after.event(pr_id, name, f"{at}T00:00:00Z")
    # An earlier reopening, undone before the interval, does not explain why it was collected either.
    after.event(14, "reopened", "2025-12-05T00:00:00Z")
    after.event(14, "closed", "2025-12-06T00:00:00Z")
    # The store exports rows ordered by their final content, such as close time.
    after.data["pull_requests"].reverse()
    after.prepare(tmp_path / "after")
    calibrate(after, tmp_path / "after/plain")

    for bundle in ("model", "plain"):
        for name in ("model.json", "calibration.json", "model-card.md"):
            assert (tmp_path / "before" / bundle / name).read_bytes() == (
                tmp_path / "after" / bundle / name
            ).read_bytes()
    assert (
        evidence(tmp_path / "before")["benchmark_observations"]
        == evidence(tmp_path / "after")["benchmark_observations"]
    )
    calibration = json.loads((tmp_path / "before/model/calibration.json").read_text())
    assert calibration["usable_pull_requests"] == usable
    assert calibration["substantive_decisions"] == (1 if policy == "created_at_proxy" else 0)
    # Neither counts nor bounds describe the holdout, which would move the evidence flags.
    assert sum(calibration["coverage"]["origin_counts"].values()) == 3
    assert calibration["coverage"]["readiness_basis_counts"]["supported_reconstruction"] == 0
    assert calibration["coverage"]["analysis_end"] == CUTOFF

    plain = json.loads((tmp_path / "before/plain/calibration.json").read_text())
    assert plain["usable_pull_requests"] == usable
    assert plain["substantive_decisions"] == (1 if policy == "created_at_proxy" else 0)
    assert plain["history_rebuilt_at_cutoff"] is True
    assert "rebuilt" in (tmp_path / "before/plain/model-card.md").read_text()
    unknown = 0 if policy == "created_at_proxy" else 2
    assert plain["coverage"]["readiness_basis_counts"] == {
        "observed_event": 1,
        "supported_reconstruction": 0,
        "created_at_proxy": 2 - unknown,
        "unknown": unknown,
    }
    assert plain["coverage"]["lifecycle_exclusion_counts"]["reopened"] == 0
    references = load_model(tmp_path / "before/plain/model.json").model.parameters[0].evidence_references
    assert "docs/feature-builder.md#datasets-collected-after-the-cutoff" in references


def test_replay_arrivals_hold_only_what_was_known_on_arrival(tmp_path: Path) -> None:
    before, after = dataset(), dataset()
    after.data["pull_requests"][-1].update(merged_at=None, closed_at=None, draft=True, updated_at=OBSERVED)
    after.event(10, "closed", "2026-02-05T00:00:00Z")
    after.event(10, "reopened", "2026-02-07T00:00:00Z")
    after.event(10, "converted_to_draft", "2026-02-08T00:00:00Z")
    after.event(10, "ready_for_review", "2026-02-09T00:00:00Z")
    after.pull(9, "2026-02-03T00:00:00Z")
    before.pull(9, "2026-02-03T00:00:00Z")
    before.data["pull_requests"].reverse()
    first = before.prepare(tmp_path / "before")
    second = after.prepare(tmp_path / "after")

    old, new = evidence(tmp_path / "before"), evidence(tmp_path / "after")
    assert old["arrivals"] == [
        {"pr_id": pr_id, "author_id": f"author-{pr_id}", "origin": "unknown", "ready_at": "2026-02-03T00:00:00Z"}
        for pr_id in ("9", "10")
    ]
    assert new["arrivals"] == old["arrivals"]
    assert first.replay_arrivals_content_hash == second.replay_arrivals_content_hash
    assert old["observed"]["merged_within_7_days_successes"] == 1
    assert new["observed"]["merged_within_7_days_successes"] == 0


def test_observed_outcomes_use_the_replay_population_and_horizons(tmp_path: Path) -> None:
    value = dataset()
    # First decision was dismissed later: its time counts, the later approval does not.
    value.pull(20, "2026-02-09T00:00:00Z", merged_at="2026-02-16T00:00:00Z")
    value.review(20, "2026-02-11T00:00:00Z", "DISMISSED")
    value.review(20, "2026-02-13T00:00:00Z")
    # Review one second past 48 hours; merge one second past seven days.
    value.pull(21, "2026-02-09T00:00:00Z", merged_at="2026-02-16T00:00:01Z")
    value.review(21, "2026-02-11T00:00:01Z")
    # Only an own, an undeclared, a dismissed comment-only and a post-merge review.
    value.pull(22, "2026-02-10T00:00:00Z", merged_at="2026-02-11T00:00:00Z", user={"id": "human-1", "type": "User"})
    value.review(22, "2026-02-10T01:00:00Z")
    value.review(22, "2026-02-10T02:00:00Z", user="bot")
    value.review(22, "2026-02-10T03:00:00Z", "DISMISSED", "human-2")
    comment = {"review_id": len(value.data["reviews"]), "state": "commented"}
    value.event(22, "review_dismissed", "2026-02-10T04:00:00Z", dismissed_review=comment)
    value.review(22, "2026-02-12T00:00:00Z", user="human-2")
    # Too late for either cohort; its merge falls on the excluded end.
    value.pull(23, "2026-02-28T00:00:01Z", merged_at=END)
    value.review(23, "2026-03-01T00:00:01Z")
    # Merged work that arrived earlier is backlog at the start, not a holdout merge.
    value.pull(24, "2025-12-01T00:00:00Z", merged_at="2026-02-04T00:00:00Z")
    # Closed at the cutoff and reopened later: not part of the initial backlog.
    value.pull(25, "2026-01-07T00:00:00Z")
    value.event(25, "closed", "2026-01-20T00:00:00Z")
    value.event(25, "reopened", "2026-02-20T00:00:00Z")
    value.review(25, "2026-01-08T00:00:00Z", "DISMISSED")
    comment = {"review_id": len(value.data["reviews"]), "state": "commented"}
    value.event(25, "review_dismissed", "2026-02-20T00:00:00Z", dismissed_review=comment)
    value.prepare(tmp_path / "out")

    data = evidence(tmp_path / "out")
    day = 86400.0
    assert {row["pr_id"] for row in data["arrivals"]} == {"10", "20", "21", "22", "23"}
    assert data["observed"] == {
        "reviewed_within_48_hours_successes": 2,
        "reviewed_mature_pull_requests": 4,
        "merged_within_7_days_successes": 3,
        "merged_mature_pull_requests": 4,
        "first_review_elapsed_seconds": [day, 2 * day, 2 * day + 1, day],
        "weekly_merge_counts": [1, 1, 2, 0],
        "initial_backlog": 3,
        "initial_backlog_unknown": 0,
        "arrivals_unplaced": 0,
    }
    # PR 24 arrived before the fitting interval; PR 25 was closed at the cutoff.
    assert [
        (row["ready_at"], row["completion_category"], row["first_review_elapsed_seconds"])
        for row in data["benchmark_observations"]
    ] == [
        ("2026-01-06T00:00:00Z", "merged", day),
        ("2026-01-12T00:00:00Z", "not_completed", None),
        ("2026-01-13T00:00:00Z", "not_completed", None),
        ("2026-01-07T00:00:00Z", "closed_without_merge", None),
    ]


def test_evidence_binds_split_model_and_inputs_and_stays_held_out(tmp_path: Path) -> None:
    record = dataset().prepare(tmp_path / "out")
    data = evidence(tmp_path / "out")
    assert data["in_sample_diagnostic"] is False
    assert (data["fitting_interval_start"], data["training_cutoff"]) == ("2026-01-05T00:00:00Z", CUTOFF)
    assert (data["validation_interval_start"], data["validation_interval_end"]) == (CUTOFF, END)
    assert (data["root_seed"], data["replications"]) == (9, 2)
    assert [row["start"] for row in data["reviewer_duty"]] == [f"2026-02-{day:02}T09:00:00Z" for day in (2, 9, 16, 23)]
    result = run_validation(load_validation_evidence(tmp_path / "out/replay-evidence.json"))
    assert result.protocol == "held_out"
    assert result.dataset_content_hash == record.dataset_content_hash == "a" * 64
    assert result.model_content_hash == record.replay_model_content_hash
    assert result.replay_arrivals_content_hash == record.replay_arrivals_content_hash
    assert result.source_model_content_hash == record.source_model_content_hash
    # Declared, so that validate can reject later edits.
    assert data["model_content_hash"] == record.replay_model_content_hash
    assert data["replay_arrivals_content_hash"] == record.replay_arrivals_content_hash


def test_population_exclusions_and_reviews_before_readiness(tmp_path: Path) -> None:
    value = dataset()
    value.pull(70, "2026-02-04T00:00:00Z")
    value.review(70, "2026-02-05T00:00:00Z")
    value.pull(71, "2026-02-04T00:00:00Z", closed_at="2026-02-05T00:00:00Z")
    for pr_id in (70, 71):
        value.event(pr_id, "ready_for_review", "2026-02-06T00:00:00Z")
    value.pull(72, "2026-02-04T00:00:00Z", user=None)
    record = value.prepare(tmp_path / "out").validation
    assert (record.included, record.missing_author, record.completed_before_readiness) == (2, 1, 1)
    observed = evidence(tmp_path / "out")["observed"]
    assert observed["first_review_elapsed_seconds"] == [86400.0]
    assert observed["arrivals_unplaced"] == 1


def test_weekly_merges_use_the_model_timezone(tmp_path: Path) -> None:
    value = dataset()
    value.pull(80, "2026-02-04T00:00:00Z", merged_at="2026-02-08T23:30:00Z")
    value.prepare(tmp_path / "out", timezone="Europe/Berlin")
    data = evidence(tmp_path / "out")
    assert data["model"]["timezone"] == "Europe/Berlin"
    assert data["observed"]["weekly_merge_counts"][:2] == [1, 1]


def test_unknown_readiness_and_origin_are_counted_not_guessed(tmp_path: Path) -> None:
    value = dataset("strict")
    value.pull(30, "2026-02-04T00:00:00Z", origin="ai")
    value.event(30, "ready_for_review", "2026-02-05T00:00:00Z")
    value.pull(31, "2026-02-04T00:00:00Z")
    record = value.prepare(tmp_path / "out")
    assert [row["pr_id"] for row in evidence(tmp_path / "out")["arrivals"]] == ["10", "30"]
    assert record.validation.included == 2
    assert record.validation.unknown_readiness == 1
    assert record.validation.origin_counts == {"human": 0, "ai": 1, "non_ai_automation": 0, "unknown": 2}
    assert record.fitting.unknown_readiness == 2
    assert evidence(tmp_path / "out")["observed"]["arrivals_unplaced"] == 1


@pytest.mark.parametrize(
    ("change", "cutoff", "message"),
    [
        ({}, "2026-02-25T00:00:00Z", "no held-out arrival has seven-day follow-up"),
        ({}, "2026-01-12T00:00:00Z", "no fitting arrival has seven-day follow-up"),
        ({"observed_at": "2026-03-01T23:59:59Z"}, CUTOFF, "collected before the validation interval ended"),
        # Requested before the end, so a merge before the end can be missing although the list arrived after it.
        (
            {"observed_at": "2026-03-01T23:59:59Z", "fetched_at": "2026-03-02T00:01:00Z"},
            CUTOFF,
            "collected before the validation interval ended",
        ),
        ({"observed_at": None}, CUTOFF, "collected before the validation interval ended"),
        ({}, "2026-01-05T00:00:00Z", "cutoff must fall inside the analysis interval"),
        ({}, END, "cutoff must fall inside the analysis interval"),
        ({}, "2026-02-02T00:00:00", "cutoff must be timezone aware"),
    ],
)
def test_unsupported_splits_write_nothing(tmp_path: Path, change: Row, cutoff: str, message: str) -> None:
    value = dataset()
    value.data["pull_requests"][0].update(change)
    with pytest.raises(ValueError, match=message):
        value.prepare(tmp_path / "out", cutoff=cutoff)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("policy", "counts"),
    [
        ("created_at_proxy", "3 in the rebuilt history; lifecycle exclusions: reopened 3"),
        # Nothing has a ready time either, so the delay benchmark is empty too; that is only a consequence.
        ("strict", "2 in the rebuilt history; lifecycle exclusions: unknown_readiness 2"),
    ],
)
def test_no_usable_training_pull_request_is_refused_with_the_counts_of_its_interval(
    tmp_path: Path, policy: str, counts: str
) -> None:
    value = dataset(policy)
    # Usable for plain calibration under the proxy, but ready before the fitting interval.
    value.pull(4, "2026-01-02T00:00:00Z")
    if policy == "strict":
        value.data["lifecycle_events"].clear()
    else:
        for pr_id, month in ((1, "01"), (2, "01"), (3, "01"), (10, "02")):
            value.event(pr_id, "closed", f"2026-{month}-14T00:00:00Z")
            value.event(pr_id, "reopened", f"2026-{month}-15T00:00:00Z")
    message = f"fitting interval holds no usable pull request.*{policy} readiness policy \\({counts}\\)$"

    with pytest.raises(ValueError, match=message):
        value.prepare(tmp_path / "out")
    assert list(tmp_path.iterdir()) == []
    (tmp_path / "out").mkdir()
    with pytest.raises(ValueError, match=message):
        value.prepare(tmp_path / "out")
    assert list(tmp_path.rglob("*")) == [tmp_path / "out"]


@pytest.mark.parametrize(("reopened", "known"), [("2026-02-01T23:59:59Z", 1), (CUTOFF, 0), ("2026-02-02T00:00:01Z", 0)])
def test_work_that_only_a_later_reopening_brought_in_is_not_fitted(tmp_path: Path, reopened: str, known: int) -> None:
    value = dataset()
    value.pull(4, "2025-12-01T00:00:00Z", origin="ai")
    # Closed before the analysis start and marked ready while closed.
    for name, at in (("closed", "2025-12-04T00:00:00Z"), ("ready_for_review", "2026-01-13T00:00:00Z")):
        value.event(4, name, at)
    value.event(4, "reopened", reopened)
    # Closed exactly at the analysis start, so it was collected without any reopening.
    value.pull(5, "2025-12-01T00:00:00Z", closed_at="2026-01-05T00:00:00Z")
    value.event(5, "ready_for_review", "2026-01-13T00:00:00Z")
    record = value.prepare(tmp_path / "out")

    calibration = json.loads((tmp_path / "out/model/calibration.json").read_text())
    assert calibration["usable_pull_requests"] == 4
    assert calibration["coverage"]["lifecycle_exclusion_counts"]["reopened"] == known
    assert calibration["coverage"]["origin_counts"]["ai"] == record.fitting.origin_counts["ai"] == known
    data = evidence(tmp_path / "out")
    assert data["observed"]["initial_backlog"] == 2 + known
    assert [row["pr_id"] for row in data["arrivals"]] == ["10"]
    assert record.validation.already_fitted == 0

    # Beside work that is not usable either, but still fills the delay benchmark.
    for pr_id in (1, 2, 3, 5):
        value.event(pr_id, "reopened", "2026-01-15T00:00:00Z")
    counts = f"\\({4 + known} in the rebuilt history; lifecycle exclusions: reopened {4 + known}\\)$"
    with pytest.raises(ValueError, match=counts):
        value.prepare(tmp_path / "refused")
    assert not (tmp_path / "refused").exists()


@pytest.mark.parametrize(("reopened", "known"), [("2026-03-01T23:59:59Z", 1), (END, 0)])
def test_work_reopened_only_after_the_validation_interval_is_not_counted(
    tmp_path: Path, reopened: str, known: int
) -> None:
    value = dataset()
    value.pull(60, "2025-12-01T00:00:00Z")
    value.pull(61, "2025-12-01T00:00:00Z", user=None)
    for pr_id in (60, 61):
        for name, at in (("closed", "2025-12-04T00:00:00Z"), ("ready_for_review", "2026-02-10T00:00:00Z")):
            value.event(pr_id, name, at)
        value.event(pr_id, "reopened", reopened)
    record = value.prepare(tmp_path / "out").validation
    assert (record.included, record.missing_author, record.completed_before_readiness) == (1 + known, known, 0)
    assert evidence(tmp_path / "out")["observed"]["arrivals_unplaced"] == known


def test_duty_outside_the_validation_interval_is_not_checked(tmp_path: Path) -> None:
    # The skipped time is after the held-out interval, in the run that only simulate starts.
    scenarios = scenario()
    execution = scenarios["execution"]
    (calendar,) = execution["calendars"]
    execution["observation_start"] = "2026-03-30T00:00:00"
    calendar["timezone"] = "Europe/Berlin"
    calendar["windows"] = [{"name": "early", "weekday": 6, "start": "02:30:00", "end": "05:00:00"}]
    dataset().prepare(tmp_path / "out", scenarios=scenarios)
    assert evidence(tmp_path / "out")


def test_deployments_after_the_cutoff_cannot_change_the_calibrated_pipeline(tmp_path: Path) -> None:
    def deploy(value: Dataset, number: int, start: str, end: str, state: str = "success") -> None:
        place = {"code": "1" * 64, "production": True}
        row = {"id": number, "environment": place, "created_at": start, "observed_at": OBSERVED}
        value.data["deployments"].append(
            {**row, "sha": f"{number:040}", "task": "2" * 64, "repeat": "none", "statuses": "complete"}
        )
        value.data["deployment_statuses"] += [
            {**row, "id": 2 * number + offset, "deployment_id": number, "state": name, "created_at": at}
            for offset, (name, at) in enumerate((("in_progress", start), (state, end)))
        ]

    before = dataset()
    before.data |= {"deployments": [], "deployment_statuses": [], "trunk_updates": []}
    before.data["collection_status"] += [
        {"kind": kind, "pr_id": None, "status": "complete", "reason": None}
        for kind in ("deployments", "deployment_statuses", "trunk_updates")
    ]
    for number in range(20):
        deploy(before, number, "2026-01-20T10:00:00Z", f"2026-01-20T10:{number + 1:02}:00Z")
    after = deepcopy(before)
    # One runs at the cutoff, and its result and all of the others come later.
    deploy(before, 20, "2026-02-01T23:00:00Z", "2026-02-20T00:00:00Z", "in_progress")
    deploy(after, 20, "2026-02-01T23:00:00Z", CUTOFF, "failure")
    deploy(after, 21, CUTOFF, "2026-02-02T09:00:00Z")
    after.data["deployments"][-1].update(environment={"code": "3" * 64, "production": True}, repeat="rollback")
    for name, value in (("before", before), ("after", after)):
        value.prepare(tmp_path / name)
    bundles = [(tmp_path / name / "model/model.json").read_bytes() for name in ("before", "after")]
    assert bundles[0] == bundles[1]
    model = load_model(tmp_path / "after/model/model.json").model
    (duration,) = [row for row in model.parameters if row.name == "pipeline.duration_seconds"]
    assert duration.value_specification["seconds"] == [60.0 * (number + 1) for number in range(20)]
    assert model.pipeline is not None
    assert (model.pipeline.deployment_status, model.pipeline.attempts["unfinished"]) == ("complete", 1)


PIPELINE = {"increment_failure_probability": 0, "flake_probability": 0, "max_run_attempts": 1, "fix_forward_seconds": 0}
SUNDAYS = {"timezone": "Europe/Berlin", "times": [{"weekday": 6, "at": "02:30:00"}]}
SCHEDULED = {**PIPELINE, "trigger": "scheduled", "duration_seconds": [60], "calendar": SUNDAYS}
SKIPPED = {"start": "2026-03-29T02:30:00", "end": "2026-03-30T00:00:00"}
REPEATED = {"start": "2026-10-25T02:30:00", "end": "2026-10-26T00:00:00"}
DAY_OFF = {"start": "2026-02-03T00:00:00", "end": "2026-02-04T00:00:00"}
CALENDAR = {"name": "weekday", "timezone": "Europe/Berlin", "windows": []}


@pytest.mark.parametrize(
    ("start", "ignored"),
    [
        ("2026-02-02", {"pipeline": {**PIPELINE, "trigger": "per_integration", "duration_seconds": "calibrated"}}),
        ("2026-03-30", {"pipeline": SCHEDULED}),
        ("2026-10-26", {"pipeline": SCHEDULED}),
        ("2026-03-30", {"calendars": [{**CALENDAR, "absences": [SKIPPED]}]}),
        ("2026-10-26", {"calendars": [{**CALENDAR, "absences": [REPEATED]}]}),
    ],
)
def test_what_only_simulate_reads_neither_stops_nor_changes_the_preparation(
    tmp_path: Path, start: str, ignored: Row
) -> None:
    integration = {
        **{"policy": "short_lived_pull_request", "packaging": {"rule": "one_increment_per_batch"}},
        **{"gate": "direct_verification", "review": "blocking_review"},
    }
    entry = {"name": "observed", "integration": integration}
    scenarios = scenario()
    scenarios["execution"]["observation_start"] = f"{start}T00:00:00"
    dataset().prepare(tmp_path / "without", scenarios={**scenarios, "scenarios": [entry]})
    dataset().prepare(tmp_path / "with", scenarios={**scenarios, "scenarios": [{**entry, **ignored}]})
    for name in ("replay-evidence.json", "preparation.json"):
        assert (tmp_path / "with" / name).read_bytes() == (tmp_path / "without" / name).read_bytes()


@pytest.mark.parametrize(
    ("scenarios", "message"),
    [
        # Fails only after the model was staged.
        (scenario(absences=({"start": "2026-02-02T00:00:00", "end": "2026-03-02T00:00:00"},)), "no reviewer duty"),
        # Without execution duty, simulate would borrow an intervention's calendar.
        (
            {
                "schema_version": 1,
                "scenarios": [{"name": "less-duty", "calendars": scenario()["execution"]["calendars"]}],
            },
            "must declare calendars and reviewers",
        ),
        # Held-out validation uses these calendars, so it checks every absence in them.
        (
            scenario(absences=(REPEATED,), timezone="Europe/Berlin"),
            "duty calendar 'weekday': ambiguous local boundary 2026-10-25T02:30:00",
        ),
        (
            {
                **scenario(),
                "scenarios": [{"name": "typo", "calendars": [{"name": "weekdays", "timezone": "UTC", "windows": []}]}],
            },
            "scenario 'typo': calendar 'weekdays' is not declared by execution",
        ),
        (
            {**scenario(), "scenarios": [{"name": "typo", "absences": [{"reviewer": "other", "absences": [DAY_OFF]}]}]},
            "scenario 'typo': absence reviewer 'other' is not declared by execution",
        ),
    ],
)
def test_unusable_duty_writes_nothing(tmp_path: Path, scenarios: Row, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        dataset().prepare(tmp_path / "out", scenarios=scenarios)
    assert list(tmp_path.iterdir()) == []


def test_evidence_is_written_only_if_validate_can_read_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out"
    dataset().prepare(out)
    written = (out / "replay-evidence.json").read_bytes()
    size = len(written)

    def allow(limit: int) -> None:
        for module in ("holdout", "validation"):
            monkeypatch.setattr(f"merge_carlo.{module}.MAX_JSON_BYTES", limit)

    allow(size)
    dataset().prepare(tmp_path / "full")
    assert (tmp_path / "full/replay-evidence.json").read_bytes() == written

    allow(size - 1)
    with pytest.raises(EvidenceError, match="^validation evidence exceeds 16 MiB$"):
        load_validation_input(out / "replay-evidence.json")
    with pytest.raises(ValueError) as refused:
        dataset().prepare(tmp_path / "large")
    assert str(refused.value) == (
        f"the evidence would hold {size:,} bytes, but validate reads at most {size - 1:,}; collect a shorter interval"
    )
    assert {path.name for path in tmp_path.iterdir()} == {"out", "full"}


@pytest.mark.parametrize("text", ['"abc"', "[1]", '[""]', "[NaN]"])
def test_reviewer_roster_must_be_an_array_of_identifiers(tmp_path: Path, text: str) -> None:
    (tmp_path / "roster.json").write_text(text)
    with pytest.raises(ValueError, match="human reviewers must be a JSON array of nonempty strings"):
        read_human_reviewers(tmp_path / "roster.json")


_REPEATED = "is set twice in one object; delete one"


@pytest.mark.parametrize(
    ("read", "text", "problem"),
    [
        (read_assumptions, '{"review_effort": {"human": 1, "ai": 2, "human": 3}}', f"the key human {_REPEATED}"),
        (read_assumptions, '[{"human": 1, "\\u0068uman": 1}]', f"the key human {_REPEATED}"),
        (read_assumptions, '{"sigma": 1, "sigma": 2}', f"the key sigma {_REPEATED}"),
        (read_coverage, '{"repository": "PRIVATE", "repository": "PRIVATE"}', f"the key repository {_REPEATED}"),
        (read_coverage, '{"created_at_proxy": 1, "created_at_proxy": 2}', f"the key created_at_proxy {_REPEATED}"),
        (read_coverage, '{"reopened": 1, "reopened": 2}', f"the key reopened {_REPEATED}"),
        (read_coverage, '{"ci_observations": 1, "ci_observations": 2}', f"the key ci_observations {_REPEATED}"),
        (read_coverage, '{"PRIVATE": 1, "PRIVATE": 1}', f"a key {_REPEATED}"),
        (read_human_reviewers, "[" * 200_000 + "]" * 200_000, "nested too deeply"),
        (read_human_reviewers, "9" * 5_000, "a whole number has too many digits"),
        (read_human_reviewers, '["PRIVATE"', "not valid JSON"),
        (read_human_reviewers, '"\xff"', "not valid JSON"),
        (read_human_reviewers, " " * 1_000_001, "larger than one megabyte"),
    ],
)
def test_json_inputs_say_what_is_wrong_without_repeating_the_file(
    tmp_path: Path, read: Callable[[Path], object], text: str, problem: str
) -> None:
    labels: dict[object, str] = {
        read_assumptions: "calibration assumptions",
        read_coverage: "calibration coverage",
        read_human_reviewers: "human reviewers",
    }
    path = tmp_path / "\x1b.json"
    path.write_text(text, encoding="latin-1")
    with pytest.raises(ValueError) as caught:
        read(path)
    assert str(caught.value) == f"invalid {labels[read]} \\x1b.json: {problem}"


@pytest.mark.parametrize("field", ["analysis_start", "analysis_end", "retrieved_at"])
def test_coverage_refuses_a_number_as_a_time_without_repeating_it(tmp_path: Path, field: str) -> None:
    path = tmp_path / "coverage.json"
    record = coverage()
    # `collect` stores the time of its last answer with fractional seconds.
    record = record.model_copy(update={"retrieved_at": record.retrieved_at + timedelta(microseconds=1)})
    valid = record.model_dump(mode="json")
    path.write_text(json.dumps(valid), encoding="utf-8")
    assert read_coverage(path) == record

    seconds = int(datetime.fromisoformat(valid[field]).timestamp())
    problem = "Value error, must be a date and time with an offset, such as 2026-01-31T00:00:00Z"
    for number in (seconds, str(seconds)):
        path.write_text(json.dumps({**valid, field: number}), encoding="utf-8")
        with pytest.raises(ValueError) as caught:
            read_coverage(path)
        assert str(caught.value) == f"invalid calibration coverage: {field}: {problem}"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_json_inputs_may_repeat_a_key_in_different_objects(tmp_path: Path, encoding: str) -> None:
    data = {
        "review_effort": dict.fromkeys(
            ("human", "ai", "non_ai_automation", "unknown"), {"kind": "constant", "seconds": 60}
        )
    }
    (tmp_path / "effort.json").write_text(json.dumps(data), encoding=encoding)
    assert read_assumptions(tmp_path / "effort.json") == load_assumptions(data)


@pytest.mark.parametrize(
    ("kind", "missing"), [("pull_requests", False), ("reviews", False), ("lifecycle_events", False), ("reviews", True)]
)
def test_incomplete_or_missing_source_collections_fail_closed(tmp_path: Path, kind: str, missing: bool) -> None:
    value = dataset()
    statuses = value.data["collection_status"]
    row = next(item for item in statuses if item["kind"] == kind)
    if missing:
        statuses.remove(row)
    else:
        row |= {"status": "partial", "reason": "permission"}
    with pytest.raises(
        IncompleteCollectionError, match="complete; .merge-carlo" if missing else "GitHub denied access"
    ):
        value.prepare(tmp_path / "out")
    assert list(tmp_path.iterdir()) == []


def test_missing_attribution_is_rejected(tmp_path: Path) -> None:
    value = dataset()
    value.data["derived_features"].pop()
    with pytest.raises(ValueError, match="one derived attribution per pull request"):
        value.prepare(tmp_path / "out")


def test_checks_collected_after_the_cutoff_are_unavailable_to_the_model_not_unrequested(tmp_path: Path) -> None:
    value = dataset()
    pr_id = value.data["pull_requests"][0]["id"]
    ci = {"kind": "ci_observations", "pr_id": pr_id, "status": "not_requested", "reason": None}
    # Merge-group checks were not asked for with the head checks and say nothing about them.
    value.data["collection_status"] += [ci, {**ci, "scope": "merge_group", "status": "complete"}]
    for collected, stated in (("not_requested", "not_requested"), ("complete", "unavailable")):
        ci["status"] = collected
        value.prepare(tmp_path / collected)
        card = (tmp_path / collected / "model/model-card.md").read_text(encoding="utf-8")
        assert f'"ci_observations": "{stated}"' in card


def test_a_later_draft_cycle_does_not_move_an_arrival(tmp_path: Path) -> None:
    value = dataset()
    value.pull(40, "2026-02-04T00:00:00Z", merged_at="2026-02-13T00:00:00Z")
    value.review(40, "2026-02-05T00:00:00Z", "CHANGES_REQUESTED")
    # Converting to draft first proves the pull request was not opened as one.
    value.event(40, "converted_to_draft", "2026-02-06T00:00:00Z")
    value.event(40, "ready_for_review", "2026-02-12T00:00:00Z")
    value.prepare(tmp_path / "out")
    data = evidence(tmp_path / "out")
    assert [(row["pr_id"], row["ready_at"]) for row in data["arrivals"]] == [
        ("10", "2026-02-03T00:00:00Z"),
        ("40", "2026-02-04T00:00:00Z"),
    ]
    assert data["observed"]["reviewed_within_48_hours_successes"] == 2
    assert data["observed"]["merged_within_7_days_successes"] == 1


def test_a_fitted_pull_request_is_never_also_a_held_out_arrival(tmp_path: Path) -> None:
    value = dataset()
    value.event(2, "ready_for_review", "2026-02-10T00:00:00Z")
    record = value.prepare(tmp_path / "out")
    data = evidence(tmp_path / "out")
    assert [row["pr_id"] for row in data["arrivals"]] == ["10"]
    assert len(data["benchmark_observations"]) == 3
    assert (record.validation.included, record.validation.already_fitted) == (1, 1)
    assert record.fitting.already_fitted == 0
    # Dropping its load must be able to withhold the verdict.
    assert data["observed"]["arrivals_unplaced"] == 1
    # It was still a draft at the cutoff, so it is not open review work either.
    assert data["observed"]["initial_backlog"] == 1


def test_open_work_with_unknown_readiness_or_author_is_reported_beside_the_backlog(tmp_path: Path) -> None:
    value = dataset("strict")
    value.pull(50, "2025-11-01T00:00:00Z")
    value.pull(51, "2025-11-01T00:00:00Z", closed_at="2026-01-10T00:00:00Z")
    value.pull(52, "2026-01-10T00:00:00Z", user=None)
    value.event(52, "ready_for_review", "2026-01-11T00:00:00Z")
    value.prepare(tmp_path / "out")
    observed = evidence(tmp_path / "out")["observed"]
    # PR 3 is known; PRs 2, 50 and 52 are open but cannot be placed.
    assert (observed["initial_backlog"], observed["initial_backlog_unknown"]) == (1, 3)


@pytest.mark.parametrize(
    ("events", "backlog"),
    [
        ((("closed", "2026-01-14"), ("reopened", "2026-01-15")), 2),
        ((("converted_to_draft", "2026-01-14"),), 1),
        ((("ready_for_review", "2026-01-14"), ("converted_to_draft", "2026-01-15")), 1),
        ((("converted_to_draft", "2026-01-14"), ("ready_for_review", "2026-01-15")), 2),
        # Opened as a draft: later history or the final state is the only evidence.
        ((), 1),
        ((("ready_for_review", "2026-03-10"),), 1),
        ((("converted_to_draft", "2026-03-10"),), 2),
    ],
)
def test_backlog_counts_work_open_for_review_at_the_cutoff(
    tmp_path: Path, events: tuple[tuple[str, str], ...], backlog: int
) -> None:
    value = dataset()
    value.data["pull_requests"][1]["draft"] = True
    for name, day in events:
        value.event(2, name, f"{day}T00:00:00Z")
    if events and events[-1][0] == "reopened":
        value.data["pull_requests"][1]["draft"] = False
    record = value.prepare(tmp_path / "out")
    assert evidence(tmp_path / "out")["observed"]["initial_backlog"] == backlog
    assert record.drafts_at_cutoff == 2 - backlog


def test_prepared_evidence_carries_the_whole_effort_distribution(tmp_path: Path) -> None:
    value = dataset()
    seconds = [600.0, 5 * 86400.0]
    value.prepare(tmp_path / "out", human_effort={"kind": "empirical", "seconds": seconds})
    data = evidence(tmp_path / "out")
    assert data["model"]["review_effort"] == {"kind": "empirical", "seconds": seconds}
    assert data["model"]["service_seconds"] is None


def test_zero_elapsed_delays_are_valid_history(tmp_path: Path) -> None:
    value = dataset()
    value.pull(60, "2026-01-08T00:00:00Z", merged_at="2026-01-08T00:00:00Z")
    value.review(60, "2026-01-08T00:00:00Z")
    value.prepare(tmp_path / "out")
    assert evidence(tmp_path / "out")["benchmark_observations"][-1]["completion_elapsed_seconds"] == 0


def test_comparisons_in_the_scenario_file_are_ignored(tmp_path: Path) -> None:
    side = {"assumption": "declared-for-simulate", "scenario": "baseline"}
    comparisons = [{"run": side, "compared_with": {**side, "assumption": "base"}}]
    value = dataset()
    value.prepare(tmp_path / "plain")
    value.prepare(tmp_path / "compared", scenarios={**scenario(), "comparisons": comparisons})
    assert evidence(tmp_path / "compared") == evidence(tmp_path / "plain")


def test_output_with_existing_content_is_preserved(tmp_path: Path) -> None:
    (tmp_path / "keep").write_text("keep")
    with pytest.raises(ValueError, match="empty or absent"):
        dataset().prepare(tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["keep"]

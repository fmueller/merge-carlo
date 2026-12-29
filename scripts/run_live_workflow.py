#!/usr/bin/env python3
"""Run the authorized GitHub collection-to-simulation workflow locally.

The script deliberately keeps calibration inputs data-only. It reads the
GitHub credential through ``GITHUB_TOKEN`` because the transport owns the
authentication boundary, and it never prints or writes that value.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import cast

import yaml

from merge_carlo.attribution import AttributionConfig
from merge_carlo.calibration import (
    CalibrationAssumptions,
    CalibrationCoverage,
    CollectionStatus,
    ReadinessPolicy,
    calibrate_model,
    load_assumptions,
    write_calibration,
)
from merge_carlo.cohort import SourceError, collect_cohort
from merge_carlo.completeness import (
    describe_missing_reviewers,
    describe_stop,
    describe_unknown_dismissals,
    dismissal_counts,
    stop_summary,
    stopped_by,
)
from merge_carlo.configuration import MAX_HORIZON_DAYS, ExecutionConfig, load_scenario_config
from merge_carlo.experiment import simulate
from merge_carlo.features import build_features
from merge_carlo.github import CredentialError, GitHubTransport, TransportLimits, github_token
from merge_carlo.holdout import read_assumptions, read_human_reviewers
from merge_carlo.inspection import ExtractionError, read_dataset, write_inspection
from merge_carlo.simulation.calendars import materialize_run_bounds, time_zone
from merge_carlo.simulation.messages import quoted
from merge_carlo.store import Batch, Manifest, ProjectedStore, StoreError, WorkspaceKey

DEFAULT_REPOSITORIES = (
    "markupsafe/markupsafe",
    "helm/helm",
    "fastapi/fastapi",
    "pandas-dev/pandas",
    "github/codeql",
)
DEFAULT_START = datetime(2026, 4, 1, tzinfo=UTC)
DEFAULT_END = datetime(2026, 9, 1, tzinfo=UTC)
DEFAULT_TIMEZONE = "Europe/Berlin"
DEFAULT_HORIZON_DAYS = 7
_REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+")
_PSEUDONYM_PATTERN = re.compile(r"[0-9a-f]{64}")
_COLLECTION_FAMILIES = ("pull_requests", "reviews", "lifecycle_events", "ci_observations")
_SOURCE_FAMILIES = ("pull_requests", "reviews", "lifecycle_events")
_READINESS_BASES = ("observed_event", "supported_reconstruction", "created_at_proxy", "unknown")
_ORIGINS = ("human", "ai", "non_ai_automation", "unknown")
_EXCLUSION_REASONS = ("reopened", "repeated_readiness_cycle", "incomplete_lifecycle", "unknown_readiness")
_INSPECTION_FILES = ("inspection.json", "report.md")
_RESULTS = ("model", "experiment")
_START_AGAIN = (
    "The dataset of this repository is empty, so --resume cannot continue it. To repeat the command, choose a new "
    "--out, leave out --resume, and pass --repo only for repositories with this advice"
)
_DEFAULT_ASSUMPTIONS: dict[str, object] = {
    "review_effort": {
        "human": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
        "ai": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
        "non_ai_automation": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
        "unknown": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
    }
}


class RunnerInputError(ValueError):
    """A static local-input diagnostic suitable for console output."""


@dataclass(frozen=True, slots=True)
class RunnerOptions:
    output: Path
    workspace: Path
    start: datetime
    end: datetime
    cutoff: datetime
    timezone: str
    horizon_days: int
    reviewers: frozenset[str]
    assumptions: CalibrationAssumptions
    attribution: AttributionConfig
    scenarios: Path
    limits: TransportLimits
    resume: bool


@dataclass(frozen=True, slots=True)
class RepositoryResult:
    repository: str
    slug: str
    status: str
    stage: str
    error: str | None = None
    dataset: Path | None = None
    inspection: Path | None = None
    coverage: Path | None = None
    model: Path | None = None
    model_card: Path | None = None
    experiment: Path | None = None
    report: Path | None = None
    reviewer_candidates: Path | None = None
    human_reviewers: Path | None = None

    def as_dict(self, root: Path) -> dict[str, object]:
        def relative(path: Path | None) -> str | None:
            if path is None:
                return None
            return path.relative_to(root).as_posix()

        return {
            "repository": self.repository,
            "slug": self.slug,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "artifacts": {
                "dataset": relative(self.dataset),
                "inspection": relative(self.inspection),
                "coverage": relative(self.coverage),
                "model": relative(self.model),
                "model_card": relative(self.model_card),
                "experiment": relative(self.experiment),
                "report": relative(self.report),
                "reviewer_candidates": relative(self.reviewer_candidates),
                "human_reviewers": relative(self.human_reviewers),
            },
        }


def _parse_datetime(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise RunnerInputError(f"invalid {label}; use an ISO-8601 timezone-aware datetime") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RunnerInputError(f"invalid {label}; use an ISO-8601 timezone-aware datetime")
    try:
        return parsed.astimezone(UTC)
    except OverflowError:
        raise RunnerInputError(f"--{label} is outside the years 1 to 9999 in UTC; choose another date") from None


def _repo_slug(repository: str) -> str:
    if _REPOSITORY_PATTERN.fullmatch(repository) is None or repository.split("/")[1] in {".", ".."}:
        raise RunnerInputError(f"invalid repository: {repository}")
    return repository.replace("/", "__")


def _safe_error(error: BaseException) -> str:
    """Keep exception diagnostics useful without allowing credential leakage."""
    if isinstance(error, CredentialError):
        # Fixed text. A token of one space would replace every space in it.
        return str(error)
    text = str(error).strip() or type(error).__name__
    if isinstance(error, OverflowError):
        text += "; choose another --start, --end, --cutoff or --timezone, or fewer --horizon-days"
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        text = text.replace(token, "[REDACTED]")
    return text[:500]


def _assert_safe_path(path: Path) -> None:
    """Reject symlinks anywhere in a generated path before following them."""
    current = path
    while True:
        if current.is_symlink():
            raise RunnerInputError("output paths must not contain symlinks")
        parent = current.parent
        if parent == current:
            return
        current = parent


def _load_reviewers(path: Path | None, extra: list[str]) -> frozenset[str]:
    reviewers = frozenset(extra) | (frozenset() if path is None else read_human_reviewers(path))
    refused = sum(_PSEUDONYM_PATTERN.fullmatch(reviewer) is None for reviewer in reviewers)
    if refused:
        # Never repeat an entry, because it may be a login.
        raise RunnerInputError(
            "human reviewers must be dataset pseudonyms of 64 lowercase hexadecimal characters, not logins or account "
            f"IDs. Entries in another form: {refused} of {len(reviewers)}. Copy pseudonyms from "
            "inputs/reviewer-candidates.json of an earlier run, or make them with the command in "
            "docs/calibration.md#human-reviewers"
        )
    return reviewers


def _overall_status(data: dict[str, object], family: str) -> str:
    statuses: list[CollectionStatus] = [
        cast(CollectionStatus, row["status"])
        for row in cast(list[dict[str, object]], data["collection_status"])
        if row.get("kind") == family
    ]
    if not statuses:
        return "not_requested" if family == "ci_observations" else "complete"
    if "partial" in statuses:
        return "partial"
    if "unavailable" in statuses:
        return "unavailable"
    if all(status == "not_requested" for status in statuses):
        return "not_requested"
    if all(status == "complete" for status in statuses):
        return "complete"
    return "partial"


def _coverage(
    repository: str,
    manifest: Manifest,
    data: dict[str, object],
    dataset_hash: str,
    readiness_policy: ReadinessPolicy,
) -> CalibrationCoverage:
    features = cast(list[dict[str, object]], data["derived_features"])
    readiness = Counter(cast(str, row["readiness_basis"]) for row in features)
    origins = Counter(cast(str, row["origin"]) for row in features)
    exclusions = Counter(
        cast(str, row["fit_exclusion_reason"]) for row in features if row.get("fit_exclusion_reason") is not None
    )
    return CalibrationCoverage(
        dataset_content_hash=dataset_hash,
        repository=repository,
        analysis_start=manifest.analysis_start,
        analysis_end=manifest.analysis_end,
        retrieved_at=manifest.retrieved_at,
        collection_status={
            family: cast(CollectionStatus, _overall_status(data, family)) for family in _COLLECTION_FAMILIES
        },
        readiness_policy=readiness_policy,
        readiness_basis_counts={basis: readiness[basis] for basis in _READINESS_BASES},
        origin_counts={origin: origins[origin] for origin in _ORIGINS},
        lifecycle_exclusion_counts={reason: exclusions[reason] for reason in _EXCLUSION_REASONS},
    )


def _write_json(path: Path, value: object) -> None:
    _assert_safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _reviewer_candidates(data: dict[str, object]) -> list[str]:
    candidates: set[str] = set()
    for row in cast(list[dict[str, object]], data["reviews"]):
        user = row.get("user")
        if isinstance(user, dict) and isinstance(user.get("id"), str):
            candidates.add(user["id"])
    return sorted(candidates)


def _default_start(cutoff: datetime, timezone: str) -> datetime:
    """Return the local time one day after the cutoff, in the whole seconds that the scenario file holds."""
    return cutoff.astimezone(time_zone(timezone)).replace(tzinfo=None, microsecond=0) + timedelta(days=1)


def _check_simulation(start: datetime, timezone: str, horizon_days: int, warmup_days: int) -> None:
    """Raise an OverflowError if the simulation would leave the supported years."""
    # A local time that a clock change skips or repeats is reported by the simulation.
    with suppress(ValueError):
        materialize_run_bounds(start, timezone, horizon_days=horizon_days, warmup_days=warmup_days)


def _check_dates(start: datetime, cutoff: datetime, timezone: str, horizon_days: int, new_scenarios: bool) -> None:
    """Refuse options that are sure to fail. The dates of the pull requests decide about the others."""
    try:
        # No pull request is older than the first supported date.
        datetime.min + timedelta(days=horizon_days)
    except OverflowError:
        raise RunnerInputError("--horizon-days is longer than the years 1 to 9999; choose fewer days") from None
    try:
        # These only raise: training weeks are local, and counted from the start to past the end of the cutoff's week.
        zone = time_zone(timezone)
        start.astimezone(zone)
        local = cutoff.astimezone(zone).date()
        local + timedelta(days=7 - local.weekday())
        if new_scenarios:
            _check_simulation(_default_start(cutoff, timezone), timezone, horizon_days, horizon_days)
    except OverflowError:
        raise RunnerInputError(
            "the training weeks or the default simulation would leave the years 1 to 9999; choose another --start, "
            "--end, --cutoff or --timezone, or fewer --horizon-days"
        ) from None


def _cutoff_for(start: datetime | None, timezone: str) -> str | None:
    """Return a cutoff that gives this start, if any does: clock changes skip some local times and repeat others."""
    if start is None:
        return None
    try:
        cutoff = (start - timedelta(days=1)).replace(tzinfo=time_zone(timezone)).astimezone(UTC)
        matches = _default_start(cutoff, timezone) == start
    except OverflowError:
        return None
    return cutoff.isoformat().replace("+00:00", "Z") if matches else None


def _check_default_scenarios(path: Path, cutoff: datetime, timezone: str, horizon_days: int) -> None:
    """Refuse an existing file for other dates. Its values count as the simulation reads them, with their defaults."""
    # Without `execution`, the simulation takes its start from the cutoff of the run, so only the days can differ.
    expected = _default_start(cutoff, timezone)
    declared = load_scenario_config(path).execution
    execution = declared or ExecutionConfig(observation_start=expected)
    start = execution.observation_start
    differences: list[str] = []
    repeat: list[str | None] = []

    # Reviewers can work in several time zones: prefer one that explains the start. Without calendars, there is none.
    zones = [calendar.timezone for calendar in execution.calendars]
    fallback = timezone if timezone in zones or not zones else zones[0]
    zone = next((name for name in (fallback, *zones) if _default_start(cutoff, name) == start), fallback)
    if zone != timezone:
        differences.append(f"time zone {quoted(zone)}, not {quoted(timezone)} (--timezone)")
        repeat.append(f"--timezone {quoted(zone)}")
    in_zone = _default_start(cutoff, zone)
    if start not in (expected, in_zone):
        found = "no start" if start is None else f"start {start.isoformat()}"
        causes = "--cutoff, or --start and --end" if zones else "--cutoff, --timezone, or --start and --end"
        differences.append(f"{found}, not {expected.isoformat()} ({causes})")
    if start != in_zone:
        matching = _cutoff_for(start, zone)
        repeat.append(f"--cutoff {matching}" if matching else None)
    horizon, warmup = execution.horizon_days, execution.warmup_days
    if horizon != horizon_days or warmup != horizon_days:
        differences.append(f"horizon {horizon} and warm-up {warmup}, not {horizon_days} days (--horizon-days)")
        repeat.append(f"--horizon-days {horizon}" if horizon == warmup <= MAX_HORIZON_DAYS // 2 else None)
    if not differences:
        begin = (
            expected
            if declared
            else datetime.combine(cutoff.astimezone(time_zone(timezone)).date(), datetime.min.time())
        )
        _check_simulation(begin, timezone, horizon, warmup)
        return
    options = [option for option in repeat if option is not None]
    advice = "Found no options that match it: "
    if len(options) == len(repeat):
        # The earlier cutoff can lie outside the interval of this run.
        interval = "" if start == in_zone else " and the earlier --start and --end"
        advice = f"Repeat with {' '.join(options)}{interval}, "
    # Diagnostics are cut after 500 characters, which this keeps to with the longest time zone names.
    raise RunnerInputError(
        f"{path.name} does not fit this run: {'; '.join(differences)}. "
        f"{advice}move the file away for a new one, or pass it with --scenarios."
    )


def _default_scenarios(
    path: Path,
    cutoff: datetime,
    timezone: str,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    replications: int = 50,
) -> Path:
    _assert_safe_path(path)
    local_start = _default_start(cutoff, timezone)
    config = {
        "schema_version": 1,
        "execution": {
            "observation_start": local_start.isoformat(timespec="seconds"),
            "horizon_days": horizon_days,
            "warmup_days": horizon_days,
            "root_seed": 42,
            "replications": replications,
            "calendars": [
                {
                    "name": "weekday-duty",
                    "timezone": timezone,
                    "windows": [
                        {"name": f"weekday-{weekday}", "weekday": weekday, "start": "09:00:00", "end": "17:00:00"}
                        for weekday in range(5)
                    ],
                }
            ],
            "reviewers": [{"name": "reviewer", "calendar": "weekday-duty"}],
        },
        "scenarios": [
            {"name": "additive-ai", "demand": {"kind": "additive_ai", "fraction": 0.25}},
            {"name": "replacement-ai", "demand": {"kind": "replacement_ai", "fraction": 0.25}},
        ],
    }
    if path.exists():
        _check_default_scenarios(path, cutoff, timezone, horizon_days)
        return path
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return path


def _blocked(
    repository: str,
    slug: str,
    stage: str,
    error: BaseException,
    *,
    dataset: Path | None = None,
    inspection: Path | None = None,
    coverage: Path | None = None,
    model: Path | None = None,
    model_card: Path | None = None,
    experiment: Path | None = None,
    report: Path | None = None,
    reviewer_candidates: Path | None = None,
    human_reviewers: Path | None = None,
) -> RepositoryResult:
    return RepositoryResult(
        repository,
        slug,
        "blocked",
        stage,
        _safe_error(error),
        dataset,
        inspection,
        coverage,
        model,
        model_card,
        experiment,
        report,
        reviewer_candidates,
        human_reviewers,
    )


def _rewritten_files(repo_dir: Path) -> list[Path]:
    """List the files that describe the stored dataset, after checking that a resumed run can replace all output."""
    files = [
        *(repo_dir.parent / name for name in ("summary.json", "summary.md")),
        *(repo_dir / "inspection" / name for name in _INSPECTION_FILES),
        *(repo_dir / "inputs" / name for name in ("calibration-coverage.json", "reviewer-candidates.json")),
    ]
    overwritten = (repo_dir / "inputs" / name for name in ("human-reviewers.json", "calibration-assumptions.json"))
    for path in (*files, *overwritten, *(repo_dir / name for name in _RESULTS)):
        _assert_safe_path(path)
    inspection_dir = repo_dir / "inspection"
    if inspection_dir.exists() and any(
        path.name not in _INSPECTION_FILES or not path.is_file() for path in inspection_dir.iterdir()
    ):
        raise RunnerInputError("inspection/ holds files that this script did not write; move them elsewhere and repeat")
    return files


def _set_earlier_results_aside(repo_dir: Path) -> None:
    """Clear the way for a new dataset. The results move as whole directories, because users may have added files."""
    outdated = _rewritten_files(repo_dir)
    results = [repo_dir / name for name in _RESULTS if (repo_dir / name).exists()]
    candidates = (repo_dir / f"replaced-{number}" for number in count(1))
    aside = next(path for path in candidates if not path.exists(follow_symlinks=False))
    if results:
        aside.mkdir()
    for path in outdated:
        path.unlink(missing_ok=True)
    for path in results:
        path.rename(aside / path.name)
    if results:
        print(f"Moved the earlier {' and '.join(path.name for path in results)} to {aside}")


class _ResumedStore(ProjectedStore):
    """Sets earlier results aside just before the dataset changes, so a run that ends earlier leaves them in place."""

    def __init__(self, path: Path, key: WorkspaceKey, repo_dir: Path) -> None:
        super().__init__(path, key, existing_only=True)
        self._repo_dir = repo_dir

    def save(self, manifest: Manifest, batches: list[Batch]) -> None:
        _set_earlier_results_aside(self._repo_dir)
        super().save(manifest, batches)


def _with_kept_results(error: BaseException, repo_dir: Path) -> BaseException:
    """Say that results still in place are not those of this run."""
    if not any((repo_dir / name).exists() for name in _RESULTS):
        return error
    return RunnerInputError(
        f"{_safe_error(error)}. The dataset was not replaced; any model or experiment here is from an earlier run"
    )


def _sleep(seconds: float) -> None:
    """Wait for GitHub, and say so if it takes long enough to look like a hang."""
    if seconds >= 10:
        until = datetime.now(UTC) + timedelta(seconds=seconds)
        # A full disk or a closed pipe must not end the collection that waits.
        with suppress(OSError):
            print(f"Waiting until {until:%H:%M:%S} UTC, because GitHub asked for a pause", flush=True)
    time.sleep(seconds)


def _run_repository(
    repository: str, options: RunnerOptions, key: WorkspaceKey, transport: GitHubTransport
) -> RepositoryResult:
    slug = _repo_slug(repository)
    repo_dir = options.output / slug
    dataset_dir = repo_dir / "dataset"
    dataset_path = dataset_dir / "dataset.sqlite"
    try:
        _assert_safe_path(repo_dir)
        _assert_safe_path(dataset_path)
        if repo_dir.exists() and not options.resume:
            raise RunnerInputError(f"output already exists: {repo_dir}")
        repo_dir.mkdir(parents=True, exist_ok=True)
        dataset_dir.mkdir(parents=True, exist_ok=True)
        if dataset_path.exists() and not options.resume:
            raise RunnerInputError("dataset output already exists")
        if options.resume and not dataset_path.is_file():
            raise RunnerInputError("resume requires an existing dataset")
        if options.resume:
            _rewritten_files(repo_dir)
    except (OSError, RunnerInputError) as error:
        return _blocked(repository, slug, "input", _with_kept_results(error, repo_dir), dataset=dataset_path)

    transport.reset_refusals()
    try:
        with (
            _ResumedStore(dataset_path, key, repo_dir) if options.resume else ProjectedStore(dataset_path, key)
        ) as store:
            if options.resume:
                # Refuse damage before any request. The store has already undone an unfinished write.
                # `collect_cohort` refuses a dataset without exactly one extraction. An empty one gets advice below.
                with suppress(ExtractionError):
                    read_dataset(dataset_path)
            try:
                manifest = collect_cohort(
                    transport,
                    store,
                    repository,
                    options.start,
                    options.end,
                    resume=options.resume,
                    attribution=options.attribution,
                )
            except StoreError as error:
                if store.manifests():
                    raise
                raise RunnerInputError(f"{_safe_error(error)}. {_START_AGAIN}") from error
            data = store.export(manifest.id)
            dataset_hash = store.content_hash(manifest.id)
    except (OSError, SourceError, StoreError, ValueError, OverflowError) as error:
        return _blocked(repository, slug, "collection", _with_kept_results(error, repo_dir), dataset=dataset_path)
    for line in [*describe_stop(stop_summary(data)), *describe_unknown_dismissals(dismissal_counts(data))]:
        print(f"{repository}: {line}")

    inspection_dir = repo_dir / "inspection"
    try:
        _assert_safe_path(inspection_dir)
        write_inspection(dataset_path, inspection_dir)
    except (OSError, ValueError, OverflowError) as error:
        return _blocked(repository, slug, "inspection", error, dataset=dataset_path)

    inputs_dir = repo_dir / "inputs"
    coverage_path = inputs_dir / "calibration-coverage.json"
    candidates_path = inputs_dir / "reviewer-candidates.json"
    human_reviewers_path = inputs_dir / "human-reviewers.json"
    try:
        _assert_safe_path(inputs_dir)
        coverage = _coverage(repository, manifest, data, dataset_hash, options.attribution.readiness_policy)
        _write_json(coverage_path, coverage.model_dump(mode="json"))
        _write_json(candidates_path, _reviewer_candidates(data))
        _write_json(human_reviewers_path, sorted(options.reviewers))
        _write_json(inputs_dir / "calibration-assumptions.json", options.assumptions.model_dump(mode="json"))
    except (OSError, TypeError, ValueError, OverflowError) as error:
        return _blocked(
            repository,
            slug,
            "calibration-inputs",
            error,
            dataset=dataset_path,
            inspection=inspection_dir / "report.md",
        )

    if any(coverage.collection_status[family] in {"partial", "unavailable"} for family in _SOURCE_FAMILIES):
        return _blocked(
            repository,
            slug,
            "collection",
            RunnerInputError(
                "source collection incomplete; calibration and simulation were not run. "
                f"{stopped_by(data)}inspection/report.md names what is missing and what to do"
            ),
            dataset=dataset_path,
            inspection=inspection_dir / "report.md",
            coverage=coverage_path,
            reviewer_candidates=candidates_path,
            human_reviewers=human_reviewers_path,
        )

    # Only now, because a review that was not collected would count its author as missing.
    for line in describe_missing_reviewers(data, options.reviewers):
        print(f"{repository}: {line}")

    try:
        features = build_features(
            data,
            dataset_content_hash=dataset_hash,
            readiness_policy=coverage.readiness_policy,
            cutoff=options.cutoff,
            timezone=options.timezone,
            outcome_horizon=timedelta(days=options.horizon_days),
            declared_human_reviewers=options.reviewers,
        )
        model_dir = repo_dir / "model"
        _assert_safe_path(model_dir)
        result = calibrate_model(features, options.assumptions, coverage)
        write_calibration(result, model_dir)
    except (OSError, ValueError, OverflowError) as error:
        return _blocked(
            repository,
            slug,
            "calibration",
            error,
            dataset=dataset_path,
            inspection=inspection_dir / "report.md",
            coverage=coverage_path,
            reviewer_candidates=candidates_path,
            human_reviewers=human_reviewers_path,
        )

    experiment_dir = repo_dir / "experiment"
    try:
        _assert_safe_path(experiment_dir)
        simulate(model_dir / "model.json", options.scenarios, experiment_dir)
    except (OSError, ValueError, OverflowError) as error:
        return _blocked(
            repository,
            slug,
            "simulation",
            error,
            dataset=dataset_path,
            inspection=inspection_dir / "report.md",
            coverage=coverage_path,
            model=model_dir / "model.json",
            model_card=model_dir / "model-card.md",
            reviewer_candidates=candidates_path,
            human_reviewers=human_reviewers_path,
        )
    return RepositoryResult(
        repository,
        slug,
        "simulated",
        "complete",
        dataset=dataset_path,
        inspection=inspection_dir / "report.md",
        coverage=coverage_path,
        model=model_dir / "model.json",
        model_card=model_dir / "model-card.md",
        experiment=experiment_dir,
        report=experiment_dir / "report.md",
        reviewer_candidates=candidates_path,
        human_reviewers=human_reviewers_path,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run authorized GitHub collection, inspection, calibration, and simulation locally."
    )
    parser.add_argument(
        "--repo", dest="repositories", action="append", help="OWNER/REPOSITORY (repeat up to five times)"
    )
    parser.add_argument("--start", default=DEFAULT_START.isoformat().replace("+00:00", "Z"), help="Inclusive UTC start")
    parser.add_argument("--end", default=DEFAULT_END.isoformat().replace("+00:00", "Z"), help="Exclusive UTC end")
    parser.add_argument("--cutoff", help="UTC training cutoff; defaults to the interval midpoint")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="Model and calendar timezone")
    parser.add_argument("--horizon-days", type=int, default=DEFAULT_HORIZON_DAYS, help="Mature-outcome horizon")
    parser.add_argument("--out", type=Path, default=Path("merge-carlo-live"), help="Output directory")
    parser.add_argument("--workspace", type=Path, help="Private actor-pseudonym key directory")
    parser.add_argument("--attribution-config", type=Path, help="Data-only readiness and actor-origin YAML")
    parser.add_argument("--assumptions", type=Path, help="JSON active-effort assumptions")
    parser.add_argument("--human-reviewers", type=Path, help="JSON array of pseudonymous human reviewer IDs")
    parser.add_argument("--human-reviewer", action="append", default=[], help="One pseudonymous human reviewer ID")
    parser.add_argument("--scenarios", type=Path, help="Scenario YAML; otherwise a local default is generated")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Collect again into the existing datasets and replace what was made from them",
    )
    parser.add_argument("--max-pages", type=int, default=100, help="Per-collection page budget")
    parser.add_argument("--max-requests", type=int, default=1000, help="Per-collection request budget")
    parser.add_argument("--max-records", type=int, default=100_000, help="Per-collection record budget")
    parser.add_argument("--max-payload-bytes", type=int, default=8_000_000, help="Per-page payload budget")
    return parser


def _options(namespace: argparse.Namespace) -> RunnerOptions:
    repositories = namespace.repositories or list(DEFAULT_REPOSITORIES)
    if not 1 <= len(repositories) <= 5:
        raise RunnerInputError("provide between one and five --repo values")
    slugs = {_repo_slug(repository) for repository in repositories}
    if len(slugs) != len(repositories):
        raise RunnerInputError("repositories must be unique")
    start = _parse_datetime(namespace.start, "start")
    end = _parse_datetime(namespace.end, "end")
    if start >= end:
        raise RunnerInputError("start must precede end")
    cutoff = _parse_datetime(namespace.cutoff, "cutoff") if namespace.cutoff else start + (end - start) / 2
    if not start <= cutoff <= end:
        raise RunnerInputError("cutoff must be inside the analysis interval")
    if namespace.horizon_days < 1:
        raise RunnerInputError("horizon-days must be positive")
    if namespace.scenarios is None and namespace.horizon_days > MAX_HORIZON_DAYS // 2:
        raise RunnerInputError(
            f"--horizon-days must be at most {MAX_HORIZON_DAYS // 2} without --scenarios, because the default "
            f"simulation has a warm-up of the same length and both together can last {MAX_HORIZON_DAYS} days"
        )
    try:
        time_zone(namespace.timezone)
    except ValueError:
        # The whole name, because _safe_error would not find a token in a shortened one.
        raise RunnerInputError(f"unknown timezone: {namespace.timezone!r}") from None
    try:
        limits = TransportLimits(
            max_pages=namespace.max_pages,
            max_requests=namespace.max_requests,
            max_records=namespace.max_records,
            max_payload_bytes=namespace.max_payload_bytes,
        )
    except ValueError:
        raise RunnerInputError("collection limits must be positive integers") from None
    output = namespace.out
    workspace = namespace.workspace or Path.home() / ".local" / "share" / "merge-carlo" / "workspace"
    if namespace.attribution_config:
        attribution = AttributionConfig.from_yaml(namespace.attribution_config)
    else:
        attribution = AttributionConfig()
    scenarios = namespace.scenarios or output / "default-scenarios.yaml"
    new_scenarios = namespace.scenarios is None and not scenarios.exists()
    _check_dates(start, cutoff, namespace.timezone, namespace.horizon_days, new_scenarios)
    if namespace.assumptions:
        assumptions = read_assumptions(namespace.assumptions)
    else:
        assumptions = load_assumptions(_DEFAULT_ASSUMPTIONS)
    reviewers = _load_reviewers(namespace.human_reviewers, namespace.human_reviewer)
    return RunnerOptions(
        output=output,
        workspace=workspace,
        start=start,
        end=end,
        cutoff=cutoff,
        timezone=namespace.timezone,
        horizon_days=namespace.horizon_days,
        reviewers=reviewers,
        assumptions=assumptions,
        attribution=attribution,
        scenarios=scenarios,
        limits=limits,
        resume=namespace.resume,
    )


def _workspace(path: Path) -> WorkspaceKey:
    try:
        _assert_safe_path(path)
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        return WorkspaceKey(path) if path.exists() else WorkspaceKey.create(path)
    except StoreError:
        raise
    except OSError:
        raise RunnerInputError("cannot create private workspace") from None


def _write_summary(root: Path, options: RunnerOptions, results: list[RepositoryResult]) -> tuple[Path, Path]:
    payload = {
        "schema_version": 1,
        "analysis": {
            "start": options.start.isoformat(),
            "end": options.end.isoformat(),
            "cutoff": options.cutoff.isoformat(),
            "timezone": options.timezone,
            "outcome_horizon_days": options.horizon_days,
            "declared_human_reviewer_count": len(options.reviewers),
            "held_out_validation": "not_supplied",
        },
        "repositories": [result.as_dict(root) for result in results],
    }
    json_path = root / "summary.json"
    markdown_path = root / "summary.md"
    _assert_safe_path(json_path)
    _assert_safe_path(markdown_path)
    _write_json(json_path, payload)
    lines = [
        "# Local repository workflow",
        "",
        f"- Analysis interval: `{options.start.isoformat()}` to `{options.end.isoformat()}`",
        f"- Training cutoff: `{options.cutoff.isoformat()}`; timezone: `{options.timezone}`",
        f"- Declared human reviewers: `{len(options.reviewers)}`",
        "- Held-out validation: not supplied; reports are exploratory simulation artifacts only.",
        "",
    ]
    for result in results:
        lines.extend((f"## `{result.repository}` — {result.status}", "", f"- Stage: `{result.stage}`"))
        if result.error:
            lines.append(f"- Diagnostic: {result.error}")
        artifacts = result.as_dict(root)["artifacts"]
        assert isinstance(artifacts, dict)
        for name, path in artifacts.items():
            if isinstance(path, str):
                lines.append(f"- [{name}]({path})")
        lines.append("")
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, markdown_path


def main(argv: list[str] | None = None) -> int:
    namespace = _parser().parse_args(argv)
    try:
        if not github_token():
            raise RunnerInputError("GITHUB_TOKEN is not set; export it in the local shell")
        options = _options(namespace)
        _assert_safe_path(options.output)
        if options.workspace.resolve(strict=False).is_relative_to(options.output.resolve(strict=False)):
            raise RunnerInputError("private workspace must be outside the output directory")
        if options.output.exists() and (
            not options.output.is_dir() or (not options.resume and any(options.output.iterdir()))
        ):
            raise RunnerInputError("output directory must be absent or empty; choose a new --out")
        options.output.mkdir(parents=True, exist_ok=True)
        if namespace.scenarios is None:
            _default_scenarios(options.scenarios, options.cutoff, options.timezone, options.horizon_days)
        elif not options.scenarios.is_file():
            raise RunnerInputError("scenario file does not exist")
        key = _workspace(options.workspace)
        # One for all repositories, because a rate limit belongs to the token: the next one must keep the wait.
        transport = GitHubTransport(limits=options.limits, sleep=_sleep)
    except (RunnerInputError, OSError, SourceError, StoreError, ValueError, OverflowError) as error:
        print(f"ERROR: {_safe_error(error)}", file=sys.stderr)
        return 2

    results: list[RepositoryResult] = []
    repositories = namespace.repositories or list(DEFAULT_REPOSITORIES)
    with transport:
        for repository in repositories:
            try:
                result = _run_repository(repository, options, key, transport)
            except (OSError, RunnerInputError, ValueError) as error:
                result = _blocked(repository, _repo_slug(repository), "input", error)
            results.append(result)
            print(f"{repository}: {result.status} ({result.stage})")

    try:
        json_path, markdown_path = _write_summary(options.output, options, results)
    except (OSError, TypeError, ValueError) as error:
        print(f"ERROR: cannot write summary: {_safe_error(error)}", file=sys.stderr)
        return 2
    print(f"Summary JSON: {json_path}")
    print(f"Summary Markdown: {markdown_path}")
    if any(result.status == "blocked" for result in results):
        return 3 if any(result.stage == "collection" for result in results) else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

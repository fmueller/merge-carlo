"""Prepare chronological held-out evidence from one collected dataset.

A collection made after the fact observes every pull request after the training
cutoff. The split therefore rebuilds what source event times prove was known at
an instant, and drops fields whose history GitHub does not expose.
"""

import json
import shutil
import tempfile
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, TypeAdapter

from merge_carlo.attribution import AttributionConfig, resolve_attribution
from merge_carlo.calibration import (
    CalibrationAssumptions,
    CalibrationCoverage,
    CollectionStatus,
    EvidenceStatus,
    ReadinessPolicy,
    calibrate_model,
    load_assumptions,
    write_calibration,
)
from merge_carlo.configuration import ScenarioConfig
from merge_carlo.experiment import build_experiment, load_model
from merge_carlo.features import SUBSTANTIVE_REVIEW_STATES, build_features
from merge_carlo.simulation.calendars import UTCInterval
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.validation import (
    ElapsedDelayObservation,
    FrozenReplayModel,
    ObservedOutcomes,
    ReplayArrival,
    ReplayDuty,
    ValidationInput,
    load_validation_input,
    replay_content_hashes,
    weekly_counts,
)

_MAX_INPUT_BYTES = 1_000_000
_REVIEW_HORIZON = timedelta(hours=48)
_FOLLOW_UP = timedelta(days=7)
_SOURCE_FAMILIES = ("pull_requests", "reviews", "lifecycle_events")
_READINESS_BASES = ("observed_event", "supported_reconstruction", "created_at_proxy", "unknown")
_EXCLUSIONS = ("reopened", "repeated_readiness_cycle", "incomplete_lifecycle", "unknown_readiness")

type _Row = dict[str, object]


class IncompleteCollectionError(ValueError):
    """A required source collection is not complete, so no split is trustworthy."""


class IntervalPopulation(BaseModel):
    """Pull requests of one interval; unknown readiness is placed by creation time."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    included: int
    unknown_readiness: int
    missing_author: int
    completed_before_readiness: int
    already_fitted: int
    readiness_basis_counts: dict[str, int]
    origin_counts: dict[str, int]


class PreparationRecord(BaseModel):
    """Split, lineage and exclusions behind one replay-evidence artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1
    dataset_content_hash: str
    source_model_content_hash: str
    replay_model_content_hash: str
    replay_arrivals_content_hash: str
    fitting_interval_start: AwareDatetime
    training_cutoff: AwareDatetime
    validation_interval_end: AwareDatetime
    readiness_policy: ReadinessPolicy
    declared_human_reviewers: int
    evidence_status: EvidenceStatus
    evidence_flags: tuple[str, ...]
    benchmark_observations: int
    drafts_at_cutoff: int
    fitting: IntervalPopulation
    validation: IntervalPopulation


@dataclass(frozen=True, slots=True)
class _Work:
    """One pull request with known readiness, as known when its view was taken."""

    pr_id: int
    author_id: str
    origin: WorkOrigin
    ready_at: datetime
    first_review_at: datetime | None
    completed_at: datetime | None
    merged: bool


def _read_json(path: Path, label: str) -> object:
    with path.open("rb") as source:
        payload = source.read(_MAX_INPUT_BYTES + 1)
    if len(payload) > _MAX_INPUT_BYTES:
        raise ValueError(f"{label} exceed 1 MB")
    try:
        return json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError(f"invalid {label}") from None


def read_assumptions(path: Path) -> CalibrationAssumptions:
    """Load the bounded active-effort assumptions JSON."""
    return load_assumptions(_read_json(path, "calibration assumptions"))


def read_human_reviewers(path: Path) -> frozenset[str]:
    """Load the operator's declared-human roster of dataset pseudonyms."""
    data = _read_json(path, "human reviewers")
    if not isinstance(data, list) or any(not isinstance(value, str) or not value for value in data):
        raise ValueError("human reviewers must be a JSON array of nonempty strings")
    return frozenset(data)


def _rows(data: Mapping[str, object], name: str) -> list[_Row]:
    return cast(list[_Row], data[name])


def _time(value: object) -> datetime:
    return datetime.fromisoformat(cast(str, value)).astimezone(UTC)


def _before(value: object, instant: datetime) -> bool:
    return value is not None and _time(value) < instant


def _actor(row: _Row) -> str | None:
    user = row.get("user")
    return cast(str, user["id"]) if isinstance(user, dict) else None


def _by_pull(rows: list[_Row]) -> dict[int, list[_Row]]:
    grouped: dict[int, list[_Row]] = {}
    for row in rows:
        grouped.setdefault(cast(int, row["pr_id"]), []).append(row)
    return grouped


def _changes(events: list[_Row], *names: str) -> list[_Row]:
    """Select the named lifecycle events in the order they happened."""
    return sorted(
        (row for row in events if row["event"] in names),
        key=lambda row: (_time(row["created_at"]), cast(int, row["id"])),
    )


def _closed_at(pull: _Row, events: list[_Row], instant: datetime) -> object:
    changes = _changes(events, "closed", "reopened")
    if changes:
        return changes[-1]["created_at"] if changes[-1]["event"] == "closed" else None
    return pull.get("closed_at") if _before(pull.get("closed_at"), instant) else None


def _as_of(data: Mapping[str, object], instant: datetime, policy: ReadinessPolicy) -> dict[str, object]:
    """Rebuild the projected dataset from source events strictly before an instant.

    Size, head and draft state have no dated history, so they are dropped. Draft
    state is dropped even when a pull request was never updated: staying untouched
    is itself an outcome observed after the instant.
    """
    pulls = {cast(int, row["id"]): row for row in _rows(data, "pull_requests") if _before(row["created_at"], instant)}
    events = [
        row for row in _rows(data, "lifecycle_events") if row["pr_id"] in pulls and _before(row["created_at"], instant)
    ]
    events_by_pull = _by_pull(events)
    observed_at = instant.isoformat()
    declared = {row["pr_id"]: row for row in _rows(data, "derived_features")}
    config = AttributionConfig(readiness_policy=policy)
    # Exported rows are ordered by final content, so their order carries outcomes.
    known: list[_Row] = []
    features: list[_Row] = []
    for pr_id, row in sorted(pulls.items()):
        pull_events = events_by_pull.get(pr_id, [])
        pull: _Row = {
            "id": pr_id,
            "user": row.get("user"),
            "created_at": row["created_at"],
            "merged_at": row.get("merged_at") if _before(row.get("merged_at"), instant) else None,
            "closed_at": _closed_at(row, pull_events, instant),
            "observed_at": observed_at,
        }
        known.append(pull)
        attribution = resolve_attribution(pull, pull_events, config)
        draft_changes = _changes(pull_events, "ready_for_review", "converted_to_draft")
        if draft_changes and draft_changes[0]["event"] == "converted_to_draft":
            # Its later ready event ends a draft cycle, so it is not the first readiness.
            opened = resolve_attribution(pull, [], config)
            attribution["ready_at"], attribution["readiness_basis"] = opened["ready_at"], opened["readiness_basis"]
        origin = {name: declared[pr_id][name] for name in ("origin", "origin_basis")}
        features.append({**attribution, **origin, "pr_id": pr_id})
    return {
        "schema_version": data["schema_version"],
        "manifest": {**cast(dict[str, object], data["manifest"]), "analysis_end": observed_at},
        "pull_requests": known,
        "reviews": [
            {**row, "observed_at": observed_at}
            for row in _rows(data, "reviews")
            if row["pr_id"] in pulls and _before(row.get("submitted_at"), instant)
        ],
        "lifecycle_events": events,
        "ci_observations": [],
        "derived_features": features,
        "collection_status": [
            row for row in _rows(data, "collection_status") if row["pr_id"] is None or row["pr_id"] in pulls
        ],
    }


def _completed_at(pull: _Row) -> datetime | None:
    value = pull["merged_at"] or pull["closed_at"]
    return None if value is None else _time(value)


def _within(view: dict[str, object], start: datetime, end: datetime) -> dict[str, object]:
    """Keep pull requests ready in [start, end), or created there if readiness is unknown."""
    created = {row["id"]: row["created_at"] for row in _rows(view, "pull_requests")}
    kept = {
        row["pr_id"]
        for row in _rows(view, "derived_features")
        if start <= _time(row["ready_at"] or created[row["pr_id"]]) < end
    }
    return {
        **view,
        "pull_requests": [row for row in _rows(view, "pull_requests") if row["id"] in kept],
        **{
            name: [row for row in _rows(view, name) if row["pr_id"] in kept]
            for name in ("reviews", "lifecycle_events", "derived_features")
        },
    }


def _population(
    view: dict[str, object], reviewers: frozenset[str], fitted: frozenset[object] = frozenset()
) -> tuple[tuple[_Work, ...], IntervalPopulation]:
    """Extract the replay population and its outcomes; reopened work stays included.

    Excluding a pull request for a later reopening or draft cycle would select
    arrivals by their future. A review after completion gated nothing and is
    no first review.
    """
    features = {row["pr_id"]: row for row in _rows(view, "derived_features")}
    reviews = _by_pull(_rows(view, "reviews"))
    work: list[_Work] = []
    excluded: Counter[str] = Counter()
    for pull in _rows(view, "pull_requests"):
        pr_id = cast(int, pull["id"])
        feature = features[pr_id]
        author, completed_at = _actor(pull), _completed_at(pull)
        if feature["ready_at"] is None:
            excluded["unknown_readiness"] += 1
            continue
        if pr_id in fitted:
            excluded["already_fitted"] += 1
            continue
        ready_at = _time(feature["ready_at"])
        if author is None:
            excluded["missing_author"] += 1
            continue
        if completed_at is not None and completed_at < ready_at:
            excluded["completed_before_readiness"] += 1
            continue
        submitted = [
            _time(row["submitted_at"])
            for row in reviews.get(pr_id, [])
            if row["state"] in SUBSTANTIVE_REVIEW_STATES and _actor(row) in reviewers and _actor(row) != author
        ]
        first_review_at = min(
            (at for at in submitted if ready_at <= at and (completed_at is None or at <= completed_at)), default=None
        )
        work.append(
            _Work(
                pr_id,
                author,
                WorkOrigin(cast(str, feature["origin"])),
                ready_at,
                first_review_at,
                completed_at,
                pull["merged_at"] is not None,
            )
        )
    bases = Counter(row["readiness_basis"] for row in features.values())
    origins = Counter(row["origin"] for row in features.values())
    return tuple(work), IntervalPopulation(
        included=len(work),
        unknown_readiness=excluded["unknown_readiness"],
        missing_author=excluded["missing_author"],
        completed_before_readiness=excluded["completed_before_readiness"],
        already_fitted=excluded["already_fitted"],
        readiness_basis_counts={basis: bases[basis] for basis in _READINESS_BASES},
        origin_counts={origin.value: origins[origin.value] for origin in WorkOrigin},
    )


def _open_drafts(data: Mapping[str, object], view: dict[str, object], instant: datetime) -> frozenset[object]:
    """Find open drafts at an instant from the whole history, for observed outcomes only.

    Without an earlier change, the first later one reveals the state before it,
    and without any change the final state always applied.
    """
    events = _by_pull(_rows(data, "lifecycle_events"))
    final = {row["id"]: row.get("draft") is True for row in _rows(data, "pull_requests")}

    def is_draft(pr_id: object) -> bool:
        changes = _changes(events.get(cast(int, pr_id), []), "ready_for_review", "converted_to_draft")
        earlier = [row for row in changes if _before(row["created_at"], instant)]
        if earlier:
            return earlier[-1]["event"] == "converted_to_draft"
        return changes[0]["event"] == "ready_for_review" if changes else final[pr_id]

    return frozenset(
        row["id"] for row in _rows(view, "pull_requests") if _completed_at(row) is None and is_draft(row["id"])
    )


def _initial_backlog(
    known_at_cutoff: dict[str, object],
    earlier_view: dict[str, object],
    drafts: frozenset[object],
    reviewers: frozenset[str],
) -> tuple[int, int]:
    """Count earlier work open for review at the cutoff, and open work the replay population cannot place."""
    open_at_cutoff = {
        row["id"] for row in _rows(known_at_cutoff, "pull_requests") if _completed_at(row) is None
    } - drafts
    earlier_work, _ = _population(earlier_view, reviewers)
    known = sum(row.pr_id in open_at_cutoff for row in earlier_work)
    total = sum(row["id"] in open_at_cutoff for row in _rows(earlier_view, "pull_requests"))
    return known, total - known


def _observed_outcomes(
    work: tuple[_Work, ...],
    start: datetime,
    end: datetime,
    timezone: str,
    *,
    initial_backlog: int,
    initial_backlog_unknown: int,
    arrivals_unplaced: int,
) -> ObservedOutcomes:
    """Apply the replay's cohort, deadline and half-open horizon definitions."""
    reviewable = tuple(row for row in work if row.ready_at + _REVIEW_HORIZON <= end)
    mergeable = tuple(row for row in work if row.ready_at + _FOLLOW_UP <= end)
    if not mergeable:
        raise ValueError("no held-out arrival has seven-day follow-up before the validation interval ends")
    merges = tuple((row.completed_at - start).total_seconds() for row in work if row.merged and row.completed_at)
    return ObservedOutcomes(
        reviewed_within_48_hours_successes=sum(
            row.first_review_at is not None and row.first_review_at <= row.ready_at + _REVIEW_HORIZON
            for row in reviewable
        ),
        reviewed_mature_pull_requests=len(reviewable),
        merged_within_7_days_successes=sum(
            row.merged and row.completed_at is not None and row.completed_at <= row.ready_at + _FOLLOW_UP
            for row in mergeable
        ),
        merged_mature_pull_requests=len(mergeable),
        first_review_elapsed_seconds=tuple(
            (row.first_review_at - row.ready_at).total_seconds() for row in work if row.first_review_at is not None
        ),
        weekly_merge_counts=weekly_counts(merges, start, end, timezone),
        initial_backlog=initial_backlog,
        initial_backlog_unknown=initial_backlog_unknown,
        arrivals_unplaced=arrivals_unplaced,
    )


def _benchmark(work: tuple[_Work, ...], cutoff: datetime) -> tuple[ElapsedDelayObservation, ...]:
    observations = tuple(
        ElapsedDelayObservation(
            row.ready_at,
            cutoff,
            None if row.first_review_at is None else (row.first_review_at - row.ready_at).total_seconds(),
            "not_completed" if row.completed_at is None else "merged" if row.merged else "closed_without_merge",
            None if row.completed_at is None else (row.completed_at - row.ready_at).total_seconds(),
        )
        for row in work
        if row.ready_at + _FOLLOW_UP <= cutoff
    )
    if not observations:
        raise ValueError("no fitting arrival has seven-day follow-up before the training cutoff")
    return observations


def _require_complete(data: Mapping[str, object], end: datetime) -> None:
    complete = {(row["kind"], row["pr_id"]) for row in _rows(data, "collection_status") if row["status"] == "complete"}
    pulls = _rows(data, "pull_requests")
    required = {(kind, row["id"]) for row in pulls for kind in _SOURCE_FAMILIES[1:]}
    if not {("pull_requests", None), *required} <= complete:
        raise IncompleteCollectionError("pull-request, review and lifecycle collections must all be complete")
    if {row["id"] for row in pulls} != {row["pr_id"] for row in _rows(data, "derived_features")}:
        raise ValueError("dataset must hold one derived attribution per pull request")
    # Children are fetched after the pull-request list, so its time bounds theirs.
    if any(row.get("observed_at") is None or _before(row["observed_at"], end) for row in pulls):
        raise ValueError("dataset was collected before the validation interval ended")


def _coverage(
    view: dict[str, object],
    population: IntervalPopulation,
    dataset_content_hash: str,
    retrieved_at: datetime,
    policy: ReadinessPolicy,
) -> CalibrationCoverage:
    """Describe only the fitting interval, so holdout rows cannot move evidence flags."""
    manifest = cast(dict[str, object], view["manifest"])
    exclusions = Counter(row["fit_exclusion_reason"] for row in _rows(view, "derived_features"))
    status: dict[str, CollectionStatus] = dict.fromkeys(_SOURCE_FAMILIES, "complete")
    return CalibrationCoverage(
        dataset_content_hash=dataset_content_hash,
        repository=f"github-repository-id:{manifest['repository_id']}",
        analysis_start=_time(manifest["analysis_start"]),
        analysis_end=_time(manifest["analysis_end"]),
        retrieved_at=retrieved_at,
        collection_status={**status, "ci_observations": "not_requested"},
        readiness_policy=policy,
        readiness_basis_counts=population.readiness_basis_counts,
        origin_counts=population.origin_counts,
        lifecycle_exclusion_counts={reason: exclusions[reason] for reason in _EXCLUSIONS},
    )


def prepare_holdout(
    data: Mapping[str, object],
    *,
    dataset_content_hash: str,
    retrieved_at: datetime,
    cutoff: datetime,
    timezone: str,
    human_reviewers: frozenset[str],
    assumptions: CalibrationAssumptions,
    scenarios: ScenarioConfig,
    out: Path,
) -> PreparationRecord:
    """Split one projected export at the cutoff and publish model and evidence.

    The fitting interval is [analysis start, cutoff) and the validation interval
    is [cutoff, analysis end). Reviewer duty, seed and replications come from the
    scenario execution; its interventions are ignored. Nothing is tuned.
    """
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("cutoff must be timezone aware")
    if not human_reviewers:
        raise ValueError("at least one declared human reviewer is required")
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise ValueError("output directory must be empty or absent")
    execution = scenarios.execution
    if execution is None or not execution.calendars or not execution.reviewers:
        raise ValueError("scenario execution must declare calendars and reviewers")
    cutoff = cutoff.astimezone(UTC)
    manifest = cast(dict[str, object], data["manifest"])
    start, end = _time(manifest["analysis_start"]), _time(manifest["analysis_end"])
    if not start < cutoff < end:
        raise ValueError("cutoff must fall inside the analysis interval")
    _require_complete(data, end)
    policies = {cast(ReadinessPolicy, row["readiness_policy"]) for row in _rows(data, "derived_features")}
    if len(policies) != 1:
        raise ValueError("dataset must declare one readiness policy")
    policy = policies.pop()

    known_at_cutoff = _as_of(data, cutoff, policy)
    fitting_view = _within(known_at_cutoff, start, cutoff)
    fitting_work, fitting = _population(fitting_view, human_reviewers)
    benchmark = _benchmark(fitting_work, cutoff)
    features = build_features(
        fitting_view,
        dataset_content_hash=dataset_content_hash,
        readiness_policy=policy,
        cutoff=cutoff,
        timezone=timezone,
        outcome_horizon=_FOLLOW_UP,
        declared_human_reviewers=human_reviewers,
    )
    coverage = _coverage(fitting_view, fitting, dataset_content_hash, retrieved_at, policy)
    calibration = calibrate_model(features, assumptions, coverage)

    known_at_end = _as_of(data, end, policy)
    # Under the proxy, a draft fitted at creation can turn ready after the cutoff.
    fitted = frozenset(row["pr_id"] for row in _rows(fitting_view, "derived_features") if row["ready_at"] is not None)
    work, validation = _population(_within(known_at_end, cutoff, end), human_reviewers, fitted)
    earlier_view = _within(known_at_end, datetime.min.replace(tzinfo=UTC), cutoff)
    drafts = _open_drafts(data, known_at_cutoff, cutoff)
    backlog, backlog_unknown = _initial_backlog(known_at_cutoff, earlier_view, drafts, human_reviewers)
    observed = _observed_outcomes(
        work,
        cutoff,
        end,
        timezone,
        initial_backlog=backlog,
        initial_backlog_unknown=backlog_unknown,
        arrivals_unplaced=validation.unknown_readiness + validation.missing_author + validation.already_fitted,
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        write_calibration(calibration, stage / "model")
        source = load_model(stage / "model" / "model.json")
        experiment = build_experiment(source, scenarios)
        calendars = dict(experiment.calendars)
        span = UTCInterval(cutoff, end)
        duty = tuple(
            ReplayDuty(reviewer, interval.start, interval.end)
            for reviewer, calendar in experiment.reviewer_calendars
            for interval in calendars[calendar].materialize(span)
        )
        if not duty:
            raise ValueError("scenario execution declares no reviewer duty in the validation interval")
        model = FrozenReplayModel(
            source.model.model_version, timezone, None, review_effort=assumptions.review_effort.human
        )
        arrivals = tuple(ReplayArrival(str(row.pr_id), row.author_id, row.origin, row.ready_at) for row in work)
        model_hash, arrivals_hash = replay_content_hashes(model, duty, arrivals)
        evidence = ValidationInput(
            dataset_content_hash=dataset_content_hash,
            fitting_interval_start=start,
            training_cutoff=cutoff,
            validation_interval_start=cutoff,
            validation_interval_end=end,
            observed=observed,
            model=model,
            arrivals=arrivals,
            benchmark_observations=benchmark,
            reviewer_duty=duty,
            root_seed=experiment.root_seed,
            replications=experiment.replications,
            source_model_content_hash=source.content_hash,
            model_content_hash=model_hash,
            replay_arrivals_content_hash=arrivals_hash,
        )
        record = PreparationRecord(
            dataset_content_hash=dataset_content_hash,
            source_model_content_hash=source.content_hash,
            replay_model_content_hash=model_hash,
            replay_arrivals_content_hash=arrivals_hash,
            fitting_interval_start=start,
            training_cutoff=cutoff,
            validation_interval_end=end,
            readiness_policy=policy,
            declared_human_reviewers=len(human_reviewers),
            evidence_status=source.model.evidence_status,
            evidence_flags=source.model.evidence_flags,
            benchmark_observations=len(benchmark),
            drafts_at_cutoff=len(drafts),
            fitting=fitting,
            validation=validation,
        )
        payload = {"schema_version": 1, **TypeAdapter(ValidationInput).dump_python(evidence, mode="json")}
        evidence_path = stage / "replay-evidence.json"
        evidence_path.write_text(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8"
        )
        # Publish only what the validate command's own strict, bounded reader accepts.
        load_validation_input(evidence_path)
        (stage / "preparation.json").write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
        if out.exists():
            out.rmdir()
        stage.rename(out)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return record

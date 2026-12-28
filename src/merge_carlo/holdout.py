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
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, TypeAdapter, ValidationError

from merge_carlo.calibration import (
    CalibrationAssumptions,
    CalibrationCoverage,
    CollectionStatus,
    ConstantDuration,
    EvidenceStatus,
    LognormalDuration,
    ReadinessPolicy,
    ReviewEffort,
    calibrate_model,
    describe_no_usable,
    load_assumptions,
    write_calibration,
)
from merge_carlo.completeness import stopped_by
from merge_carlo.configuration import ScenarioConfig
from merge_carlo.experiment import build_experiment, load_model
from merge_carlo.features import (
    INCOMPLETE_HINT,
    LIFECYCLE_EXCLUSIONS,
    READINESS_BASES,
    SUBSTANTIVE_REVIEW_STATES,
    IncompleteCollectionError,
    as_of,
    build_features,
    count_attributions,
    is_before,
    lifecycle_changes,
    observe_pipeline,
    rows_by_pull,
)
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
from merge_carlo.yaml_files import printable

_MAX_INPUT_BYTES = 1_000_000
_REVIEW_HORIZON = timedelta(hours=48)
_FOLLOW_UP = timedelta(days=7)
_SOURCE_FAMILIES = ("pull_requests", "reviews", "lifecycle_events")
# Every key that a JSON input can hold. A message may name these, because they say nothing about the file.
_INPUT_KEYS = frozenset(
    (
        *CalibrationAssumptions.model_fields,
        *ReviewEffort.model_fields,
        *ConstantDuration.model_fields,
        *LognormalDuration.model_fields,
        *CalibrationCoverage.model_fields,
        *_SOURCE_FAMILIES,
        "ci_observations",
        *READINESS_BASES,
        *LIFECYCLE_EXCLUSIONS,
    )
)

type _Row = dict[str, object]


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


class _InputError(ValueError):
    """A problem whose message holds no value of the file, and no unknown key."""


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build one JSON object, but refuse a repeated key, of which `json` would keep only the last value."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            name = f"the key {key}" if key in _INPUT_KEYS else "a key"
            raise _InputError(f"{name} is set twice in one object; delete one")
        result[key] = value
    return result


def _read_json(path: Path, label: str) -> object:
    """Read a file that a person wrote; messages never repeat its content."""
    with path.open("rb") as source:
        payload = source.read(_MAX_INPUT_BYTES + 1)
    try:
        if len(payload) > _MAX_INPUT_BYTES:
            raise _InputError("larger than one megabyte")
        return json.loads(payload, object_pairs_hook=_unique)
    except _InputError as error:
        problem = str(error)
    except RecursionError:
        problem = "nested too deeply"
    except (UnicodeDecodeError, json.JSONDecodeError):
        problem = "not valid JSON"
    except ValueError:  # By default, Python converts at most 4,300 digits.
        problem = "a whole number has too many digits"
    raise ValueError(printable(f"invalid {label} {path.name}: {problem}"))


def read_assumptions(path: Path) -> CalibrationAssumptions:
    """Load the bounded active-effort assumptions JSON."""
    return load_assumptions(_read_json(path, "calibration assumptions"))


def read_coverage(path: Path) -> CalibrationCoverage:
    """Load the bounded dataset coverage JSON; diagnostics never repeat its content."""
    try:
        return CalibrationCoverage.model_validate(_read_json(path, "calibration coverage"))
    except ValidationError as error:
        problems = []
        for item in error.errors():
            if item["type"] == "extra_forbidden":
                problems.append("unknown field")
            elif item["loc"]:
                problems.append(f"{item['loc'][0]}: {item['msg']}")
            else:
                problems.append(item["msg"])
        raise ValueError(f"invalid calibration coverage: {'; '.join(problems)}") from None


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


def _actor(row: _Row) -> str | None:
    user = row.get("user")
    return cast(str, user["id"]) if isinstance(user, dict) else None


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
    reviews = rows_by_pull(_rows(view, "reviews"))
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
        readiness_basis_counts={basis: bases[basis] for basis in READINESS_BASES},
        origin_counts={origin.value: origins[origin.value] for origin in WorkOrigin},
    )


def _open_drafts(data: Mapping[str, object], view: dict[str, object], instant: datetime) -> frozenset[object]:
    """Find open drafts at an instant from the whole history, for observed outcomes only.

    Without an earlier change, the first later one reveals the state before it,
    and without any change the final state always applied.
    """
    events = rows_by_pull(_rows(data, "lifecycle_events"))
    final = {row["id"]: row.get("draft") is True for row in _rows(data, "pull_requests")}

    def is_draft(pr_id: object) -> bool:
        changes = lifecycle_changes(events.get(cast(int, pr_id), []), "ready_for_review", "converted_to_draft")
        earlier = [row for row in changes if is_before(row["created_at"], instant)]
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
        raise IncompleteCollectionError(
            f"pull-request, review and lifecycle collections must all be complete; {stopped_by(data)}{INCOMPLETE_HINT}"
        )
    if {row["id"] for row in pulls} != {row["pr_id"] for row in _rows(data, "derived_features")}:
        raise ValueError("dataset must hold one derived attribution per pull request")
    # Children are fetched after the pull-request list, so its time bounds theirs.
    if any(row.get("observed_at") is None or is_before(row["observed_at"], end) for row in pulls):
        raise ValueError("dataset was collected before the validation interval ended")


def _coverage(
    view: dict[str, object],
    dataset_content_hash: str,
    retrieved_at: datetime,
    policy: ReadinessPolicy,
) -> CalibrationCoverage:
    """Describe only the fitting interval, so holdout rows cannot move evidence flags."""
    manifest = cast(dict[str, object], view["manifest"])
    counts = count_attributions(view)
    status: dict[str, CollectionStatus] = dict.fromkeys(_SOURCE_FAMILIES, "complete")
    # A view at the cutoff holds no checks, even if the collection read some later.
    ci = {
        row["status"]
        for row in _rows(view, "collection_status")
        if row["kind"] == "ci_observations" and row.get("scope") is None
    }
    status["ci_observations"] = "unavailable" if ci - {"not_requested"} else "not_requested"
    return CalibrationCoverage(
        dataset_content_hash=dataset_content_hash,
        repository=f"github-repository-id:{manifest['repository_id']}",
        analysis_start=_time(manifest["analysis_start"]),
        analysis_end=_time(manifest["analysis_end"]),
        retrieved_at=retrieved_at,
        collection_status=status,
        readiness_policy=policy,
        readiness_basis_counts=counts.readiness_basis,
        origin_counts=counts.origin,
        lifecycle_exclusion_counts=counts.lifecycle_exclusion,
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
    scenario execution; interventions and comparisons are ignored. Nothing is tuned.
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

    known_at_cutoff = as_of(data, cutoff, policy)
    fitting_view = _within(known_at_cutoff, start, cutoff)
    fitting_work, fitting = _population(fitting_view, human_reviewers)
    features = build_features(
        fitting_view,
        dataset_content_hash=dataset_content_hash,
        readiness_policy=policy,
        cutoff=cutoff,
        timezone=timezone,
        outcome_horizon=_FOLLOW_UP,
        declared_human_reviewers=human_reviewers,
    )
    # The view has no delivery history, so read the collected one up to the cutoff.
    features = replace(features, pipeline=observe_pipeline(data, cutoff))
    # The view is already rebuilt, so calibrate_model cannot tell that this dataset was observed late.
    if not features.pull_requests:
        counts = count_attributions(fitting_view)
        raise ValueError(f"the history rebuilt for the fitting interval holds {describe_no_usable(features, counts)}")
    benchmark = _benchmark(fitting_work, cutoff)
    coverage = _coverage(fitting_view, dataset_content_hash, retrieved_at, policy)
    calibration = calibrate_model(features, assumptions, coverage)

    known_at_end = as_of(data, end, policy)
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
        # Like the interventions, comparisons belong to simulate and may name its assumption sets.
        # So do pipelines and the absences in a scenario's own calendars: they can need durations that
        # this model lacks, or name a local time that a clock change skips or repeats.
        ignored = {
            "comparisons": (),
            "scenarios": tuple(
                entry.model_copy(
                    update={
                        "pipeline": None,
                        "calendars": tuple(item.model_copy(update={"absences": ()}) for item in entry.calendars),
                    }
                )
                for entry in scenarios.scenarios
            ),
        }
        experiment = build_experiment(source, scenarios.model_copy(update=ignored))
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

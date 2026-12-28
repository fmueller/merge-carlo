"""Leakage-checked empirical features at one frozen training cutoff."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, cast
from zoneinfo import ZoneInfo

from merge_carlo.attribution import AttributionConfig, resolve_attribution
from merge_carlo.completeness import stopped_by
from merge_carlo.simulation.arrivals import TemplateArrival, WeekTemplate
from merge_carlo.simulation.calendars import time_zone
from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.store import CISource, Status, known_from

Decision = Literal["approved", "changes_requested"]
# GitHub does not say why it returns nothing, so `unavailable` is never certain to be a refusal.
Refusal = Literal["authentication", "permission", "unavailable"]

# A review that is still DISMISSED in a view was a decision withdrawn by then, or its
# original state is not recorded. The second kind may have been only a comment.
SUBSTANTIVE_REVIEW_STATES = frozenset(("APPROVED", "CHANGES_REQUESTED", "DISMISSED"))
READINESS_BASES = ("observed_event", "supported_reconstruction", "created_at_proxy", "unknown")
LIFECYCLE_EXCLUSIONS = ("reopened", "repeated_readiness_cycle", "incomplete_lifecycle", "unknown_readiness")
INCOMPLETE_HINT = "`merge-carlo inspect` names what is missing and what to do"


class IncompleteCollectionError(ValueError):
    """A required source collection is not complete, so nothing built on it is trustworthy."""


@dataclass(frozen=True, slots=True)
class SizeSnapshot:
    """Descriptive snapshot known by the cutoff, never a historical size."""

    observed_at: datetime
    additions: int | None
    deletions: int | None
    changed_files: int | None


@dataclass(frozen=True, slots=True)
class PullRequestFeatures:
    pr_id: int
    ready_at: datetime
    author_id: str
    origin: WorkOrigin
    first_substantive_review_elapsed: timedelta | None
    first_observed_decision: Decision | None
    comment_only_reviews: int
    ready_to_merge_elapsed_completion_conditioned: timedelta | None
    fixed_horizon_eligible: bool
    reviewed_within_horizon: bool | None
    merged_within_horizon: bool | None
    size_snapshot: SizeSnapshot | None


@dataclass(frozen=True, slots=True)
class RequestedChangePrevalence:
    """First-decision prevalence among mature PRs with a known decision within the horizon."""

    numerator: int
    denominator: int
    observation_horizon: timedelta
    label: Literal["requested_change_prevalence"] = "requested_change_prevalence"


@dataclass(frozen=True, slots=True)
class ReadyToMerge:
    """Observed merge durations; censored work is intentionally not represented."""

    observations: tuple[timedelta, ...]
    label: Literal["completion_conditioned_ready_to_merge_elapsed"] = "completion_conditioned_ready_to_merge_elapsed"


@dataclass(frozen=True, slots=True)
class CIObservation:
    """One finished check on a pull-request head, never the summary of a commit.

    An `attempt` of None is unknown, so a success may follow failures that nobody
    recorded. For a commit status, `completed_at` is the time it was reported.
    A `source` of None comes from an older dataset.
    """

    pr_id: int
    observation_id: int
    conclusion: str | None
    completed_at: datetime
    runtime: timedelta | None
    source: CISource | None = None
    attempt: int | None = None


@dataclass(frozen=True, slots=True)
class AttributionCounts:
    """Readiness, origin and exclusion coverage of the pull requests in one view."""

    readiness_basis: dict[str, int]
    origin: dict[str, int]
    lifecycle_exclusion: dict[str, int]


@dataclass(frozen=True, slots=True)
class TrunkCheck:
    """One check on trunk commits, recognized by its code because its name is not stored."""

    code: str
    # Only successful runs, from the start of each to its end.
    elapsed: tuple[timedelta, ...]
    failed: int
    # Commits on which one workflow run holds it several times: a rerun, or two jobs with the same name.
    repeated: int


@dataclass(frozen=True, slots=True)
class PipelineHistory:
    """Production deployments and trunk checks known before the cutoff, kept apart from each other.

    `elapsed` has one time for each successful deployment whose statuses show when it started.
    `attempts` says how every production deployment was counted, and how many were repeats.
    """

    deployment_status: Status = "not_requested"
    elapsed: tuple[timedelta, ...] = ()
    attempts: dict[str, int] = field(default_factory=dict)
    environments: int = 0
    tasks: int = 0
    check_status: Status = "not_requested"
    checks: tuple[TrunkCheck, ...] = ()
    unfinished_checks: int = 0
    # Any other result, such as skipped or cancelled, or no known check or valid start.
    unmeasured_checks: int = 0
    # Why GitHub did not give the deployments, their statuses, and trunk with its checks, if access may be missing.
    deployment_refusal: Refusal | None = None
    status_refusal: Refusal | None = None
    check_refusal: Refusal | None = None


@dataclass(frozen=True, slots=True)
class FeatureSet:
    dataset_content_hash: str
    readiness_policy: Literal["strict", "created_at_proxy"]
    training_cutoff: datetime
    timezone: str
    outcome_horizon: timedelta
    week_templates: tuple[WeekTemplate, ...]
    pull_requests: tuple[PullRequestFeatures, ...]
    requested_change_prevalence: RequestedChangePrevalence
    ready_to_merge: ReadyToMerge
    ci_observations: tuple[CIObservation, ...]
    ci_coverage: tuple[int, int]
    # Set only when late snapshots forced a rebuild of what was known at the cutoff.
    rebuilt_history: AttributionCounts | None = None
    # Includes undated snapshots of work created at or after the cutoff. Without a rebuild, all are such work.
    observed_after_cutoff: int = 0
    # The earliest observation time of the stored list, or None for an empty one.
    pull_requests_observed_at: datetime | None = None
    # Weeks that ended by the cutoff but not by that time, so they are no templates.
    unobserved_weeks: int = 0
    pipeline: PipelineHistory = field(default_factory=PipelineHistory)


def _rows(data: Mapping[str, object], name: str) -> list[dict[str, object]]:
    rows = data.get(name)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("invalid projected feature input")
    return cast(list[dict[str, object]], rows)


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("invalid projected feature input")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid projected feature input") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("invalid projected feature input")
    try:
        return result.astimezone(UTC)
    except OverflowError:
        raise ValueError("the dataset holds a date outside the years 1 to 9999 in UTC; collect it again") from None


def _optional_timestamp(value: object) -> datetime | None:
    return None if value is None else _timestamp(value)


def _actor(row: dict[str, object]) -> str | None:
    user = row.get("user")
    if not isinstance(user, dict):
        return None
    identifier = user.get("id")
    return identifier if isinstance(identifier, str) and identifier else None


def _first_statuses(data: dict[str, object]) -> dict[tuple[object, object], object]:
    """Index collection statuses by kind and pull request. The first of several rows counts."""
    first: dict[tuple[object, object], object] = {}
    for row in _rows(data, "collection_status"):
        first.setdefault((row.get("kind"), row.get("pr_id")), row.get("status"))
    return first


def is_before(value: object, instant: datetime) -> bool:
    return value is not None and _timestamp(value) < instant


def rows_by_pull(rows: list[dict[str, object]]) -> dict[int, list[dict[str, object]]]:
    grouped: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(cast(int, row["pr_id"]), []).append(row)
    return grouped


def lifecycle_changes(events: list[dict[str, object]], *names: str) -> list[dict[str, object]]:
    """Select the named lifecycle events in the order they happened."""
    return sorted(
        (row for row in events if row["event"] in names),
        key=lambda row: (_timestamp(row["created_at"]), cast(int, row["id"])),
    )


def _closed_at(pull: dict[str, object], events: list[dict[str, object]], instant: datetime) -> object:
    changes = lifecycle_changes(events, "closed", "reopened")
    if changes:
        return changes[-1]["created_at"] if changes[-1]["event"] == "closed" else None
    return pull.get("closed_at") if is_before(pull.get("closed_at"), instant) else None


def _restore_dismissed(data: Mapping[str, object], instant: datetime) -> list[dict[str, object]]:
    """Give each dismissed review the state it had just before an instant.

    A decision dismissed earlier stays withdrawn. A comment never was a decision, so
    it is restored in either case. Only the first dismissal counts: it names the
    original state, and a later one must not change what was known before it.
    """
    first: dict[tuple[object, object], tuple[object, object]] = {}
    for event in lifecycle_changes(_rows(data, "lifecycle_events"), "review_dismissed"):
        dismissed = event.get("dismissed_review")
        if isinstance(dismissed, dict):
            key = (event["pr_id"], dismissed.get("review_id"))
            first.setdefault(key, (event["created_at"], dismissed.get("state")))

    reviews: list[dict[str, object]] = []
    for review in _rows(data, "reviews"):
        dismissed_at, original = first.get((review["pr_id"], review["id"]), (None, None))
        withdrawn = original != "commented" and is_before(dismissed_at, instant)
        if review["state"] == "DISMISSED" and isinstance(original, str) and not withdrawn:
            reviews.append({**review, "state": original.upper()})
        else:
            reviews.append(review)
    return reviews


def as_of(
    data: Mapping[str, object], instant: datetime, policy: Literal["strict", "created_at_proxy"]
) -> dict[str, object]:
    """Rebuild the projected dataset from source events strictly before an instant.

    The one exception is a later dismissal, which is read only to undo it.
    Size, head and draft state have no dated history, so they are dropped. Draft
    state is dropped even when a pull request was never updated: staying untouched
    is itself an outcome observed after the instant. A pull request last observed
    before the instant keeps that time, because nothing shows what followed it. Its
    reviews were fetched after it, so its observation time stands for theirs too,
    even for a review submitted in between.

    Work closed before the analysis start was collected only because it was reopened
    at or after the instant. It gets no attribution row, so it is neither fitted
    nor in the attribution counts.
    """
    analysis_start = _timestamp(cast(dict[str, object], data["manifest"])["analysis_start"])
    pulls = {cast(int, row["id"]): row for row in _rows(data, "pull_requests") if is_before(row["created_at"], instant)}
    events = [
        row
        for row in _rows(data, "lifecycle_events")
        if row["pr_id"] in pulls and is_before(row["created_at"], instant)
    ]
    events_by_pull = rows_by_pull(events)
    declared = {row["pr_id"]: row for row in _rows(data, "derived_features")}
    statuses = [row for row in _rows(data, "collection_status") if row["pr_id"] is None or row["pr_id"] in pulls]
    complete = {row["pr_id"] for row in statuses if row["kind"] == "lifecycle_events" and row["status"] == "complete"}
    config = AttributionConfig(readiness_policy=policy)

    observed_at = {
        pr_id: value if (value := row.get("observed_at")) is None or is_before(value, instant) else instant.isoformat()
        for pr_id, row in pulls.items()
    }
    # Exported rows are ordered by final content, so their order carries outcomes.
    known: list[dict[str, object]] = []
    features: list[dict[str, object]] = []
    for pr_id, row in sorted(pulls.items()):
        pull_events = events_by_pull.get(pr_id, [])
        pull: dict[str, object] = {
            "id": pr_id,
            "user": row.get("user"),
            "created_at": row["created_at"],
            "merged_at": row.get("merged_at") if is_before(row.get("merged_at"), instant) else None,
            "closed_at": _closed_at(row, pull_events, instant),
            "observed_at": observed_at[pr_id],
        }
        known.append(pull)
        if pr_id not in declared or is_before(pull["closed_at"], analysis_start):
            continue
        attribution = resolve_attribution(pull, pull_events, config, lifecycle_complete=pr_id in complete)
        draft_changes = lifecycle_changes(pull_events, "ready_for_review", "converted_to_draft")
        if draft_changes and draft_changes[0]["event"] == "converted_to_draft":
            # Its later ready event ends a draft cycle, so it is not the first readiness.
            opened = resolve_attribution(pull, [], config)
            attribution["ready_at"], attribution["readiness_basis"] = opened["ready_at"], opened["readiness_basis"]
        origin = {name: declared[pr_id][name] for name in ("origin", "origin_basis")}
        features.append({**attribution, **origin, "pr_id": pr_id})
    return {
        "schema_version": data["schema_version"],
        "manifest": {**cast(dict[str, object], data["manifest"]), "analysis_end": instant.isoformat()},
        "pull_requests": known,
        "reviews": [
            {**row, "observed_at": observed_at[row["pr_id"]]}
            for row in _restore_dismissed(data, instant)
            if row["pr_id"] in pulls and is_before(row.get("submitted_at"), instant)
        ],
        "lifecycle_events": events,
        "ci_observations": [],
        "derived_features": features,
        "collection_status": statuses,
    }


def count_attributions(data: Mapping[str, object]) -> AttributionCounts:
    rows = _rows(data, "derived_features")
    bases = Counter(row["readiness_basis"] for row in rows)
    origins = Counter(row["origin"] for row in rows)
    exclusions = Counter(row["fit_exclusion_reason"] for row in rows)
    return AttributionCounts(
        {basis: bases[basis] for basis in READINESS_BASES},
        {origin.value: origins[origin.value] for origin in WorkOrigin},
        {reason: exclusions[reason] for reason in LIFECYCLE_EXCLUSIONS},
    )


def _known_snapshot(row: dict[str, object], cutoff: datetime) -> bool:
    known = _optional_timestamp(known_from(row))
    return known is not None and known <= cutoff


def _late_snapshot(row: dict[str, object], cutoff: datetime) -> bool:
    known = _optional_timestamp(known_from(row))
    return known is not None and known > cutoff


def _readiness(
    pull: dict[str, object],
    events: list[dict[str, object]],
    feature: dict[str, object],
    cutoff: datetime,
    lifecycle_complete: bool,
) -> datetime | None:
    if not lifecycle_complete:
        return None
    ready_events = sorted(
        _timestamp(row["created_at"])
        for row in events
        if row.get("event") == "ready_for_review" and _timestamp(row["created_at"]) <= cutoff
    )
    event_names = [row.get("event") for row in events]
    if "reopened" in event_names or len(ready_events) > 1 or (ready_events and "converted_to_draft" in event_names):
        return None
    if ready_events:
        return ready_events[0]
    if not _known_snapshot(pull, cutoff):
        return None
    created_at = _timestamp(pull["created_at"])
    if pull.get("draft") is False and _timestamp(pull["updated_at"]) == created_at:
        return created_at
    if feature.get("readiness_policy") == "created_at_proxy":
        return created_at
    return None


def _observed_through(pulls: list[dict[str, object]]) -> datetime | None:
    """Return the time up to which the stored list shows every pull request.

    The earliest observation decides, because a later one of another pull request
    does not show that the whole list was read again. An undated pull request was
    observed at its creation at the earliest.
    """
    return min((_timestamp(row.get("observed_at") or row["created_at"]) for row in pulls), default=None)


def _complete_week_starts(analysis_start: datetime, limit: datetime, zone: ZoneInfo) -> tuple[date, ...]:
    start_local = analysis_start.astimezone(zone)
    first = start_local.date() - timedelta(days=start_local.weekday())
    if start_local != datetime.combine(first, time(), zone):
        first += timedelta(days=7)
    weeks: list[date] = []
    current = first
    while datetime.combine(current + timedelta(days=7), time(), zone).astimezone(UTC) <= limit:
        weeks.append(current)
        current += timedelta(days=7)
    return tuple(weeks)


def _size(pull: dict[str, object], cutoff: datetime) -> SizeSnapshot | None:
    if not _known_snapshot(pull, cutoff):
        return None
    return SizeSnapshot(
        _timestamp(known_from(pull)),
        cast(int | None, pull.get("additions")),
        cast(int | None, pull.get("deletions")),
        cast(int | None, pull.get("changed_files")),
    )


def _attempt(deployment: dict[str, object], statuses: list[dict[str, object]]) -> tuple[str, timedelta | None]:
    """Classify one deployment by its statuses from before the cutoff, and measure it if they show how long it ran.

    GitHub reports a rejected or cancelled deployment as `failure` or `error` too, so only a
    success is sure to have run to its end. Time before `in_progress` is waiting. A start in
    the same second as the success was reported with it, so it shows no instant deployment.
    """
    if deployment["statuses"] != "complete":
        return "incomplete_statuses", None
    times: dict[object, list[datetime]] = {}
    for row in statuses:
        if row["environment"] not in (None, deployment["environment"]):
            return "unclear_result", None
        times.setdefault(row["state"], []).append(_timestamp(row["created_at"]))
    failed = not times.keys().isdisjoint(("failure", "error"))
    if "success" not in times:
        if failed:
            return "failed", None
        return "unclear_result" if "inactive" in times else "unfinished", None
    if failed:
        return "unclear_result", None
    ended, starts = min(times["success"]), set(times.get("in_progress", ()))
    if len(starts) != 1 or (started := min(starts)) >= ended:
        return "start_unknown", None
    if any(started < at <= ended for state in ("waiting", "queued", "pending") for at in times.get(state, ())):
        return "start_unknown", None
    return "measured", ended - started


def _trunk_checks(
    data: Mapping[str, object], commits: set[object], cutoff: datetime
) -> tuple[tuple[TrunkCheck, ...], int, int]:
    """Describe each check on these trunk commits, and count its unfinished runs and those that show no duration."""
    elapsed: dict[str, list[timedelta]] = {}
    failed: Counter[str] = Counter()
    runs: Counter[tuple[str, object, object]] = Counter()
    unfinished = unmeasured = 0
    for row in _rows(data, "ci_observations"):
        if row.get("scope") != "trunk" or row["head_sha"] not in commits:
            continue
        if not is_before(row["started_at"] or row["completed_at"], cutoff):
            continue
        if not is_before(row["completed_at"], cutoff):
            unfinished += 1
            continue
        check = cast(dict[str, object], row.get("check") or {})
        code = check.get("code")
        if isinstance(code, str):
            runs[code, row["head_sha"], check["suite_id"]] += 1
        started_at = _optional_timestamp(row["started_at"])
        duration = None if started_at is None else _timestamp(row["completed_at"]) - started_at
        if (
            not isinstance(code, str)
            or duration is None
            or duration < timedelta(0)
            or row["conclusion"] not in ("success", "failure", "timed_out")
        ):
            unmeasured += 1
            continue
        measured = elapsed.setdefault(code, [])
        if row["conclusion"] == "success":
            measured.append(duration)
        else:
            failed[code] += 1
    repeated = Counter(code for code, _ in {(code, sha) for (code, sha, _), count in runs.items() if count > 1})
    checks = tuple(
        TrunkCheck(code, tuple(sorted(elapsed[code])), failed[code], repeated[code]) for code in sorted(elapsed)
    )
    return checks, unfinished, unmeasured


def observe_pipeline(data: Mapping[str, object], cutoff: datetime) -> PipelineHistory:
    """Measure the delivery history of a collected dataset with events strictly before the cutoff.

    It reads the collected dataset, not a view of `as_of`, which has no delivery history.
    A deployment or commit after the cutoff that lacks its statuses or checks leaves no gap, but a gap in
    a list itself always counts, because nothing shows where it is. So does a cutoff that the
    collection did not reach. A repository with redeployments, rollbacks or unknown
    repeats is partial, because they are not modeled.
    """

    def known(name: str) -> list[dict[str, object]]:
        return [row for row in _rows({name: [], **data}, name) if is_before(row["created_at"], cutoff)]

    collected = {
        row["kind"]: row["status"] for row in _rows(data, "collection_status") if row["status"] != "not_requested"
    }

    analysis_end = _timestamp(cast(dict[str, object], data["manifest"])["analysis_end"])

    def refusal(kind: str, scope: str | None = None, *, explained: bool = False) -> Refusal | None:
        for row in _rows(data, "collection_status"):
            if (row["kind"], row.get("scope")) == (kind, scope) and (
                row["reason"] in ("authentication", "permission")
                # A part that is not empty shows that the token has access.
                or (not explained and (row["status"], row["reason"]) == ("unavailable", "unavailable"))
            ):
                return cast(Refusal, row["reason"])
        return None

    def status(kind: str, found: object, complete: bool) -> Status:
        if kind not in collected:
            return "not_requested"
        if not found:
            return "unavailable"
        reached = all(_timestamp(row["observed_at"]) >= cutoff for row in known(kind))
        whole = complete and reached and cutoff <= analysis_end and collected[kind] == "complete"
        return "complete" if whole else "partial"

    production = [
        row for row in known("deployments") if cast(dict[str, object], row["environment"])["production"] is True
    ]
    statuses: dict[object, list[dict[str, object]]] = {}
    for row in known("deployment_statuses"):
        statuses.setdefault(row["deployment_id"], []).append(row)
    attempts = [_attempt(row, statuses.get(row["id"], [])) for row in production]
    results = Counter(result for result, _ in attempts)
    repeats = Counter(row["repeat"] for row in production)
    # A later update can return trunk to an old commit, whose checks were not trunk history before the cutoff.
    updates = [row for row in known("trunk_updates") if row["update"] != "branch_deletion"]
    checks, unfinished, unmeasured = _trunk_checks(data, {row["sha"] for row in updates}, cutoff)
    check_refusal = refusal("trunk_updates")
    if check_refusal is None and any(row["checks"] != "complete" for row in updates):
        # Trunk without a workflow run for its pushes has no check either, so only an explained refusal counts.
        check_refusal = refusal("ci_observations", "trunk", explained=True)
    return PipelineHistory(
        status(
            "deployments",
            production,
            all(row["statuses"] == "complete" and row["repeat"] in ("none", "retry") for row in production),
        ),
        tuple(sorted(elapsed for _, elapsed in attempts if elapsed is not None)),
        {
            **{
                name: results[name]
                for name in (
                    "measured",
                    "unfinished",
                    "failed",
                    "start_unknown",
                    "unclear_result",
                    "incomplete_statuses",
                )
            },
            "retries": repeats["retry"],
            "redeployments": repeats["redeployment"],
            "rollbacks": repeats["rollback"],
            "unknown_repeats": repeats[None],
        },
        len({cast(dict[str, object], row["environment"])["code"] for row in production}),
        len({row["task"] for row in production}),
        status(
            "trunk_updates",
            checks or unfinished or unmeasured,
            all(row["checks"] == "complete" for row in updates),
        ),
        checks,
        unfinished,
        unmeasured,
        refusal("deployments"),
        # The deployments need the same access, so without an explanation it is not missing.
        refusal("deployment_statuses", explained=True),
        check_refusal,
    )


def build_features(
    data: dict[str, object],
    *,
    dataset_content_hash: str,
    readiness_policy: Literal["strict", "created_at_proxy"],
    cutoff: datetime,
    timezone: str,
    outcome_horizon: timedelta,
    declared_human_reviewers: frozenset[str],
) -> FeatureSet:
    """Build immutable descriptive features using only evidence known by cutoff.

    Reviewers are substantive only when explicitly declared human and different
    from the PR author. Requested changes are prevalence, never a defect label.
    When a pull request created before the cutoff, or any of its reviews, was
    observed after it, the whole dataset is first rebuilt with `as_of`, and
    `rebuilt_history` counts that view.
    A week is a template only when it also ended by the earliest observation of
    any pull request, so a week nobody could observe never counts as empty.
    CI coverage is `(validly_attributed, observed)` and runtimes require starts.
    """
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("cutoff must be timezone aware")
    if len(dataset_content_hash) != 64 or any(
        character not in "0123456789abcdef" for character in dataset_content_hash
    ):
        raise ValueError("invalid dataset content hash")
    cutoff = cutoff.astimezone(UTC)
    if outcome_horizon <= timedelta(0):
        raise ValueError("outcome horizon must be positive")
    zone = time_zone(timezone)
    manifest = data.get("manifest")
    if data.get("schema_version") != 1 or not isinstance(manifest, dict):
        raise ValueError("invalid projected feature input")
    analysis_start = _timestamp(manifest.get("analysis_start"))
    analysis_end = _timestamp(manifest.get("analysis_end"))
    if analysis_start >= analysis_end:
        raise ValueError("invalid projected feature input")
    if _first_statuses(data).get(("pull_requests", None)) != "complete":
        raise IncompleteCollectionError(
            f"complete pull-request collection required; {stopped_by(data, 'pull_requests')}{INCOMPLETE_HINT}"
        )

    readiness_policies = {row.get("readiness_policy") for row in _rows(data, "derived_features")}
    if readiness_policies and readiness_policies != {readiness_policy}:
        raise ValueError("projected features do not match the declared readiness policy")
    # The interval above and this time stay the collected ones: a rebuild cannot certify weeks nobody
    # collected, and it moves later observations to the cutoff.
    list_observed_at = _observed_through(_rows(data, "pull_requests"))
    pipeline = observe_pipeline(data, cutoff)
    rebuilt_history = None
    earlier = {row["id"] for row in _rows(data, "pull_requests") if is_before(row["created_at"], cutoff)}
    late = [row for row in _rows(data, "pull_requests") if row["id"] not in earlier or _late_snapshot(row, cutoff)]
    with_late_reviews = {row["pr_id"] for row in _rows(data, "reviews") if _late_snapshot(row, cutoff)}
    if earlier & (with_late_reviews | {row["id"] for row in late}):
        data = as_of(data, cutoff, readiness_policy)
        rebuilt_history = count_attributions(data)
    else:
        # Every review used below was observed by the cutoff, so its dismissal was known by then.
        data = {**data, "reviews": _restore_dismissed(data, datetime.max.replace(tzinfo=UTC))}
    pulls = {cast(int, row["id"]): row for row in _rows(data, "pull_requests")}
    features = {cast(int, row["pr_id"]): row for row in _rows(data, "derived_features")}
    events_by_pr: dict[int, list[dict[str, object]]] = {}
    for row in _rows(data, "lifecycle_events"):
        created_at = _timestamp(row.get("created_at"))
        if created_at <= cutoff:
            events_by_pr.setdefault(cast(int, row["pr_id"]), []).append(row)
    reviews_by_pr: dict[int, list[dict[str, object]]] = {}
    review_observed_through: dict[int, datetime] = {}
    for row in _rows(data, "reviews"):
        observed_at = _optional_timestamp(row.get("observed_at"))
        if observed_at is not None and observed_at <= cutoff:
            pr_id = cast(int, row["pr_id"])
            review_observed_through[pr_id] = max(review_observed_through.get(pr_id, observed_at), observed_at)
        submitted_at = _optional_timestamp(row.get("submitted_at"))
        if submitted_at is not None and submitted_at <= cutoff and _known_snapshot(row, cutoff):
            reviews_by_pr.setdefault(cast(int, row["pr_id"]), []).append(row)

    collected = _first_statuses(data)
    built: list[PullRequestFeatures] = []
    for pr_id, pull in sorted(pulls.items()):
        feature = features.get(pr_id)
        if feature is None or not _known_snapshot(pull, cutoff):
            continue
        ready_at = _readiness(
            pull,
            events_by_pr.get(pr_id, []),
            feature,
            cutoff,
            collected.get(("lifecycle_events", pr_id)) == "complete",
        )
        author = _actor(pull)
        if ready_at is None or ready_at > cutoff or author is None:
            continue
        reviews_complete = collected.get(("reviews", pr_id)) == "complete"
        reviews = sorted(
            reviews_by_pr.get(pr_id, []) if reviews_complete else [],
            key=lambda row: (_timestamp(row["submitted_at"]), row["id"]),
        )
        human_reviews = [
            row
            for row in reviews
            if _actor(row) in declared_human_reviewers
            and _actor(row) != author
            and _timestamp(row["submitted_at"]) >= ready_at
        ]
        comments = sum(row.get("state") == "COMMENTED" for row in human_reviews)
        substantive = [row for row in human_reviews if row.get("state") in SUBSTANTIVE_REVIEW_STATES]
        first_review = substantive[0] if substantive else None
        first_at = _timestamp(first_review["submitted_at"]) if first_review else None
        decision: Decision | None = None
        if first_review is not None and first_review["state"] != "DISMISSED":
            decision = "approved" if first_review["state"] == "APPROVED" else "changes_requested"
        merged_at = _optional_timestamp(pull.get("merged_at"))
        if merged_at is not None and not ready_at <= merged_at <= cutoff:
            merged_at = None
        try:
            horizon_end = ready_at + outcome_horizon
        except OverflowError:
            raise ValueError(
                f"the outcome horizon of {outcome_horizon.days} days ends after the year 9999 for a pull request; "
                "choose a shorter horizon or an earlier cutoff"
            ) from None
        # Reviews are stamped after their fetch, which alone could hide a review submitted meanwhile. They are
        # requested after the pull requests, so the first time also shows that this request followed the horizon.
        mature = (
            horizon_end <= cutoff
            and reviews_complete
            and _timestamp(pull["observed_at"]) >= horizon_end
            and review_observed_through.get(pr_id, datetime.min.replace(tzinfo=UTC)) >= horizon_end
        )
        reviewed_within_horizon = None
        merged_within_horizon = None
        if mature:
            reviewed_within_horizon = first_at is not None and first_at <= horizon_end
            merged_within_horizon = merged_at is not None and merged_at <= horizon_end
        built.append(
            PullRequestFeatures(
                pr_id=pr_id,
                ready_at=ready_at,
                author_id=author,
                origin=WorkOrigin(cast(str, feature.get("origin"))),
                first_substantive_review_elapsed=first_at - ready_at if first_at else None,
                first_observed_decision=decision,
                comment_only_reviews=comments,
                ready_to_merge_elapsed_completion_conditioned=merged_at - ready_at if merged_at else None,
                fixed_horizon_eligible=mature,
                reviewed_within_horizon=reviewed_within_horizon,
                merged_within_horizon=merged_within_horizon,
                size_snapshot=_size(pull, cutoff) if rebuilt_history is None else None,
            )
        )

    limit = min(analysis_end, cutoff)
    ended_weeks = _complete_week_starts(analysis_start, limit, zone)
    week_starts = (
        () if list_observed_at is None else _complete_week_starts(analysis_start, min(limit, list_observed_at), zone)
    )
    arrivals: dict[date, list[TemplateArrival]] = {week: [] for week in week_starts}
    for built_row in built:
        local = built_row.ready_at.astimezone(zone)
        week = local.date() - timedelta(days=local.weekday())
        if week in arrivals:
            offset = local.replace(tzinfo=None) - datetime.combine(week, time())
            arrivals[week].append(TemplateArrival(offset, built_row.author_id, built_row.origin))
    templates = tuple(
        WeekTemplate(week, tuple(sorted(rows, key=lambda row: (row.offset, row.author_id))))
        for week, rows in arrivals.items()
    )

    prevalence_rows = [
        row
        for row in built
        if row.fixed_horizon_eligible
        and row.first_substantive_review_elapsed is not None
        and row.first_substantive_review_elapsed <= outcome_horizon
        and row.first_observed_decision is not None
    ]
    prevalence = RequestedChangePrevalence(
        sum(row.first_observed_decision == "changes_requested" for row in prevalence_rows),
        len(prevalence_rows),
        outcome_horizon,
    )
    merge_durations = tuple(
        row.ready_to_merge_elapsed_completion_conditioned
        for row in built
        if row.ready_to_merge_elapsed_completion_conditioned is not None
    )

    ci_complete = {
        row["pr_id"]
        for row in _rows(data, "collection_status")
        if row["kind"] == "ci_observations" and row.get("scope") is None and row["status"] == "complete"
    }
    ci_candidates: list[tuple[dict[str, object], datetime]] = []
    for ci_row in _rows(data, "ci_observations"):
        # Checks on merge groups and trunk say nothing about the head of a pull request.
        if ci_row.get("scope") not in (None, "pull_request_head") or ci_row["pr_id"] not in ci_complete:
            continue
        # A commit status has no completion time. A pending one is no result.
        reported_at = ci_row.get("created_at") if ci_row.get("conclusion") else None
        finished_at = _optional_timestamp(ci_row.get("completed_at") or reported_at)
        if finished_at is not None and finished_at <= cutoff and not _late_snapshot(ci_row, cutoff):
            ci_candidates.append((ci_row, finished_at))
    ci: list[CIObservation] = []
    for ci_row, completed_at in ci_candidates:
        pr_id = cast(int, ci_row["pr_id"])
        ci_pull = pulls.get(pr_id)
        head = ci_pull.get("head") if ci_pull and _known_snapshot(ci_pull, cutoff) else None
        if not isinstance(head, dict) or ci_row.get("head_sha") != head.get("sha"):
            continue
        started_at = _optional_timestamp(ci_row.get("started_at"))
        runtime = completed_at - started_at if started_at is not None and started_at <= completed_at else None
        ci.append(
            CIObservation(
                pr_id,
                cast(int, ci_row["id"]),
                cast(str | None, ci_row.get("conclusion")),
                completed_at,
                runtime,
                cast(CISource | None, ci_row.get("source")),
                cast(int | None, ci_row.get("attempt")),
            )
        )

    return FeatureSet(
        dataset_content_hash=dataset_content_hash,
        readiness_policy=readiness_policy,
        training_cutoff=cutoff,
        timezone=timezone,
        outcome_horizon=outcome_horizon,
        week_templates=templates,
        pull_requests=tuple(built),
        requested_change_prevalence=prevalence,
        ready_to_merge=ReadyToMerge(merge_durations),
        ci_observations=tuple(
            sorted(ci, key=lambda row: (row.pr_id, row.completed_at, row.observation_id, row.source or ""))
        ),
        ci_coverage=(len(ci), len(ci_candidates)),
        rebuilt_history=rebuilt_history,
        observed_after_cutoff=len(late),
        pull_requests_observed_at=list_observed_at,
        unobserved_weeks=len(ended_weeks) - len(week_starts),
        pipeline=pipeline,
    )

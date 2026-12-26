"""Reconcile bounded GitHub collections into one atomic projected extraction."""

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal, cast, get_args
from uuid import uuid4

from pydantic import ValidationError

from merge_carlo.attribution import AttributionConfig, resolve_attribution
from merge_carlo.completeness import reason_to_keep
from merge_carlo.github import Collection, GitHubTransport
from merge_carlo.store import (
    QUEUE_KINDS,
    Batch,
    CIScope,
    CollectedScope,
    Kind,
    Manifest,
    ProjectedStore,
    Reason,
    RemovalReason,
    Status,
    StoreError,
    project_dismissal,
    project_observation,
)

# GitHub's REST name for the event the projected schema calls converted_to_draft.
_EVENT_ALIASES = {"convert_to_draft": "converted_to_draft"}
# A commit status has one state where a check run has a status and a conclusion.
_STATUS_STATES = {
    "pending": ("pending", None),
    "success": ("completed", "success"),
    "failure": ("completed", "failure"),
    "error": ("completed", "error"),
}
_QUEUE_EVENTS = {
    "AddedToMergeQueueEvent": "added_to_merge_queue",
    "RemovedFromMergeQueueEvent": "removed_from_merge_queue",
}
_QUEUE_SETTINGS = {
    "check_response_timeout_minutes": "checkResponseTimeout",
    "max_entries_to_build": "maximumEntriesToBuild",
    "max_entries_to_merge": "maximumEntriesToMerge",
    "min_entries_to_merge": "minimumEntriesToMerge",
    "min_entries_to_merge_wait_minutes": "minimumEntriesToMergeWaitTime",
    "merge_method": "mergeMethod",
    "merging_strategy": "mergingStrategy",
}
_EVENTS = {"ready_for_review", "converted_to_draft", "closed", "reopened", "merged", "review_dismissed"}


class SourceError(StoreError):
    """Source metadata is unavailable; no valid extraction can be identified."""


def _batch(
    kind: Kind,
    results: list[Collection],
    fetched_at: datetime,
    pr_id: int | None = None,
    scope: CollectedScope | None = None,
) -> Batch:
    """Reconcile fetched collections. `fetched_at` must not precede the arrival of any of their pages."""

    def rank(row: dict[str, object]) -> tuple[datetime, str, datetime]:
        content = json.dumps({name: value for name, value in row.items() if name != "observed_at"}, sort_keys=True)
        if kind != "pull_requests":
            return fetched_at, content, fetched_at
        updated_at, observed_at = (datetime.fromisoformat(str(row[name])) for name in ("updated_at", "observed_at"))
        return updated_at, content, observed_at

    # A check run and a commit status can share an ID.
    records: dict[tuple[object, object], dict[str, object]] = {}
    reasons = [cast(Reason, result.reason) for result in results if result.status != "complete"]
    for result in results:
        for raw, requested_at in zip(result.records, result.requested_at, strict=True):
            event = raw.get("event")
            if kind == "lifecycle_events" and isinstance(event, str):
                event = _EVENT_ALIASES.get(event, event)
                if event not in _EVENTS:
                    continue
                raw = {**raw, "event": event}
                if event == "review_dismissed":
                    # Always stored, so an unknown value differs from an older dataset, which lacks the field.
                    raw["dismissed_review"] = project_dismissal(raw.get("dismissed_review"))
            times = {"observed_at": fetched_at}
            if kind == "pull_requests":
                times = {"observed_at": requested_at, "fetched_at": fetched_at}
            try:
                row = project_observation(kind, {**raw, **times})
            except StoreError:
                reasons.append("invalid_record")
                continue
            identifier = (row.get("source"), row["id"])
            previous = records.get(identifier)
            if previous is not None and previous.get("check") != row.get("check"):
                # Two pages disagree on what identifies a check, such as after a rename. No result is missing, so the
                # differing part becomes unknown instead of a conflict.
                old, new = (cast(dict[str, object], item["check"]) for item in (previous, row))
                row["check"] = {name: value if new[name] == value else None for name, value in old.items()}
                previous = {**previous, "check": row["check"]}
            if previous is not None and previous != row:
                # Updated PR snapshots supersede older ones; equal-time conflicts
                # and mutable child conflicts remain explicitly incomplete.
                # The same snapshot on two pages is no conflict: the later request saw it unchanged.
                (old_time, old_content, _), (new_time, new_content, _) = rank(previous), rank(row)
                if old_time == new_time and old_content != new_content:
                    reasons.append("conflicting_records")
                row = max(previous, row, key=rank)
            records[identifier] = row
    status = "partial" if reasons else "complete"
    # Without the checks of one CI source, an empty other source is no answer either.
    unavailable = [result.status == "unavailable" for result in results]
    if not records and (any(unavailable) if kind == "ci_observations" else all(unavailable)):
        status = "unavailable"
    return Batch(kind, list(records.values()), pr_id=pr_id, scope=scope, status=status, reason=reason_to_keep(reasons))


def _number(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _linked_id(raw: dict[str, object], name: str) -> int | None:
    """Return the ID of an object nested in a check run, such as its app or check suite."""
    linked = raw.get(name)
    return _number(linked.get("id")) if isinstance(linked, dict) else None


def _check_run(raw: dict[str, object], sha: object, scope: CIScope, attempt: int | None = None) -> dict[str, object]:
    return {
        "id": raw.get("id"),
        "source": "check_run",
        "scope": scope,
        # A run on another commit loses its SHA here, so the projection rejects it.
        "head_sha": sha if raw.get("head_sha") == sha else None,
        "attempt": attempt,
        "status": raw.get("status"),
        "conclusion": raw.get("conclusion"),
        "started_at": raw.get("started_at"),
        "completed_at": raw.get("completed_at"),
        "check": {
            "name": raw.get("name"),
            "app_id": _linked_id(raw, "app"),
            "suite_id": _linked_id(raw, "check_suite"),
        },
    }


def _collect_ci(transport: GitHubTransport, base: str, pull: dict[str, object], clock: Callable[[], datetime]) -> Batch:
    """Read both kinds of checks on the head commit stored for a pull request.

    `filter=all` includes reruns, which GitHub leaves out by default. No response
    numbers them, and older ones may be deleted, so the attempt stays unknown.
    """
    pr_id = cast(int, pull["id"])
    if pull["head"] is None:
        return Batch("ci_observations", [], pr_id=pr_id, status="unavailable", reason="unavailable")
    sha = cast(dict[str, object], pull["head"])["sha"]

    def commit_status(raw: dict[str, object]) -> dict[str, object]:
        status, conclusion = _STATUS_STATES.get(str(raw.get("state")), (None, None))
        return {
            "id": raw.get("id"),
            "source": "commit_status",
            "scope": "pull_request_head",
            # The response does not repeat the commit it was requested for.
            "head_sha": sha,
            "status": status,
            "conclusion": conclusion,
            "created_at": raw.get("created_at"),
            "check": {"name": raw.get("context")},
        }

    commit = f"{base}/commits/{sha}"
    runs = transport.collect(f"{commit}/check-runs?filter=all&per_page=100", records_key="check_runs")
    statuses = transport.collect(f"{commit}/statuses?per_page=100")
    results = [
        replace(runs, records=[_check_run(raw, sha, "pull_request_head") for raw in runs.records]),
        replace(statuses, records=[commit_status(raw) for raw in statuses.records]),
    ]
    return _batch("ci_observations", results, clock(), pr_id)


def _gap(transport: GitHubTransport, status: Status, reason: str | None) -> Collection:
    """An answer without records that only says why a collection is not complete."""
    return Collection(
        transport.api_version, cast(Literal["complete", "partial", "unavailable"], status), reason, [], []
    )


def _group_checks(transport: GitHubTransport, base: str, sha: object) -> list[Collection]:
    """Read the checks that GitHub Actions ran for the merge group with this commit.

    A workflow run states the event that started it. That shows that the commit belongs to
    a merge group, and tells the checks of the group from those of trunk, which can move to
    the same commit. Checks of other services state no event, so they are left out. A run
    without a rerun shows that its checks are first attempts, so runs are read last.
    """
    checks = transport.collect(f"{base}/commits/{sha}/check-runs?filter=all&per_page=100", records_key="check_runs")
    query = f"head_sha={sha}&event=merge_group&per_page=100"
    runs = transport.collect(f"{base}/actions/runs?{query}", records_key="workflow_runs")
    found = [run for run in runs.records if run.get("event") == "merge_group" and run.get("head_sha") == sha]
    if not found:
        missing = _gap(transport, "unavailable", runs.reason or "unavailable")
        return [missing, _gap(transport, checks.status, checks.reason)]
    attempts = {_number(run.get("check_suite_id")): 1 if run.get("run_attempt") == 1 else None for run in found}
    suites = [_linked_id(raw, "check_suite") for raw in checks.records]
    results = [_gap(transport, runs.status, runs.reason)]
    # A run that does not match the request, or a run or check that names no suite, cannot be linked, so a check of the
    # group may be missing.
    if len(found) < len(runs.records) or None in attempts or None in suites:
        results.append(_gap(transport, "partial", "invalid_record"))
    # GitHub may have deleted the checks of a run it still lists, and one that has not ended may get more.
    ended = all(run.get("status") == "completed" for run in found)
    if checks.status == "complete" and not (ended and attempts.keys() <= set(suites)):
        results.append(_gap(transport, "unavailable", "unavailable"))
    rows = [
        _check_run(raw, sha, "merge_group", attempts[suite])
        for raw, suite in zip(checks.records, suites, strict=True)
        if suite is not None and suite in attempts
    ]
    return [*results, replace(checks, records=rows, requested_at=checks.requested_at[: len(rows)])]


def _collect_queue(
    transport: GitHubTransport, repository: str, pull: dict[str, object], clock: Callable[[], datetime]
) -> list[Batch]:
    """Read the merge queue events of a pull request and the checks of the groups it left."""
    pr_id = cast(int, pull["id"])
    owner, name = repository.split("/")

    def event(raw: dict[str, object]) -> dict[str, object]:
        commit, reason = raw.get("beforeCommit"), raw.get("reason")
        return {
            "id": raw.get("id"),
            "event": _QUEUE_EVENTS.get(str(raw.get("__typename"))),
            "created_at": raw.get("createdAt"),
            "reason": reason if reason in get_args(RemovalReason) else None,
            "before_sha": commit.get("oid") if isinstance(commit, dict) else commit,
        }

    answer = transport.query("merge_queue_events", {"owner": owner, "name": name, "number": cast(int, pull["number"])})
    events = _batch(
        "merge_queue_events", [replace(answer, records=[event(raw) for raw in answer.records])], clock(), pr_id
    )
    results = [_gap(transport, events.status, events.reason)]
    for sha in dict.fromkeys(row["before_sha"] for row in events.records if row["event"] == "removed_from_merge_queue"):
        if sha is None:
            results.append(_gap(transport, "unavailable", "unavailable"))
        else:
            results.extend(_group_checks(transport, f"/repos/{repository}", sha))
    return [events, _batch("ci_observations", results, clock(), pr_id, "merge_group")]


def _collect_queue_configuration(transport: GitHubTransport, repository: str, clock: Callable[[], datetime]) -> Batch:
    """Read the current settings of the default branch's queue. No answer is unknown, never "no queue"."""
    owner, name = repository.split("/")
    answer = transport.query("merge_queue_configuration", {"owner": owner, "name": name})
    rows = [
        {"id": raw.get("id"), **{stored: settings.get(source) for stored, source in _QUEUE_SETTINGS.items()}}
        for raw in answer.records
        if isinstance(settings := raw.get("configuration"), dict)
    ]
    answer = replace(answer, records=rows) if rows else _gap(transport, "unavailable", answer.reason or "unavailable")
    return _batch("merge_queue_configuration", [answer], clock())


def collect_cohort(
    transport: GitHubTransport,
    store: ProjectedStore,
    repository: str,
    analysis_start: datetime,
    analysis_end: datetime,
    *,
    resume: bool = False,
    attribution: AttributionConfig | None = None,
    ci: bool = False,
    merge_queue: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Manifest:
    """Always start at page one; no update-time cutoff or stored offset.

    The half-open cohort includes creations in the interval and carry-in work
    whose latest close does not precede it. Snapshot reconciliation is not a
    point-in-time GitHub transaction. Checks on head commits are requested only
    with `ci`, and merge queue history with the checks of its groups only with
    `merge_queue`. A failed request for them leaves the other collections unaffected.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository) or repository.split("/")[1] in {".", ".."}:
        raise StoreError("invalid repository")
    base = f"/repos/{repository}"
    metadata = transport.collect(base, single=True)
    if metadata.status != "complete" or len(metadata.records) != 1:
        raise SourceError("repository identity unavailable")
    try:
        manifest = Manifest(
            id=uuid4(),
            repository_id=cast(int, metadata.records[0].get("id")),
            api_version=transport.api_version,
            analysis_start=analysis_start,
            analysis_end=analysis_end,
            retrieved_at=clock(),
        )
    except ValidationError:
        raise StoreError("invalid collection input") from None
    existing = store.manifests()
    if resume:
        if len(existing) != 1:
            raise StoreError("resume requires one existing extraction")
        prior = existing[0]
        if (prior.repository_id, prior.analysis_start, prior.analysis_end, prior.api_version) != (
            manifest.repository_id,
            manifest.analysis_start,
            manifest.analysis_end,
            manifest.api_version,
        ):
            raise StoreError("resume identity mismatch")
        manifest = manifest.model_copy(update={"id": prior.id})
    elif existing:
        raise StoreError("existing extraction requires resume")
    else:
        store.save(manifest, [Batch("pull_requests", [], status="partial", reason="interrupted")])

    attribution = attribution or AttributionConfig()
    # The list of all states comes last: its last page holds every pull request created before that request, so
    # no stored observation time is later than a time up to which the list is known to be complete.
    results = [
        transport.collect(f"{base}/pulls?state={state}&sort=created&direction=asc&per_page=100", stamp=clock)
        for state in ("open", "all")
    ]
    pulls = _batch("pull_requests", results, clock())
    pulls.records[:] = [
        row
        for row in pulls.records
        if datetime.fromisoformat(str(row["created_at"])) < manifest.analysis_end
        and (
            datetime.fromisoformat(str(row["created_at"])) >= manifest.analysis_start
            or row["state"] == "open"
            or row["closed_at"] is None
            or datetime.fromisoformat(str(row["closed_at"])) >= manifest.analysis_start
        )
    ]
    batches = [pulls]
    for row in pulls.records:
        pr_id = cast(int, row["id"])
        lifecycle: Batch | None = None
        children: tuple[tuple[Kind, str], ...] = (
            ("reviews", f"{base}/pulls/{row['number']}/reviews?per_page=100"),
            ("lifecycle_events", f"{base}/issues/{row['number']}/events?per_page=100"),
        )
        for kind, path in children:
            result = transport.collect(path)
            batch = _batch(kind, [result], clock(), pr_id)
            batches.append(batch)
            if kind == "lifecycle_events":
                lifecycle = batch
        assert lifecycle is not None
        feature = resolve_attribution(
            row,
            lifecycle.records,
            attribution,
            lifecycle_complete=lifecycle.status == "complete",
        )
        batches.append(Batch("derived_features", [dict(feature)], pr_id=pr_id))
    interrupted = {"status": "unavailable", "reason": "interrupted"}
    pending = interrupted if ci else {"status": "not_requested"}
    checks = [Batch("ci_observations", [], pr_id=cast(int, row["id"]), **pending) for row in pulls.records]
    queue: list[Batch] = []
    if merge_queue:
        queue.append(Batch("merge_queue_configuration", [], **interrupted))
        for row in pulls.records:
            pr_id = cast(int, row["id"])
            queue.append(Batch("merge_queue_events", [], pr_id=pr_id, **interrupted))
            queue.append(Batch("ci_observations", [], pr_id=pr_id, scope="merge_group", **interrupted))
    if ci or merge_queue:
        # Optional requests come last, after a save of the core data. If optional data is already stored, the whole
        # earlier dataset stays until its replacements are here, because GitHub may have deleted it.
        stored = store.export(manifest.id)
        if not any(stored.get(kind) for kind in ("ci_observations", *QUEUE_KINDS)):
            store.save(manifest.model_copy(update={"retrieved_at": clock()}), [*batches, *checks, *queue])
    if ci:
        checks = [_collect_ci(transport, base, row, clock) for row in pulls.records]
    if merge_queue:
        queue = [_collect_queue_configuration(transport, repository, clock)]
        for row in pulls.records:
            queue.extend(_collect_queue(transport, repository, row, clock))
    manifest = manifest.model_copy(update={"retrieved_at": clock()})
    store.save(manifest, [*batches, *checks, *queue])
    return manifest

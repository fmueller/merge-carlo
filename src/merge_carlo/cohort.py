"""Reconcile bounded GitHub collections into one atomic projected extraction."""

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from pydantic import ValidationError

from merge_carlo.attribution import AttributionConfig, resolve_attribution
from merge_carlo.completeness import reason_to_keep
from merge_carlo.github import Collection, GitHubTransport
from merge_carlo.store import (
    Batch,
    Kind,
    Manifest,
    ProjectedStore,
    Reason,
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
_EVENTS = {"ready_for_review", "converted_to_draft", "closed", "reopened", "merged", "review_dismissed"}


class SourceError(StoreError):
    """Source metadata is unavailable; no valid extraction can be identified."""


def _batch(kind: Kind, results: list[Collection], fetched_at: datetime, pr_id: int | None = None) -> Batch:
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
    return Batch(kind, list(records.values()), pr_id=pr_id, status=status, reason=reason_to_keep(reasons))


def _collect_ci(transport: GitHubTransport, base: str, pull: dict[str, object], clock: Callable[[], datetime]) -> Batch:
    """Read both kinds of checks on the head commit stored for a pull request.

    `filter=all` includes reruns, which GitHub leaves out by default. No response
    numbers them, and older ones may be deleted, so the attempt stays unknown.
    """
    pr_id = cast(int, pull["id"])
    if pull["head"] is None:
        return Batch("ci_observations", [], pr_id=pr_id, status="unavailable", reason="unavailable")
    sha = cast(dict[str, object], pull["head"])["sha"]

    def check_run(raw: dict[str, object]) -> dict[str, object]:
        return {
            "id": raw.get("id"),
            "source": "check_run",
            "scope": "pull_request_head",
            # A run on another commit loses its SHA here, so the projection rejects it.
            "head_sha": sha if raw.get("head_sha") == sha else None,
            "status": raw.get("status"),
            "conclusion": raw.get("conclusion"),
            "started_at": raw.get("started_at"),
            "completed_at": raw.get("completed_at"),
        }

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
        }

    commit = f"{base}/commits/{sha}"
    runs = transport.collect(f"{commit}/check-runs?filter=all&per_page=100", records_key="check_runs")
    statuses = transport.collect(f"{commit}/statuses?per_page=100")
    results = [
        replace(runs, records=[check_run(raw) for raw in runs.records]),
        replace(statuses, records=[commit_status(raw) for raw in statuses.records]),
    ]
    return _batch("ci_observations", results, clock(), pr_id)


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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Manifest:
    """Always start at page one; no update-time cutoff or stored offset.

    The half-open cohort includes creations in the interval and carry-in work
    whose latest close does not precede it. Snapshot reconciliation is not a
    point-in-time GitHub transaction. Checks on head commits are requested only
    with `ci`, and a failed request for them leaves the other collections unaffected.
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
    pending = {"status": "unavailable", "reason": "interrupted"} if ci else {"status": "not_requested"}
    checks = [Batch("ci_observations", [], pr_id=cast(int, row["id"]), **pending) for row in pulls.records]
    if ci:
        # Optional requests come last, after a save of the core data. If checks are already stored, the whole
        # earlier dataset stays until their replacements are here, because GitHub may have deleted them.
        if not store.export(manifest.id)["ci_observations"]:
            store.save(manifest.model_copy(update={"retrieved_at": clock()}), [*batches, *checks])
        checks = [_collect_ci(transport, base, row, clock) for row in pulls.records]
    manifest = manifest.model_copy(update={"retrieved_at": clock()})
    store.save(manifest, [*batches, *checks])
    return manifest

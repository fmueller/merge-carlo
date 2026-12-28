"""Reconcile bounded GitHub collections into one atomic projected extraction."""

import json
import re
from collections import Counter
from collections.abc import Callable
from collections.abc import Collection as AbstractCollection
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import groupby, pairwise
from typing import Literal, cast, get_args
from urllib.parse import quote
from uuid import uuid4

from pydantic import ValidationError

from merge_carlo.attribution import AttributionConfig, resolve_attribution
from merge_carlo.completeness import FAILED_STATES, describe_repository_failure, in_production, reason_to_keep
from merge_carlo.github import Collection, GitHubTransport
from merge_carlo.store import (
    DELIVERY_KINDS,
    QUEUE_KINDS,
    UNSTATED_KINDS,
    Batch,
    CIScope,
    CollectedScope,
    Kind,
    Manifest,
    ProjectedStore,
    Reason,
    RemovalReason,
    Repeat,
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
# GitHub deletes older deployment statuses, except the current one.
_STATUS_RETENTION = timedelta(days=90)
_EVENTS = {"ready_for_review", "converted_to_draft", "closed", "reopened", "merged", "review_dismissed"}


class SourceError(StoreError):
    """Source metadata is unavailable; no valid extraction can be identified. The message says why and what to do."""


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


def _check_run(
    raw: dict[str, object],
    sha: object,
    scope: CIScope,
    attempt: int | None = None,
    whole: bool | None = None,
    unread: str | None = None,
) -> dict[str, object]:
    return {
        "id": raw.get("id"),
        "source": "check_run",
        "scope": scope,
        # A run on another commit loses its SHA here, so the projection rejects it.
        "head_sha": sha if raw.get("head_sha") == sha else None,
        "attempt": attempt,
        "first_attempt_complete": whole,
        "job_list_reason": unread,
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

    `filter=all` includes reruns, which GitHub leaves out by default. Neither response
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


def _quote(name: str) -> str:
    """Encode a branch name. One that is no valid Unicode then names no branch instead of raising."""
    return quote(name, safe="", errors="replace")


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(cast(str, value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def _first_attempt_whole(jobs: list[tuple[int, dict[str, object]]], latest: int, began: datetime | None) -> bool:
    """Say if the `jobs`, each with its attempt, show every job of the first attempt as one of it.

    GitHub does not document how it lists a job that a later attempt did not repeat. If only the
    later attempt has it, the first must not pass for whole without it. So no later attempt may have
    more jobs of one name than the first. Two jobs can share a name, so each later job must also
    be a copy, with the times of an earlier one, or start after the repeat began. That is known for the
    `latest` attempt only. Any other one began after the first ended.
    """
    names: dict[int, Counter[object]] = {1: Counter()}
    ran = []
    for attempt, job in jobs:
        name = job.get("name")
        names.setdefault(attempt, Counter())[name] += 1
        # A skipped job took no part, so it cannot change the time.
        if job.get("conclusion") != "skipped":
            start, end = _moment(job.get("started_at")), _moment(job.get("completed_at"))
            if start is None or end is None:
                return False
            ran.append((attempt, name, start, end))
    ended = max((end for attempt, _, _, end in ran if attempt == 1), default=None)
    # Not `>`, which is false as soon as the first attempt has a job that the later one lacks.
    if ended is None or began is None or began < ended or any(not later <= names[1] for later in names.values()):
        return False
    return all(
        attempt == 1
        or start >= (began if attempt == latest else ended)
        or any(earlier < attempt and other == [name, start, end] for earlier, *other in ran)
        for attempt, name, start, end in ran
    )


def _job_attempts(
    transport: GitHubTransport, base: str, run: dict[str, object], checks: list[dict[str, object]]
) -> tuple[list[int | None], bool, str | None]:
    """Read the attempt of each of the `checks` of a repeated workflow run from the jobs of the run.

    Also say if all checks of the first attempt are among them, and why the list of jobs broke off.
    Any job or check without a counterpart leaves that open. Names are only compared here.
    """
    number, latest = run.get("id"), run.get("run_attempt")
    unknown: list[int | None] = [None] * len(checks)
    if type(number) is not int or type(latest) is not int:
        return unknown, False, None
    answer = transport.collect(f"{base}/actions/runs/{number}/jobs?filter=all&per_page=100", records_key="jobs")
    if answer.status != "complete":
        return unknown, False, answer.reason
    stated: dict[str, list[int | None]] = {}
    jobs = []
    for job in answer.records:
        attempt = job.get("run_attempt")
        fits = job.get("run_id") == number and job.get("head_sha") == run.get("head_sha")
        known = attempt if fits and type(attempt) is int and 1 <= attempt <= latest else None
        # GitHub ignores the case of a repository name.
        stated.setdefault(str(job.get("check_run_url")).lower(), []).append(known)
        if known is not None and isinstance(job.get("name"), str):
            jobs.append((known, job))
    urls = [f"https://api.github.com{base}/check-runs/{raw.get('id')}".lower() for raw in checks]
    # Two jobs of one check run contradict each other.
    attempts = [found[0] if len(found := stated.get(url, [])) == 1 else None for url in urls]
    first = {url for url, found in stated.items() if 1 in found}
    whole = (
        len(jobs) == len(answer.records)
        and None not in attempts
        and first <= set(urls)
        and _first_attempt_whole(jobs, latest, _moment(run.get("run_started_at")))
    )
    return attempts, whole, None


def _run_checks(
    transport: GitHubTransport, base: str, sha: object, scope: CollectedScope, branch: str = ""
) -> list[Collection]:
    """Read the checks that GitHub Actions ran for a merge group, or for a push to trunk, with this commit.

    A workflow run states the event that started it. That shows that the commit belongs to
    a merge group, and tells the checks of the group from those of trunk, which can move to
    the same commit. Checks of other services state no event, so they are left out. A run
    without a rerun shows that its checks are first attempts, so runs are read after them.
    For a repeated run of a merge group, its jobs state the attempts.
    A commit can be pushed to several branches, so trunk checks also need the `branch`.
    """
    event = "merge_group" if scope == "merge_group" else "push"
    checks = transport.collect(f"{base}/commits/{sha}/check-runs?filter=all&per_page=100", records_key="check_runs")
    query = f"head_sha={sha}&event={event}&per_page=100"
    if branch:
        query += f"&branch={_quote(branch)}"
    runs = transport.collect(f"{base}/actions/runs?{query}", records_key="workflow_runs")
    found = [
        run
        for run in runs.records
        if run.get("event") == event and run.get("head_sha") == sha and branch in ("", run.get("head_branch"))
    ]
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
    repeated = {_number(run.get("check_suite_id")): run for run in found if run.get("run_attempt") != 1}
    rows = []
    for suite, attempt in attempts.items():
        own = [raw for raw, linked in zip(checks.records, suites, strict=True) if suite is not None and linked == suite]
        numbers, whole, unread = [attempt] * len(own), None, None
        if own and scope == "merge_group" and suite in repeated:
            numbers, whole, unread = _job_attempts(transport, base, repeated[suite], own)
            if unread == "credential_in_response":
                # Any other reason leaves the checks complete and is only stored with them.
                results.append(_gap(transport, "partial", unread))
        rows += [_check_run(raw, sha, scope, number, whole, unread) for raw, number in zip(own, numbers, strict=True)]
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
            results.extend(_run_checks(transport, f"/repos/{repository}", sha, "merge_group"))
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


def _time(row: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(row["created_at"]))


def _mark_repeats(deployments: list[dict[str, object]]) -> list[tuple[dict[str, object], list[dict[str, object]]]]:
    """Compare each deployment with all earlier ones to the same environment, by commit and task only.

    `rollback`: a commit deployed before, after another one. The commit of the deployment just
    before, with a task that already ran since that commit came or returned, is a retry or a
    redeployment. This depends on the result of the latest attempt, so these deployments are
    returned with it. Several attempts in one second may each be the latest. GitHub states no
    order within one second, so an answer that may depend on it is None, for unknown.
    """
    repeated = []
    seen: set[object] = set()
    # The commits that may be the latest one, and the latest attempts of its tasks since it came or returned, if they
    # are `known`.
    latest: set[object] = set()
    attempts: dict[object, list[dict[str, object]]] = {}
    known = True
    for _, instant in groupby(sorted(deployments, key=_time), key=_time):
        rows = list(instant)
        commits = Counter(row["sha"] for row in rows)
        new: dict[object, list[dict[str, object]]] = {}
        for row in rows:
            new.setdefault(row["task"], []).append(row)
        # One commit with different tasks gives the same answers in any order, unless it returns.
        any_order = len(commits) == 1 and len(new) == len(rows)
        for row in rows:
            sha = row["sha"]
            repeat: Repeat | None = None
            if sha not in seen:
                if any_order or commits[sha] == 1:
                    repeat = "none"
            elif sha not in latest:
                if len(rows) == 1:
                    repeat = "rollback"
            elif any_order and known:
                if row["task"] in attempts:
                    repeated.append((row, attempts[row["task"]]))
                else:
                    repeat = "none"
            row["repeat"] = repeat
        if len(commits) > 1:
            known = False
        elif commits.keys() <= latest:
            attempts |= new
        else:
            attempts, known = new, True
        latest = set(commits)
        seen |= latest
    return repeated


def _repeat_after(statuses: list[dict[str, object]], complete: bool, repeated_at: datetime) -> Repeat | None:
    """Say what a repeat of an attempt is, from the `statuses` of that attempt. None is unknown.

    Any success makes it a redeployment. A failure counts only if nothing can be missing, no other
    state came after it, and it came before the repeat. GitHub adds `inactive` to a deployment that succeeded,
    but people can set it too, so without a success it leaves the result open.
    """
    found = [row for row in statuses if in_production(row)]
    states = {row["state"] for row in found}
    if "success" in states:
        return "redeployment"
    if not found or not complete or "inactive" in states:
        return None
    ended = max(map(_time, found))
    last = {row["state"] for row in found if _time(row) == ended}
    return "retry" if last <= FAILED_STATES and ended < repeated_at else None


def _collect_each(
    transport: GitHubTransport,
    parent: Batch,
    rows: list[dict[str, object]],
    kind: Kind,
    field: str,
    read: Callable[[dict[str, object]], Batch],
    scope: CollectedScope | None = None,
) -> Batch:
    """Read one collection for all `rows` of `parent` and store in `field` how complete each part is.

    The requests share the budget of one collection. The newest rows come first, because
    GitHub deletes the oldest data first, so a limit leaves out what is least likely to exist.
    """
    if not rows:
        if parent.status == "complete":
            return Batch(kind, [], scope=scope, status="not_requested")
        return Batch(kind, [], scope=scope, status="unavailable", reason=parent.reason)
    reasons = [parent.reason] if parent.reason else []
    records: dict[object, dict[str, object]] = {}
    done: dict[object, Status] = {}
    first = transport.requests_sent
    for row in sorted(rows, key=_time, reverse=True):
        # One commit can be the result of several updates.
        part = row["sha"] if scope else row["id"]
        if part not in done:
            if transport.requests_sent - first >= transport.limits.max_requests:
                reasons.append("request_limit")
                continue
            batch = read(row)
            done[part] = batch.status
            if batch.reason:
                reasons.append(batch.reason)
            for record in batch.records:
                if records.setdefault(record["id"], record) is not record:
                    # An ID that GitHub also gave to another part. The store accepts only one of them.
                    reasons.append("conflicting_records")
                    done[part] = "partial"
        row[field] = done[part]
    status: Status = "partial" if reasons else "complete"
    if set(done.values()) == {"unavailable"}:
        status = "unavailable"
    return Batch(kind, list(records.values()), scope=scope, status=status, reason=reason_to_keep(reasons))


def _collect_deployments(
    transport: GitHubTransport,
    base: str,
    manifest: Manifest,
    production: AbstractCollection[str],
    clock: Callable[[], datetime],
) -> list[Batch]:
    """Read the deployments of the interval, and the statuses of those to a declared production environment.

    The statuses of an attempt before the interval are read, but not kept, if one inside repeats it.
    """
    declared = {name.lower() for name in production}

    def environment(name: object) -> dict[str, object] | None:
        return {"name": name, "production": str(name).lower() in declared} if name else None

    def prepare(raw: dict[str, object]) -> dict[str, object]:
        kept = {name: raw.get(name) for name in ("id", "sha", "task", "created_at")}
        return {**kept, "environment": environment(raw.get("environment"))}

    def statuses(row: dict[str, object]) -> Batch:
        answer = transport.collect(f"{base}/deployments/{row['id']}/statuses?per_page=100")
        found = [
            {
                **{name: raw.get(name) for name in ("id", "state", "created_at")},
                "deployment_id": row["id"],
                "environment": environment(raw.get("environment")),
            }
            for raw in answer.records
        ]
        fetched_at = clock()
        results = [replace(answer, records=found)]
        if answer.status == "complete" and _time(row) < fetched_at - _STATUS_RETENTION:
            results.append(_gap(transport, "partial", "unavailable"))
        return _batch("deployment_statuses", results, fetched_at)

    answer = transport.collect(f"{base}/deployments?per_page=100")
    if answer.status == "complete" and not answer.records:
        answer = _gap(transport, "unavailable", "unavailable")
    deployments = _batch("deployments", [replace(answer, records=[prepare(raw) for raw in answer.records])], clock())
    repeated = []
    # A missing deployment could turn any of these into another.
    if deployments.status == "complete":
        by_environment: dict[str, list[dict[str, object]]] = {}
        for row in deployments.records:
            place = cast(dict[str, object], row["environment"])
            if place["production"]:
                by_environment.setdefault(str(place["name"]).lower(), []).append(row)
        for rows in by_environment.values():
            repeated += _mark_repeats(rows)
    deployments.records[:] = [
        row for row in deployments.records if manifest.analysis_start <= _time(row) < manifest.analysis_end
    ]
    chosen = [row for row in deployments.records if cast(dict[str, object], row["environment"])["production"]]
    kept = {row["id"] for row in chosen}
    repeated = [(row, attempts) for row, attempts in repeated if row["id"] in kept]
    earlier = [row for _, attempts in repeated for row in attempts if _time(row) < manifest.analysis_start]
    results = _collect_each(transport, deployments, chosen + earlier, "deployment_statuses", "statuses", statuses)
    reported: dict[object, list[dict[str, object]]] = {}
    for status in results.records:
        reported.setdefault(status["deployment_id"], []).append(status)
    for row, attempts in repeated:
        answers = {
            _repeat_after(reported.get(attempt["id"], []), attempt["statuses"] == "complete", _time(row))
            for attempt in attempts
        }
        row["repeat"] = answers.pop() if len(answers) == 1 else None
    results.records[:] = [row for row in results.records if row["deployment_id"] in kept]
    return [deployments, results]


def _collect_trunk(
    transport: GitHubTransport, base: str, manifest: Manifest, branch: object, clock: Callable[[], datetime]
) -> list[Batch]:
    """Read how the default branch changed in the interval, and the checks of each new state.

    Each update names the commit before and after it. So an unbroken chain from an update
    before the interval shows that none is missing, even if the list breaks off earlier.
    It must exist all the time, because without it another branch was the default. So its
    creation is no such start, and a deletion breaks the chain.
    """
    if not isinstance(branch, str) or not branch:
        missing = Batch("trunk_updates", [], status="unavailable", reason="unavailable")
        return [missing, Batch("ci_observations", [], scope="trunk", status="unavailable", reason="unavailable")]
    answer = transport.collect(f"{base}/activity?ref={_quote(f'refs/heads/{branch}')}&per_page=100")
    # GitHub sends the newest first. Reversed, updates of the same second keep their order.
    rows = [
        {
            "id": raw.get("id"),
            "update": raw.get("activity_type"),
            "before_sha": raw.get("before"),
            "sha": raw.get("after"),
            "created_at": raw.get("timestamp"),
        }
        for raw in reversed(answer.records)
    ]
    # Here only a record that cannot be used makes the list incomplete, because the chain covers a list that breaks off.
    listed = _batch("trunk_updates", [replace(answer, records=rows, status="complete")], clock())
    history = sorted(listed.records, key=_time)
    inside = [row for row in history if manifest.analysis_start <= _time(row) < manifest.analysis_end]
    earlier = [row for row in history if _time(row) < manifest.analysis_start]
    later = [row for row in history if _time(row) >= manifest.analysis_end]
    chain = [*earlier[-1:], *inside, *later[:1]]
    unbroken = all(old["sha"] == new["before_sha"] for old, new in pairwise(chain)) and all(
        row["update"] != "branch_deletion" for row in chain
    )
    # A leaked token must be reported, whatever else is known.
    leaked = answer.reason == "credential_in_response"
    if earlier and unbroken and listed.status == "complete" and not leaked:
        updates = Batch("trunk_updates", inside)
    else:
        status: Status = "partial" if history else "unavailable"
        reasons = [cast(Reason, reason) for reason in (answer.reason, listed.reason) if reason]
        updates = Batch("trunk_updates", inside, status=status, reason=reason_to_keep(reasons) or "unavailable")

    def checks(row: dict[str, object]) -> Batch:
        return _batch(
            "ci_observations", _run_checks(transport, base, row["sha"], "trunk", branch), clock(), scope="trunk"
        )

    # A deletion leaves no commit to check.
    chosen = [row for row in updates.records if row["update"] != "branch_deletion"]
    return [updates, _collect_each(transport, updates, chosen, "ci_observations", "checks", checks, "trunk")]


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
    delivery: bool = False,
    production: AbstractCollection[str] = (),
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Manifest:
    """Always start at page one; no update-time cutoff or stored offset.

    The half-open cohort includes creations in the interval and carry-in work
    whose latest close does not precede it. Snapshot reconciliation is not a
    point-in-time GitHub transaction. Checks on head commits are requested only
    with `ci`, and merge queue history with the checks of its groups only with
    `merge_queue`. Deployments, updates of trunk and its checks are requested only with
    `delivery`; `production` declares the names of the production environments. A failed
    request for any of them leaves the pull requests, reviews and lifecycle events unaffected.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository) or repository.split("/")[1] in {".", ".."}:
        raise StoreError("invalid repository")
    base = f"/repos/{repository}"
    metadata = transport.collect(base, single=True)
    if metadata.status != "complete" or len(metadata.records) != 1:
        raise SourceError(describe_repository_failure(metadata.reason))
    try:
        manifest = Manifest(
            id=uuid4(),
            repository_id=cast(int, metadata.records[0].get("id")),
            api_version=transport.api_version,
            analysis_start=analysis_start,
            analysis_end=analysis_end,
            retrieved_at=clock(),
        )
    except ValidationError as error:
        if any(item["loc"] == ("repository_id",) for item in error.errors()):
            raise SourceError("GitHub returned no valid repository ID; try again later") from None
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
            raise StoreError("resume needs the repository, start, end and API version of the stored extraction")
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
    unstated = [Batch(kind, [], status="unavailable", reason="not_stated") for kind in UNSTATED_KINDS]
    history: list[Batch] = []
    if delivery:
        history = [Batch(kind, [], **interrupted) for kind in DELIVERY_KINDS]
        history += [Batch("ci_observations", [], scope="trunk", **interrupted), *unstated]
    if ci or merge_queue or delivery:
        # Optional requests come last, after a save of the core data. If optional data is already stored, the whole
        # earlier dataset stays until its replacements are here, because GitHub may have deleted it.
        stored = store.export(manifest.id)
        if not any(stored.get(kind) for kind in ("ci_observations", *QUEUE_KINDS, *DELIVERY_KINDS)):
            store.save(manifest.model_copy(update={"retrieved_at": clock()}), [*batches, *checks, *queue, *history])
    if ci:
        checks = [_collect_ci(transport, base, row, clock) for row in pulls.records]
    if merge_queue:
        queue = [_collect_queue_configuration(transport, repository, clock)]
        for row in pulls.records:
            queue.extend(_collect_queue(transport, repository, row, clock))
    if delivery:
        history = [
            *_collect_deployments(transport, base, manifest, production, clock),
            *_collect_trunk(transport, base, manifest, metadata.records[0].get("default_branch"), clock),
            *unstated,
        ]
    manifest = manifest.model_copy(update={"retrieved_at": clock()})
    store.save(manifest, [*batches, *checks, *queue, *history])
    return manifest

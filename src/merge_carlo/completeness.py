"""Say what a collected dataset is missing, and what its user can do about it."""

from collections import Counter
from collections.abc import Collection, Mapping
from datetime import datetime
from statistics import median
from typing import Literal, cast

from merge_carlo.store import DELIVERY_KINDS, UNSTATED_KINDS, CollectedScope, Kind, Reason

LISTED_COLLECTIONS = 20

# The core collections. CI, merge queue history and delivery history are optional: without them a dataset is still
# complete, and the exit code stays the same.
_KINDS = {
    "pull_requests": "pull-request list",
    "reviews": "reviews",
    "lifecycle_events": "lifecycle events",
    "derived_features": "derived features",
}
_ISSUES = "https://github.com/fmueller/merge-carlo/issues"
_REFUSED = (
    "GitHub answered in a way that merge-carlo refuses. A new attempt is unlikely to help. "
    f"Report the kind and reason at {_ISSUES}."
)
_NO_REASON = "no stored reason"
_LEAKED = "A response contained your GITHUB_TOKEN and was discarded. Revoke the token."
_AGAIN = "Repeat the collection with --resume."
# GitHub describes these deployment states as "has failed" and "experienced an error".
FAILED_STATES = {"failure", "error"}


def _raise_limit(subject: str, option: str) -> str:
    return f"{subject} than {option} allows. Repeat the collection with --resume and a higher {option}."


# A leaked token comes first, then the reasons from the hardest to fix to the easiest. The order decides which
# reason a collection keeps and which entries are listed first, so a reason that a plain new attempt fixes
# never hides one that needs more. Only `reason_to_keep` treats a stop differently.
_ADVICE: dict[Reason, str] = {
    "credential_in_response": (
        "A response contained your GITHUB_TOKEN and was discarded. Revoke the token, set a new one, "
        "then repeat the collection with --resume."
    ),
    "invalid_record": (
        "GitHub sent a record that this version of merge-carlo cannot read, and a new attempt gets the same record. "
        f"Report the kind and reason at {_ISSUES}. Unless the pull-request list is affected, calibrate still "
        "works without the missing data."
    ),
    "unsupported_encoding": _REFUSED,
    "unsafe_url": _REFUSED,
    "pagination_cycle": _REFUSED,
    "not_modified": _REFUSED,
    "invalid_validator": _REFUSED,
    "authentication": "GitHub rejected your GITHUB_TOKEN. Set a valid one, then repeat the collection with --resume.",
    "permission": (
        "GitHub denied access. Your GITHUB_TOKEN may lack read access to pull requests, or an organization policy may "
        "block it. Correct this, then repeat the collection with --resume."
    ),
    "unavailable": (
        "GitHub did not return this. Check that your GITHUB_TOKEN can read pull requests, "
        "then repeat the collection with --resume. A pull request deleted meanwhile is then left out."
    ),
    "page_limit": _raise_limit("There are more pages", "--max-pages"),
    "request_limit": _raise_limit("The collection needs more requests", "--max-requests"),
    "record_limit": _raise_limit("There are more records", "--max-records"),
    "payload_limit": _raise_limit("A page is larger", "--max-payload-bytes"),
    "invalid_payload": (
        "A response had an unexpected form, or an earlier version of merge-carlo rejected a record. Repeat the "
        "collection with --resume once. If this reason returns, further attempts are unlikely to help."
    ),
    "wait_limit": "GitHub asked for a wait of more than an hour. Repeat the collection with --resume after it.",
    "retry_limit": (
        f"GitHub kept refusing because of a rate limit or a server error. Wait at least a few minutes. {_AGAIN}"
    ),
    "conflicting_records": f"GitHub sent two different versions of one record. {_AGAIN}",
    "invalid_response": f"A response broke off or could not be read. {_AGAIN}",
    "network_error": f"The connection to GitHub failed. {_AGAIN}",
    "interrupted": f"The collection stopped before it was saved. {_AGAIN}",
    "rate_limit_stop": f"Left out, because the collection stopped early. Wait, for example for an hour. {_AGAIN}",
    "not_stated": "GitHub does not state this, so a new attempt does not help.",
}
_RANK = {reason: rank for rank, reason in enumerate(_ADVICE)}

# Why the first request failed. Nothing was collected, so there is nothing to resume.
_REPOSITORY_FAILURES: dict[str, str] = {
    "authentication": (
        "GitHub rejected your GITHUB_TOKEN. It may be mistyped, expired or revoked. Set a valid one, then repeat the "
        "command"
    ),
    "permission": (
        "GitHub denied access to the repository. GITHUB_TOKEN may be missing or lack access to it, or an organization "
        "policy may block it. Correct this, then repeat the command"
    ),
    "unavailable": (
        "GitHub did not return the repository. Check its name, and --api-version if you set it. It may not exist, or "
        "it may be private and not visible to you. A private one needs a GITHUB_TOKEN with access to it"
    ),
    "credential_in_response": (
        "a response contained your GITHUB_TOKEN and was discarded. Revoke the token, set a new one, then repeat the "
        "command"
    ),
    "wait_limit": (
        "GitHub asked for a wait of more than an hour because of a rate limit. Repeat the command after that time"
    ),
    "retry_limit": (
        "GitHub kept refusing because of a rate limit or a server error. Wait a few minutes, then repeat the command"
    ),
    "rate_limit_stop": (
        "GitHub kept refusing earlier requests because of a rate limit, so the repository was not requested. Wait, "
        "then repeat the command"
    ),
    "network_error": "the connection to GitHub failed. Check it, then repeat the command",
}
# Why a command stops that needs complete core collections. GitHub does not explain the last one.
_REFUSED_CORE = {
    "authentication": "GitHub rejected the GITHUB_TOKEN of that collection",
    "permission": "GitHub denied access to some of this data, which needs read access to pull requests",
    "rate_limit_stop": "GitHub kept refusing requests because of a rate limit, so the collection stopped early",
    "unavailable": (
        "GitHub did not return some of this data, possibly because the GITHUB_TOKEN lacked read access to pull requests"
    ),
}
# The repository permissions that each optional part needs, as GitHub names them for fine-grained tokens.
_ACCESS = {
    "CI checks": ("Checks", "Commit statuses"),
    "merge queue events": ("Merge queues", "Pull requests"),
    "merge queue settings": ("Merge queues",),
    "merge-group checks": ("Actions", "Checks"),
    "job lists of merge groups": ("Actions",),
    "deployments": ("Deployments",),
    "deployment statuses": ("Deployments",),
    "trunk updates": ("Contents",),
    "trunk checks": ("Actions", "Checks"),
}
_REFUSED_OPTIONAL = {
    "authentication": "GITHUB_TOKEN is not set, or GitHub rejected it. Set a valid token if you want this data.",
    "permission": (
        "GitHub denied access. Your GITHUB_TOKEN may lack a permission, or an organization policy may block it."
    ),
    "unavailable": (
        "GitHub returned nothing or did not find it. That can be normal, for example if there is no such data or "
        "GitHub deleted it. If you expect data, your GITHUB_TOKEN may lack access."
    ),
}


def describe_repository_failure(reason: str | None) -> str:
    """Say why the repository itself could not be read. Only a refusal is blamed on the token."""
    return _REPOSITORY_FAILURES.get(
        reason or "", f"merge-carlo could not read GitHub's answer about the repository ({reason or _NO_REASON})"
    )


def stopped_by(data: Mapping[str, object], *kinds: Kind) -> str:
    """Name each refusal of the core collections, or of those of `kinds`, as a prefix, or nothing without one."""
    found = {row["reason"] for row in _rows(data, "collection_status") if row["kind"] in (kinds or _KINDS)}
    return "".join(f"{text}; " for reason, text in _REFUSED_CORE.items() if reason in found)


def describe_access(refused: Mapping[str, Collection[str]]) -> list[str]:
    """Explain each refusal once and name the access that its parts need. `refused` holds the parts by reason."""
    lines = []
    listed: set[str] = set()
    for reason, text in _REFUSED_OPTIONAL.items():
        parts = [part for part in _ACCESS if part in refused.get(reason, ())]
        if parts:
            listed.update(parts)
            named = ", ".join(f"{part} ({', '.join(_ACCESS[part])})" for part in parts)
            lines.append(f"{reason}: {text} Read access needed for a private repository: {named}.")
    if lines:
        tokens = "A fine-grained token needs the permissions in brackets, a classic token the repo scope."
        if any("Checks" in _ACCESS[part] for part in listed):
            tokens += (
                " A fine-grained personal token cannot have Checks, so use a classic token or a GitHub App token for "
                "them."
            )
        lines.append(tokens)
    return lines


def reason_to_keep(reasons: list[Reason]) -> Reason | None:
    """Choose the one reason a collection keeps when several apply.

    A stop hides every reason but a leaked token. The collection was not fully tried, and the
    user could otherwise take data that was left out for data that GitHub does not have.
    """
    if "rate_limit_stop" in reasons and "credential_in_response" not in reasons:
        return "rate_limit_stop"
    return min(reasons, key=_RANK.__getitem__, default=None)


def _rows(data: Mapping[str, object], name: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], data[name])


def incomplete_collections(data: Mapping[str, object]) -> dict[str, object]:
    """Name the affected core collections of one extraction in an order that does not depend on how it was stored."""
    numbers = {row["id"]: row["number"] for row in _rows(data, "pull_requests")}
    kinds = list(_KINDS)

    def order(row: dict[str, object]) -> tuple[int, int, int]:
        return (
            _RANK.get(cast(Reason, row["reason"]), len(_RANK)),
            kinds.index(cast(str, row["kind"])),
            cast(int, row["pr_id"] or 0),
        )

    affected = sorted(
        (
            row
            for row in _rows(data, "collection_status")
            if row["status"] in {"partial", "unavailable"} and row["kind"] in _KINDS
        ),
        key=order,
    )
    return {
        "total": len(affected),
        "listed": [{**row, "pr_number": numbers.get(row["pr_id"])} for row in affected[:LISTED_COLLECTIONS]],
        "reasons": [
            {
                "reason": reason,
                "count": count,
                "advice": _ADVICE.get(cast(Reason, reason), "It is unclear whether a new attempt helps."),
            }
            for reason, count in Counter(row["reason"] for row in affected).items()
        ],
    }


def describe_incomplete(report: Mapping[str, object]) -> list[str]:
    """Render `incomplete_collections` as message lines, or none for a complete collection."""
    total, listed = cast(int, report["total"]), _rows(report, "listed")
    if not total:
        return []
    lines = [f"Collection incomplete. Parts affected: {total}."]
    for row in listed:
        parent = "" if row["pr_id"] is None else f" of pull request {row['pr_id']} (number {row['pr_number']})"
        lines.append(f"- {_KINDS[cast(str, row['kind'])]}{parent}: {row['reason'] or _NO_REASON}")
    if total > len(listed):
        lines.append(f"- Not listed: {total - len(listed)}. At most {LISTED_COLLECTIONS} are.")
    lines.extend(f"{row['reason'] or _NO_REASON} ({row['count']}): {row['advice']}" for row in _rows(report, "reasons"))
    return lines


def stop_summary(data: Mapping[str, object]) -> dict[str, int]:
    """Count the parts that were left out because GitHub kept refusing, separately for core and optional data."""
    kinds = [row["kind"] for row in _rows(data, "collection_status") if row["reason"] == "rate_limit_stop"]
    core = sum(kind in _KINDS for kind in kinds)
    jobs = cast(dict[str, int], _unread_job_lists(data)["incomplete_reasons"]).get("rate_limit_stop", 0)
    return {"core": core, "optional": len(kinds) - core + jobs}


def describe_stop(summary: Mapping[str, int]) -> list[str]:
    """Render `stop_summary` as a message line, or none if nothing was left out."""
    total = summary["core"] + summary["optional"]
    if not total:
        return []
    optional = "" if summary["core"] else ", all of them optional"
    return [
        "Stopped early: GitHub kept refusing requests because of a rate limit. Parts left out: "
        f"{total}{optional}. Wait, for example for an hour, then repeat the collection with --resume. It collects "
        "everything again and replaces this dataset."
    ]


def _requested(
    data: Mapping[str, object], kind: Kind, scope: CollectedScope | None = None
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Select the requested collections of one optional kind and scope, and count those without a full answer."""
    requested = [
        row
        for row in _rows(data, "collection_status")
        if row["kind"] == kind and row.get("scope") == scope and row["status"] != "not_requested"
    ]
    incomplete = Counter(cast(str, row["reason"] or _NO_REASON) for row in requested if row["status"] != "complete")
    counts: dict[str, object] = {
        "requested": len(requested),
        "incomplete": incomplete.total(),
        "incomplete_reasons": dict(sorted(incomplete.items())),
    }
    return requested, counts


def ci_summary(data: Mapping[str, object]) -> dict[str, object]:
    """Count the pull requests for which head checks were requested, and those without a full answer or any check."""
    requested, counts = _requested(data, "ci_observations")
    with_checks = {
        row["pr_id"] for row in _rows(data, "ci_observations") if row.get("scope") in (None, "pull_request_head")
    }
    without = sum(row["status"] == "complete" and row["pr_id"] not in with_checks for row in requested)
    return {**counts, "complete_without_checks": without}


def ejection_reason(removal: Mapping[str, object]) -> Literal["merge_conflict", "unknown"] | None:
    """Name the simulator's ejection reason of a removal, or None for a merge.

    Failed checks stay unknown: they do not show whether this entry, an earlier one or a
    flaky check caused the failure. An unknown removal may even have been a merge.
    """
    if removal["reason"] == "merged":
        return None
    return "merge_conflict" if removal["reason"] == "merge_conflict" else "unknown"


def _group_seconds(data: Mapping[str, object], complete: set[object]) -> dict[str, object]:
    """Measure each merge-group commit from the start of its first check to the end of its last.

    A commit counts only if all checks of the first attempts of its workflow runs are stored,
    finished and were not cancelled. Later attempts are left out, because the time would include
    the pause before them. So are skipped checks, which took no part.
    """
    groups: dict[object, list[dict[str, object]]] = {}
    for row in _rows(data, "ci_observations"):
        if row.get("scope") == "merge_group":
            groups.setdefault(row["head_sha"], []).append(row)
    seconds: list[float] = []
    for rows in groups.values():
        ran = [row for row in rows if row["conclusion"] != "skipped"]
        # Only a check of a repeated run says if the first attempt is whole.
        if any(row.get("first_attempt_complete") is False for row in rows) or any(
            row["pr_id"] not in complete or (row["attempt"] != 1 and not row.get("first_attempt_complete"))
            for row in ran
        ):
            continue
        checks = [row for row in ran if row["attempt"] == 1]
        spans = [
            (datetime.fromisoformat(str(row["started_at"])), datetime.fromisoformat(str(row["completed_at"])))
            for row in checks
            if row["status"] == "completed"
            and row["conclusion"] not in (None, "cancelled", "stale")
            and row["started_at"]
            and row["completed_at"]
        ]
        if spans and len(spans) == len(checks) and all(start <= end for start, end in spans):
            seconds.append((max(end for _, end in spans) - min(start for start, _ in spans)).total_seconds())
    return {
        "commits": len(groups),
        "measured": len(seconds),
        "minimum_seconds": min(seconds, default=None),
        "median_seconds": median(seconds) if seconds else None,
        "maximum_seconds": max(seconds, default=None),
    }


def _unread_job_lists(data: Mapping[str, object]) -> dict[str, object]:
    """Count the merge-group commits with a repeated workflow run whose list of jobs did not fully arrive."""
    reasons: dict[object, list[Reason]] = {}
    for row in _rows(data, "ci_observations"):
        if row.get("job_list_reason"):
            reasons.setdefault(row["head_sha"], []).append(cast(Reason, row["job_list_reason"]))
    counts = Counter(cast(str, reason_to_keep(found)) for found in reasons.values())
    return {"incomplete": counts.total(), "incomplete_reasons": dict(sorted(counts.items()))}


def queue_summary(data: Mapping[str, object]) -> dict[str, object]:
    """Describe the stored merge queue history. Without any event it is unavailable, never "no queue"."""
    events = cast(list[dict[str, object]], data.get("merge_queue_events", []))
    _, history = _requested(data, "merge_queue_events")
    groups, checks = _requested(data, "ci_observations", "merge_group")
    _, settings = _requested(data, "merge_queue_configuration")
    configurations = cast(list[dict[str, object]], data.get("merge_queue_configuration", []))
    removals = [row for row in events if row["event"] == "removed_from_merge_queue"]
    ejections = Counter(reason for row in removals if (reason := ejection_reason(row)) is not None)
    status = "unavailable" if not events else "partial" if history["incomplete"] else "complete"
    return {
        "history": {"status": status, **history},
        "added": len(events) - len(removals),
        "merged": len(removals) - ejections.total(),
        "ejected": dict(sorted(ejections.items())),
        "settings": {**settings, "snapshot": configurations[0] if configurations else None},
        "group_checks": checks,
        "group_verification": _group_seconds(data, {row["pr_id"] for row in groups if row["status"] == "complete"}),
        "job_lists": _unread_job_lists(data),
    }


def describe_queue(summary: Mapping[str, object]) -> list[str]:
    """Render `queue_summary` as message lines, or none if neither history nor settings were requested."""
    history, settings, checks, groups = (
        cast(dict[str, object], summary[name]) for name in ("history", "settings", "group_checks", "group_verification")
    )
    if not history["requested"] and not settings["requested"]:
        return []
    lines = []
    if history["status"] == "unavailable":
        lines.append("Merge queue history: unavailable. This does not show that the repository has no queue.")
    else:
        ejected = ", ".join(f"{name} {count}" for name, count in cast(dict[str, int], summary["ejected"]).items())
        lines.append(
            f"Merge queue history: {history['status']}. Entries: {summary['added']}. Merged: {summary['merged']}. "
            f"Other removals by reason: {ejected or 'none'}."
        )
    snapshot = cast(dict[str, object] | None, settings["snapshot"])
    refused = ", ".join(cast(dict[str, int], settings["incomplete_reasons"]))
    if snapshot:
        gap = f", but incomplete ({refused})" if refused else ""
        lines.append(
            f"Merge queue settings of the default branch as of {snapshot['observed_at']} are stored{gap}. They may "
            "not apply to earlier entries."
        )
    else:
        lines.append(f"Merge queue settings of the default branch: unavailable ({refused}).")
    lines.append(
        f"Merge-group commits with checks: {groups['commits']}. Verification time measured: {groups['measured']}."
    )
    for name, counts in (("merge queue events", history), ("merge-group checks", checks)):
        reasons = cast(dict[str, int], counts["incomplete_reasons"])
        if reasons:
            named = ", ".join(f"{reason} ({count})" for reason, count in reasons.items())
            lines.append(
                f"Optional {name} could not be fully read for {counts['incomplete']} of {counts['requested']} pull "
                f"requests: {named}. This does not affect pull requests, reviews and lifecycle events."
            )
    jobs = cast(dict[str, object], summary["job_lists"])
    if jobs["incomplete"]:
        reasons = cast(dict[str, int], jobs["incomplete_reasons"])
        named = ", ".join(f"{reason} ({count})" for reason, count in reasons.items())
        lines.append(
            f"The list of jobs of a repeated workflow run could not be read for {jobs['incomplete']} of "
            f"{groups['commits']} merge-group commits: {named}. Their verification time is not measured."
        )
    if any(
        "credential_in_response" in cast(dict[str, int], part["incomplete_reasons"])
        for part in (history, settings, checks)
    ):
        lines.append(_LEAKED)
    return lines


def in_production(row: Mapping[str, object]) -> bool:
    """Tell if a deployment or status counts. A status can name another environment than its deployment."""
    return row["environment"] is None or cast(dict[str, object], row["environment"])["production"] is True


def delivery_summary(data: Mapping[str, object]) -> dict[str, object]:
    """Describe the stored delivery history. Without a production deployment it is unavailable, never "no pipeline".

    Redeployments and rollbacks are not modeled, so they make the history partial. An unknown
    repeat could be one. A retry after a failure is modeled. A failed deployment is an observation
    of the pipeline, not a defect.
    """

    def stored(name: str) -> list[dict[str, object]]:
        return cast(list[dict[str, object]], data.get(name, []))

    requested: dict[object, dict[str, object]] = {
        (row["kind"], row.get("scope")): {"status": row["status"], "reason": row["reason"]}
        for row in _rows(data, "collection_status")
    }
    # Each is one collection of the repository. None was not asked for.
    collections: dict[str, dict[str, object] | None] = {
        **{kind: requested.get((kind, None)) for kind in DELIVERY_KINDS},
        "trunk_checks": requested.get(("ci_observations", "trunk")),
        **{kind: requested.get((kind, None)) for kind in UNSTATED_KINDS},
    }

    def complete(*names: str) -> bool:
        return all((collections[name] or {}).get("status") == "complete" for name in names)

    production = {row["id"]: row for row in stored("deployments") if in_production(row)}
    repeats = Counter(row["repeat"] for row in production.values())
    states: dict[object, set[object]] = {}
    for row in stored("deployment_statuses"):
        if in_production(row):
            states.setdefault(row["deployment_id"], set()).add(row["state"])
    status = "unavailable"
    if production:
        modeled = repeats["none"] + repeats["retry"]
        whole = complete("deployments", "deployment_statuses") and modeled == len(production)
        status = "complete" if whole else "partial"
    updates = Counter(cast(str, row["update"]) for row in stored("trunk_updates"))
    pushes = updates["push"] + updates["force_push"]
    # A push or a new branch names only its last commit, so it does not say how many commits came with it.
    direct = "partial" if updates else "unavailable"
    if complete("trunk_updates") and not pushes and not updates["branch_creation"]:
        direct = "complete"
    return {
        "collections": collections,
        "deployments": {
            "status": status,
            "stored": len(stored("deployments")),
            "production": len(production),
            "succeeded": sum("success" in found for found in states.values()),
            "failed": sum(bool(found & FAILED_STATES) for found in states.values()),
            "retries": repeats["retry"],
            "redeployments": repeats["redeployment"],
            "rollbacks": repeats["rollback"],
            "unknown_repeats": repeats[None],
        },
        "trunk_updates": dict(sorted(updates.items())),
        "trunk_checks": sum(row.get("scope") == "trunk" for row in _rows(data, "ci_observations")),
        "direct_mainline": {"status": direct, "pushes": pushes},
    }


def describe_delivery(summary: Mapping[str, object]) -> list[str]:
    """Render `delivery_summary` as message lines, or none if the history was not requested."""
    collections = cast(dict[str, dict[str, object] | None], summary["collections"])
    if collections["deployments"] is None:
        return []
    deployments, direct = (cast(dict[str, object], summary[name]) for name in ("deployments", "direct_mainline"))
    lines = []
    if collections["deployments"]["status"] == "unavailable":
        lines.append(
            "Production deployment history: unavailable. GitHub returned no deployment "
            f"({collections['deployments']['reason'] or _NO_REASON}). This does not show that there is no pipeline."
        )
    elif deployments["status"] == "unavailable":
        lines.append(
            f"Production deployment history: unavailable. Deployments stored: {deployments['stored']}, none to an "
            "environment declared with --production-environment. This does not show that there is no pipeline."
        )
    else:
        lines.append(
            f"Production deployment history: {deployments['status']}. Deployments: {deployments['production']}. With a "
            f"success: {deployments['succeeded']}. With a failure or error: {deployments['failed']}. Retries after a "
            f"failure: {deployments['retries']}. Redeployments: {deployments['redeployments']}. Rollbacks: "
            f"{deployments['rollbacks']}. Relation to earlier ones unknown: {deployments['unknown_repeats']}."
        )
    updates = ", ".join(f"{name} {count}" for name, count in cast(dict[str, int], summary["trunk_updates"]).items())
    lines.append(f"Updates of the default branch: {updates or 'none stored'}. Checks on it: {summary['trunk_checks']}.")
    lines.append(f"Direct commits to the default branch: {direct['status']}. Pushes stored: {direct['pushes']}.")
    incomplete = {
        name: row["reason"] for name, row in collections.items() if row and row["status"] in ("partial", "unavailable")
    }
    named = ", ".join(f"{name.replace('_', ' ')} ({reason or _NO_REASON})" for name, reason in incomplete.items())
    lines.append(
        f"Optional delivery history that is not complete: {named}. This does not affect pull requests, reviews and "
        "lifecycle events."
    )
    if "credential_in_response" in incomplete.values():
        lines.append(_LEAKED)
    return lines


def refused_access(
    ci: Mapping[str, object], queue: Mapping[str, object], delivery: Mapping[str, object]
) -> dict[str, set[str]]:
    """Group the optional parts by the refusal that affects them, from the three summaries.

    `unavailable` can also mean that there is no data. It is left out if another answer shows that
    the token has the access. For CI checks, which need two permissions, only a complete one does.
    """
    refused: dict[str, set[str]] = {}

    def add(part: str, reasons: Collection[object], answered: bool) -> None:
        for reason in reasons:
            if reason in _REFUSED_OPTIONAL and not (reason == "unavailable" and answered):
                refused.setdefault(reason, set()).add(part)

    history, settings, checks, groups, jobs = (
        cast(dict[str, object], queue[name])
        for name in ("history", "settings", "group_checks", "group_verification", "job_lists")
    )
    events_answered = history["status"] != "unavailable" or history["incomplete"] != history["requested"]
    # Only the removal of an entry names a commit whose checks are requested.
    no_group = events_answered and not queue["merged"] and not queue["ejected"]
    for part, counts, answered in (
        ("CI checks", ci, ci["incomplete"] != ci["requested"]),
        ("merge queue events", history, events_answered),
        ("merge queue settings", settings, settings["snapshot"] is not None),
        ("merge-group checks", checks, bool(groups["commits"]) or no_group),
        # The list of runs, which needs the same access, was read before.
        ("job lists of merge groups", jobs, True),
    ):
        add(part, cast(dict[str, int], counts["incomplete_reasons"]), answered)
    collections = cast(dict[str, dict[str, object] | None], delivery["collections"])
    updates = collections["trunk_updates"]
    # Likewise, only an update that leaves a commit has checks to request.
    no_commit = (
        updates is not None
        and updates["status"] != "unavailable"
        and not set(cast(dict[str, int], delivery["trunk_updates"])) - {"branch_deletion"}
    )
    # The deployments need the same access as their statuses.
    deployments_read = (collections["deployments"] or {}).get("status") != "unavailable"
    for name, row in collections.items():
        if row:
            answered = (
                row["status"] != "unavailable"
                or (name == "trunk_checks" and no_commit)
                or (name == "deployment_statuses" and deployments_read)
            )
            add(name.replace("_", " "), [row["reason"]], answered)
    return refused


def describe_ci(summary: Mapping[str, object]) -> list[str]:
    """Render `ci_summary` as message lines. None advises a new attempt, because the core dataset does not need it."""
    lines = []
    reasons = cast(dict[str, int], summary["incomplete_reasons"])
    if reasons:
        named = ", ".join(f"{reason} ({count})" for reason, count in reasons.items())
        lines.append(
            f"Optional CI checks could not be fully read for {summary['incomplete']} of {summary['requested']} pull "
            f"requests: {named}. This does not affect pull requests, reviews and lifecycle events. "
            "Estimates based on CI checks leave out these pull requests."
        )
    if "credential_in_response" in reasons:
        lines.append(_LEAKED)
    if summary["complete_without_checks"]:
        lines.append(
            f"Pull requests for which GitHub returned no CI check: {summary['complete_without_checks']}. Their CI "
            "result is unknown, not successful."
        )
    return lines


def dismissal_counts(data: Mapping[str, object]) -> dict[str, int]:
    """Count stored dismissals. Older datasets lack both values, which says nothing about GitHub's answer."""
    dismissals = [
        row.get("dismissed_review") for row in _rows(data, "lifecycle_events") if row["event"] == "review_dismissed"
    ]
    recorded = [cast(dict[str, object], value) for value in dismissals if value is not None]
    return {
        "stored": len(dismissals),
        "unknown_state_or_review_id": sum(None in (row["state"], row["review_id"]) for row in recorded),
        "collected_without_these_fields": len(dismissals) - len(recorded),
    }


def describe_unknown_dismissals(counts: Mapping[str, int]) -> list[str]:
    """Render `dismissal_counts` as a message line, or none when every collected value is known."""
    count = counts["unknown_state_or_review_id"]
    return [f"Dismissals with an unknown original state or review ID: {count}."] if count else []


def describe_missing_reviewers(data: Mapping[str, object], reviewers: frozenset[str]) -> list[str]:
    """Count declared reviewers without a submitted review of any kind, never naming one."""
    authors = {
        cast(dict[str, object], row["user"])["id"]
        for row in _rows(data, "reviews")
        if row.get("user") is not None and row.get("submitted_at") is not None
    }
    missing = len(reviewers - authors)
    if not missing:
        return []
    return [
        f"Declared human reviewers who submitted no review in this dataset: {missing} of {len(reviewers)}. Their "
        "entries do not change the estimates. The usual cause is a wrong account ID or another workspace's key. "
        "Reviews by the person you meant are then left out. A reviewer who has not reviewed yet is fine."
    ]

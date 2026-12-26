"""Say what a collected dataset is missing, and what its user can do about it."""

from collections import Counter
from collections.abc import Mapping
from typing import cast

from merge_carlo.store import Reason

LISTED_COLLECTIONS = 20

# The core collections. CI is optional: without it a dataset is still complete, and the exit code stays the same.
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
_AGAIN = "Repeat the collection with --resume."


def _raise_limit(subject: str, option: str) -> str:
    return f"{subject} than {option} allows. Repeat the collection with --resume and a higher {option}."


# A leaked token comes first, then the reasons from the hardest to fix to the easiest. The order decides which
# reason a collection keeps and which entries are listed first, so a reason that a plain new attempt fixes
# never hides one that needs more.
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
        "Your GITHUB_TOKEN may not read this. Give it read access to pull requests and issues, "
        "then repeat the collection with --resume."
    ),
    "unavailable": (
        "GitHub did not return this. Check that your GITHUB_TOKEN can read pull requests and issues, "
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
    "retry_limit": f"GitHub kept refusing because of a rate limit or a server error. Wait a few minutes. {_AGAIN}",
    "conflicting_records": f"GitHub sent two different versions of one record. {_AGAIN}",
    "invalid_response": f"A response broke off or could not be read. {_AGAIN}",
    "network_error": f"The connection to GitHub failed. {_AGAIN}",
    "interrupted": f"The collection stopped before it was saved. {_AGAIN}",
}
_RANK = {reason: rank for rank, reason in enumerate(_ADVICE)}


def reason_to_keep(reasons: list[Reason]) -> Reason | None:
    """Choose the one reason a collection keeps when several apply."""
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


def ci_summary(data: Mapping[str, object]) -> dict[str, object]:
    """Count the pull requests for which checks were requested, and those without a full answer or any check."""
    requested = [
        row
        for row in _rows(data, "collection_status")
        if row["kind"] == "ci_observations" and row["pr_id"] is not None and row["status"] != "not_requested"
    ]
    incomplete = Counter(cast(str, row["reason"] or _NO_REASON) for row in requested if row["status"] != "complete")
    with_checks = {row["pr_id"] for row in _rows(data, "ci_observations")}
    return {
        "requested": len(requested),
        "incomplete": incomplete.total(),
        "incomplete_reasons": dict(sorted(incomplete.items())),
        "complete_without_checks": sum(
            row["status"] == "complete" and row["pr_id"] not in with_checks for row in requested
        ),
    }


def describe_ci(summary: Mapping[str, object]) -> list[str]:
    """Render `ci_summary` as message lines. None advises a new attempt, because the core dataset does not need it."""
    lines = []
    reasons = cast(dict[str, int], summary["incomplete_reasons"])
    if reasons:
        named = ", ".join(f"{reason} ({count})" for reason, count in reasons.items())
        lines.append(
            f"Optional CI checks could not be fully read for {summary['incomplete']} of {summary['requested']} pull "
            f"requests: {named}. This does not affect the other collections. Estimates based on CI checks leave out "
            "these pull requests."
        )
    if "credential_in_response" in reasons:
        lines.append("A response contained your GITHUB_TOKEN and was discarded. Revoke the token.")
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

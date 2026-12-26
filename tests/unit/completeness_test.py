"""What an incomplete collection is said to be missing, and what the user is told to do."""

from itertools import permutations
from typing import cast, get_args

import pytest

from merge_carlo.completeness import (
    ci_summary,
    describe_ci,
    describe_incomplete,
    describe_unknown_dismissals,
    dismissal_counts,
    incomplete_collections,
    reason_to_keep,
)
from merge_carlo.store import Reason

pytestmark = pytest.mark.unit

# What the user must change before a new attempt can succeed; None when nothing they can set would help.
FIXES: dict[str, str | None] = {
    "invalid_record": None,
    "unsupported_encoding": None,
    "unsafe_url": None,
    "pagination_cycle": None,
    "not_modified": None,
    "invalid_validator": None,
    "credential_in_response": "GITHUB_TOKEN",
    "authentication": "GITHUB_TOKEN",
    "permission": "GITHUB_TOKEN",
    "unavailable": "GITHUB_TOKEN",
    "payload_limit": "--max-payload-bytes",
    "page_limit": "--max-pages",
    "request_limit": "--max-requests",
    "record_limit": "--max-records",
    "invalid_payload": "",
    "conflicting_records": "",
    "invalid_response": "",
    "wait_limit": "",
    "retry_limit": "",
    "network_error": "",
    "interrupted": "",
}


def dataset(*statuses: tuple[str, int | None, str | None]) -> dict[str, object]:
    return {
        "pull_requests": [{"id": 1000 + number, "number": number} for number in range(1, 31)],
        "collection_status": [
            {"kind": kind, "pr_id": pr_id, "status": "partial", "reason": reason} for kind, pr_id, reason in statuses
        ],
    }


def test_resume_is_advised_only_where_a_new_attempt_can_help() -> None:
    assert set(FIXES) == set(get_args(Reason))
    for reason, change in FIXES.items():
        advice = describe_incomplete(incomplete_collections(dataset(("reviews", 1001, reason))))[-1]
        assert advice.startswith(f"{reason} (1): ")
        assert ("--resume" in advice) == (change is not None), advice
        options = {word.strip(".,") for word in advice.split() if word.startswith("--")} - {"--resume"}
        assert options == ({change} if change and change.startswith("--") else set())
        assert ("GITHUB_TOKEN" in advice) == (change == "GITHUB_TOKEN")


def test_a_collection_keeps_the_reason_that_matters_most() -> None:
    reasons = cast(list[Reason], ["network_error", "page_limit", "invalid_record", "conflicting_records"])
    assert {reason_to_keep(list(order)) for order in permutations(reasons)} == {"invalid_record"}
    assert reason_to_keep(["conflicting_records", "page_limit"]) == "page_limit"
    # A leaked token is urgent, even when something else cannot be fixed at all.
    assert reason_to_keep(["invalid_record", "credential_in_response"]) == "credential_in_response"
    assert reason_to_keep(["network_error", "wait_limit"]) == "wait_limit"
    assert reason_to_keep([]) is None


def test_entries_are_capped_in_a_fixed_order_and_every_reason_keeps_its_advice() -> None:
    failed = [("reviews", 1000 + number, "network_error") for number in range(20, 0, -1)]
    statuses = [
        *failed,
        ("lifecycle_events", 1030, None),
        ("lifecycle_events", 1025, "invalid_record"),
        ("reviews", 1026, "invalid_record"),
        ("pull_requests", None, "page_limit"),
    ]
    data = dataset(*statuses)
    cast(list[object], data["collection_status"]).append(
        {"kind": "reviews", "pr_id": 1021, "status": "complete", "reason": None}
    )

    lines = describe_incomplete(incomplete_collections(data))

    assert lines[:5] == [
        "Collection incomplete. Parts affected: 24.",
        "- reviews of pull request 1026 (number 26): invalid_record",
        "- lifecycle events of pull request 1025 (number 25): invalid_record",
        "- pull-request list: page_limit",
        "- reviews of pull request 1001 (number 1): network_error",
    ]
    # Three of the 20 entries are above, so 17 of the 20 network errors fit.
    assert lines[20] == "- reviews of pull request 1017 (number 17): network_error"
    assert lines[21] == "- Not listed: 4. At most 20 are."
    assert [line.split(":")[0] for line in lines[22:]] == [
        "invalid_record (2)",
        "page_limit (1)",
        "network_error (20)",
        "no stored reason (1)",
    ]
    assert lines[-1].endswith(": It is unclear whether a new attempt helps.")
    reordered = dataset(*reversed(statuses))
    assert describe_incomplete(incomplete_collections(reordered)) == lines
    exactly = describe_incomplete(incomplete_collections(dataset(*failed)))
    assert len(exactly) == 22 and not any("Not listed" in line for line in exactly)
    assert describe_incomplete(incomplete_collections(dataset())) == []


def test_unknown_dismissals_are_not_confused_with_older_or_valid_ones() -> None:
    def event(name: str, dismissed: object) -> dict[str, object]:
        return {"event": name, "dismissed_review": dismissed}

    unknown = {"review_id": None, "state": None}
    data: dict[str, object] = {
        "lifecycle_events": [
            {"event": "review_dismissed"},  # An export leaves the missing field out; read_dataset gives None.
            event("review_dismissed", None),
            event("review_dismissed", {"review_id": 5, "state": "approved"}),
            event("review_dismissed", {"review_id": 5, "state": None}),
            event("review_dismissed", {"review_id": None, "state": "approved"}),
            event("review_dismissed", unknown),
            event("closed", unknown),
        ]
    }
    counts = dismissal_counts(data)
    assert counts == {"stored": 6, "unknown_state_or_review_id": 3, "collected_without_these_fields": 2}
    assert describe_unknown_dismissals(counts) == ["Dismissals with an unknown original state or review ID: 3."]
    assert describe_unknown_dismissals({**counts, "unknown_state_or_review_id": 0}) == []


def test_a_token_leaked_through_optional_ci_is_still_urgent() -> None:
    data = dataset(("ci_observations", 1001, "credential_in_response"))
    data["ci_observations"] = []
    assert describe_incomplete(incomplete_collections(data)) == []
    lines = describe_ci(ci_summary(data))
    assert len(lines) == 2
    assert "Revoke the token" in lines[1] and "--resume" not in lines[1]

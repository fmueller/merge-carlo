"""What an incomplete collection is said to be missing, and what the user is told to do."""

from itertools import permutations
from typing import cast, get_args

import pytest

from merge_carlo.completeness import (
    ci_summary,
    delivery_summary,
    describe_access,
    describe_ci,
    describe_delivery,
    describe_incomplete,
    describe_missing_reviewers,
    describe_queue,
    describe_repository_failure,
    describe_unknown_dismissals,
    dismissal_counts,
    incomplete_collections,
    queue_summary,
    reason_to_keep,
    refused_access,
    stop_summary,
    stopped_by,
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
    "rate_limit_stop": "",
    "not_stated": None,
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


def test_only_a_refusal_of_the_repository_is_blamed_on_the_token() -> None:
    for reason in get_args(Reason):
        message = describe_repository_failure(reason)
        refused = reason in {"authentication", "permission", "unavailable", "credential_in_response"}
        assert ("GITHUB_TOKEN" in message) == refused, message
        # Nothing was collected that could be resumed, and the live script keeps 500 characters.
        assert "--resume" not in message and len(message) < 350
    for reason in ("retry_limit", "rate_limit_stop"):
        assert "rate limit" in describe_repository_failure(reason)
    assert "connection" in describe_repository_failure("network_error")


def test_a_command_that_stops_names_a_refusal_only_of_what_it_needs() -> None:
    data = dataset(
        ("reviews", 1001, "permission"), ("reviews", 1002, "permission"), ("pull_requests", None, "page_limit")
    )
    assert stopped_by(data, "pull_requests") == ""
    assert stopped_by(data) == "GitHub denied access to some of this data, which needs read access to pull requests; "
    assert "rejected the GITHUB_TOKEN" in stopped_by(dataset(("reviews", 1001, "authentication")))
    # Not certain, because GitHub does not say why.
    assert "possibly because" in stopped_by(dataset(("reviews", 1001, "unavailable")))
    assert "stopped early" in stopped_by(dataset(("reviews", 1001, "rate_limit_stop")))
    assert stopped_by(dataset(("ci_observations", 1001, "permission"))) == ""


def test_an_unexplained_gap_mentions_access_only_if_nothing_shows_that_the_token_has_it() -> None:
    def advice(
        *statuses: tuple[str, str | None, str, str | None],
        checks: int = 0,
        events: int = 0,
        updates: int = 0,
        deletions: int = 0,
    ) -> list[str]:
        data = dataset()
        data["collection_status"] = [
            {"kind": kind, "pr_id": number, "scope": scope, "status": status, "reason": reason}
            for number, (kind, scope, status, reason) in enumerate(statuses, 1001)
        ]
        data["ci_observations"] = [group_check(number, "a", 1, 2) for number in range(checks)]
        data["merge_queue_events"] = [{"event": "added_to_merge_queue", "reason": None}] * events
        data["trunk_updates"] = [{"update": "pr_merge"}] * updates + [{"update": "branch_deletion"}] * deletions
        return describe_access(refused_access(ci_summary(data), queue_summary(data), delivery_summary(data)))

    for kind in ("ci_observations", "merge_queue_events", "trunk_updates"):
        (cause, _) = advice((kind, None, "unavailable", "unavailable"))
        assert cause.startswith("unavailable: ") and "can be normal" in cause
    # GitHub answered with some of this data. It deletes old statuses, for example.
    for kind in ("deployment_statuses", "trunk_updates"):
        assert advice((kind, None, "partial", "unavailable")) == []
        assert advice((kind, None, "partial", "permission"))[0].startswith("permission: ")
    assert (
        advice(("ci_observations", None, "unavailable", "unavailable"), ("ci_observations", None, "complete", None))
        == []
    )
    group = ("ci_observations", "merge_group", "partial", "unavailable")
    assert "merge-group checks (Actions, Checks)" in advice(group)[0]
    assert advice(group, checks=1) == []
    events = ("merge_queue_events", None, "partial", "unavailable")
    assert advice(events, events=1) == []
    # Nothing left the queue, so no check of a group was requested.
    assert advice(events, group, events=1) == []
    assert advice(("merge_queue_events", None, "complete", None), (*events[:2], "unavailable", "unavailable")) == []
    # Without an update in the interval no check of trunk was requested.
    trunk = (
        ("trunk_updates", None, "partial", "unavailable"),
        ("ci_observations", "trunk", "unavailable", "unavailable"),
    )
    assert advice(*trunk) == []
    assert advice(*trunk, deletions=1) == []
    assert "(Contents)" not in advice(*trunk, updates=1)[0] and "trunk checks" in advice(*trunk, updates=1)[0]
    # The list of deployments needs the same access as their statuses.
    statuses = ("deployment_statuses", None, "unavailable", "unavailable")
    assert advice(("deployments", None, "complete", None), statuses) == []
    assert "deployment statuses" in advice(("deployments", None, "unavailable", "unavailable"), statuses)[0]
    # Neither is a refusal, nor is a gap that GitHub never fills.
    for reason in ("retry_limit", "rate_limit_stop", "network_error", "wait_limit", "not_stated"):
        assert (
            advice(("ci_observations", None, "unavailable", reason), ("deployments", None, "unavailable", reason)) == []
        )


def test_a_collection_keeps_the_reason_that_matters_most() -> None:
    reasons = cast(list[Reason], ["network_error", "page_limit", "invalid_record", "conflicting_records"])
    assert {reason_to_keep(list(order)) for order in permutations(reasons)} == {"invalid_record"}
    assert reason_to_keep(["conflicting_records", "page_limit"]) == "page_limit"
    # A leaked token is urgent, even when something else cannot be fixed at all.
    assert reason_to_keep(["invalid_record", "credential_in_response"]) == "credential_in_response"
    assert reason_to_keep(["network_error", "wait_limit"]) == "wait_limit"
    # Otherwise nobody would learn that something was left out.
    assert reason_to_keep(["unavailable", "rate_limit_stop", "invalid_record"]) == "rate_limit_stop"
    assert reason_to_keep(["rate_limit_stop", "credential_in_response"]) == "credential_in_response"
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


def test_a_declared_reviewer_counts_as_missing_only_without_any_submitted_review() -> None:
    def review(author: str | None, state: str, submitted_at: str | None = "2026-01-02T00:00:00Z") -> dict[str, object]:
        user = None if author is None else {"id": author, "type": "User"}
        return {"state": state, "submitted_at": submitted_at, "user": user}

    data: dict[str, object] = {
        "reviews": [
            review("approver", "APPROVED"),
            review("approver", "APPROVED"),
            review("dismissed", "DISMISSED"),
            review("commenter", "COMMENTED"),
            review("drafting", "PENDING", None),
            review("undeclared", "APPROVED"),
            review(None, "APPROVED"),
        ]
    }
    present = frozenset({"approver", "dismissed", "commenter"})
    assert describe_missing_reviewers(data, present) == []
    assert describe_missing_reviewers(data, frozenset()) == []
    (all_missing,) = describe_missing_reviewers(data, frozenset({"absent"}))
    assert "in this dataset: 1 of 1. " in all_missing
    assert describe_missing_reviewers(data, present | {"drafting", "absent"}) == [
        "Declared human reviewers who submitted no review in this dataset: 2 of 5. Their entries do not change the "
        "estimates. The usual cause is a wrong account ID or another workspace's key. Reviews by the person you meant "
        "are then left out. A reviewer who has not reviewed yet is fine."
    ]


def test_a_token_leaked_through_optional_ci_is_still_urgent() -> None:
    data = dataset(("ci_observations", 1001, "credential_in_response"))
    data["ci_observations"] = []
    assert describe_incomplete(incomplete_collections(data)) == []
    lines = describe_ci(ci_summary(data))
    assert len(lines) == 2
    assert "Revoke the token" in lines[1] and "--resume" not in lines[1]


def group_check(identifier: int, sha: str, start: int, end: int, **fields: object) -> dict[str, object]:
    return {
        "id": identifier,
        "pr_id": 1001,
        "scope": "merge_group",
        "head_sha": sha,
        "attempt": 1,
        "status": "completed",
        "conclusion": "success",
        "started_at": f"2026-01-07T00:{start:02}:00Z",
        "completed_at": f"2026-01-07T00:{end:02}:00Z",
        **fields,
    }


def test_group_time_comes_only_from_complete_first_attempts_on_the_group_commit() -> None:
    data = dataset(("merge_queue_events", 1001, None))
    data["collection_status"] = [
        {"kind": "merge_queue_events", "pr_id": 1001, "status": "complete", "reason": None},
        {"kind": "ci_observations", "pr_id": 1001, "scope": "merge_group", "status": "complete", "reason": None},
        {
            "kind": "ci_observations",
            "pr_id": 1002,
            "scope": "merge_group",
            "status": "partial",
            "reason": "permission",
        },
        {"kind": "ci_observations", "pr_id": 1001, "status": "complete", "reason": None},
    ]
    data["ci_observations"] = [
        # Checks overlap, so their times are neither added nor averaged: minutes 3 to 20.
        group_check(1, "a", 5, 20),
        group_check(2, "a", 3, 9, conclusion="failure"),
        group_check(3, "b", 1, 5),
        # A skipped check took no part.
        group_check(11, "b", 0, 0, conclusion="skipped"),
        group_check(12, "i", 0, 0, conclusion="skipped"),
        group_check(4, "c", 1, 50),
        group_check(5, "c", 1, 2, attempt=None),
        group_check(6, "d", 1, 50, conclusion="cancelled"),
        group_check(13, "j", 1, 50, conclusion="stale"),
        group_check(7, "e", 1, 50, status="in_progress", conclusion=None, completed_at=None),
        group_check(8, "f", 1, 50, pr_id=1002),
        group_check(9, "g", 50, 1),
        group_check(10, "h", 1, 50, scope="pull_request_head"),
        # A repeated run counts from minute 10 to 20 of its first attempt, whatever became of the later one.
        group_check(14, "k", 10, 20, first_attempt_complete=True),
        group_check(15, "k", 40, 50, first_attempt_complete=True, attempt=2, conclusion="cancelled"),
        # The missing check may have been the last, even if those that are left were skipped.
        group_check(16, "l", 1, 50),
        group_check(17, "l", 0, 0, conclusion="skipped", first_attempt_complete=False),
        group_check(18, "m", 1, 50, first_attempt_complete=True, status="in_progress", completed_at=None),
        # A stored attempt alone does not show that the first one is whole.
        group_check(19, "n", 1, 50),
        group_check(20, "n", 51, 52, attempt=2),
    ]
    # Entering and leaving the queue two days apart is not verification time.
    data["merge_queue_events"] = [
        {"event": "added_to_merge_queue", "reason": None, "created_at": "2026-01-05T00:00:00Z"},
        *(
            {"event": "removed_from_merge_queue", "reason": reason, "created_at": "2026-01-07T00:00:00Z"}
            for reason in ("merged", "merge_conflict", "failed_checks", None)
        ),
    ]
    summary = queue_summary(data)
    assert summary["group_verification"] == {
        "commits": 13,
        "measured": 3,
        "minimum_seconds": 240,
        "median_seconds": 600,
        "maximum_seconds": 1020,
    }
    assert (summary["added"], summary["merged"]) == (1, 1)
    # Failed checks do not show which entry caused the failure.
    assert summary["ejected"] == {"merge_conflict": 1, "unknown": 2}
    assert cast(dict[str, object], summary["history"])["status"] == "complete"
    # Checks of the group are no evidence about the head commit.
    assert ci_summary(data)["requested"] == 1
    data["ci_observations"] = [group_check(1, "a", 5, 20)]
    assert ci_summary(data)["complete_without_checks"] == 1

    data["merge_queue_configuration"] = [{"id": "MQ_1", "observed_at": "2026-03-01T00:00:00Z"}]
    cast(list[object], data["collection_status"]).extend(
        [
            {"kind": "merge_queue_events", "pr_id": 1002, "status": "unavailable", "reason": "permission"},
            {"kind": "merge_queue_configuration", "pr_id": None, "status": "complete", "reason": None},
        ]
    )
    lines = describe_queue(queue_summary(data))
    assert lines[:3] == [
        "Merge queue history: partial. Entries: 1. Merged: 1. Other removals by reason: merge_conflict 1, unknown 2.",
        "Merge queue settings of the default branch as of 2026-03-01T00:00:00Z are stored. They may not apply to "
        "earlier entries.",
        "Merge-group commits with checks: 1. Verification time measured: 1.",
    ]
    assert len(lines) == 5
    # One commit counts once, with the reason that is hardest to fix.
    data["ci_observations"] = [
        group_check(1, "a", 5, 20, first_attempt_complete=False, job_list_reason="network_error"),
        group_check(2, "a", 5, 20, first_attempt_complete=False, job_list_reason="unavailable"),
        group_check(3, "b", 5, 20),
        group_check(4, "c", 5, 20, first_attempt_complete=False, job_list_reason="unavailable"),
    ]
    queue = queue_summary(data)
    assert queue["job_lists"] == {"incomplete": 2, "incomplete_reasons": {"unavailable": 2}}
    # The list of runs needs the same access and was read, so a missing list of jobs is no missing access.
    assert "unavailable" not in refused_access(ci_summary(data), queue, delivery_summary(data))
    cast(list[dict[str, object]], data["collection_status"])[-1].update(status="partial", reason="permission")
    assert "are stored, but incomplete (permission). They may" in describe_queue(queue_summary(data))[1]
    # Such a list leaves the status of its collection complete, but a stop can leave out nothing else.
    data["ci_observations"] = [
        group_check(number, commit, 5, 20, job_list_reason="rate_limit_stop") for number, commit in ((1, "a"), (2, "b"))
    ]
    assert stop_summary(data) == {"core": 0, "optional": 2}


def test_a_token_leaked_through_queue_or_delivery_history_is_still_urgent() -> None:
    data = dataset(
        ("merge_queue_events", 1001, "permission"), ("merge_queue_configuration", None, "credential_in_response")
    )
    data["ci_observations"] = []
    lines = describe_queue(queue_summary(data))
    assert "unavailable (credential_in_response)" in lines[1]
    assert "Revoke the token" in lines[-1]
    assert not any("--resume" in line for line in lines)
    # The settings are requested even if the interval holds no pull request.
    data["collection_status"] = [
        row for row in cast(list[dict[str, object]], data["collection_status"]) if row["pr_id"] is None
    ]
    assert "Revoke the token" in describe_queue(queue_summary(data))[-1]
    delivery = dataset(("deployments", None, "permission"), ("trunk_updates", None, "credential_in_response"))
    delivery["ci_observations"] = []
    assert "Revoke the token" in describe_delivery(delivery_summary(delivery))[-1]


@pytest.mark.parametrize(
    "status,updates,expected,pushes",
    [
        ("complete", ["pr_merge"], "complete", 0),
        ("complete", ["push", "force_push"], "partial", 2),
        # A new branch can bring commits that no pull request holds, and GitHub names only the last one.
        ("complete", ["branch_creation", "pr_merge"], "partial", 0),
        ("partial", ["pr_merge"], "partial", 0),
        ("partial", [], "unavailable", 0),
    ],
)
def test_direct_commits_are_ruled_out_only_by_complete_updates_from_pull_requests(
    status: str, updates: list[str], expected: str, pushes: int
) -> None:
    data: dict[str, object] = {
        "collection_status": [{"kind": "trunk_updates", "status": status, "reason": None}],
        "trunk_updates": [{"update": update} for update in updates],
        "ci_observations": [],
    }
    assert delivery_summary(data)["direct_mainline"] == {"status": expected, "pushes": pushes}


@pytest.mark.parametrize(
    "deployments,statuses,repeat,expected",
    [
        ("complete", "complete", "none", "complete"),
        ("complete", "complete", "retry", "complete"),
        ("partial", "complete", "none", "partial"),
        ("complete", "partial", "none", "partial"),
        ("complete", "complete", "redeployment", "partial"),
        ("complete", "complete", "rollback", "partial"),
        ("complete", "complete", None, "partial"),
    ],
)
def test_a_deployment_history_is_complete_only_without_gaps_and_repeats(
    deployments: str, statuses: str, repeat: str | None, expected: str
) -> None:
    data: dict[str, object] = {
        "collection_status": [
            {"kind": "deployments", "status": deployments, "reason": None},
            {"kind": "deployment_statuses", "status": statuses, "reason": None},
        ],
        "deployments": [{"id": 1, "environment": {"production": True}, "repeat": repeat}],
        "ci_observations": [],
    }
    summary = delivery_summary(data)
    counts = cast(dict[str, object], summary["deployments"])
    assert (counts["status"], counts["retries"]) == (expected, int(repeat == "retry"))
    line = f"Retries after a failure: {int(repeat == 'retry')}. Redeployments: {int(repeat == 'redeployment')}."
    assert line in describe_delivery(summary)[0]

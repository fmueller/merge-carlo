"""Frozen-cutoff empirical feature extraction from projected observations."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from merge_carlo.features import FeatureSet, build_features
from merge_carlo.simulation.domain import WorkOrigin

pytestmark = pytest.mark.unit
CUTOFF = datetime.fromisoformat("2026-01-15T00:00:00Z")
HORIZON = timedelta(days=2)


def fixture() -> dict[str, object]:
    return {
        "schema_version": 1,
        "manifest": {
            "repository_id": 17,
            "api_version": "2022-11-28",
            "analysis_start": "2026-01-05T00:00:00Z",
            "analysis_end": "2026-01-19T00:00:00Z",
        },
        "pull_requests": [
            {
                "id": 1,
                "number": 11,
                "state": "closed",
                "created_at": "2026-01-04T00:00:00Z",
                "updated_at": "2026-01-08T00:00:00Z",
                "observed_at": "2026-01-12T12:00:00Z",
                "merged_at": "2026-01-08T12:00:00Z",
                "user": {"id": "author-1", "type": "User"},
                "head": {"sha": "a" * 40},
                "additions": 8,
                "deletions": 3,
                "changed_files": 2,
            },
            {
                "id": 2,
                "number": 12,
                "state": "open",
                "created_at": "2026-01-12T09:00:00Z",
                "updated_at": "2026-01-12T09:00:00Z",
                "observed_at": "2026-01-14T12:00:00Z",
                "merged_at": None,
                "draft": False,
                "user": {"id": "author-2", "type": "User"},
                "head": {"sha": "b" * 40},
                "additions": 5,
                "deletions": 1,
                "changed_files": 1,
            },
        ],
        "derived_features": [
            {
                "id": 1,
                "pr_id": 1,
                "ready_at": "2026-01-05T09:00:00Z",
                "readiness_basis": "observed_event",
                "readiness_policy": "strict",
                "origin": "human",
                "origin_basis": "assumed",
                "fit_eligible": True,
                "fit_exclusion_reason": None,
                "basis": "derived",
            },
            {
                "id": 2,
                "pr_id": 2,
                "ready_at": "2026-01-12T09:00:00Z",
                "readiness_basis": "supported_reconstruction",
                "readiness_policy": "strict",
                "origin": "ai",
                "origin_basis": "assumed",
                "fit_eligible": True,
                "fit_exclusion_reason": None,
                "basis": "derived",
            },
        ],
        "reviews": [
            {
                "id": 10,
                "pr_id": 1,
                "state": "PENDING",
                "submitted_at": None,
                "observed_at": "2026-01-10T00:00:00Z",
                "user": {"id": "human-1", "type": "User"},
            },
            {
                "id": 11,
                "pr_id": 1,
                "state": "COMMENTED",
                "submitted_at": "2026-01-05T10:00:00Z",
                "observed_at": "2026-01-10T00:00:00Z",
                "user": {"id": "human-1", "type": "User"},
            },
            {
                "id": 12,
                "pr_id": 1,
                "state": "APPROVED",
                "submitted_at": "2026-01-05T11:00:00Z",
                "observed_at": "2026-01-10T00:00:00Z",
                "user": {"id": "author-1", "type": "User"},
            },
            {
                "id": 13,
                "pr_id": 1,
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-01-05T13:00:00Z",
                "observed_at": "2026-01-10T00:00:00Z",
                "user": {"id": "human-1", "type": "User"},
            },
            {
                "id": 20,
                "pr_id": 2,
                "state": "APPROVED",
                "submitted_at": "2026-01-14T12:00:00Z",
                "observed_at": "2026-01-14T13:00:00Z",
                "user": {"id": "human-1", "type": "User"},
            },
        ],
        "lifecycle_events": [
            {
                "id": 40,
                "pr_id": 1,
                "event": "ready_for_review",
                "created_at": "2026-01-05T09:00:00Z",
            }
        ],
        "ci_observations": [
            {
                "id": 30,
                "pr_id": 1,
                "status": "completed",
                "conclusion": "failure",
                "started_at": "2026-01-05T09:30:00Z",
                "completed_at": "2026-01-05T09:40:00Z",
                "head_sha": "a" * 40,
            },
            {
                "id": 31,
                "pr_id": 1,
                "status": "completed",
                "conclusion": "success",
                "started_at": "2026-01-05T09:31:00Z",
                "completed_at": "2026-01-05T09:41:00Z",
                "head_sha": "c" * 40,
            },
        ],
        "collection_status": [
            {"kind": "pull_requests", "pr_id": None, "status": "complete", "reason": None},
            {"kind": "reviews", "pr_id": 1, "status": "complete", "reason": None},
            {"kind": "reviews", "pr_id": 2, "status": "complete", "reason": None},
            {"kind": "lifecycle_events", "pr_id": 1, "status": "complete", "reason": None},
            {"kind": "lifecycle_events", "pr_id": 2, "status": "complete", "reason": None},
            {"kind": "ci_observations", "pr_id": 1, "status": "complete", "reason": None},
            {"kind": "ci_observations", "pr_id": 2, "status": "not_requested", "reason": None},
        ],
    }


def build(data: dict[str, object] | None = None, *, timezone: str = "UTC", cutoff: datetime = CUTOFF) -> FeatureSet:
    return build_features(
        data or fixture(),
        dataset_content_hash="a" * 64,
        readiness_policy="strict",
        cutoff=cutoff,
        timezone=timezone,
        outcome_horizon=HORIZON,
        declared_human_reviewers=frozenset({"human-1"}),
    )


def test_hand_computed_features_and_labels() -> None:
    result = build()

    assert len(result.week_templates) == 1
    week = result.week_templates[0]
    assert week.week_start.isoformat() == "2026-01-05"
    assert [(arrival.offset, arrival.author_id, arrival.origin) for arrival in week.arrivals] == [
        (timedelta(hours=9), "author-1", WorkOrigin.HUMAN)
    ]

    first, second = result.pull_requests
    assert first.first_substantive_review_elapsed == timedelta(hours=4)
    assert first.first_observed_decision == "changes_requested"
    assert first.comment_only_reviews == 1
    assert first.ready_to_merge_elapsed_completion_conditioned == timedelta(days=3, hours=3)
    assert (first.fixed_horizon_eligible, first.reviewed_within_horizon, first.merged_within_horizon) == (
        True,
        True,
        False,
    )
    assert first.size_snapshot is not None
    assert (first.size_snapshot.additions, first.size_snapshot.deletions, first.size_snapshot.changed_files) == (
        8,
        3,
        2,
    )
    assert second.first_substantive_review_elapsed == timedelta(days=2, hours=3)
    assert (second.fixed_horizon_eligible, second.reviewed_within_horizon, second.merged_within_horizon) == (
        True,
        False,
        False,
    )

    prevalence = result.requested_change_prevalence
    assert prevalence.label == "requested_change_prevalence"
    assert (prevalence.numerator, prevalence.denominator, prevalence.observation_horizon) == (1, 1, HORIZON)
    assert result.ready_to_merge.label == "completion_conditioned_ready_to_merge_elapsed"
    assert result.ready_to_merge.observations == (timedelta(days=3, hours=3),)
    assert result.ci_coverage == (1, 2)
    assert len(result.ci_observations) == 1
    assert result.ci_observations[0].runtime == timedelta(minutes=10)


def test_a_green_snapshot_is_no_first_attempt_and_only_known_head_checks_count() -> None:
    data = fixture()
    observed = {"pr_id": 1, "status": "completed", "conclusion": "success", "head_sha": "a" * 40, "attempt": None}
    observed.update(scope="pull_request_head", source="check_run", observed_at=CUTOFF.isoformat())
    run = {**observed, "id": 50, "started_at": "2026-01-05T10:00:00Z", "completed_at": "2026-01-05T10:05:00Z"}
    status = {**observed, "id": 50, "source": "commit_status", "created_at": CUTOFF.isoformat()}
    data["ci_observations"] = [
        status,
        run,
        {**status, "id": 51, "status": "pending", "conclusion": None},
        {**run, "id": 52, "observed_at": "2026-01-15T00:00:01Z"},
        {**run, "id": 53, "scope": "trunk", "pr_id": None},
        {**run, "id": 54, "scope": "merge_group"},
    ]

    result = build(data)

    assert [(row.source, row.observation_id, row.attempt, row.runtime) for row in result.ci_observations] == [
        ("check_run", 50, None, timedelta(minutes=5)),
        ("commit_status", 50, None, None),
    ]
    assert result.ci_observations[1].completed_at == CUTOFF
    assert result.ci_coverage == (2, 2)

    statuses = data["collection_status"]
    assert isinstance(statuses, list)
    for row in statuses:
        if row["kind"] == "ci_observations":
            row.update(status="partial", reason="permission")
    # Complete checks of the merge group do not make the head checks complete.
    statuses.append(
        {"kind": "ci_observations", "pr_id": 1, "scope": "merge_group", "status": "complete", "reason": None}
    )
    disabled = build(data)
    assert (disabled.ci_observations, disabled.ci_coverage) == ((), (0, 0))
    assert disabled.pull_requests == result.pull_requests


def test_late_snapshots_are_rebuilt_from_dated_history_only() -> None:
    data = fixture()
    pulls, reviews, events = data["pull_requests"], data["reviews"], data["lifecycle_events"]
    assert isinstance(pulls, list) and isinstance(reviews, list) and isinstance(events, list)
    pulls[0].update(merged_at="2026-01-15T00:00:00Z", additions=999_999, observed_at="2026-01-16T01:00:00Z")
    for event_id, name in ((41, "reopened"), (42, "ready_for_review")):
        events.append({"id": event_id, "pr_id": 1, "event": name, "created_at": "2026-01-15T00:00:00Z"})
    # Last observed before its two-day horizon ended, although its review was observed after it.
    pulls[1]["observed_at"] = "2026-01-13T00:00:00Z"
    events.append({"id": 43, "pr_id": 2, "event": "ready_for_review", "created_at": "2026-01-12T09:00:00Z"})

    result = build(data)

    first, second = result.pull_requests
    assert first.first_substantive_review_elapsed == timedelta(hours=4)
    assert first.ready_to_merge_elapsed_completion_conditioned is None
    assert (first.fixed_horizon_eligible, first.merged_within_horizon) == (True, False)
    assert (second.fixed_horizon_eligible, second.reviewed_within_horizon) == (False, None)
    # PR 2 was observed in time, but one view cannot mix dated and undated fields.
    assert first.size_snapshot is None and second.size_snapshot is None
    assert result.ci_observations == ()
    assert [arrival.author_id for arrival in result.week_templates[0].arrivals] == ["author-1"]
    assert (result.requested_change_prevalence.numerator, result.requested_change_prevalence.denominator) == (1, 1)

    # Draft state is undated, so an untouched pull request has no strict readiness.
    events.pop()
    assert [row.pr_id for row in build(data).pull_requests] == [1]


def test_a_list_still_being_fetched_at_the_cutoff_leaks_nothing_later() -> None:
    """The page was requested before the cutoff, but shows a merge and a size from after it."""
    data = fixture()
    pulls = data["pull_requests"]
    assert isinstance(pulls, list)
    requested, after = "2026-01-14T23:59:00Z", "2026-01-15T00:00:30Z"
    pulls[0].update(updated_at=after, merged_at=after, additions=999_999)
    for pull in pulls:
        pull.update(observed_at=requested, fetched_at="2026-01-15T00:01:00Z")

    result = build(data)

    (first,) = result.pull_requests
    assert first.size_snapshot is None
    assert first.ready_to_merge_elapsed_completion_conditioned is None
    assert (first.fixed_horizon_eligible, first.merged_within_horizon) == (True, False)
    assert result.rebuilt_history is not None and result.observed_after_cutoff == 2

    # A later cutoff keeps the merge, although it is dated after the row's own observation time.
    result = build(data, cutoff=CUTOFF + timedelta(minutes=1))
    first, second = result.pull_requests
    assert first.ready_to_merge_elapsed_completion_conditioned == timedelta(days=9, hours=15, seconds=30)
    assert first.size_snapshot is not None and first.size_snapshot.additions == 999_999
    # The size may be from any time up to the end of the fetch.
    assert first.size_snapshot.observed_at == CUTOFF + timedelta(minutes=1)
    assert (second.fixed_horizon_eligible, second.merged_within_horizon) == (True, False)
    assert result.rebuilt_history is None and result.observed_after_cutoff == 0

    # The end of the fetch alone does not say when a pull request was seen.
    for pull in pulls:
        del pull["observed_at"]
    assert build(data, cutoff=CUTOFF + timedelta(minutes=1)).pull_requests == ()


def test_one_late_review_rebuilds_history_and_keeps_reviews_from_before_the_cutoff() -> None:
    data = fixture()
    pulls, reviews, events = data["pull_requests"], data["reviews"], data["lifecycle_events"]
    assert isinstance(pulls, list) and isinstance(reviews, list) and isinstance(events, list)
    for pull in pulls:
        pull["observed_at"] = "2026-01-14T23:59:00Z"
    events.append({"id": 43, "pr_id": 2, "event": "ready_for_review", "created_at": "2026-01-12T09:00:00Z"})
    # Only PR 2's reviews were fetched after the cutoff, two of them submitted after its own snapshot.
    late = {**reviews.pop(), "observed_at": "2026-01-15T00:01:00Z"}
    reviews.append(late)
    for review_id, at in ((21, "2026-01-14T23:59:59Z"), (22, "2026-01-15T00:00:00Z")):
        reviews.append({**late, "id": review_id, "state": "COMMENTED", "submitted_at": at})

    result = build(data)

    first, second = result.pull_requests
    assert first.first_substantive_review_elapsed == timedelta(hours=4)
    assert second.first_substantive_review_elapsed == timedelta(days=2, hours=3)
    assert (second.first_observed_decision, second.comment_only_reviews) == ("approved", 1)
    assert (second.fixed_horizon_eligible, second.reviewed_within_horizon) == (True, False)
    assert result.rebuilt_history is not None and result.observed_after_cutoff == 0
    assert first.size_snapshot is None


def test_a_pull_request_created_at_the_cutoff_needs_no_rebuild() -> None:
    data = fixture()
    pulls, features = data["pull_requests"], data["derived_features"]
    events, statuses, reviews = data["lifecycle_events"], data["collection_status"], data["reviews"]
    assert isinstance(pulls, list) and isinstance(features, list) and isinstance(reviews, list)
    assert isinstance(events, list) and isinstance(statuses, list)
    at = "2026-01-15T00:00:00Z"
    # A review observed exactly at the cutoff is known; PR 3's late one belongs to later work.
    reviews[-1]["observed_at"] = at
    reviews.append({**reviews[-1], "id": 23, "pr_id": 3, "submitted_at": at, "observed_at": "2026-01-16T00:00:00Z"})
    # Its page was requested at the cutoff, but its fetch ended later, so its size was not known at the cutoff.
    late = {"observed_at": at, "fetched_at": "2026-01-16T00:00:00Z"}
    pulls.append({**pulls[1], "id": 3, "created_at": at, "updated_at": at, **late})
    features.append({**features[1], "id": 3, "pr_id": 3, "ready_at": at})
    events.append({"id": 44, "pr_id": 3, "event": "ready_for_review", "created_at": at})
    statuses += [{"kind": kind, "pr_id": 3, "status": "complete"} for kind in ("reviews", "lifecycle_events")]

    assert build(data) == replace(build(), observed_after_cutoff=1)
    del pulls[-1]["observed_at"], pulls[-1]["fetched_at"]
    assert build(data) == replace(build(), observed_after_cutoff=1)


def test_rebuilt_history_certifies_no_week_after_the_collected_interval() -> None:
    data = fixture()
    pulls, manifest = data["pull_requests"], data["manifest"]
    assert isinstance(pulls, list) and isinstance(manifest, dict)
    pulls[0]["observed_at"] = "2026-01-16T00:00:00Z"
    manifest["analysis_end"] = "2026-01-11T00:00:00Z"

    assert build(data).week_templates == ()


# Berlin's twelfth week of this interval, 23 to 29 March, is an hour short: it ends at 22:00 UTC.
SPRING_END, SPRING_EARLY = "2026-03-29T22:00:00Z", "2026-03-29T21:59:59Z"
JANUARY, AFTER_ALL = "2026-01-13T00:00:00Z", "2026-05-02T00:00:00Z"


@pytest.mark.parametrize(
    ("first", "second", "weeks", "deciding"),
    [
        (SPRING_END, SPRING_END, 12, SPRING_END),
        (SPRING_EARLY, SPRING_EARLY, 11, SPRING_EARLY),
        # The earliest observation decides, also when the later one forces a rebuild at the cutoff.
        (JANUARY, SPRING_END, 1, JANUARY),
        (SPRING_END, JANUARY, 1, JANUARY),
        (JANUARY, AFTER_ALL, 1, JANUARY),
        # Without an observation time, a pull request was seen at its creation at the earliest.
        (SPRING_END, None, 1, "2026-01-12T09:00:00Z"),
        (None, SPRING_END, 0, "2026-01-04T00:00:00Z"),
        # Observed after the cutoff of 20 April, 02:00 in Berlin: every week up to it counts.
        (AFTER_ALL, AFTER_ALL, 15, AFTER_ALL),
    ],
)
def test_a_week_counts_only_when_every_pull_request_was_observed_after_it(
    first: str | None, second: str | None, weeks: int, deciding: str
) -> None:
    data = fixture()
    pulls = data["pull_requests"]
    assert isinstance(pulls, list)
    data["manifest"] = {"analysis_start": "2026-01-04T23:00:00Z", "analysis_end": "2026-05-01T00:00:00Z"}
    pulls[0]["observed_at"], pulls[1]["observed_at"] = first, second

    result = build(data, timezone="Europe/Berlin", cutoff=datetime.fromisoformat("2026-04-20T00:00:00Z"))

    assert [week.week_start for week in result.week_templates] == [
        date(2026, 1, 5) + timedelta(weeks=index) for index in range(weeks)
    ]
    assert result.unobserved_weeks == 15 - weeks
    assert result.pull_requests_observed_at == datetime.fromisoformat(deciding)


def test_an_empty_pull_request_list_certifies_no_week() -> None:
    result = build({**fixture(), "pull_requests": [], "derived_features": [], "reviews": []})

    assert (result.week_templates, result.unobserved_weeks, result.pull_requests_observed_at) == ((), 1, None)


def test_week_template_offsets_use_the_declared_timezone_not_the_host_timezone(
    pin_host_timezone: Callable[[str], None],
) -> None:
    pin_host_timezone("Europe/Berlin")

    result = build(timezone="America/New_York")

    assert [(arrival.offset, arrival.author_id) for arrival in result.week_templates[0].arrivals] == [
        (timedelta(hours=4), "author-1")
    ]


@pytest.mark.parametrize("evidence", ["early pull", "early reviews", "no reviews"])
def test_fixed_horizon_negatives_require_evidence_through_horizon(evidence: str) -> None:
    data = fixture()
    pulls = data["pull_requests"]
    reviews = data["reviews"]
    assert isinstance(pulls, list)
    assert isinstance(reviews, list)
    if evidence == "early pull":
        pulls[1]["observed_at"] = "2026-01-13T00:00:00Z"
    elif evidence == "no reviews":
        reviews.pop()
    else:
        reviews[-1]["submitted_at"] = "2026-01-13T00:00:00Z"
        reviews[-1]["observed_at"] = "2026-01-13T12:00:00Z"

    second = build(data).pull_requests[1]

    assert (second.fixed_horizon_eligible, second.reviewed_within_horizon, second.merged_within_horizon) == (
        False,
        None,
        None,
    )


def test_incomplete_collections_cannot_certify_empty_weeks_or_first_reviews() -> None:
    data = fixture()
    statuses = data["collection_status"]
    assert isinstance(statuses, list)
    statuses[0]["status"] = "partial"
    with pytest.raises(ValueError, match="complete pull-request collection"):
        build(data)

    data = fixture()
    statuses = data["collection_status"]
    assert isinstance(statuses, list)
    statuses[1]["status"] = "partial"
    result = build(data)
    first = result.pull_requests[0]
    assert first.first_substantive_review_elapsed is None
    assert first.first_observed_decision is None
    assert first.comment_only_reviews == 0
    assert (first.fixed_horizon_eligible, first.reviewed_within_horizon, first.merged_within_horizon) == (
        False,
        None,
        None,
    )
    assert result.requested_change_prevalence.denominator == 0


@pytest.mark.parametrize(
    "cutoff,horizon,timezone,match",
    [
        (datetime(2026, 1, 15), HORIZON, "UTC", "cutoff"),
        (CUTOFF, timedelta(0), "UTC", "horizon"),
        (CUTOFF, HORIZON, "not/a-zone", "timezone"),
    ],
)
def test_invalid_feature_boundary_inputs(cutoff: datetime, horizon: timedelta, timezone: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        build_features(
            fixture(),
            dataset_content_hash="a" * 64,
            readiness_policy="strict",
            cutoff=cutoff,
            timezone=timezone,
            outcome_horizon=horizon,
            declared_human_reviewers=frozenset(),
        )


BEFORE, AFTER = "2026-01-14T23:59:59Z", "2026-01-16T00:00:00Z"
AT_CUTOFF = "2026-01-15T00:00:00Z"
UNDECIDED = (4, None, 1)


def dismissal(at: str, state: str | None, review_id: int | None = 13, pr_id: int = 1) -> dict[str, object]:
    return {
        "id": 50,
        "pr_id": pr_id,
        "event": "review_dismissed",
        "created_at": at,
        "dismissed_review": {"review_id": review_id, "state": state},
    }


@pytest.mark.parametrize(
    ("collected_late", "dismissals", "expected"),
    [
        pytest.param(False, [dismissal(AT_CUTOFF, "approved")], UNDECIDED, id="early collection, at the cutoff"),
        pytest.param(False, [dismissal(BEFORE, "commented")], (None, None, 2), id="early collection, comment"),
        pytest.param(True, [dismissal(BEFORE, "changes_requested")], UNDECIDED, id="before"),
        pytest.param(True, [dismissal(BEFORE, "commented")], (None, None, 2), id="comment before"),
        pytest.param(True, [dismissal(AT_CUTOFF, "changes_requested")], (4, "changes_requested", 1), id="at"),
        pytest.param(True, [dismissal(AFTER, "approved")], (4, "approved", 1), id="after"),
        pytest.param(True, [dismissal(AFTER, "commented")], (None, None, 2), id="comment after"),
        pytest.param(
            True,
            [{"id": 50, "pr_id": 1, "event": "review_dismissed", "created_at": AFTER}],
            UNDECIDED,
            id="event without the fields",
        ),
        pytest.param(True, [dismissal(AFTER, None)], UNDECIDED, id="no state"),
        pytest.param(True, [dismissal(AFTER, "approved", 99)], UNDECIDED, id="unknown review ID"),
        pytest.param(True, [dismissal(AFTER, "approved", 13, 2)], UNDECIDED, id="review of another pull request"),
        pytest.param(
            True,
            [dismissal(AFTER, "changes_requested"), dismissal(BEFORE, "approved")],
            UNDECIDED,
            id="dismissed again after the cutoff",
        ),
        pytest.param(
            True,
            [dismissal(AFTER, "changes_requested"), dismissal(AT_CUTOFF, "approved")],
            (4, "approved", 1),
            id="first of two dismissals",
        ),
        # A dismissal without its ID belongs to some other review and decides nothing here.
        pytest.param(
            True,
            [dismissal(BEFORE, None, None), dismissal(AFTER, "approved")],
            (4, "approved", 1),
            id="beside one without an ID",
        ),
        pytest.param(
            False,
            [dismissal(BEFORE, "approved", None), dismissal(AT_CUTOFF, "commented")],
            (None, None, 2),
            id="early collection, beside one without an ID",
        ),
    ],
)
def test_a_dismissed_review_counts_as_known_at_the_cutoff(
    collected_late: bool, dismissals: list[dict[str, object]], expected: tuple[int | None, str | None, int]
) -> None:
    data = fixture()
    reviews, events = data["reviews"], data["lifecycle_events"]
    assert isinstance(reviews, list) and isinstance(events, list)
    next(row for row in reviews if row["id"] == 13)["state"] = "DISMISSED"
    if collected_late:
        for row in reviews:
            row["observed_at"] = "2026-01-17T00:00:00Z"
    events += dismissals

    result = build(data)

    first = result.pull_requests[0]
    hours, decision, comments = expected
    assert first.first_substantive_review_elapsed == (None if hours is None else timedelta(hours=hours))
    assert (first.first_observed_decision, first.comment_only_reviews) == (decision, comments)
    assert first.reviewed_within_horizon is (hours is not None)
    prevalence = result.requested_change_prevalence
    assert (prevalence.numerator, prevalence.denominator) == (decision == "changes_requested", decision is not None)

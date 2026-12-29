"""Offline cohort reconciliation and historical observation boundaries."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID

import httpx
import pytest

from merge_carlo.attribution import AttributionConfig, OriginDeclaration
from merge_carlo.cohort import _batch, _check_run, collect_cohort
from merge_carlo.features import build_features, observe_pipeline
from merge_carlo.github import Collection, GitHubTransport, TransportLimits
from merge_carlo.inspection import inspect_dataset, read_dataset, render_inspection
from merge_carlo.store import Batch, Manifest, ProjectedStore, StoreError, WorkspaceKey, project_observation

pytestmark = pytest.mark.unit
START = datetime.fromisoformat("2026-01-01T00:00:00Z")
END = datetime.fromisoformat("2026-02-01T00:00:00Z")
NOW = datetime.fromisoformat("2026-03-01T00:00:00Z")


def pull(identifier: int, created: str = "2026-01-05T00:00:00Z", **fields: object) -> dict[str, object]:
    return dict(
        id=identifier,
        number=identifier + 10,
        state="open",
        created_at=created,
        updated_at=created,
        body="PRIVATE_BODY",
        **fields,
    )


def rows(data: dict[str, object], kind: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], data[kind])


def test_cohort_union_pagination_children_and_cutoff(tmp_path: Path) -> None:
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(str(request.url))
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if request.url.path.endswith("/pulls"):
            if request.url.params.get("state") == "open":
                return httpx.Response(200, json=[pull(1, "2020-01-01T00:00:00Z"), pull(2)])
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json=[pull(2), pull(4, "2026-02-01T00:00:00Z")])
            closed = pull(3, closed_at="2026-01-08T00:00:00Z")
            closed["state"] = "closed"
            return httpx.Response(
                200,
                json=[closed, pull(2)],
                headers={"Link": '<https://api.github.com/repos/example/repo/pulls?page=2>; rel="next"'},
            )
        if request.url.path.endswith("/reviews"):
            return httpx.Response(
                200, json=[{"id": 5, "state": "APPROVED", "submitted_at": "2026-02-02T00:00:00Z"}] * 2
            )
        return httpx.Response(
            200,
            json=[
                {"id": 6, "event": "ready_for_review", "created_at": "2026-01-09T00:00:00Z"},
                {"id": 7, "event": "labeled", "label": {"name": "PRIVATE"}},
                {"id": 8, "event": "closed", "created_at": "2026-02-02T00:00:00Z"},
            ],
        )

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(transport, store, "example/repo", START, END, clock=lambda: NOW)
        data = store.export(manifest.id)
        assert {row["id"] for row in rows(data, "pull_requests")} == {1, 2, 3}
        assert len(rows(data, "reviews")) == 3
        assert all(row["submitted_at"] == "2026-02-02T00:00:00Z" for row in rows(data, "reviews"))
        assert len(rows(data, "lifecycle_events")) == 6
        assert sum(row["created_at"] == "2026-02-02T00:00:00Z" for row in rows(data, "lifecycle_events")) == 3
        assert len(rows(data, "derived_features")) == 3
        assert {row["origin"] for row in rows(data, "derived_features")} == {"unknown"}
        assert "PRIVATE" not in str(data)
        assert all(row["observed_at"] == "2026-03-01T00:00:00Z" for row in rows(data, "pull_requests"))
        assert store.historical(manifest.id, END)["pull_requests"] == []
        assert len(store.historical(manifest.id, END)["lifecycle_events"]) == 3
        assert store.historical(manifest.id, NOW)["pull_requests"] == data["pull_requests"]
        assert len(paths) == 10


def test_a_slow_list_certifies_nothing_after_the_request_of_its_page(tmp_path: Path) -> None:
    """Each list page takes five minutes; the seven-day horizon and the first week end at midnight, in between."""
    now = datetime.fromisoformat("2026-01-11T23:50:00Z")
    merge, midnight = "2026-01-11T23:58:00Z", datetime.fromisoformat("2026-01-12T00:00:00Z")

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal now
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if request.url.path.endswith("/reviews"):
            return httpx.Response(200, json=[{"id": 5, "state": "COMMENTED", "submitted_at": "2026-01-06T00:00:00Z"}])
        if not request.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[])
        user = {"id": 42, "type": "User"}
        first, second = [pull(1, user=user)], [pull(2, user=user)]
        if now >= datetime.fromisoformat(merge):
            # Pull request 3 was opened and closed between two requests, so no list ever shows it open.
            brief = pull(3, "2026-01-11T23:56:00Z", user=user)
            brief.update(state="closed", updated_at=merge, closed_at=merge)
            first[0].update(state="closed", updated_at=merge, closed_at=merge, merged_at=merge)
            second.append(brief)
        now += timedelta(minutes=5)
        if request.url.params["state"] == "open":
            return httpx.Response(200, json=[row for row in first + second if row["state"] == "open"])
        assert request.url.params["state"] == "all"
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=second)
        return httpx.Response(200, json=first, headers={"Link": '<?state=all&page=2>; rel="next"'})

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(
            transport,
            store,
            "example/repo",
            START,
            END,
            attribution=AttributionConfig(readiness_policy="created_at_proxy"),
            clock=lambda: now,
        )
        data = store.export(manifest.id)
        # The second page was requested at midnight, but nothing shows what it held before it arrived.
        assert store.historical(manifest.id, midnight)["pull_requests"] == []
        assert len(store.historical(manifest.id, midnight + timedelta(minutes=5))["pull_requests"]) == 3

    result = build_features(
        data,
        dataset_content_hash="a" * 64,
        readiness_policy="created_at_proxy",
        cutoff=midnight + timedelta(days=1),
        timezone="UTC",
        outcome_horizon=timedelta(days=7),
        declared_human_reviewers=frozenset(),
    )
    # Pull request 1 merged within its horizon after its page was read; 2 was still open when it ended.
    assert [(row.pr_id, row.merged_within_horizon) for row in result.pull_requests] == [
        (1, None),
        (2, False),
        (3, None),
    ]
    assert (result.week_templates, result.unobserved_weeks) == ((), 1)
    assert {row["id"]: row["observed_at"] for row in rows(data, "pull_requests")} == {
        1: "2026-01-11T23:55:00Z",
        2: "2026-01-12T00:00:00Z",
        3: "2026-01-12T00:00:00Z",
    }


def test_collection_exports_readiness_origin_and_fit_exclusions(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if request.url.path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    pull(1, user={"id": 42, "type": "Bot"}),
                    pull(2, user=None),
                ],
            )
        if request.url.path.endswith("/reviews"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/11/events"):
            return httpx.Response(
                200,
                json=[
                    {"id": 8, "event": "ready_for_review", "created_at": "2026-01-06T00:00:00Z"},
                    {"id": 9, "event": "reopened", "created_at": "2026-01-07T00:00:00Z"},
                ],
            )
        return httpx.Response(200, json=[])

    config = AttributionConfig(actor_origins=(OriginDeclaration(actor_id=42, origin="ai", basis="assumed"),))
    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(
            transport,
            store,
            "example/repo",
            START,
            END,
            attribution=config,
            clock=lambda: NOW,
        )
        data = store.export(manifest.id)

    features = {row["pr_id"]: row for row in rows(data, "derived_features")}
    assert (features[1]["origin"], features[1]["origin_basis"]) == ("ai", "assumed")
    assert (features[1]["fit_eligible"], features[1]["fit_exclusion_reason"]) == (False, "reopened")
    assert (features[2]["origin"], features[2]["origin_basis"]) == ("unknown", "missing_author")
    assert (features[2]["ready_at"], features[2]["readiness_basis"]) == (None, "unknown")
    assert "ai_generated_ratio" not in str(data)


def test_projected_partial_lifecycle_is_excluded_from_fit(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if request.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[pull(1)])
        if request.url.path.endswith("/events"):
            return httpx.Response(
                200,
                json=[
                    {"id": 8, "event": "ready_for_review", "created_at": "2026-01-06T00:00:00Z"},
                    {"event": "reopened"},
                ],
            )
        return httpx.Response(200, json=[])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(transport, store, "example/repo", START, END, clock=lambda: NOW)
        data = store.export(manifest.id)

    lifecycle_status = next(row for row in rows(data, "collection_status") if row["kind"] == "lifecycle_events")
    feature = rows(data, "derived_features")[0]
    assert (lifecycle_status["status"], lifecycle_status["reason"]) == ("partial", "invalid_record")
    assert (feature["fit_eligible"], feature["fit_exclusion_reason"]) == (False, "incomplete_lifecycle")


def test_partial_resume_restarts_enumeration_and_preserves_on_interrupt(tmp_path: Path) -> None:
    phase = "partial"
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if phase == "interrupt":
            raise KeyboardInterrupt
        if request.url.path.endswith("/pulls"):
            headers = {"Link": '<?page=2>; rel="next"'} if phase == "partial" else {}
            return httpx.Response(200, json=[pull(2)], headers=headers)
        return httpx.Response(200, json=[])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond), limits=TransportLimits(max_pages=1)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        first = collect_cohort(transport, store, "example/repo", START, END, clock=lambda: NOW)
        assert rows(store.export(first.id), "collection_status")[0]["status"] == "not_requested"
        assert store.schema_version == 1
        assert any(row["status"] == "partial" for row in rows(store.export(first.id), "collection_status"))
        phase = "complete"
        second = collect_cohort(transport, store, "example/repo", START, END, resume=True, clock=lambda: NOW)
        assert first.id == second.id
        before = store.export(first.id)
        assert not any(row["status"] == "partial" for row in rows(before, "collection_status"))
        phase = "interrupt"
        with pytest.raises(KeyboardInterrupt):
            collect_cohort(transport, store, "example/repo", START, END, resume=True, clock=lambda: NOW)
        assert store.export(first.id) == before
        assert calls.count("/repos/example/repo/pulls") == 5


def fetched(*records: dict[str, object]) -> Collection:
    """One minute passes between the requests of two records, the last of them a minute before the list ended."""
    requested_at = [NOW - timedelta(minutes=minutes) for minutes in range(len(records), 0, -1)]
    return Collection("2022-11-28", "complete", None, list(records), requested_at)


def test_reconciliation_prefers_newer_time_not_page_order() -> None:
    old = pull(1)
    new = {**old, "updated_at": "2026-01-05T00:00:00.100Z", "draft": True}
    # The stored time is that of the stored row, even if a later page still showed the older row.
    for records, observed_at in (((old, new), "23:59"), ((new, old), "23:58")):
        batch = _batch("pull_requests", [fetched(*records)], NOW)
        assert batch.status == "complete"
        assert batch.records[0]["draft"] is True
        assert batch.records[0]["observed_at"] == f"2026-02-28T{observed_at}:00Z"
        assert batch.records[0]["fetched_at"] == "2026-03-01T00:00:00Z"
    # An unchanged row on two lists is no conflict, and the later request saw it unchanged.
    for results in ([fetched(old, old)], [fetched(old), fetched(pull(2), old)], [fetched(old, pull(2)), fetched(old)]):
        batch = _batch("pull_requests", results, NOW)
        assert batch.status == "complete"
        assert batch.records[0]["observed_at"] == "2026-02-28T23:59:00Z"
    conflict = {**old, "draft": False}
    a = _batch("pull_requests", [fetched(old, conflict)], NOW)
    b = _batch("pull_requests", [fetched(conflict, old)], NOW)
    assert [row["draft"] for row in a.records] == [row["draft"] for row in b.records]
    assert (a.status, a.reason) == (b.status, b.reason) == ("partial", "conflicting_records")
    # A new attempt can settle the conflict, but neither read the rejected record nor pass the page limit.
    limited = replace(fetched(old), status="partial", reason="page_limit")
    assert _batch("pull_requests", [fetched(conflict), limited], NOW).reason == "page_limit"
    assert _batch("pull_requests", [limited, fetched({"id": "PRIVATE"}, conflict)], NOW).reason == "invalid_record"


@pytest.mark.parametrize(
    "fields",
    [
        {"event": None},
        {"event": []},
        {"event": {"secret": "PRIVATE"}},
        # Only the state and ID of the dismissed review may be unsupported.
        {"event": "review_dismissed", "id": "PRIVATE"},
        {"event": "review_dismissed", "created_at": "PRIVATE"},
        {"event": "review_dismissed", "commit_id": "PRIVATE"},
        # Numbers, which would be read as seconds since 1970.
        {"event": "closed", "created_at": 1_778_500_000},
        {"event": "closed", "created_at": "1778500000"},
    ],
)
def test_malformed_event_is_partial_not_silently_complete(fields: dict[str, object]) -> None:
    raw: dict[str, object] = {"id": 1, "created_at": "2026-01-06T00:00:00Z", **fields}
    valid: dict[str, object] = {"id": 2, "event": "closed", "created_at": "2026-01-07T00:00:00Z"}
    batch = _batch("lifecycle_events", [fetched(raw, valid)], NOW, 1)
    assert (batch.status, batch.reason, [row["id"] for row in batch.records]) == ("partial", "invalid_record", [2])
    with pytest.raises(StoreError) as error:
        project_observation("lifecycle_events", raw)
    assert str(error.value) == "invalid projected observation"
    # The validation error holds the rejected input, even when its display is suppressed.
    assert error.value.__context__ is None


def test_invalid_repository_identity_is_static(tmp_path: Path) -> None:
    with (
        GitHubTransport(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"id": "PRIVATE"}))
        ) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        with pytest.raises(StoreError, match="^GitHub returned no valid repository ID; try again later$") as error:
            collect_cohort(transport, store, "example/repo", START, END)
        assert "PRIVATE" not in str(error.value)


def test_boundaries_child_pagination_and_statuses(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    {**pull(1, "2025-01-01T00:00:00Z"), "state": "closed", "closed_at": "2025-12-31T23:59:59Z"},
                    {**pull(2, "2025-01-01T00:00:00Z"), "state": "closed", "closed_at": "2026-01-01T00:00:00Z"},
                    pull(3, "2026-01-01T00:00:00Z"),
                    {**pull(4, "2025-01-01T00:00:00Z"), "state": "closed"},
                ],
            )
        if path.endswith("/reviews"):
            if request.url.params.get("page") == "2":
                return httpx.Response(403)
            return httpx.Response(
                200, json=[{"id": 81, "state": "COMMENTED"}], headers={"Link": '<?page=2>; rel="next"'}
            )
        return httpx.Response(404)

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(transport, store, "example/repo", START, END, clock=lambda: NOW)
        data = store.export(manifest.id)
        assert {row["id"] for row in rows(data, "pull_requests")} == {2, 3, 4}
        assert len(rows(data, "reviews")) == 3
        statuses = {
            (row["kind"], row["pr_id"]): (row["status"], row["reason"]) for row in rows(data, "collection_status")
        }
        assert statuses["reviews", 2] == ("partial", "permission")
        assert statuses["lifecycle_events", 3] == ("unavailable", "unavailable")
        assert statuses["pull_requests", None] == ("complete", None)


@pytest.mark.parametrize("change", ["repository", "start", "end", "version", "missing", "no_resume"])
def test_resume_rejects_incompatible_identity(tmp_path: Path, change: str) -> None:
    repository_id = 91

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": repository_id} if request.url.path == "/repos/example/repo" else [])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        if change != "missing":
            collect_cohort(transport, store, "example/repo", START, END, clock=lambda: NOW)
        repository_id = 92 if change == "repository" else 91
        transport.api_version = "2026-03-10" if change == "version" else "2022-11-28"
        message = "existing" if change in {"missing", "no_resume"} else "^resume needs the repository, "
        with pytest.raises(StoreError, match=message):
            collect_cohort(
                transport,
                store,
                "example/repo",
                END if change == "start" else START,
                NOW if change in {"start", "end"} else END,
                resume=change != "no_resume",
            )


def test_initial_interrupt_leaves_incomplete_manifest(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        raise KeyboardInterrupt

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        with pytest.raises(KeyboardInterrupt):
            collect_cohort(transport, store, "example/repo", START, END)
        manifest = store.manifests()[0]
        assert rows(store.export(manifest.id), "collection_status") == [
            {"kind": "pull_requests", "pr_id": None, "status": "partial", "reason": "interrupted"}
        ]


@pytest.mark.parametrize(
    "repository", ["https://evil/repo", "example/../other", "example/..", "example/repo?token=PRIVATE"]
)
def test_invalid_path_never_reaches_transport(tmp_path: Path, repository: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid repository reached transport")

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
        pytest.raises(StoreError, match="invalid repository"),
    ):
        collect_cohort(transport, store, repository, START, END)


def test_github_draft_conversion_event_reaches_the_projected_lifecycle() -> None:
    """REST names it convert_to_draft; converted_to_draft is the webhook action."""
    raw: dict[str, object] = {"id": 1, "event": "convert_to_draft", "created_at": "2026-01-06T00:00:00Z"}
    result = _batch("lifecycle_events", [fetched(raw)], NOW, 1)
    assert result.status == "complete"
    assert [row["event"] for row in result.records] == ["converted_to_draft"]


@pytest.mark.parametrize(
    ("dismissed", "stored"),
    [
        ({"review_id": 80, "state": "changes_requested"}, {"review_id": 80, "state": "changes_requested"}),
        # GitHub's event page documents the ID as a string, its endpoint schema as an integer.
        ({"review_id": "80", "state": "commented"}, {"review_id": 80, "state": "commented"}),
        ({"review_id": "80", "state": "PRIVATE"}, {"review_id": 80, "state": None}),
        ({"review_id": 80, "state": ["PRIVATE"]}, {"review_id": 80, "state": None}),
        ({"review_id": "PRIVATE", "state": "approved"}, {"review_id": None, "state": "approved"}),
        ({"review_id": {"PRIVATE": 80}, "state": "approved"}, {"review_id": None, "state": "approved"}),
        ({"review_id": "\u0668\u0660", "state": "approved"}, {"review_id": None, "state": "approved"}),
        ({"review_id": 0, "state": "approved"}, {"review_id": None, "state": "approved"}),
        ({}, {"review_id": None, "state": None}),
        ("PRIVATE", {"review_id": None, "state": None}),
        (None, {"review_id": None, "state": None}),
        # Datasets collected before the values were stored lack the field, and keep lacking it.
        ("older dataset", None),
    ],
)
def test_a_dismissal_keeps_only_its_review_id_and_original_state(
    tmp_path: Path, dismissed: object, stored: dict[str, object] | None
) -> None:
    raw: dict[str, object] = {"id": 1, "event": "review_dismissed", "created_at": "2026-01-06T00:00:00Z"}
    if isinstance(dismissed, dict):
        dismissed = {**dismissed, "dismissal_message": "PRIVATE", "dismissal_commit_id": "PRIVATE"}
    if dismissed == "older dataset":
        batch = Batch("lifecycle_events", [raw], pr_id=1)
    else:
        batch = _batch("lifecycle_events", [fetched({**raw, "dismissed_review": dismissed})], NOW, 1)
    assert batch.status == "complete"
    path = tmp_path / "data.sqlite"
    extraction = Manifest(
        id=UUID(int=1),
        repository_id=91,
        api_version="2022-11-28",
        analysis_start=START,
        analysis_end=END,
        retrieved_at=NOW,
    )
    with ProjectedStore(path, WorkspaceKey.create(tmp_path / "key")) as store:
        store.save(extraction, [Batch("pull_requests", [pull(1)]), batch])
        (event,) = rows(store.export(extraction.id), "lifecycle_events")
    assert event.get("dismissed_review") == stored
    assert ("dismissed_review" in event) == (stored is not None)
    assert rows(read_dataset(path), "lifecycle_events")[0]["dismissed_review"] == stored
    assert b"PRIVATE" not in path.read_bytes()


SHA = "a" * 40
RUN = {
    "id": 70,
    "head_sha": SHA,
    "name": "PRIVATE",
    "app": {"id": 15368, "name": "PRIVATE"},
    "output": {"title": "PRIVATE"},
    "status": "completed",
    "conclusion": "failure",
    "started_at": "2026-01-06T00:00:00Z",
    "completed_at": "2026-01-06T00:10:00Z",
}
CHECKS = {
    "check-runs": {"total_count": 1, "check_runs": [RUN]},
    "statuses": [{"id": 70, "state": "success", "context": "PRIVATE", "created_at": "2026-01-06T00:20:00Z"}],
}


def collect_ci(
    tmp_path: Path, answers: dict[str, httpx.Response], pulls: list[dict[str, object]] | None = None
) -> tuple[dict[str, object], list[httpx.URL]]:
    urls: list[httpx.URL] = []

    def respond(request: httpx.Request) -> httpx.Response:
        urls.append(request.url)
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            return httpx.Response(200, json=pulls or [pull(1, head={"sha": SHA})])
        name = path.rsplit("/", 1)[1]
        if name in CHECKS:
            page = request.url.params.get("page")
            return answers.get(name if page is None else f"{name}{page}") or httpx.Response(200, json=CHECKS[name])
        return httpx.Response(200, json=[])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(transport, store, "example/repo", START, END, ci=True, clock=lambda: NOW)
        return store.export(manifest.id), urls


def test_ci_keeps_reruns_and_shared_ids_apart_and_never_names_a_first_attempt(tmp_path: Path) -> None:
    rerun = {**RUN, "id": 71, "conclusion": "success", "started_at": None}
    data, urls = collect_ci(
        tmp_path,
        {
            "check-runs": httpx.Response(200, json=CHECKS["check-runs"], headers={"Link": '<?page=2>; rel="next"'}),
            "check-runs2": httpx.Response(200, json={"total_count": 2, "check_runs": [rerun]}),
        },
        [pull(1, head={"sha": SHA}), pull(2, head={"sha": "b" * 40})],
    )
    common = {"pr_id": 1, "scope": "pull_request_head", "head_sha": SHA, "observed_at": "2026-03-01T00:00:00Z"}
    common.update(attempt=None, status="completed")
    run = {"source": "check_run", "created_at": None, "completed_at": RUN["completed_at"]}
    for row in rows(data, "ci_observations"):
        assert cast(dict[str, object], row.pop("check"))["code"]
    assert sorted(
        (row for row in rows(data, "ci_observations") if row["pr_id"] == 1),
        key=lambda row: (cast(int, row["id"]), str(row["source"])),
    ) == [
        {**common, **run, "id": 70, "conclusion": "failure", "started_at": RUN["started_at"]},
        {
            **common,
            "source": "commit_status",
            "id": 70,
            "conclusion": "success",
            "created_at": "2026-01-06T00:20:00Z",
            "started_at": None,
            "completed_at": None,
        },
        {**common, **run, "id": 71, "conclusion": "success", "started_at": None},
    ]
    assert "PRIVATE" not in str(data)
    assert b"PRIVATE" not in (tmp_path / "data.sqlite").read_bytes()
    assert next(url for url in urls if url.path.endswith("/check-runs")).params["filter"] == "all"


def test_a_rerun_shares_code_and_suite_and_another_check_does_not(tmp_path: Path) -> None:
    first = {**RUN, "check_suite": {"id": 9}}
    checks = {
        70: first,
        71: {**first, "conclusion": "success"},
        # Another workflow of the same app may use the same job name. GitHub gives each workflow run its own suite.
        72: {**first, "check_suite": {"id": 10}},
        73: {**first, "app": {"id": 5}, "check_suite": {"id": 11}},
        74: {**first, "app": "PRIVATE", "check_suite": None},
        75: first,
    }
    found = [{**check, "id": number} for number, check in checks.items()]
    # Renamed before the second page: which name the result belongs to is unknown, but no check is missing.
    renamed = {**found[-1], "name": "PRIVATE 2"}
    data, _ = collect_ci(
        tmp_path,
        {
            "check-runs": httpx.Response(200, json={"check_runs": found}, headers={"Link": '<?page=2>; rel="next"'}),
            "check-runs2": httpx.Response(200, json={"check_runs": [renamed]}),
        },
    )
    assert {row["status"] for row in rows(data, "collection_status")} == {"complete"}
    ordered = sorted(rows(data, "ci_observations"), key=lambda row: cast(int, row["id"]))
    stored = {(row["source"], row["id"]): cast(dict[str, object], row["check"]) for row in ordered}
    status = stored.pop(("commit_status", 70))
    code = stored[("check_run", 70)]["code"]
    assert [(check["code"] == code, check["code"] is None, check["suite_id"]) for check in stored.values()] == [
        (True, False, 9),
        (True, False, 9),
        (True, False, 10),
        (False, False, 11),
        (False, True, None),
        (False, True, 9),
    ]
    # A new name does not hide two different results.
    run = _check_run(first, SHA, "pull_request_head")
    changed = _check_run({**renamed, "id": 70, "conclusion": "success"}, SHA, "pull_request_head")
    assert _batch("ci_observations", [fetched(run, changed)], NOW, 1).reason == "conflicting_records"
    assert status["code"] not in {None, *(check["code"] for check in stored.values())}
    assert status["suite_id"] is None
    assert {row["attempt"] for row in rows(data, "ci_observations")} == {None}
    assert b"private" not in (tmp_path / "data.sqlite").read_bytes().lower()


@pytest.mark.parametrize(
    "answers,expected,sources",
    [
        # Nothing shows whether the denied half held a failure, so an empty other half is no answer.
        (
            {"check-runs": httpx.Response(403), "statuses": httpx.Response(200, json=[])},
            ("unavailable", "permission"),
            [],
        ),
        ({"check-runs": httpx.Response(403)}, ("partial", "permission"), ["commit_status"]),
        # A check that names another commit, such as a test merge, is not evidence about this head.
        (
            {"check-runs": httpx.Response(200, json={"check_runs": [{**RUN, "head_sha": "c" * 40}]})},
            ("partial", "invalid_record"),
            ["commit_status"],
        ),
        # Moving this time to UTC would leave the supported years.
        (
            {
                "check-runs": httpx.Response(
                    200, json={"check_runs": [{**RUN, "started_at": "0001-01-01T00:00:00+01:00"}]}
                )
            },
            ("partial", "invalid_record"),
            ["commit_status"],
        ),
        (
            {"statuses": httpx.Response(200, json=[{"id": 70, "state": "PRIVATE"}])},
            ("partial", "invalid_record"),
            ["check_run"],
        ),
        (
            {
                "check-runs": httpx.Response(200, json={"total_count": 0, "check_runs": []}),
                "statuses": httpx.Response(200, json=[]),
            },
            ("complete", None),
            [],
        ),
    ],
)
def test_ci_that_cannot_be_read_never_affects_core_data(
    tmp_path: Path, answers: dict[str, httpx.Response], expected: tuple[str, str | None], sources: list[str]
) -> None:
    data, _ = collect_ci(tmp_path, answers)
    statuses = {row["kind"]: (row["status"], row["reason"]) for row in rows(data, "collection_status")}
    assert statuses.pop("ci_observations") == expected
    assert set(statuses.values()) == {("complete", None)}
    assert [row["source"] for row in rows(data, "ci_observations")] == sources


def test_only_a_successful_commit_status_is_stored_as_success(tmp_path: Path) -> None:
    states = ["pending", "failure", "error", "success"]
    found = [{"id": number, "state": state, "created_at": NOW.isoformat()} for number, state in enumerate(states, 1)]
    data, _ = collect_ci(tmp_path, {"statuses": httpx.Response(200, json=found)})
    stored = {row["id"]: (row["status"], row["conclusion"]) for row in rows(data, "ci_observations")}
    assert [stored[number] for number in range(1, 5)] == [
        ("pending", None),
        ("completed", "failure"),
        ("completed", "error"),
        ("completed", "success"),
    ]


def test_ci_without_a_known_head_commit_is_unavailable_and_not_requested(tmp_path: Path) -> None:
    data, urls = collect_ci(tmp_path, {}, [pull(1)])
    assert {"kind": "ci_observations", "pr_id": 1, "status": "unavailable", "reason": "unavailable"} in rows(
        data, "collection_status"
    )
    assert not any("/commits/" in url.path for url in urls)


GROUP = "d" * 40
QUEUE = {
    "id": "MQ_1",
    "configuration": {
        "checkResponseTimeout": 60,
        "maximumEntriesToBuild": 5,
        "maximumEntriesToMerge": 4,
        "mergeMethod": "SQUASH",
        "mergingStrategy": "ALLGREEN",
        "minimumEntriesToMerge": 1,
        "minimumEntriesToMergeWaitTime": 5,
    },
}
ACTIONS_RUN = {
    "id": 1,
    "event": "merge_group",
    "status": "completed",
    "head_sha": GROUP,
    "check_suite_id": 9,
    "run_attempt": 1,
}


def removal(identifier: str, reason: str | None, oid: str | None = GROUP) -> dict[str, object]:
    return {
        "__typename": "RemovedFromMergeQueueEvent",
        "id": identifier,
        "createdAt": "2026-01-07T01:00:00Z",
        "reason": reason,
        "beforeCommit": oid and {"oid": oid},
    }


ADDED: dict[str, object] = {"__typename": "AddedToMergeQueueEvent", "id": "A_1", "createdAt": "2026-01-07T00:00:00Z"}


def group_checks(*suites: int | None) -> httpx.Response:
    checks = [
        {**RUN, "id": 80 + index, "head_sha": GROUP, "check_suite": suite and {"id": suite}}
        for index, suite in enumerate(suites)
    ]
    return httpx.Response(200, json={"total_count": len(checks), "check_runs": checks})


def queue_answers(nodes: list[dict[str, object]], runs: list[dict[str, object]]) -> dict[str, httpx.Response]:
    items = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
    return {
        "history": httpx.Response(200, json={"data": {"repository": {"pullRequest": {"timelineItems": items}}}}),
        "queue": httpx.Response(200, json={"data": {"repository": {"mergeQueue": QUEUE}}}),
        "runs": httpx.Response(200, json={"total_count": len(runs), "workflow_runs": runs}),
        "check-runs": group_checks(9, 8),
    }


def graphql_answer(answers: dict[str, httpx.Response], request: httpx.Request) -> httpx.Response:
    return answers["history" if "timelineItems" in json.loads(request.content)["query"] else "queue"]


def collect_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: dict[str, httpx.Response], *, ci: bool = False
) -> tuple[dict[str, object], list[httpx.Request]]:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/pulls"):
            return httpx.Response(200, json=[pull(1, head={"sha": SHA})])
        if path == "/graphql":
            return graphql_answer(answers, request)
        if SHA in path:
            return httpx.Response(200, json=CHECKS[path.rsplit("/", 1)[1]])
        return answers.get(path.rsplit("/", 1)[1]) or httpx.Response(200, json=[])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(
            transport, store, "example/repo", START, END, ci=ci, merge_queue=True, clock=lambda: NOW
        )
        return store.export(manifest.id), requests


def optional_statuses(data: dict[str, object]) -> dict[object, tuple[object, object]]:
    core = {"pull_requests", "reviews", "lifecycle_events", "derived_features"}
    found = rows(data, "collection_status")
    assert {(row["status"], row["reason"]) for row in found if row["kind"] in core} == {("complete", None)}
    return {row.get("scope", row["kind"]): (row["status"], row["reason"]) for row in found if row["kind"] not in core}


def test_queue_history_keeps_what_github_states_and_separates_group_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = [ADDED, removal("R_1", "merge_conflict"), removal("R_2", "PRIVATE reason"), removal("R_3", "merged")]
    data, requests = collect_queue(tmp_path, monkeypatch, queue_answers(nodes, [ACTIONS_RUN]), ci=True)
    observed_at = "2026-03-01T00:00:00Z"
    common = {"pr_id": 1, "observed_at": observed_at}
    removed = {**common, "event": "removed_from_merge_queue", "created_at": "2026-01-07T01:00:00Z", "before_sha": GROUP}
    assert sorted(rows(data, "merge_queue_events"), key=lambda row: str(row["id"])) == [
        {
            **common,
            "id": "A_1",
            "event": "added_to_merge_queue",
            "created_at": "2026-01-07T00:00:00Z",
            "reason": None,
            "before_sha": None,
        },
        {**removed, "id": "R_1", "reason": "merge_conflict"},
        {**removed, "id": "R_2", "reason": None},
        {**removed, "id": "R_3", "reason": "merged"},
    ]
    assert rows(data, "merge_queue_configuration") == [
        {
            "id": "MQ_1",
            "observed_at": observed_at,
            "check_response_timeout_minutes": 60,
            "max_entries_to_build": 5,
            "max_entries_to_merge": 4,
            "merge_method": "SQUASH",
            "merging_strategy": "ALLGREEN",
            "min_entries_to_merge": 1,
            "min_entries_to_merge_wait_minutes": 5,
        }
    ]
    checks = sorted(
        (str(row["scope"]), row["pr_id"], row["id"], row["head_sha"], row["attempt"])
        for row in rows(data, "ci_observations")
    )
    # Check run 81 belongs to another workflow run on the same commit, such as the push to trunk after the merge.
    assert checks == [
        ("merge_group", 1, 80, GROUP, 1),
        ("pull_request_head", 1, 70, SHA, None),
        ("pull_request_head", 1, 70, SHA, None),
    ]
    # The same job keeps its code on another commit, where its workflow run has another suite.
    identities = {row["id"]: row["check"] for row in rows(data, "ci_observations") if row["source"] == "check_run"}
    head, group = (cast(dict[str, object], identities[number]) for number in (70, 80))
    assert (group["code"], group["suite_id"], head["suite_id"]) == (head["code"], 9, None)
    assert set(optional_statuses(data).values()) == {("complete", None)}
    assert len(optional_statuses(data)) == 4
    assert b"PRIVATE" not in (tmp_path / "data.sqlite").read_bytes()
    # Three removals name one commit, which is read once.
    asked = [request.url for request in requests if request.url.path.endswith("/actions/runs")]
    assert [(url.params["head_sha"], url.params["event"]) for url in asked] == [(GROUP, "merge_group")]
    # Head and group checks are never counted as one collection.
    report = inspect_dataset(tmp_path / "data.sqlite")
    for part in ("counts", "missingness", "date_coverage", "endpoint_coverage"):
        assert {"ci_observations", "ci_observations:merge_group"} <= cast(dict[str, object], report[part]).keys()
    counts = cast(dict[str, int], report["counts"])
    assert (counts["ci_observations"], counts["ci_observations:merge_group"], counts["merge_queue_events"]) == (2, 1, 4)
    assert cast(dict[str, object], report["ci_checks"])["complete_without_checks"] == 0
    assert "time in seconds: minimum 600.0, median 600.0, maximum 600.0." in render_inspection(report)
    # Read in this order, a rerun that starts in between is seen as one.
    order = [request.url.path for request in requests if GROUP in str(request.url)]
    assert order == [f"/repos/example/repo/commits/{GROUP}/check-runs", "/repos/example/repo/actions/runs"]
    variables = [json.loads(request.content)["variables"] for request in requests if request.method == "POST"]
    repository = {"owner": "example", "name": "repo"}
    assert variables == [repository, {**repository, "number": 11}]


DENIED = httpx.Response(200, json={"data": None, "errors": [{"type": "FORBIDDEN"}]})
NO_QUEUE = httpx.Response(200, json={"data": {"repository": {"mergeQueue": None}}})
COMPLETE = ("complete", None)
UNKNOWN = ("unavailable", "unavailable")
REFUSED = ("unavailable", "permission")
LEAKED = ("unavailable", "credential_in_response")


@pytest.mark.parametrize(
    "changes,runs,events,configuration,group",
    [
        ({"history": DENIED}, [ACTIONS_RUN], REFUSED, COMPLETE, REFUSED),
        # An empty answer for the default branch does not say that there never was a queue.
        ({"queue": NO_QUEUE}, [ACTIONS_RUN], COMPLETE, UNKNOWN, COMPLETE),
        # Without a merge_group run, GitHub does not say that the commit belongs to a merge group.
        ({}, [], COMPLETE, COMPLETE, UNKNOWN),
        ({"check-runs": httpx.Response(200, text="private-token")}, [], COMPLETE, COMPLETE, LEAKED),
        ({}, [{**ACTIONS_RUN, "event": "push"}], COMPLETE, COMPLETE, UNKNOWN),
        ({}, [{**ACTIONS_RUN, "head_sha": SHA}], COMPLETE, COMPLETE, UNKNOWN),
        ({"runs": httpx.Response(403)}, [], COMPLETE, COMPLETE, REFUSED),
        ({"check-runs": httpx.Response(403)}, [ACTIONS_RUN], COMPLETE, COMPLETE, REFUSED),
        # One run cannot be linked to its checks, so those stored may not be all.
        (
            {},
            [ACTIONS_RUN, {**ACTIONS_RUN, "check_suite_id": None}],
            COMPLETE,
            COMPLETE,
            ("partial", "invalid_record"),
        ),
        ({}, [ACTIONS_RUN, {**ACTIONS_RUN, "event": None}], COMPLETE, COMPLETE, ("partial", "invalid_record")),
        ({"check-runs": group_checks(9, None)}, [ACTIONS_RUN], COMPLETE, COMPLETE, ("partial", "invalid_record")),
        # GitHub names a run without its checks, so the time of the others would be too short.
        ({}, [ACTIONS_RUN, {**ACTIONS_RUN, "check_suite_id": 10}], COMPLETE, COMPLETE, ("partial", "unavailable")),
        ({"check-runs": group_checks(8)}, [ACTIONS_RUN], COMPLETE, COMPLETE, UNKNOWN),
        # A run that has not ended may get more checks.
        ({}, [{**ACTIONS_RUN, "status": "in_progress"}], COMPLETE, COMPLETE, ("partial", "unavailable")),
        # Every page names the next one, so the list of runs breaks off.
        (
            {
                "runs": httpx.Response(
                    200, json={"workflow_runs": [ACTIONS_RUN]}, headers={"Link": '<?page=2>; rel="next"'}
                )
            },
            [],
            COMPLETE,
            COMPLETE,
            ("partial", "pagination_cycle"),
        ),
    ],
)
def test_missing_queue_data_is_unavailable_and_leaves_core_data_complete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, httpx.Response],
    runs: list[dict[str, object]],
    events: tuple[str, str | None],
    configuration: tuple[str, str | None],
    group: tuple[str, str | None],
) -> None:
    answers = {**queue_answers([ADDED, removal("R_1", None)], runs), **changes}
    data, _ = collect_queue(tmp_path, monkeypatch, answers)
    assert optional_statuses(data) == {
        "merge_queue_events": events,
        "merge_queue_configuration": configuration,
        "merge_group": group,
        "ci_observations": ("not_requested", None),
    }


def test_a_removal_without_a_commit_leaves_group_checks_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = [removal("R_1", None), removal("R_2", "manual", None)]
    data, _ = collect_queue(tmp_path, monkeypatch, queue_answers(nodes, [ACTIONS_RUN]))
    assert optional_statuses(data)["merge_group"] == ("partial", "unavailable")


def test_a_repeat_without_a_start_time_leaves_the_first_attempt_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = queue_answers([removal("R_1", None)], [{**ACTIONS_RUN, "run_attempt": 2}])
    answers |= {"check-runs": httpx.Response(200, json={"check_runs": REPEATED}), "jobs": found_jobs(*JOBS)}
    data, _ = collect_queue(tmp_path, monkeypatch, answers)
    assert by_id(data, "ci_observations", "attempt", "first_attempt_complete") == {
        80: (1, False),
        81: (1, False),
        82: (2, False),
    }


def group_check(identifier: int, name: str, start: int, end: int, suite: int = 9) -> dict[str, object]:
    times = {"started_at": f"2026-01-06T00:{start:02}:00Z", "completed_at": f"2026-01-06T00:{end:02}:00Z"}
    return {**RUN, "id": identifier, "name": name, "head_sha": GROUP, "check_suite": {"id": suite}, **times}


def group_job(check: dict[str, object], attempt: int) -> dict[str, object]:
    return {
        "id": cast(int, check["id"]) + 1000,
        "run_id": 1,
        "head_sha": GROUP,
        "run_attempt": attempt,
        "check_run_url": f"https://api.github.com/repos/Example/repo/check-runs/{check['id']}",
        **{name: check[name] for name in ("name", "conclusion", "started_at", "completed_at")},
        "steps": [{"name": "PRIVATE-step"}],
        "runner_name": "PRIVATE-runner",
        "runner_group_name": "PRIVATE-pool",
        "workflow_name": "PRIVATE-workflow",
    }


BUILD, TEST = "PRIVATE-build", "PRIVATE-test"
# The first attempt lasts from minute 0 to 10. Only the failed test is repeated, after a pause.
REPEATED = [group_check(80, BUILD, 0, 5), group_check(81, TEST, 2, 10), group_check(82, TEST, 40, 48)]
JOBS = [group_job(check, attempt) for check, attempt in zip(REPEATED, (1, 1, 2), strict=True)]
COPY = group_check(83, BUILD, 0, 5)
OTHER_RUN = {**ACTIONS_RUN, "id": 2, "check_suite_id": 8}


def found_jobs(*jobs: dict[str, object], **headers: str) -> httpx.Response:
    return httpx.Response(200, json={"total_count": len(jobs), "jobs": jobs}, headers=headers)


@pytest.mark.parametrize(
    "checks,jobs,others,attempts,seconds",
    [
        *(
            (checks, found_jobs(*map(group_job, checks, attempts)), [], attempts, seconds)
            for checks, attempts, seconds in [
                # Two jobs share a name. The one that passed ran last, and only the later attempt lists it.
                (
                    [
                        group_check(80, TEST, 12, 20),
                        group_check(81, TEST, 2, 10),
                        group_check(82, BUILD, 2, 10),
                        group_check(83, BUILD, 40, 48),
                    ],
                    [2, 1, 1, 2],
                    None,
                ),
                # GitHub returns neither the first test nor its job, but the test was repeated.
                ([REPEATED[0], REPEATED[2]], [1, 2], None),
                # Nor one of two first tests with the same name. Both were repeated.
                (
                    [group_check(80 + index, TEST, *times) for index, times in enumerate([(0, 5), (40, 45), (40, 48)])],
                    [1, 2, 2],
                    None,
                ),
                # Nor anything of the first attempt.
                (REPEATED[2:], [2], None),
                # Only the second of three attempts lists the last job of the first.
                (
                    [*REPEATED, group_check(83, "PRIVATE-slow", 12, 20), group_check(84, TEST, 25, 28)],
                    [1, 1, 3, 2, 2],
                    None,
                ),
                # The repeat, at minute 40, cannot have begun before the first attempt ended.
                ([REPEATED[0], group_check(81, TEST, 2, 45), REPEATED[2]], [1, 1, 2], None),
                # A job skipped in the first attempt took no part in it.
                (
                    [
                        *REPEATED,
                        {**group_check(83, "PRIVATE-deploy", 12, 12), "conclusion": "skipped", "completed_at": None},
                        group_check(84, "PRIVATE-deploy", 50, 55),
                    ],
                    [1, 1, 2, 1, 2],
                    600,
                ),
                # Repeated twice. The third attempt lists the test of the second again.
                (
                    [
                        *REPEATED[:2],
                        group_check(82, BUILD, 20, 25),
                        group_check(83, TEST, 20, 28),
                        group_check(84, BUILD, 40, 48),
                        group_check(85, TEST, 20, 28),
                    ],
                    [1, 1, 2, 2, 3, 3],
                    600,
                ),
                # The second attempt cannot have started before the first ended.
                ([*REPEATED, COPY, group_check(84, TEST, 5, 28)], [1, 1, 3, 3, 2], None),
            ]
        ),
        # GitHub does not document how it lists the build, which was not repeated: once ...
        (REPEATED, found_jobs(*JOBS), [], [1, 1, 2], 600),
        # ... or again, as another check run with the old times ...
        ([*REPEATED, COPY], found_jobs(*JOBS, group_job(COPY, 2)), [], [1, 1, 2, 2], 600),
        # ... or only under the later attempt. The test alone would then look like the whole first attempt.
        (REPEATED, found_jobs(group_job(REPEATED[0], 2), *JOBS[1:]), [], [2, 1, 2], None),
        # GitHub still lists a job of the first attempt, but no longer its check run.
        (REPEATED[1:], found_jobs(*JOBS), [], [1, 2], None),
        # The repeat began after the checks were read.
        (REPEATED[:2], found_jobs(*JOBS), [], [1, 1], 600),
        # Without its job, a check may belong to any attempt.
        (REPEATED, found_jobs(*JOBS[1:]), [], [None, 1, 2], None),
        (REPEATED, httpx.Response(403), [], [None] * 3, None),
        (REPEATED, found_jobs(*JOBS, Link='<?page=2>; rel="next"'), [], [None] * 3, None),
        # Every run of the commit counts: this one was not repeated and ended last.
        ([*REPEATED, group_check(90, BUILD, 1, 20, 8)], found_jobs(*JOBS), [OTHER_RUN], [1, 1, 2, 1], 1200),
        # Whether this run was repeated is unknown, so its jobs are not requested.
        (
            [*REPEATED, group_check(90, BUILD, 1, 20, 8)],
            found_jobs(*JOBS),
            [{**OTHER_RUN, "run_attempt": None}],
            [1, 1, 2, None],
            None,
        ),
        # The jobs of this run are not known, because the answer lists those of the first.
        (
            [*REPEATED, group_check(90, BUILD, 1, 20, 8)],
            found_jobs(*JOBS),
            [{**OTHER_RUN, "run_attempt": 2}],
            [1, 1, 2, None],
            None,
        ),
        *(
            (REPEATED, found_jobs(*JOBS[:2], {**JOBS[2], **wrong}), [], [1, 1, None], None)
            for wrong in cast(
                list[dict[str, object]],
                [
                    {"run_attempt": None},
                    {"run_attempt": True},
                    {"run_attempt": 0},
                    # Repeated once more while collect reads it.
                    {"run_attempt": 3},
                    {"run_id": 2},
                    {"head_sha": SHA},
                    {"check_run_url": None},
                    {"check_run_url": "PRIVATE-url/82"},
                    {"check_run_url": "https://api.github.com/repos/example/other/check-runs/82"},
                ],
            )
        ),
        (REPEATED, found_jobs(*JOBS, group_job(REPEATED[2], 1)), [], [1, 1, None], None),
        # Without the end of a first job, it is unknown when the first attempt ended.
        (REPEATED, found_jobs(JOBS[0], {**JOBS[1], "completed_at": None}, JOBS[2]), [], [1, 1, 2], None),
        # The attempt is known, but not whether this job is a repeat.
        *(
            (REPEATED, found_jobs(*JOBS[:2], {**JOBS[2], **missing}), [], [1, 1, 2], None)
            for missing in ({"name": None}, {"started_at": "2026-01-06T00:40:00"})
        ),
    ],
)
def test_a_repeated_group_is_measured_only_if_its_whole_first_attempt_is_known(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    checks: list[dict[str, object]],
    jobs: httpx.Response,
    others: list[dict[str, object]],
    attempts: list[int | None],
    seconds: float | None,
) -> None:
    caplog.set_level("DEBUG")
    run = {**ACTIONS_RUN, "run_attempt": max(2, *(number or 0 for number in attempts))}
    run["run_started_at"] = "2026-01-06T00:40:00Z"
    answers = queue_answers([removal("R_1", "merged")], [run, *others])
    answers |= {"check-runs": httpx.Response(200, json={"check_runs": checks}), "jobs": jobs}
    data, requests = collect_queue(tmp_path, monkeypatch, answers)
    stored = sorted(rows(data, "ci_observations"), key=lambda row: cast(int, row["id"]))
    assert [row["attempt"] for row in stored] == attempts
    assert all(row["first_attempt_complete"] is False for row in stored if row["attempt"] is None)
    # Whatever the jobs say, the checks are complete.
    assert optional_statuses(data)["merge_group"] == COMPLETE
    asked = {(request.url.path, request.url.query) for request in requests if request.url.path.endswith("/jobs")}
    assert asked - {("/repos/example/repo/actions/runs/1/jobs", b"page=2")} == {
        (f"/repos/example/repo/actions/runs/{number}/jobs", b"filter=all&per_page=100")
        for number in (1, *(run["id"] for run in others if run["run_attempt"] == 2))
    }
    report = inspect_dataset(tmp_path / "data.sqlite")
    queue = cast(dict[str, dict[str, object]], report["merge_queue"])
    assert queue["group_verification"]["maximum_seconds"] == seconds
    # Only a list that did not arrive leaves a reason, on each check of its run.
    unread = "permission" if jobs.status_code == 403 else "pagination_cycle" if "Link" in jobs.headers else None
    assert {row.get("job_list_reason") for row in stored} == {unread}
    assert all(("job_list_reason" in row) == (unread is not None) for row in stored)
    assert queue["job_lists"] == {
        "incomplete": int(unread is not None),
        "incomplete_reasons": {unread: 1} if unread else {},
    }
    stated = f"could not be read for 1 of 1 merge-group commits: {unread} (1). Their verification time is not measured."
    assert (stated in render_inspection(report)) == (unread is not None)
    assert ("job lists of merge groups (Actions)" in render_inspection(report)) == (unread == "permission")
    assert b"PRIVATE" not in (tmp_path / "data.sqlite").read_bytes()
    assert "PRIVATE" not in json.dumps(report) + render_inspection(report) + caplog.text


def test_a_token_leaked_through_the_jobs_of_a_repeated_run_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = queue_answers([removal("R_1", None)], [{**ACTIONS_RUN, "run_attempt": 2}])
    answers["jobs"] = found_jobs({"name": "private-token"})
    data, _ = collect_queue(tmp_path, monkeypatch, answers)
    assert optional_statuses(data)["merge_group"] == ("partial", "credential_in_response")
    assert [row["attempt"] for row in rows(data, "ci_observations")] == [None]


@pytest.mark.parametrize("option", ["ci", "merge_queue", "delivery"])
def test_an_interruption_keeps_core_data_and_any_stored_optional_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    interrupt = True
    answers = queue_answers([ADDED, removal("R_1", None)], [])

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/graphql" or "/commits/" in path or path.endswith("/deployments"):
            if interrupt:
                raise KeyboardInterrupt
            if path == "/graphql":
                return graphql_answer(answers, request)
            if path.endswith("/deployments"):
                return httpx.Response(200, json=DEPLOYMENTS)
            return httpx.Response(200, json=CHECKS[path.rsplit("/", 1)[1]])
        if path == "/repos/example/repo":
            return httpx.Response(200, json={"id": 91})
        if path.endswith("/runs"):
            return answers["runs"]
        return httpx.Response(200, json=[pull(1, head={"sha": SHA})] if path.endswith("/pulls") else [])

    with (
        GitHubTransport(transport=httpx.MockTransport(respond)) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):

        def collect(chosen: str, resume: bool = True) -> Manifest:
            return collect_cohort(
                transport,
                store,
                "example/repo",
                START,
                END,
                resume=resume,
                ci=chosen == "ci",
                merge_queue=chosen == "merge_queue",
                delivery=chosen == "delivery",
                clock=lambda: NOW,
            )

        with pytest.raises(KeyboardInterrupt):
            collect(option, resume=False)
        statuses = optional_statuses(store.export(store.manifests()[0].id))
        assert ("unavailable", "interrupted") in statuses.values()
        assert COMPLETE not in statuses.values()

        # GitHub may have deleted the stored data, so it goes only once a run with either option has ended.
        interrupt = False
        stored = store.export(collect(option).id)
        interrupt = True
        for other in ("ci", "merge_queue", "delivery"):
            with pytest.raises(KeyboardInterrupt):
                collect(other)
            assert store.export(store.manifests()[0].id) == stored


A, B = "1" * 40, "2" * 40
MERGED, PUSHED, QUEUED = "3" * 40, "4" * 40, "5" * 40


def deployment(identifier: int, created: str, sha: str, environment: str, **fields: object) -> dict[str, object]:
    return {
        "id": identifier,
        "created_at": created,
        "sha": sha,
        "environment": environment,
        "task": "deploy",
        "ref": "PRIVATE-ref",
        "description": "PRIVATE text",
        # GitHub sets this from the name unless told otherwise, so it is no declaration.
        "production_environment": True,
        **fields,
    }


def deployed(identifier: int, state: str, environment: str = "Live") -> dict[str, object]:
    created = "2026-01-08T00:00:00Z"
    return {
        "id": identifier,
        "state": state,
        "environment": environment,
        "created_at": created,
        "description": "PRIVATE",
    }


def activity(identifier: int, day: str, kind: str, before: str, after: str) -> dict[str, object]:
    timestamp = f"{day}T00:00:00Z"
    return {"id": identifier, "timestamp": timestamp, "activity_type": kind, "before": before, "after": after}


DEPLOYMENTS = [
    deployment(4, "2026-01-07T00:00:00Z", A, "live"),
    deployment(5, "2026-01-08T00:00:00Z", B, "production"),
    deployment(6, "2026-02-01T00:00:00Z", B, "Live"),
    # The second task of the same return to an earlier commit is no redeployment.
    deployment(8, "2026-01-07T01:00:00Z", A, "Live", task="PRIVATE-migrate"),
    deployment(9, "2026-01-07T02:00:00Z", B, "Live", task="PRIVATE-migrate"),
    deployment(10, "2026-01-07T03:00:00Z", B, "Live"),
    deployment(3, "2026-01-06T00:00:00Z", B, "LIVE"),
    deployment(7, "2026-01-05T12:00:00Z", B, "Live", task="PRIVATE-migrate"),
    deployment(2, "2026-01-01T00:00:00Z", B, "Live"),
    # The first deployment to another declared environment repeats nothing.
    deployment(12, "2026-01-06T12:00:00Z", B, "live-eu"),
    deployment(1, "2025-12-20T00:00:00Z", A, "Live"),
]
ACTIVITY = [
    activity(24, "2026-02-01", "push", QUEUED, A),
    activity(23, "2026-01-08", "merge_queue_merge", PUSHED, QUEUED),
    activity(22, "2026-01-01", "push", MERGED, PUSHED),
    activity(21, "2026-01-01", "pr_merge", B, MERGED),
    activity(20, "2025-12-31", "pr_merge", A, B),
]


def trunk_run(sha: str, **fields: object) -> dict[str, object]:
    return {**ACTIONS_RUN, "event": "push", "head_sha": sha, "head_branch": "release/main", **fields}


def collect_delivery(
    tmp_path: Path,
    answers: dict[str, httpx.Response] | None = None,
    *,
    limits: TransportLimits | None = None,
    now: datetime = NOW,
) -> tuple[dict[str, object], list[httpx.URL]]:
    """Answer by the last part of the path, or by commit or deployment and that part."""
    urls: list[httpx.URL] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        urls.append(request.url)
        *_, parent, name = request.url.path.split("/")
        sha = request.url.params.get("head_sha", parent)
        name += request.url.params.get("page", "")
        found = (answers or {}).get(f"{sha[0]}/{name}") or (answers or {}).get(name)
        if found:
            return found
        if name == "repo":
            return httpx.Response(200, json={"id": 91, "default_branch": "release/main"})
        if name == "check-runs":
            suites = [{"id": 9}, {"id": 8}]
            checks = [
                {**RUN, "id": int(sha[0]) * 10 + i, "head_sha": sha, "check_suite": s} for i, s in enumerate(suites)
            ]
            return httpx.Response(200, json={"check_runs": checks})
        if name == "runs":
            return httpx.Response(200, json={"workflow_runs": [trunk_run(sha, run_attempt=2 if sha == PUSHED else 1)]})
        if name == "statuses":
            number, other = int(parent) * 10, "PRIVATE-staging" if parent == "3" else "Live"
            return httpx.Response(200, json=[deployed(number, "success"), deployed(number + 1, "failure", other)])
        lists = {"pulls": [pull(1)], "deployments": DEPLOYMENTS, "activity": ACTIVITY}
        return httpx.Response(200, json=lists.get(name, []))

    with (
        GitHubTransport(transport=httpx.MockTransport(respond), limits=limits) as transport,
        ProjectedStore(tmp_path / "data.sqlite", WorkspaceKey.create(tmp_path / "key")) as store,
    ):
        manifest = collect_cohort(
            transport,
            store,
            "example/repo",
            START,
            END,
            delivery=True,
            production={"Live", "Live-EU"},
            clock=lambda: now,
        )
        return store.export(manifest.id), urls


def by_id(data: dict[str, object], kind: str, *fields: str) -> dict[object, tuple[object, ...]]:
    return {row["id"]: tuple(row[name] for name in fields) for row in rows(data, kind)}


def test_delivery_history_keeps_declared_production_repeats_and_trunk_checks(tmp_path: Path) -> None:
    data, urls = collect_delivery(tmp_path)
    # Deployment 1 precedes the interval, but shows that 4 returns to an earlier commit. 7 is another task on the
    # commit of 2. The name "production" alone means nothing.
    assert by_id(data, "deployments", "sha", "repeat", "statuses") == {
        2: (B, "none", "complete"),
        3: (B, "redeployment", "complete"),
        4: (A, "rollback", "complete"),
        5: (B, None, "not_requested"),
        7: (B, "none", "complete"),
        8: (A, "none", "complete"),
        9: (B, "rollback", "complete"),
        10: (B, "none", "complete"),
        12: (B, "none", "complete"),
    }
    environments = {row["id"]: cast(dict[str, object], row["environment"]) for row in rows(data, "deployments")}
    assert [number for number, value in environments.items() if not value["production"]] == [5]
    assert environments[2] == environments[3] == environments[4]
    assert environments[5]["code"] != environments[2]["code"]
    tasks = by_id(data, "deployments", "task")
    assert tasks[2] == tasks[3] != tasks[7] == tasks[8]
    assert by_id(data, "deployment_statuses", "deployment_id", "state") == {
        number * 10 + offset: (number, state)
        for number in (2, 3, 4, 7, 8, 9, 10, 12)
        for offset, state in enumerate(("success", "failure"))
    }
    assert by_id(data, "trunk_updates", "update", "before_sha", "sha", "checks") == {
        21: ("pr_merge", B, MERGED, "complete"),
        22: ("push", MERGED, PUSHED, "complete"),
        23: ("merge_queue_merge", PUSHED, QUEUED, "complete"),
    }
    # The second check of each commit belongs to a workflow run of another event, such as merge_group.
    assert by_id(data, "ci_observations", "scope", "pr_id", "head_sha", "attempt") == {
        30: ("trunk", None, MERGED, 1),
        # Its run was repeated, and the jobs of trunk runs are not requested.
        40: ("trunk", None, PUSHED, None),
        50: ("trunk", None, QUEUED, 1),
    }
    assert optional_statuses(data) == {
        "deployments": COMPLETE,
        "deployment_statuses": COMPLETE,
        "trunk_updates": COMPLETE,
        "trunk": COMPLETE,
        "conflict_work": ("unavailable", "not_stated"),
        "review_tool_metadata": ("unavailable", "not_stated"),
        "ci_observations": ("not_requested", None),
    }
    stored = (tmp_path / "data.sqlite").read_bytes()
    assert not any(text in stored for text in (b"PRIVATE", b"Live", b"LIVE", b"release/main"))
    assert all(url.path.startswith("/repos/example/repo") and not url.path.endswith("/jobs") for url in urls)
    asked = [url.params for url in urls if url.path.endswith("/actions/runs")]
    assert {(params["event"], params["branch"]) for params in asked} == {("push", "release/main")}
    assert next(url.params["ref"] for url in urls if url.path.endswith("/activity")) == "refs/heads/release/main"
    report = inspect_dataset(tmp_path / "data.sqlite")
    assert "derives from this history is how long a deployment attempt takes" in str(report["limitations"])
    summary = cast(dict[str, dict[str, object]], report["delivery"])
    assert summary["deployments"] == {
        "status": "partial",
        "stored": 9,
        "production": 8,
        "succeeded": 8,
        # One failure names another environment.
        "failed": 7,
        "retries": 0,
        "redeployments": 1,
        "rollbacks": 2,
        "unknown_repeats": 0,
    }
    assert summary["direct_mainline"] == {"status": "partial", "pushes": 1}
    # Calibration reads the exported records as they are. A status of another environment leaves the result open.
    history = observe_pipeline(data, datetime.fromisoformat("2026-02-01T00:00:00Z"))
    assert history.attempts["unclear_result"] == 8 and history.attempts["rollbacks"] == 2
    assert (history.deployment_status, history.environments, history.tasks) == ("partial", 2, 2)
    assert (history.check_status, [(check.failed, check.repeated) for check in history.checks]) == (
        "complete",
        [(3, 0)],
    )


STATES = {"s": "success", "f": "failure", "e": "error", "i": "inactive", "p": "in_progress", "w": "waiting"}


@pytest.mark.parametrize(
    "history,expected",
    [
        # Each word is one minute, and each part a commit, a task and the states reported for it, by default a success.
        # The interval starts at the bar. A capital state names an undeclared environment, and "x" is a refused request.
        ("| Ad Am Ad", ["none", "none", "redeployment"]),
        ("| Ad Bd Am Ad Am", ["none", "none", "rollback", "none", "redeployment"]),
        # GitHub states no order within a second, so A may have come back after B or not.
        ("| Ad Am,Bd Ax Cd Ad", ["none", None, "none", None, "none", "rollback"]),
        ("| Ad,Am,Bd", [None, None, "none"]),
        ("| Ad Bd Ad,Am", ["none", "none", None, None]),
        ("| Ad,Bd Am Ad", ["none", "none", None, None]),
        # Two tasks of one commit give the same answer in any order.
        ("| Ad,Am Ad,Am Bd", ["none", "none", "redeployment", "redeployment", "none"]),
        # Either attempt may be the latest, which matters only if their results differ.
        ("| Ad,Ad Ad", [None, None, "redeployment"]),
        ("| Adf,Ade Ad", [None, None, "retry"]),
        ("| Adf,Ad Ad", [None, None, None]),
        # Only the latest attempt of the same task counts, and any success of it.
        ("| Adf Ade Ad Ad", ["none", "retry", "retry", "redeployment"]),
        ("| Adf Am Ad Am", ["none", "none", "retry", "redeployment"]),
        ("| Adsf Adfs Ad", ["none", "redeployment", "redeployment"]),
        ("| Adf Bd Ad", ["none", "none", "rollback"]),
        # GitHub sets "inactive" after a success, but people can set it too. "in_progress" is not the end.
        ("| Adsi Adif Adfp Adp Adwpf Ad", ["none", "redeployment", None, None, None, "retry"]),
        ("| Adx Ad", ["none", None]),
        ("| AdfS AdF Ad", ["none", "retry", None]),
        # The results from before the interval are read, but not kept.
        ("Adf | Ad Ad", ["retry", "redeployment"]),
        ("Adf Ad Amf | Ad Am", ["redeployment", "retry"]),
        ("Adx | Ad", [None]),
    ],
)
def test_a_repeat_is_a_retry_only_after_a_known_failure(
    tmp_path: Path, history: str, expected: list[str | None]
) -> None:
    words = history.replace("| ", "").split()
    first = START - timedelta(minutes=history.split().index("|"))
    found: list[dict[str, object]] = []
    answers: dict[str, httpx.Response] = {}
    for minute, word in enumerate(words):
        created = first + timedelta(minutes=minute)
        for part in word.split(","):
            sha, task, states = part[0], part[1], part[2:] or "s"
            number = len(found) + 1
            found.append(deployment(number, created.isoformat(), {"A": A, "B": B, "C": MERGED}[sha], "live", task=task))
            reported = [
                {
                    **deployed(number * 10 + i, STATES[state.lower()], "Live" if state.islower() else "staging"),
                    "created_at": (created + timedelta(seconds=i)).isoformat(),
                }
                for i, state in enumerate(states)
                if state != "x"
            ]
            answers[f"{number}/statuses"] = httpx.Response(403 if "x" in states else 200, json=reported)
    answers["deployments"] = httpx.Response(200, json=found)
    data, urls = collect_delivery(tmp_path, answers)
    kept = sorted(rows(data, "deployments"), key=lambda row: cast(int, row["id"]))
    assert [row["repeat"] for row in kept] == expected
    assert optional_statuses(data)["deployment_statuses"] == (
        ("partial", "permission") if "dx" in history else COMPLETE
    )
    assert {row["deployment_id"] for row in rows(data, "deployment_statuses")} <= {row["id"] for row in kept}
    # One request per deployment in the interval, and one per attempt before it that is repeated inside.
    asked = {int(url.path.split("/")[-2]) for url in urls if url.path.endswith("/statuses")}
    earlier = {"Adf | Ad Ad": {1}, "Adf Ad Amf | Ad Am": {2, 3}, "Adx | Ad": {1}}.get(history, set())
    assert asked == {row["id"] for row in kept} | earlier


@pytest.mark.parametrize(
    "reported,now,expected",
    [
        # The repeat started at minute 60. Before or in that minute, the first attempt had not certainly failed.
        ([("failure", 59)], NOW, "retry"),
        ([("failure", 60)], NOW, None),
        ([("failure", 61)], NOW, None),
        ([("failure", 59), ("in_progress", 59)], NOW, None),
        ([("failure", 59), ("in_progress", 61)], NOW, None),
        # After 90 days GitHub may have deleted an earlier success, but one that is left is certain.
        ([("failure", 59)], NOW + timedelta(days=90), None),
        ([("success", 59)], NOW + timedelta(days=90), "redeployment"),
        ([], NOW, None),
    ],
)
def test_a_result_counts_only_if_it_is_certain_when_the_repeat_starts(
    tmp_path: Path, reported: list[tuple[str, int]], now: datetime, expected: str | None
) -> None:
    found = [deployment(n, (START + timedelta(hours=n)).isoformat(), A, "live") for n in (1, 2)]
    # A status without an environment belongs to that of its deployment.
    first = [
        {**deployed(i, state, ""), "created_at": (START + timedelta(hours=1, minutes=minute)).isoformat()}
        for i, (state, minute) in enumerate(reported, 1)
    ]
    answers = {
        "deployments": httpx.Response(200, json=found),
        "1/statuses": httpx.Response(200, json=first),
        "2/statuses": httpx.Response(200, json=[deployed(9, "success")]),
    }
    data, _ = collect_delivery(tmp_path, answers, now=now)
    assert by_id(data, "deployments", "repeat") == {1: ("none",), 2: (expected,)}


NONE = "0" * 40
DELETED = activity(25, "2025-12-31", "branch_deletion", A, NONE)
ABSENT = httpx.Response(200, json=[])
BROKEN = httpx.Response(200, json=ACTIVITY[1:], headers={"Link": '<?page=2>; rel="next"'})


@pytest.mark.parametrize(
    "answers,expected",
    [
        ({"deployments": httpx.Response(403)}, {"deployments": REFUSED, "deployment_statuses": REFUSED}),
        # An empty list does not say that nothing is deployed.
        ({"deployments": ABSENT}, {"deployments": UNKNOWN, "deployment_statuses": UNKNOWN}),
        # The only repeat of an attempt from before the interval comes after it.
        (
            {"deployments": httpx.Response(200, json=[*DEPLOYMENTS[1:3], {**DEPLOYMENTS[-1], "sha": B}])},
            {"deployment_statuses": ("not_requested", None)},
        ),
        ({"statuses": httpx.Response(403)}, {"deployment_statuses": REFUSED}),
        ({"4/statuses": httpx.Response(403)}, {"deployment_statuses": ("partial", "permission")}),
        ({"activity": httpx.Response(403)}, {"trunk_updates": REFUSED, "trunk": REFUSED}),
        ({"activity": ABSENT}, {"trunk_updates": UNKNOWN, "trunk": UNKNOWN}),
        ({"activity": httpx.Response(200, json=ACTIVITY[4:])}, {"trunk": ("not_requested", None)}),
        # Nothing shows that the list reaches back to the start of the interval, or an update in between is missing.
        (
            {"activity": httpx.Response(200, json=ACTIVITY[:4])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": ("partial", "unavailable")},
        ),
        (
            {"activity": httpx.Response(200, json=ACTIVITY[:2] + ACTIVITY[3:])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": ("partial", "unavailable")},
        ),
        # The list breaks off, but only after it has passed the start of the interval.
        ({"activity": BROKEN, "activity2": httpx.Response(403)}, {}),
        # An update is missing at the end of the interval, as the next one shows.
        (
            {"activity": httpx.Response(200, json=ACTIVITY[:1] + ACTIVITY[2:])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": ("partial", "unavailable")},
        ),
        # The branch was deleted and created again, inside the interval or only after it.
        (
            {"activity": httpx.Response(200, json=[activity(26, "2026-01-08", "branch_creation", NONE, A), DELETED])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": ("partial", "unavailable")},
        ),
        (
            {"activity": httpx.Response(200, json=[activity(26, "2026-02-01", "branch_creation", NONE, A), DELETED])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": UNKNOWN},
        ),
        # Before this branch existed, another one may have been the default.
        (
            {"activity": httpx.Response(200, json=[{**ACTIVITY[1], "activity_type": "branch_creation"}])},
            {"trunk_updates": ("partial", "unavailable"), "trunk": ("partial", "unavailable")},
        ),
        (
            {
                "deployments": httpx.Response(200, json=DEPLOYMENTS, headers={"Link": '<?page=2>; rel="next"'}),
                "deployments2": httpx.Response(403),
            },
            {"deployments": ("partial", "permission"), "deployment_statuses": ("partial", "permission")},
        ),
        # One ID for two deployments or commits, and text that is no valid Unicode, must not stop the save.
        (
            {"statuses": httpx.Response(200, json=[deployed(1, "success")])},
            {"deployment_statuses": ("partial", "conflicting_records")},
        ),
        (
            {"deployments": httpx.Response(200, text=json.dumps([*DEPLOYMENTS, {**DEPLOYMENTS[0], "task": "\ud800"}]))},
            {"deployments": ("partial", "invalid_record"), "deployment_statuses": ("partial", "invalid_record")},
        ),
        ({"repo": httpx.Response(200, text='{"id": 91, "default_branch": "\\ud800"}')}, {"trunk": UNKNOWN}),
        # The rest is a chain without a break, but the newest update cannot be read, or the answer held the token.
        (
            {"activity": httpx.Response(200, json=[{**ACTIVITY[1], "activity_type": "new"}, *ACTIVITY[2:]])},
            {"trunk_updates": ("partial", "invalid_record"), "trunk": ("partial", "invalid_record")},
        ),
        (
            {"activity": BROKEN, "activity2": httpx.Response(200, text="private-token")},
            {
                "trunk_updates": ("partial", "credential_in_response"),
                "trunk": ("partial", "credential_in_response"),
            },
        ),
        ({"4/runs": httpx.Response(200, json={"workflow_runs": []})}, {"trunk": ("partial", "unavailable")}),
        (
            {"runs": httpx.Response(200, json={"workflow_runs": [trunk_run(MERGED, head_branch="other")]})},
            {"trunk": UNKNOWN},
        ),
        ({"check-runs": httpx.Response(403)}, {"trunk": REFUSED}),
        ({"repo": httpx.Response(200, json={"id": 91})}, {"trunk_updates": UNKNOWN, "trunk": UNKNOWN}),
    ],
)
def test_missing_delivery_data_is_never_an_empty_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: dict[str, httpx.Response],
    expected: dict[str, tuple[str, str | None]],
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    data, _ = collect_delivery(tmp_path, answers)
    found = optional_statuses(data)
    kinds = ("deployments", "deployment_statuses", "trunk_updates", "trunk")
    assert {kind: found[kind] for kind in kinds} == {**dict.fromkeys(kinds, COMPLETE), **expected}
    if found["deployment_statuses"] == ("partial", "conflicting_records"):
        assert sorted(str(row["statuses"]) for row in rows(data, "deployments")) == [
            "complete",
            "not_requested",
            *["partial"] * 7,
        ]
    if found["deployments"] != COMPLETE:
        assert {row["repeat"] for row in rows(data, "deployments")} <= {None}


def test_delivery_limits_and_retention_leave_a_visible_gap(tmp_path: Path) -> None:
    data, urls = collect_delivery(tmp_path, limits=TransportLimits(max_requests=2))
    limited = ("partial", "request_limit")
    found = optional_statuses(data)
    assert (found["deployment_statuses"], found["trunk"]) == (limited, limited)
    # The newest come first, because GitHub deletes the oldest first. A commit takes two requests.
    assert {row["id"] for row in rows(data, "deployments") if row["statuses"] == "complete"} == {10, 9}
    assert {row["id"] for row in rows(data, "trunk_updates") if row["checks"] == "complete"} == {23}
    assert sum("/deployments/" in url.path for url in urls) == 2

    # GitHub deletes statuses after 90 days: deployment 7 is exactly that old, and 2 is older.
    later = datetime.fromisoformat("2026-04-05T12:00:00Z")
    (tmp_path / "later").mkdir()
    data, _ = collect_delivery(tmp_path / "later", now=later)
    assert by_id(data, "deployments", "statuses") == {
        2: ("partial",),
        3: ("complete",),
        4: ("complete",),
        5: ("not_requested",),
        7: ("complete",),
        8: ("complete",),
        9: ("complete",),
        10: ("complete",),
        12: ("complete",),
    }
    assert optional_statuses(data)["deployment_statuses"] == ("partial", "unavailable")

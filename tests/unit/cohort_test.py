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
from merge_carlo.features import build_features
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
        with pytest.raises(StoreError, match="invalid collection input") as error:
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
        with pytest.raises(StoreError, match="resume"):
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
    rerun = {**ACTIONS_RUN, "run_attempt": 2}
    nodes = [removal("R_1", None), removal("R_2", "manual", None)]
    data, _ = collect_queue(tmp_path, monkeypatch, queue_answers(nodes, [rerun]))
    assert optional_statuses(data)["merge_group"] == ("partial", "unavailable")
    # The run was repeated, and a check does not say which attempt it belongs to.
    assert [row["attempt"] for row in rows(data, "ci_observations")] == [None]


@pytest.mark.parametrize("option", ["ci", "merge_queue"])
def test_an_interruption_keeps_core_data_and_any_stored_optional_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    interrupt = True
    answers = queue_answers([ADDED, removal("R_1", None)], [])

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/graphql" or "/commits/" in path:
            if interrupt:
                raise KeyboardInterrupt
            if path == "/graphql":
                return graphql_answer(answers, request)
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
                clock=lambda: NOW,
            )

        with pytest.raises(KeyboardInterrupt):
            collect(option, resume=False)
        statuses = optional_statuses(store.export(store.manifests()[0].id))
        assert ("unavailable", "interrupted") in statuses.values()

        # GitHub may have deleted the stored data, so it goes only once a run with either option has ended.
        interrupt = False
        stored = store.export(collect(option).id)
        interrupt = True
        for other in ("ci", "merge_queue"):
            with pytest.raises(KeyboardInterrupt):
                collect(other)
            assert store.export(store.manifests()[0].id) == stored

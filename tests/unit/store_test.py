"""Projected-store contracts exercised with synthetic observations only."""

import errno
import hashlib
import hmac
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest
from pydantic import ValidationError

from merge_carlo import store as store_module
from merge_carlo.inspection import InspectionError, read_dataset
from merge_carlo.store import (
    Batch,
    DatasetVersionError,
    Manifest,
    ProjectedStore,
    StorageError,
    StoreError,
    WorkspaceKey,
    _CIRecord,
    reading_dataset,
)

pytestmark = pytest.mark.unit
STAMP = "2026-01-02T03:04:05Z"


def manifest(number: int = 1, retrieved_at: str = STAMP) -> Manifest:
    return Manifest(
        id=UUID(int=number),
        repository_id=17,
        api_version="2022-11-28",
        analysis_start=datetime.fromisoformat("2026-01-01T00:00:00Z"),
        analysis_end=datetime.fromisoformat("2026-02-01T00:00:00Z"),
        retrieved_at=datetime.fromisoformat(retrieved_at),
    )


def pull(number: int = 7) -> dict[str, object]:
    return {
        "id": number,
        "number": number + 10,
        "state": "open",
        "created_at": STAMP,
        "updated_at": STAMP,
        "user": {"id": 42, "type": "User", "login": "private-login"},
    }


@pytest.fixture
def key(tmp_path: Path) -> WorkspaceKey:
    return WorkspaceKey.create(tmp_path / "private")


def test_migration_reopen_foreign_keys_and_future_version(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "observations.sqlite"
    for _ in range(2):
        with ProjectedStore(path, key) as store:
            assert store.schema_version == 1
            store.save(manifest(), [Batch("pull_requests", [pull()])])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("INSERT INTO schema_migrations VALUES (3)")
    with pytest.raises(StoreError, match="unsupported schema"):
        ProjectedStore(path, key)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO schema_migrations VALUES (4)")
    with pytest.raises(DatasetVersionError, match="newer version .* upgrade merge-carlo$"):
        ProjectedStore(path, key)
    with pytest.raises(DatasetVersionError, match="newer version .* upgrade merge-carlo$"):
        read_dataset(path)


def test_existing_only_reopen_uses_an_explicit_uri_and_never_creates_missing_store(
    tmp_path: Path, key: WorkspaceKey, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "observations.sqlite"
    with ProjectedStore(path, key):
        pass

    real_connect = sqlite3.connect
    calls: list[tuple[Any, Any]] = []

    def connect(database: Any, **kwargs: Any) -> sqlite3.Connection:
        calls.append((database, kwargs.get("uri")))
        assert kwargs.get("uri") is True
        return cast(sqlite3.Connection, real_connect(database, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", connect)

    with ProjectedStore(path, key, existing_only=True):
        pass

    missing = tmp_path / "missing.sqlite"
    with pytest.raises(StoreError, match="cannot open projected store"):
        ProjectedStore(missing, key, existing_only=True)

    assert calls == [
        (path.resolve().as_uri() + "?mode=rw", True),
        (missing.resolve().as_uri() + "?mode=rw", True),
    ]
    assert not missing.exists()


def test_projection_export_and_privacy(tmp_path: Path, key: WorkspaceKey) -> None:
    secrets = ["BODY_SECRET", "PATCH_SECRET", "a@private.example", "TOKEN_SECRET", "private-login"]
    raw = pull()
    raw.update(
        body=secrets[0],
        patch=secrets[1],
        email=secrets[2],
        token=secrets[3],
        description="DESCRIPTION_SECRET",
        diff="DIFF_SECRET",
        message="MESSAGE_SECRET",
        avatar_url="AVATAR_SECRET",
        output={"text": "OUTPUT_SECRET"},
    )
    batches = [
        Batch("pull_requests", [raw]),
        Batch(
            "reviews",
            [
                {
                    "id": 11,
                    "state": "APPROVED",
                    "submitted_at": STAMP,
                    "user": {"id": 42, "type": "Bot", "email": secrets[2]},
                    "body": secrets[0],
                }
            ],
            pr_id=7,
        ),
        Batch(
            "lifecycle_events",
            [
                {
                    "id": 12,
                    "event": "ready_for_review",
                    "created_at": STAMP,
                    "actor": {"id": 42, "type": "User"},
                    "body": secrets[0],
                }
            ],
            pr_id=7,
        ),
        Batch(
            "ci_observations",
            [
                {
                    "id": 13,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": STAMP,
                    "completed_at": STAMP,
                    "output": secrets[0],
                }
            ],
            pr_id=7,
        ),
        Batch(
            "derived_features",
            [
                {
                    "id": 7,
                    "ready_at": STAMP,
                    "readiness_basis": "observed_event",
                    "readiness_policy": "strict",
                    "origin": "unknown",
                    "origin_basis": "unmapped",
                    "fit_eligible": True,
                    "fit_exclusion_reason": None,
                    "basis": "derived",
                    "body": secrets[0],
                }
            ],
            pr_id=7,
        ),
    ]
    path = tmp_path / "observations.sqlite"
    with ProjectedStore(path, key) as store:
        store.save(manifest(), batches)
        exported = store.export(manifest().id)
        assert exported["schema_version"] == 1
        text = json.dumps(exported)
        expected = hmac.new(
            (tmp_path / "private" / "actor.key").read_bytes(), b"github-actor:42", hashlib.sha256
        ).hexdigest()
        assert text.count(expected) == 3
        assert '"origin": "unknown"' in text
        assert '"type": "Bot"' in text
        assert exported["reviews"] == [
            {
                "id": 11,
                "pr_id": 7,
                "state": "APPROVED",
                "submitted_at": STAMP,
                "user": {"id": expected, "type": "Bot"},
                "commit_id": None,
            }
        ]
        # An added null field would change the content hash of every event.
        assert exported["lifecycle_events"] == [
            {
                "id": 12,
                "pr_id": 7,
                "event": "ready_for_review",
                "created_at": STAMP,
                "actor": {"id": expected, "type": "User"},
                "commit_id": None,
            }
        ]
        assert exported["manifest"] == {
            "repository_id": 17,
            "api_version": "2022-11-28",
            "analysis_start": "2026-01-01T00:00:00Z",
            "analysis_end": "2026-02-01T00:00:00Z",
        }
        first_hash = store.content_hash(manifest().id)
        store.save(manifest(2), list(reversed(batches)))
        assert store.content_hash(manifest(2).id) == first_hash
        # Replacing a populated extraction removes its children and old statuses.
        store.save(manifest(), [Batch("pull_requests", [pull(8)])])
        replacement = store.export(manifest().id)
        for name in ("reviews", "lifecycle_events", "ci_observations", "derived_features"):
            assert replacement[name] == []
    for forbidden in secrets + [
        "DESCRIPTION_SECRET",
        "DIFF_SECRET",
        "MESSAGE_SECRET",
        "AVATAR_SECRET",
        "OUTPUT_SECRET",
    ]:
        assert forbidden not in text
        assert forbidden.encode() not in path.read_bytes()
    assert (tmp_path / "private").stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "private" / "actor.key").stat().st_mode & 0o777 == 0o600
    assert WorkspaceKey(tmp_path / "private").actor(42) == key.actor(42)
    assert WorkspaceKey.create(tmp_path / "other").actor(42) != key.actor(42)


def test_hash_normalization_dedup_order_and_retrieval_independence(tmp_path: Path, key: WorkspaceKey) -> None:
    with ProjectedStore(tmp_path / "store.sqlite", key) as store:
        a, b = pull(7), pull(8)
        equivalent = dict(a, created_at="2026-01-02T04:04:05+01:00")
        store.save(manifest(), [Batch("pull_requests", [a, b, a])])
        first = store.content_hash(manifest().id)
        store.save(manifest(2, "2026-02-02T00:00:00Z"), [Batch("pull_requests", [b, equivalent])])
        assert store.content_hash(manifest(2).id) == first
        exported = store.export(manifest().id)
        assert (
            first
            == hashlib.sha256(
                json.dumps(exported, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            ).hexdigest()
        )
        store.save(manifest(3), [Batch("pull_requests", [dict(a, state="closed"), b])])
        assert store.content_hash(manifest(3).id) != first


def test_atomic_replacement_orphan_and_conflicting_duplicate(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"
    with ProjectedStore(path, key) as store:
        store.save(manifest(), [Batch("pull_requests", [pull()])])
        before = store.export(manifest().id)
        for batches in [
            [Batch("reviews", [{"id": 11, "state": "APPROVED"}], pr_id=99)],
            [Batch("pull_requests", [pull(), dict(pull(), state="closed")])],
            [Batch("pull_requests", [dict(pull(), id="DROP TABLE pull_requests;TOKEN_SECRET")])],
        ]:
            with pytest.raises(StoreError) as error:
                store.save(manifest(), batches)
            assert "TOKEN_SECRET" not in str(error.value)
            assert store.export(manifest().id) == before
        # A successful replace removes obsolete children, not the other extraction.
        store.save(manifest(2), [Batch("pull_requests", [pull(8)])])
        store.save(manifest(), [Batch("pull_requests", [pull(9)])])
        assert store.export(manifest(2).id)["pull_requests"] != store.export(manifest().id)["pull_requests"]


def test_statuses_and_empty_missing_are_distinct(tmp_path: Path, key: WorkspaceKey) -> None:
    with ProjectedStore(tmp_path / "store.sqlite", key) as store:
        store.save(
            manifest(),
            [
                Batch("pull_requests", [pull()], status="partial", reason="page_limit"),
                Batch("reviews", [], pr_id=7, status="unavailable", reason="permission"),
                Batch("ci_observations", [], pr_id=7, status="not_requested"),
            ],
        )
        assert store.export(manifest().id)["collection_status"] == [
            {"kind": "ci_observations", "pr_id": 7, "status": "not_requested", "reason": None},
            {"kind": "pull_requests", "pr_id": None, "status": "partial", "reason": "page_limit"},
            {"kind": "reviews", "pr_id": 7, "status": "unavailable", "reason": "permission"},
        ]
        with pytest.raises(StoreError, match="not found"):
            store.export(UUID(int=900))


def test_key_mismatch_and_unsafe_permissions(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"
    with ProjectedStore(path, key):
        pass
    with pytest.raises(StoreError, match="workspace key"):
        ProjectedStore(path, WorkspaceKey.create(tmp_path / "other"))
    (tmp_path / "private" / "actor.key").chmod(0o644)
    with pytest.raises(StoreError, match="private workspace"):
        WorkspaceKey(tmp_path / "private")


def test_interrupted_save_rolls_back(tmp_path: Path, key: WorkspaceKey, monkeypatch: pytest.MonkeyPatch) -> None:
    with ProjectedStore(tmp_path / "store.sqlite", key) as store:
        store.save(manifest(), [Batch("pull_requests", [pull()])])
        before = store.export(manifest().id)
        canonical = store_module._canonical

        def interrupt(value: object) -> str:
            if isinstance(value, dict) and "repository_id" in value:
                raise KeyboardInterrupt
            return canonical(value)

        with monkeypatch.context() as patch:
            patch.setattr(store_module, "_canonical", interrupt)
            with pytest.raises(KeyboardInterrupt):
                store.save(manifest(), [Batch("pull_requests", [pull(8)])])
        assert store.export(manifest().id) == before


def test_open_failure_has_static_error(tmp_path: Path, key: WorkspaceKey) -> None:
    with pytest.raises(StoreError, match="cannot open projected store"):
        ProjectedStore(tmp_path / "missing" / "TOKEN_SECRET", key)


@pytest.mark.parametrize(
    ("code", "kind", "cause"),
    [
        (sqlite3.SQLITE_BUSY_SNAPSHOT, StorageError, ": another program is using the dataset"),
        (sqlite3.SQLITE_READONLY_DIRECTORY, StorageError, ": the dataset or its directory cannot be written"),
        (sqlite3.SQLITE_IOERR_WRITE, StorageError, ": a local file or directory could not be read or written"),
        (sqlite3.SQLITE_CANTOPEN, StorageError, ": a local file or directory could not be read or written"),
        (sqlite3.SQLITE_PERM, StorageError, ": a local file or directory could not be read or written"),
        (sqlite3.SQLITE_CORRUPT, StoreError, ": the file is damaged or is not a merge-carlo dataset"),
        (sqlite3.SQLITE_ERROR, StoreError, ": the file is damaged or is not a merge-carlo dataset"),
        (sqlite3.SQLITE_CONSTRAINT, StoreError, ""),
        (None, StoreError, ": the file is damaged or is not a merge-carlo dataset"),
    ],
)
def test_a_database_failure_is_local_only_if_sqlite_says_so(
    tmp_path: Path,
    key: WorkspaceKey,
    monkeypatch: pytest.MonkeyPatch,
    code: int | None,
    kind: type[StoreError],
    cause: str,
) -> None:
    failure = sqlite3.OperationalError("TOKEN_SECRET")
    if code is not None:
        failure.sqlite_errorcode = code

    def connect(*args: object, **kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(StoreError) as error:
        ProjectedStore(tmp_path / "store.sqlite", key)
    assert (type(error.value), str(error.value)) == (kind, f"cannot open projected store{cause}")


def test_a_mistake_in_the_program_is_not_called_damage() -> None:
    with pytest.raises(TypeError), reading_dataset("cannot read projected dataset"):
        raise TypeError


def test_parallel_initialization_and_writes(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"

    def write(number: int) -> str:
        with ProjectedStore(path, key) as store:
            store.save(manifest(number), [Batch("pull_requests", [pull(number)])])
            return store.content_hash(manifest(number).id)

    with ThreadPoolExecutor(max_workers=4) as pool:
        hashes = list(pool.map(write, range(1, 9)))
        # A key too can be created outside the main thread, where Python handles no signals.
        pool.submit(WorkspaceKey.create, tmp_path / "other").result()
    assert len(set(hashes)) == 8
    with ProjectedStore(path, key) as store:
        assert [store.content_hash(manifest(n).id) for n in range(1, 9)] == hashes


@pytest.mark.parametrize("value", [0, -1, True, "42", 2**63])
def test_identifiers_reject_coercion_and_overflow(tmp_path: Path, key: WorkspaceKey, value: object) -> None:
    with (
        ProjectedStore(tmp_path / "store.sqlite", key) as store,
        pytest.raises(StoreError, match="invalid projected observation"),
    ):
        store.save(manifest(), [Batch("pull_requests", [dict(pull(), id=value)])])


@pytest.mark.parametrize(
    "changes",
    [
        {"pr_id": 7},
        {"scope": "trunk"},
        {"status": "unavailable"},
        {"status": "not_requested"},
        {"reason": "permission"},
        {"status": "invented"},
        {"reason": "TOKEN_SECRET"},
    ],
)
def test_invalid_batch_metadata(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as error:
        Batch("pull_requests", [pull()], **changes)
    assert "TOKEN_SECRET" not in str(error.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_canonical_json_rejects_nonfinite_numbers(value: float) -> None:
    with pytest.raises(ValueError):
        store_module._canonical({"value": value})


@pytest.mark.parametrize("size", [0, 31, 33, 64])
def test_invalid_key_length(tmp_path: Path, key: WorkspaceKey, size: int) -> None:
    (tmp_path / "private" / "actor.key").write_bytes(b"x" * size)
    with pytest.raises(StoreError, match="^invalid private workspace$"):
        WorkspaceKey(tmp_path / "private")


def test_key_create_never_overwrites_and_rejects_symlinks(tmp_path: Path, key: WorkspaceKey) -> None:
    with pytest.raises(StorageError, match=r"^cannot create private workspace \(File exists\)$"):
        WorkspaceKey.create(tmp_path / "private")
    assert WorkspaceKey(tmp_path / "private").actor(42) == key.actor(42)
    (tmp_path / "linked").symlink_to(tmp_path / "private", target_is_directory=True)
    with pytest.raises(StoreError, match="^invalid private workspace$"):
        WorkspaceKey(tmp_path / "linked")
    (tmp_path / "private" / "actor.key").rename(tmp_path / "private" / "original.key")
    (tmp_path / "private" / "actor.key").symlink_to(tmp_path / "private" / "original.key")
    with pytest.raises(StoreError, match="^invalid private workspace$"):
        WorkspaceKey(tmp_path / "private")


def test_a_complete_key_stays_even_if_the_disk_does_not_confirm_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(descriptor: int) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(StorageError, match=r"^cannot create private workspace \(Input/output error\)$"):
        WorkspaceKey.create(tmp_path / "private")
    # Another run may already have used it.
    WorkspaceKey(tmp_path / "private")


def test_workspace_directory_permissions_and_missing_key(tmp_path: Path, key: WorkspaceKey) -> None:
    (tmp_path / "private").chmod(0o750)
    with pytest.raises(StoreError, match="^invalid private workspace$"):
        WorkspaceKey(tmp_path / "private")
    (tmp_path / "private").chmod(0o700)
    (tmp_path / "private" / "actor.key").unlink()
    with pytest.raises(StoreError, match="^invalid private workspace$"):
        WorkspaceKey(tmp_path / "private")


def test_failed_migration_rolls_back_and_existing_orphans_are_rejected(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE reviews (unrelated TEXT)")
    with pytest.raises(StoreError, match="the file is damaged or is not a merge-carlo dataset$"):
        ProjectedStore(path, key)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall() == [("reviews",)]
        db.execute("DROP TABLE reviews")
    with ProjectedStore(path, key) as store:
        store.save(manifest(), [Batch("pull_requests", [pull()])])
    with sqlite3.connect(path) as db:
        saved = json.loads(db.execute("SELECT manifest FROM extractions").fetchone()[0])
        assert saved == manifest().model_dump(mode="json")
        db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?)", (str(manifest().id), 99, 1, "{}"))
    with pytest.raises(StoreError, match="the file is damaged or is not a merge-carlo dataset$"):
        ProjectedStore(path, key)


def test_duplicate_batches_and_empty_orphans_are_not_complete(tmp_path: Path, key: WorkspaceKey) -> None:
    with ProjectedStore(tmp_path / "store.sqlite", key) as store:
        with pytest.raises(StoreError, match="^duplicate collection$"):
            store.save(manifest(), [Batch("pull_requests", []), Batch("pull_requests", [])])
        with pytest.raises(StoreError, match="^cannot save projected extraction$"):
            store.save(manifest(), [Batch("reviews", [], pr_id=7)])
        with pytest.raises(StoreError, match="^extraction not found$"):
            store.export(manifest().id)


def ci_record(**fields: object) -> dict[str, object]:
    return {
        "id": 13,
        "source": "check_run",
        "scope": "pull_request_head",
        "head_sha": "a" * 40,
        "status": "completed",
        "conclusion": "success",
        "observed_at": STAMP,
        **fields,
    }


def test_older_ci_rows_keep_their_hash_when_a_new_record_upgrades_the_file(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"
    head = {"sha": "a" * 40}
    old = [
        {
            "id": 13,
            "status": "completed",
            "conclusion": "success",
            "started_at": STAMP,
            "completed_at": STAMP,
            "head_sha": "a" * 40,
        },
        {"id": 14, "status": "queued"},
    ]
    # Computed for the same rows by the last commit before the source and scope existed.
    before = "cd5e9f8409d1a08047ca1786a58506f92aa816ffef688bbfee3ddcdc21e513a2"
    with ProjectedStore(path, key) as store:
        store.save(
            manifest(),
            [Batch("pull_requests", [{**pull(), "user": None, "head": head}]), Batch("ci_observations", old, pr_id=7)],
        )
        # The upgrade is part of the save, so one that fails later leaves the file as it was.
        orphan = Batch("reviews", [], pr_id=99)
        with pytest.raises(StoreError, match="cannot save"):
            store.save(manifest(2), [Batch("ci_observations", [ci_record(scope="trunk")], scope="trunk"), orphan])
        assert (store.schema_version, store.content_hash(manifest().id)) == (1, before)
        store.save(manifest(2), [Batch("pull_requests", [pull()]), Batch("ci_observations", [ci_record()], pr_id=7)])
    with ProjectedStore(path, key, existing_only=True) as store:
        assert (store.schema_version, store.content_hash(manifest().id)) == (2, before)
        store.save(manifest(2), [Batch("pull_requests", [pull(8)])])
        assert store.export(manifest(2).id)["ci_observations"] == []
    assert read_dataset(path, manifest().id, content_hash=True)["dataset_content_hash"] == before


def test_one_check_stays_separate_by_source_and_scope_and_needs_a_parent_only_as_a_head_check(
    tmp_path: Path, key: WorkspaceKey
) -> None:
    path = tmp_path / "store.sqlite"
    # A merge queue moves trunk to the commit of the group, so one check run can belong to both scopes.
    trunk = [ci_record(scope="trunk"), ci_record(scope="trunk", id=14, attempt=2)]
    group = [ci_record(scope="merge_group")]
    head = [ci_record(), ci_record(source="commit_status", conclusion="error", created_at=STAMP)]
    with ProjectedStore(path, key) as store:
        store.save(
            manifest(),
            [
                Batch("pull_requests", [{**pull(), "user": None}]),
                Batch("ci_observations", head, pr_id=7),
                Batch("ci_observations", group, pr_id=7, scope="merge_group"),
                Batch("ci_observations", group, scope="merge_group"),
                Batch("ci_observations", trunk, scope="trunk", status="partial", reason="permission"),
            ],
        )
        stored = cast(list[dict[str, object]], store.export(manifest().id)["ci_observations"])
        assert sorted(
            (str(row["pr_id"]), row["scope"], row["source"], row["id"], row["attempt"]) for row in stored
        ) == [
            ("7", "merge_group", "check_run", 13, None),
            ("7", "pull_request_head", "check_run", 13, None),
            ("7", "pull_request_head", "commit_status", 13, None),
            ("None", "merge_group", "check_run", 13, None),
            ("None", "trunk", "check_run", 13, None),
            ("None", "trunk", "check_run", 14, 2),
        ]
        # Each scope has its own completeness.
        assert store.export(manifest().id)["collection_status"] == [
            {"kind": "ci_observations", "pr_id": None, "scope": "merge_group", "status": "complete", "reason": None},
            {"kind": "ci_observations", "pr_id": None, "scope": "trunk", "status": "partial", "reason": "permission"},
            {"kind": "ci_observations", "pr_id": 7, "status": "complete", "reason": None},
            {"kind": "ci_observations", "pr_id": 7, "scope": "merge_group", "status": "complete", "reason": None},
            {"kind": "pull_requests", "pr_id": None, "status": "complete", "reason": None},
        ]
        # Computed for the same records by the last commit before checks had codes.
        before = "14fa24e61a0b14dfe8dd29f6b3d7119370694e53587c230ed08512270bc3b0df"
        assert store.content_hash(manifest().id) == before
        # Delivery history needs new tables, which leave the stored extractions as they are.
        assert store.schema_version == 2
        store.save(manifest(2), [Batch("conflict_work", [], status="unavailable", reason="not_stated")])
        assert (store.schema_version, store.content_hash(manifest().id)) == (3, before)
        old_shape = {"id": 13, "status": "queued"}
        for bad in (ci_record(), old_shape, group[0], ci_record(scope="trunk", head_sha=None)):
            with pytest.raises(StoreError):
                store.save(manifest(), [Batch("ci_observations", [bad], scope="trunk")])
        with pytest.raises(StoreError, match="scope mismatch"):
            store.save(manifest(), [Batch("pull_requests", [pull()]), Batch("ci_observations", group, pr_id=7)])
    assert len(cast(list[object], read_dataset(path, manifest().id)["ci_observations"])) == 6
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ci_observations SET pr_id = NULL")
    with pytest.raises(InspectionError, match="the dataset is damaged"):
        read_dataset(path, manifest().id)


def test_a_check_code_tells_checks_apart_without_the_name(tmp_path: Path, key: WorkspaceKey) -> None:
    name = "PRIVATE build (3.12)"
    run = {"name": name, "app_id": 5, "suite_id": 9}
    runs = {
        "first": run,
        "rerun": run,
        "other_app": {**run, "app_id": 6, "suite_id": 10},
        "other_name": {**run, "name": "PRIVATE build (3.13)"},
        "other_case": {**run, "name": name.lower()},
        "no_name": {"app_id": 5, "suite_id": 9},
        "blank": {**run, "name": " "},
        "no_text": {**run, "name": ["PRIVATE"]},
        "no_unicode": {**run, "name": "PRIVATE \ud800"},
        "no_app": {**run, "app_id": None},
        "no_suite": {**run, "suite_id": "PRIVATE"},
    }
    # GitHub ignores the case of a context.
    contexts = {"status": {"name": name}, "status_case": {"name": name.upper()}, "status_actor": {"name": "42"}}
    labels = [*runs, *contexts]
    records = [ci_record(scope="trunk", check=check) for check in runs.values()]
    records += [ci_record(scope="trunk", source="commit_status", check=check) for check in contexts.values()]
    records = [{**record, "id": number} for number, record in enumerate(records, 1)]
    batch = Batch("ci_observations", records, scope="trunk")
    assert "PRIVATE" not in repr(batch) + repr(_CIRecord.model_validate(records[0]))

    def save(path: Path, key: WorkspaceKey) -> dict[str, dict[str, object]]:
        with ProjectedStore(path, key) as store:
            store.save(manifest(), [batch])
        rows = cast(list[dict[str, object]], read_dataset(path)["ci_observations"])
        assert b"private" not in path.read_bytes().lower()
        return {labels[cast(int, row["id"]) - 1]: cast(dict[str, object], row["check"]) for row in rows}

    stored = save(tmp_path / "store.sqlite", key)
    codes = {label: check["code"] for label, check in stored.items()}
    unknown = {"no_name", "blank", "no_text", "no_unicode", "no_app"}
    assert {label for label, code in codes.items() if code is None} == unknown
    secret = (tmp_path / "private" / "actor.key").read_bytes()
    # A later version must give the same codes, or its datasets would not match older ones.
    assert [codes["first"], codes["status"]] == [
        hmac.new(secret, subject.encode(), "sha256").hexdigest()
        for subject in (f"github-check-run:5:{name}", "github-commit-status:private build (3.12)")
    ]
    assert stored["first"] == stored["rerun"]
    assert codes["no_suite"] == codes["first"] and codes["status_case"] == codes["status"]
    assert {label: check["suite_id"] for label, check in stored.items() if check["suite_id"] != 9} == {
        "other_app": 10,
        "no_suite": None,
        **dict.fromkeys(contexts),
    }
    distinct = [codes[label] for label in ("first", "other_app", "other_name", "other_case", "status", "status_actor")]
    assert len({*distinct, key.actor(42)}) == 7
    other = save(tmp_path / "other.sqlite", WorkspaceKey.create(tmp_path / "other"))
    assert not {code for code in codes.values() if code} & {check["code"] for check in other.values()}

    # Neither a rejected record nor a failed write shows the name, not even in a chained error.
    rejected = Batch("ci_observations", [{**records[0], "head_sha": "PRIVATE"}], scope="trunk")
    # An exported check has lost its name, so saving it again would silently lose the code too.
    coded = Batch("ci_observations", [{**records[0], "check": stored["first"]}], scope="trunk")
    orphan = Batch("reviews", [], pr_id=99)
    with ProjectedStore(tmp_path / "store.sqlite", key) as store:
        for batches in ([rejected], [coded], [batch, orphan]):
            with pytest.raises(StoreError) as error:
                store.save(manifest(), batches)
            chained = error.value.__cause__ or error.value.__context__
            assert "PRIVATE" not in f"{error.value!r}{chained!r}"


def test_a_development_file_without_collection_scopes_is_refused_when_opened(tmp_path: Path, key: WorkspaceKey) -> None:
    path = tmp_path / "store.sqlite"
    with ProjectedStore(path, key) as store:
        store.save(manifest(), [Batch("ci_observations", [ci_record(scope="trunk")], scope="trunk")])
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE collection_status RENAME COLUMN scope TO other")
    with pytest.raises(DatasetVersionError, match="collect it again into a new directory"):
        ProjectedStore(path, key, existing_only=True)
    with pytest.raises(DatasetVersionError, match="collect it again into a new directory"):
        read_dataset(path)

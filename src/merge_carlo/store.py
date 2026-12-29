"""Allowlisted observations, transactional SQLite snapshots, and private identities.

This layer has no transport dependency. Raw dictionaries exist only at the
projection boundary; text-bearing API fields are never handed to SQLite.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import sqlite3
import stat
import threading
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    model_validator,
)


class StoreError(ValueError):
    """Diagnostics without raw input or the text of database errors."""


class DatasetVersionError(StoreError):
    """Another version wrote the file in a form this one cannot read. The message says what to do."""


class StorageError(StoreError):
    """The local file system or another program stopped the store, whatever the dataset holds."""


_DAMAGED = "the file is damaged or is not a merge-carlo dataset"
# By SQLite's result code. The text of SQLite can quote the file, so it is never used.
_LOCAL_CAUSES = {
    sqlite3.SQLITE_FULL: "the disk is full, or a size limit is reached",
    sqlite3.SQLITE_BUSY: "another program is using the dataset",
    sqlite3.SQLITE_READONLY: "the dataset or its directory cannot be written",
    sqlite3.SQLITE_READONLY_ROLLBACK: "a write was not finished, and only `collect --resume` with write access can "
    "undo it",
    **dict.fromkeys(
        (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PERM),
        "a local file or directory could not be read or written",
    ),
}


def _database_error(message: str, error: sqlite3.Error) -> StoreError:
    """Add a cause to the message only if SQLite tells it apart."""
    extended = getattr(error, "sqlite_errorcode", 0)
    code = extended & 0xFF
    if cause := _LOCAL_CAUSES.get(extended) or _LOCAL_CAUSES.get(code):
        return StorageError(f"{message}: {cause}")
    # Every statement is fixed text and tested, so a general error means that a table or column is missing. Python
    # itself raises an OperationalError without a code for text that is not UTF-8.
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR) or (
        not code and isinstance(error, sqlite3.OperationalError)
    ):
        return StoreError(f"{message}: {_DAMAGED}")
    return StoreError(message)


@contextmanager
def reading_dataset(message: str) -> Iterator[None]:
    """Turn every error that a file can cause while it is read into one refusal without its content.

    A TypeError or KeyError passes, because it would rather be a mistake in the program.
    """
    try:
        yield
    except sqlite3.Error as error:
        raise _database_error(message, error) from None
    except OSError:
        raise StorageError(f"{message}: {_LOCAL_CAUSES[sqlite3.SQLITE_CANTOPEN]}") from None
    # SQLite's own message can quote a schema that is not UTF-8, which Python then cannot decode.
    except (RecursionError, UnicodeDecodeError, json.JSONDecodeError, ValidationError):
        raise StoreError(f"{message}: {_DAMAGED}") from None


@contextmanager
def _interrupt_deferred() -> Iterator[None]:
    """Let Ctrl+C take effect only after the block, so that it cannot separate creating a file from noting it."""
    # Python handles signals only in the main thread. A signal mask is not enough, because NumPy starts threads.
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    interrupts: list[int] = []
    previous = signal.signal(signal.SIGINT, lambda number, frame: interrupts.append(number))
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
        if interrupts:
            signal.raise_signal(signal.SIGINT)


def _is_open_file(path: Path, fd: int) -> bool:
    """Whether the path still leads to the open file. While it is open, no other file can get its inode number."""
    return os.path.samestat(path.lstat(), os.fstat(fd))


_KEY_BYTES = 32


class WorkspaceKey:
    """Local secret outside datasets; no reversible mapping of actors or check names is retained.

    Create once in an owner-only directory, then reopen it for every dataset in
    that workspace. Losing the key loses stable cross-extraction identities.
    """

    @classmethod
    def create(cls, directory: Path) -> Self:
        try:
            with _interrupt_deferred():
                directory.mkdir(mode=0o700)
                try:
                    cls._write(directory / "actor.key")
                except BaseException:
                    # Fails if the directory holds anything, such as a complete key.
                    with suppress(OSError):
                        directory.rmdir()
                    raise
        except OSError as error:
            raise StorageError(f"cannot create private workspace ({error.strerror})") from None
        return cls(directory)

    @staticmethod
    def _write(path: Path) -> None:
        """Write a new key. A failure removes the file, unless the key is complete: another run may already use it."""
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            try:
                stream.write(secrets.token_bytes(_KEY_BYTES))
                stream.flush()
                os.fsync(fd)
            except BaseException:
                with suppress(OSError):
                    if os.fstat(fd).st_size < _KEY_BYTES and _is_open_file(path, fd):
                        path.unlink()
                raise

    def __init__(self, directory: Path) -> None:
        try:
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise StoreError("invalid private workspace")
            fd = os.open(directory / "actor.key", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                    raise StoreError("invalid private workspace")
                key = stream.read(_KEY_BYTES + 1)
            if len(key) != _KEY_BYTES:
                raise StoreError("invalid private workspace")
        except OSError:
            raise StoreError("invalid private workspace") from None
        self._key = key

    def _code(self, subject: str) -> str:
        return hmac.new(self._key, subject.encode(), hashlib.sha256).hexdigest()

    def actor(self, actor_id: int) -> str:
        return self._code(f"github-actor:{actor_id}")

    def check(self, source: object, name: str | None, app_id: int | None) -> str | None:
        """Code a check by what GitHub tells it apart by, or return None if that is unknown.

        Two apps can report check runs of one name. The context of a commit status
        belongs to no app, and GitHub ignores its case. The prefixes keep the codes
        of actors, check runs and commit statuses apart.
        """
        if name is None:
            return None
        if source == "commit_status":
            return self._code(f"github-commit-status:{name.lower()}")
        return None if app_id is None else self._code(f"github-check-run:{app_id}:{name}")

    def environment(self, name: str) -> str:
        """Code a deployment environment, whose case GitHub ignores."""
        return self._code(f"github-environment:{name.lower()}")

    def task(self, name: str) -> str:
        return self._code(f"github-deployment-task:{name}")


Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
DismissedState = Literal["approved", "changes_requested", "commented"]
Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


def _utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        # Pydantic turns only a ValueError into its own error, which callers handle.
        raise ValueError("is out of range") from None


def dated(value: object) -> object:
    """Reject numbers, also quoted ones, which would be read as seconds since 1970."""
    if isinstance(value, (int, float)) or (isinstance(value, str) and ":" not in value):
        raise ValueError("must be a date and time with an offset, such as 2026-01-31T00:00:00Z")
    return value


DatedTime = Annotated[AwareDatetime, BeforeValidator(dated)]
Timestamp = Annotated[DatedTime, AfterValidator(_utc)]
Sha = Annotated[str, Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]
Kind = Literal[
    "pull_requests",
    "reviews",
    "lifecycle_events",
    "ci_observations",
    "derived_features",
    "merge_queue_events",
    "merge_queue_configuration",
    "deployments",
    "deployment_statuses",
    "trunk_updates",
    "conflict_work",
    "review_tool_metadata",
]
Status = Literal["complete", "partial", "unavailable", "not_requested"]
CISource = Literal["check_run", "commit_status"]
CIScope = Literal["pull_request_head", "merge_group", "trunk"]
# The scope of a CI collection. Without one it covers pull-request heads, as in every older dataset.
CollectedScope = Literal["merge_group", "trunk"]
# `waiting` is for example for an approval. GitHub documents it for GraphQL only, but the REST API returns it too.
DeploymentState = Literal["error", "failure", "inactive", "in_progress", "queued", "pending", "success", "waiting"]
# How a deployment relates to earlier ones to its environment. It says nothing about why. A `redeployment` alone does
# not show that the attempt before it succeeded: datasets from before `retry` existed hold it after a failure too.
Repeat = Literal["none", "retry", "redeployment", "rollback"]
# GitHub's activity types for one branch.
TrunkUpdate = Literal["push", "force_push", "pr_merge", "merge_queue_merge", "branch_creation", "branch_deletion"]
NodeId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_=+/-]{1,200}$")]
# GitHub documents the reason as free text. These are the values seen in practice; any other is unknown.
RemovalReason = Literal[
    "merged", "merge_conflict", "failed_checks", "checks_timed_out", "manual", "branch_protection_failure"
]
Reason = Literal[
    "page_limit",
    "request_limit",
    "record_limit",
    "payload_limit",
    "wait_limit",
    "retry_limit",
    "network_error",
    "unsupported_encoding",
    "authentication",
    "permission",
    "not_modified",
    "unavailable",
    "credential_in_response",
    "invalid_payload",
    "invalid_record",
    "conflicting_records",
    "pagination_cycle",
    "invalid_validator",
    "unsafe_url",
    "invalid_response",
    "interrupted",
    "rate_limit_stop",
    "not_stated",
]


# Only extractions that asked for them have these collections. The export of any other stays as it was.
QUEUE_KINDS: tuple[Kind, ...] = ("merge_queue_events", "merge_queue_configuration")
DELIVERY_KINDS: tuple[Kind, ...] = ("deployments", "deployment_statuses", "trunk_updates")
# GitHub states neither of these, so they have a status but never a record.
UNSTATED_KINDS: tuple[Kind, ...] = ("conflict_work", "review_tool_metadata")
# These belong to the repository, not to a pull request.
PARENTLESS_KINDS = ("pull_requests", "merge_queue_configuration", *DELIVERY_KINDS, *UNSTATED_KINDS)


def check_parent(kind: Kind, pr_id: int | None, scope: CollectedScope | None) -> None:
    """Only CI collections have a scope, and only those with one may choose whether to have a parent."""
    if scope is None:
        if (kind in PARENTLESS_KINDS) != (pr_id is None):
            raise ValueError("invalid collection parent")
    elif kind != "ci_observations":
        raise ValueError("invalid collection scope")


class Manifest(BaseModel):
    """Extraction identity and observation time, separate from source timestamps."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    id: UUID
    repository_id: Identifier
    api_version: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    analysis_start: Timestamp
    analysis_end: Timestamp
    retrieved_at: Timestamp

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.analysis_start >= self.analysis_end:
            raise ValueError("invalid analysis interval")
        return self


class Batch(BaseModel):
    """One complete collection result, not one transport page.

    A PR batch has no parent; child batches use the immutable PR identifier.
    CI on merge-group or trunk commits is a collection of its own, named by `scope`,
    with its own status, and may omit the parent.
    Omitted collections remain omitted, never inferred complete.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    kind: Kind
    records: list[dict[str, object]] = Field(repr=False)
    pr_id: Identifier | None = None
    scope: CollectedScope | None = None
    status: Status = "complete"
    reason: Reason | None = None

    def __init__(self, kind: Kind, records: list[dict[str, object]], **kwargs: object) -> None:
        super().__init__(kind=kind, records=records, **kwargs)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        check_parent(self.kind, self.pr_id, self.scope)
        if self.status in ("not_requested", "unavailable") and self.records:
            raise ValueError("unavailable collection has records")
        if self.status in ("complete", "not_requested") and self.reason is not None:
            raise ValueError("invalid collection reason")
        return self


class _Projection(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class _Actor(_Projection):
    id: Identifier
    type: Literal["User", "Bot", "Organization", "Mannequin"]


class _Head(_Projection):
    sha: Sha


class _Pull(_Projection):
    # Taken just before the request for the page, so it certifies what had not happened yet.
    observed_at: Timestamp | None = Field(default=None, exclude_if=lambda value: value is None)
    # Taken after the whole list arrived, so nothing in the row is later. Older datasets lack it.
    fetched_at: Timestamp | None = Field(default=None, exclude_if=lambda value: value is None)
    id: Identifier
    number: Identifier
    state: Literal["open", "closed"]
    created_at: Timestamp
    updated_at: Timestamp
    closed_at: Timestamp | None = None
    merged_at: Timestamp | None = None
    draft: Annotated[bool, Field(strict=True)] | None = None
    user: _Actor | None = None
    head: _Head | None = None
    additions: Count | None = None
    deletions: Count | None = None
    changed_files: Count | None = None


class _Review(_Projection):
    observed_at: Timestamp | None = Field(default=None, exclude_if=lambda value: value is None)
    id: Identifier
    state: Literal["APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING"]
    submitted_at: Timestamp | None = None
    user: _Actor | None = None
    commit_id: Sha | None = None


def _decimal(value: object) -> object:
    return int(value) if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value) else value


class _DismissedReview(_Projection):
    # GitHub's event page documents this ID as a string, its endpoint schema as an integer.
    review_id: Annotated[Identifier | None, BeforeValidator(_decimal)] = None
    state: DismissedState | None = None


class _Event(_Projection):
    id: Identifier
    event: Literal["ready_for_review", "converted_to_draft", "closed", "reopened", "merged", "review_dismissed"]
    created_at: Timestamp
    actor: _Actor | None = None
    commit_id: Sha | None = None
    dismissed_review: _DismissedReview | None = Field(default=None, exclude_if=lambda value: value is None)


class _CI(_Projection):
    id: Identifier
    status: Literal["queued", "in_progress", "completed", "waiting", "requested", "pending"]
    conclusion: (
        Literal[
            "success",
            "failure",
            "neutral",
            "cancelled",
            "skipped",
            "timed_out",
            "action_required",
            "stale",
            "startup_failure",
            "error",
        ]
        | None
    ) = None
    started_at: Timestamp | None = None
    completed_at: Timestamp | None = None
    head_sha: Sha | None = None


def _valid_or_none(value: object, validate: ValidatorFunctionWrapHandler) -> object:
    try:
        return validate(value)
    except ValidationError:
        return None


class _Check(_Projection):
    """What tells a check from others. A missing or malformed value is None and does not reject the record.

    `save` replaces the transient name and app with a code. An already coded check is refused.
    """

    model_config = ConfigDict(extra="forbid")
    name: Annotated[
        Annotated[str, StringConstraints(strict=True, pattern=r"\S")] | None, WrapValidator(_valid_or_none)
    ] = Field(default=None, repr=False)
    app_id: Annotated[Identifier | None, WrapValidator(_valid_or_none)] = None
    # GitHub Actions opens a suite per workflow run, and a rerun belongs to the same run. Commit statuses have none.
    suite_id: Annotated[Identifier | None, WrapValidator(_valid_or_none)] = None


class _CIRecord(_CI):
    """An observation that states its origin. Rows without a source come from older datasets and stay as they are."""

    source: CISource
    scope: CIScope
    head_sha: Sha
    # None is unknown, never a first attempt.
    attempt: Identifier | None = None
    # Whether every check of the first attempt of a repeated workflow run is stored. Any other check lacks it.
    first_attempt_complete: Annotated[bool, Field(strict=True)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Why the list of jobs of that run did not fully arrive. The checks are complete all the same.
    job_list_reason: Reason | None = Field(default=None, exclude_if=lambda value: value is None)
    # When a commit status was reported. It has neither a start nor a completion time.
    created_at: Timestamp | None = None
    observed_at: Timestamp
    # Older datasets lack it.
    check: _Check | None = Field(default=None, exclude_if=lambda value: value is None)


class _Feature(_Projection):
    id: Identifier
    ready_at: Timestamp | None = None
    readiness_basis: Literal["observed_event", "supported_reconstruction", "created_at_proxy", "unknown"]
    readiness_policy: Literal["strict", "created_at_proxy"]
    origin: Literal["human", "ai", "non_ai_automation", "unknown"]
    origin_basis: Literal[
        "observed",
        "derived",
        "proxy",
        "assumed",
        "synthetic",
        "unmapped",
        "missing_author",
        "conflicting_mapping",
    ]
    fit_eligible: Annotated[bool, Field(strict=True)]
    fit_exclusion_reason: (
        Literal["reopened", "repeated_readiness_cycle", "incomplete_lifecycle", "unknown_readiness"] | None
    ) = None
    basis: Literal["observed", "derived", "proxy", "assumed", "synthetic"]


class _QueueEvent(_Projection):
    id: NodeId
    event: Literal["added_to_merge_queue", "removed_from_merge_queue"]
    created_at: Timestamp
    # None is unknown. A merge is a removal too, with the reason `merged`.
    reason: RemovalReason | None = None
    # GitHub's `beforeCommit`. Only a merge_group workflow run shows that it is the commit of a merge group.
    before_sha: Sha | None = None
    observed_at: Timestamp


class _QueueConfiguration(_Projection):
    """The settings at `observed_at`. They say nothing about earlier ones."""

    id: NodeId
    observed_at: Timestamp
    check_response_timeout_minutes: Count | None = None
    max_entries_to_build: Count | None = None
    max_entries_to_merge: Count | None = None
    min_entries_to_merge: Count | None = None
    min_entries_to_merge_wait_minutes: Count | None = None
    merge_method: Literal["MERGE", "SQUASH", "REBASE"] | None = None
    merging_strategy: Literal["ALLGREEN", "HEADGREEN"] | None = None


class _Environment(_Projection):
    """`save` replaces the transient name with a code. An already coded environment is refused."""

    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strict=True, min_length=1)] = Field(repr=False)
    # Whether the operator declared it. Neither the name nor GitHub's own flag, which follows from the name, counts.
    production: Annotated[bool, Field(strict=True)]


class _Deployment(_Projection):
    id: Identifier
    sha: Sha
    environment: _Environment
    # Transient too: `save` stores a code. The length constraint makes pydantic refuse invalid Unicode here.
    task: Annotated[str, StringConstraints(strict=True, min_length=0)] = Field(repr=False)
    created_at: Timestamp
    # None is unknown.
    repeat: Repeat | None = None
    # The completeness of its own status history.
    statuses: Status = "not_requested"
    observed_at: Timestamp


class _DeploymentStatus(_Projection):
    id: Identifier
    deployment_id: Identifier
    state: DeploymentState
    environment: _Environment | None = None
    created_at: Timestamp
    observed_at: Timestamp


class _TrunkUpdate(_Projection):
    id: Identifier
    update: TrunkUpdate
    before_sha: Sha
    sha: Sha
    created_at: Timestamp
    # The completeness of the checks on `sha`.
    checks: Status = "not_requested"
    observed_at: Timestamp


_MODELS: dict[str, type[_Projection]] = {
    "pull_requests": _Pull,
    "reviews": _Review,
    "lifecycle_events": _Event,
    "ci_observations": _CI,
    "derived_features": _Feature,
    "merge_queue_events": _QueueEvent,
    "merge_queue_configuration": _QueueConfiguration,
    "deployments": _Deployment,
    "deployment_statuses": _DeploymentStatus,
    "trunk_updates": _TrunkUpdate,
}


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def dataset_content_hash(data: dict[str, object]) -> str:
    """Hash one exported extraction, so a caller can bind exactly what it read."""
    return hashlib.sha256(_canonical(data).encode()).hexdigest()


def schema_version(db: sqlite3.Connection) -> int:
    return cast(int, db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])


def refuse_other_versions(db: sqlite3.Connection, versions: list[tuple[int]]) -> None:
    """Refuse a file of a newer schema, and a schema 2 file from before collection scopes were stored."""
    # Only a damaged table holds anything else, and it could not be compared.
    if not all(type(version) is int for (version,) in versions):
        raise StoreError(f"cannot read the version of the dataset: {_DAMAGED}")
    if versions and versions[-1] > SUPPORTED_VERSIONS[-1][-1]:
        raise DatasetVersionError(
            "a newer version of merge-carlo wrote this dataset and this version cannot read it; upgrade merge-carlo"
        )
    scope = db.execute("SELECT 1 FROM pragma_table_info('collection_status') WHERE name = 'scope'").fetchone()
    if versions == SUPPORTED_VERSIONS[1] and scope is None:
        raise DatasetVersionError(
            "a development version of merge-carlo wrote this dataset and this version cannot read it; "
            "collect it again into a new directory"
        )


def export_extraction(db: sqlite3.Connection, extraction_id: UUID) -> dict[str, object]:
    """Versioned semantic content: no extraction UUID, retrieval time or secret.

    Source timestamps, analysis bounds, API version, statuses, and repository
    identity are semantic. Retrieval provenance remains in the local manifest.
    The caller holds the transaction. No workspace key is needed.
    """
    row = db.execute("SELECT manifest FROM extractions WHERE id = ?", (str(extraction_id),)).fetchone()
    if row is None:
        raise StoreError("extraction not found")
    metadata = json.loads(row[0])
    del metadata["id"], metadata["retrieved_at"]
    result: dict[str, object] = {"schema_version": 1, "manifest": metadata}
    scope_column = "scope" if schema_version(db) >= 2 else "''"
    statuses = db.execute(
        f"SELECT kind, pr_id, {scope_column} AS scope, status, reason FROM collection_status "
        "WHERE extraction_id = ? ORDER BY kind, pr_id, scope",
        (str(extraction_id),),
    ).fetchall()
    collected = {kind for kind, *_ in statuses}
    for name in _MODELS:
        if name in (*QUEUE_KINDS, *DELIVERY_KINDS) and name not in collected:
            continue
        parentless = name in PARENTLESS_KINDS
        columns = "payload" if parentless else "pr_id, payload"
        rows = db.execute(f"SELECT {columns} FROM {name} WHERE extraction_id = ?", (str(extraction_id),)).fetchall()
        result[name] = sorted(
            [json.loads(row[0]) if parentless else {"pr_id": row[0], **json.loads(row[1])} for row in rows],
            key=_canonical,
        )
    result["collection_status"] = [
        {
            "kind": kind,
            "pr_id": parent or None,
            **({"scope": scope} if scope else {}),
            "status": status,
            "reason": reason,
        }
        for kind, parent, scope, status, reason in statuses
    ]
    return result


def known_from(row: Mapping[str, object]) -> object:
    """Return the earliest time from which a view may use a snapshot, or None if it is undated.

    A pull request can show changes made after its `observed_at`, but none after its
    `fetched_at`. Reviews, CI records and pull requests of older datasets have only an
    `observed_at`, taken after their fetch.
    """
    return row.get("observed_at") and (row.get("fetched_at") or row["observed_at"])


def project_observation(kind: Kind, raw: dict[str, object]) -> dict[str, object]:
    """Validate and allowlist a transient record; actors and names are coded at save."""
    model = _CIRecord if kind == "ci_observations" and "source" in raw else _MODELS[kind]
    try:
        return model.model_validate(raw).model_dump(mode="json")
    except ValidationError:
        pass
    # Raised outside the handler, so the error does not reference the rejected input.
    raise StoreError("invalid projected observation")


def project_dismissal(raw: object) -> dict[str, object]:
    """Keep the supported review ID and state of a dismissal; anything else becomes None and is not retained."""
    source = raw if isinstance(raw, dict) else {}
    result: dict[str, object] = {}
    for name in _DismissedReview.model_fields:
        try:
            result[name] = getattr(_DismissedReview.model_validate({name: source.get(name)}), name)
        except ValidationError:
            result[name] = None
    return result


# Only these source-owned identifiers are interpolated in SQL; every value is bound.
_MIGRATION_1 = (
    "CREATE TABLE workspace (fingerprint TEXT NOT NULL)",
    "CREATE TABLE extractions (id TEXT PRIMARY KEY, manifest TEXT NOT NULL)",
    "CREATE TABLE pull_requests (extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE, "
    "id INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (extraction_id, id))",
    *(
        f"CREATE TABLE {name} (extraction_id TEXT NOT NULL, pr_id INTEGER NOT NULL, "
        "id INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (extraction_id, pr_id, id), "
        "FOREIGN KEY (extraction_id, pr_id) REFERENCES pull_requests(extraction_id, id) ON DELETE CASCADE)"
        for name in ("reviews", "lifecycle_events", "ci_observations", "derived_features")
    ),
    "CREATE TABLE collection_status (extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE, "
    "kind TEXT NOT NULL, pr_id INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, "
    "PRIMARY KEY (extraction_id, kind, pr_id))",
)
# Applied by the first save that holds a CI record with a source, a scoped CI collection or merge queue data,
# and never undone. Other files stay at version 1. A null pr_id satisfies the foreign key.
_MIGRATION_2 = (
    "ALTER TABLE ci_observations RENAME TO ci_observations_1",
    "CREATE TABLE ci_observations (extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE, "
    "pr_id INTEGER, scope TEXT NOT NULL, source TEXT NOT NULL, id INTEGER NOT NULL, payload TEXT NOT NULL, "
    "PRIMARY KEY (extraction_id, pr_id, scope, source, id), "
    "FOREIGN KEY (extraction_id, pr_id) REFERENCES pull_requests(extraction_id, id) ON DELETE CASCADE)",
    "INSERT INTO ci_observations SELECT extraction_id, pr_id, '', '', id, payload FROM ci_observations_1",
    "DROP TABLE ci_observations_1",
    "ALTER TABLE collection_status RENAME TO collection_status_1",
    "CREATE TABLE collection_status (extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE, "
    "kind TEXT NOT NULL, pr_id INTEGER NOT NULL, scope TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, "
    "PRIMARY KEY (extraction_id, kind, pr_id, scope))",
    "INSERT INTO collection_status SELECT extraction_id, kind, pr_id, '', status, reason FROM collection_status_1",
    "DROP TABLE collection_status_1",
    "CREATE TABLE merge_queue_events (extraction_id TEXT NOT NULL, pr_id INTEGER NOT NULL, id TEXT NOT NULL, "
    "payload TEXT NOT NULL, PRIMARY KEY (extraction_id, pr_id, id), "
    "FOREIGN KEY (extraction_id, pr_id) REFERENCES pull_requests(extraction_id, id) ON DELETE CASCADE)",
    "CREATE TABLE merge_queue_configuration (extraction_id TEXT NOT NULL REFERENCES extractions(id) "
    "ON DELETE CASCADE, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (extraction_id, id))",
    "INSERT INTO schema_migrations VALUES (2)",
)
# Applied by the first save with a delivery collection. Files of version 2 stay readable as they are.
_MIGRATION_3 = (
    *(
        f"CREATE TABLE {name} (extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE, "
        "id INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (extraction_id, id))"
        for name in DELIVERY_KINDS
    ),
    "INSERT INTO schema_migrations VALUES (3)",
)
SUPPORTED_VERSIONS = ([(1,)], [(1,), (2,)], [(1,), (2,), (3,)])


@contextmanager
def new_dataset(path: Path) -> Iterator[None]:
    """Create an empty file for a ProjectedStore, and remove it if the block fails before an extraction is stored.

    Nobody else can create the file at the same time, so a run never removes the dataset of another one.
    The store must be closed when the block ends.
    """
    fd = None
    try:
        with _interrupt_deferred():
            try:
                # The mode that SQLite uses.
                fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
            except OSError as error:
                code = sqlite3.SQLITE_BUSY if isinstance(error, FileExistsError) else sqlite3.SQLITE_CANTOPEN
                raise StorageError(f"cannot open projected store: {_LOCAL_CAUSES[code]}") from None
        yield
    except BaseException:
        if fd is not None:
            # In doubt the file stays, and the first error is the one to report.
            with _interrupt_deferred(), suppress(OSError, sqlite3.Error):
                _remove_unused(path, fd)
        raise
    finally:
        # Not earlier: closing any descriptor of the file also drops the locks of SQLite.
        if fd is not None:
            os.close(fd)


def _remove_unused(path: Path, fd: int) -> None:
    """Remove the open file unless it holds an extraction, is in use, or has lost its name."""
    uri = path.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=0)) as db:
        # A full disk has no room for the journal that locking an empty file would create.
        db.execute("PRAGMA journal_mode = MEMORY")
        # Nobody can store anything between the check and the removal. This also undoes an unfinished write.
        db.execute("BEGIN EXCLUSIVE")
        if db.execute("SELECT 1 FROM sqlite_master").fetchone() and db.execute("SELECT 1 FROM extractions").fetchone():
            return
        if _is_open_file(path, fd):
            path.unlink()


class ProjectedStore:
    """One connection per thread; SQLite serializes writes across connections.

    save() atomically replaces an extraction, including statuses and children.
    Readers export a single snapshot. Conflicting duplicates fail closed; cohort
    reconciliation belongs to the collector, not insertion order.
    """

    def __init__(self, path: Path, key: WorkspaceKey, *, existing_only: bool = False) -> None:
        self._key = key
        with reading_dataset("cannot open projected store"):
            self._db = sqlite3.connect(
                path.resolve().as_uri() + "?mode=rw" if existing_only else path,
                uri=existing_only,
                isolation_level=None,
            )
            try:
                self._db.execute("PRAGMA foreign_keys = ON")
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")
                versions = self._db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
                if existing_only and not versions:
                    raise StoreError("the file holds no merge-carlo dataset")
                # Now, not after a collection.
                refuse_other_versions(self._db, versions)
                if versions and versions not in SUPPORTED_VERSIONS:
                    raise StoreError("unsupported schema")
                if not versions:
                    for statement in _MIGRATION_1:
                        self._db.execute(statement)
                    self._db.execute("INSERT INTO workspace VALUES (?)", (key.actor(0),))
                    self._db.execute("INSERT INTO schema_migrations VALUES (?)", (1,))
                if self._db.execute("SELECT fingerprint FROM workspace").fetchall() != [(key.actor(0),)]:
                    raise StoreError("workspace key mismatch")
                if self._db.execute("PRAGMA foreign_key_check").fetchall():
                    raise StoreError(f"cannot open projected store: {_DAMAGED}")
                # Nothing changed in an existing file, but a commit would write what SQLite corrected in its header.
                self._db.execute("ROLLBACK" if existing_only else "COMMIT")
            except BaseException:
                self._db.close()
                raise

    @property
    def schema_version(self) -> int:
        return schema_version(self._db)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._db.close()

    def save(self, manifest: Manifest, batches: list[Batch]) -> None:
        """Project before beginning a write; rollback the entire replacement on error."""
        projected: dict[tuple[str, int, str, str, int | str], str] = {}
        statuses: dict[tuple[str, int, str], tuple[str, str | None]] = {}
        try:
            for batch in batches:
                parent = batch.pr_id or 0
                status_key = (batch.kind, parent, batch.scope or "")
                if status_key in statuses:
                    raise StoreError("duplicate collection")
                statuses[status_key] = (batch.status, batch.reason)
                for raw in batch.records:
                    data = project_observation(batch.kind, raw)
                    for actor_field in ("user", "actor"):
                        actor = data.get(actor_field)
                        if actor is not None:
                            assert isinstance(actor, dict)
                            actor["id"] = self._key.actor(actor["id"])
                    check = data.get("check")
                    if check is not None:
                        assert isinstance(check, dict)
                        code = self._key.check(data["source"], check["name"], check["app_id"])
                        data["check"] = {"code": code, "suite_id": check["suite_id"]}
                    environment = data.get("environment")
                    if environment is not None:
                        assert isinstance(environment, dict)
                        environment["code"] = self._key.environment(environment.pop("name"))
                    if "task" in data:
                        data["task"] = self._key.task(cast(str, data["task"]))
                    scope, source = (cast(str, data.get(name, "")) for name in ("scope", "source"))
                    if batch.kind == "ci_observations" and (scope or "pull_request_head") != (
                        batch.scope or "pull_request_head"
                    ):
                        raise StoreError("collection scope mismatch")
                    record_key = (batch.kind, parent, scope, source, cast(int | str, data["id"]))
                    payload = _canonical(data)
                    if record_key in projected and projected[record_key] != payload:
                        raise StoreError("conflicting duplicate observation")
                    projected[record_key] = payload
        except StoreError:
            raise
        except (ValidationError, KeyError, TypeError, ValueError):
            raise StoreError("invalid projected observation") from None
        extraction_id = str(manifest.id)
        try:
            self._db.execute("BEGIN IMMEDIATE")
            version = self.schema_version
            needed = 1
            if any(source for _, _, _, source, _ in projected) or any(
                scope or kind in QUEUE_KINDS for kind, _, scope in statuses
            ):
                needed = 2
            if any(kind in (*DELIVERY_KINDS, *UNSTATED_KINDS) for kind, _, _ in statuses):
                needed = 3
            for number, migration in ((2, _MIGRATION_2), (3, _MIGRATION_3)):
                if version < number <= needed:
                    for statement in migration:
                        self._db.execute(statement)
                    version = number
            self._db.execute("DELETE FROM extractions WHERE id = ?", (extraction_id,))
            self._db.execute(
                "INSERT INTO extractions VALUES (?, ?)",
                (extraction_id, _canonical(manifest.model_dump(mode="json"))),
            )
            # Parent rows always precede children, regardless of completion order.
            for name in _MODELS:
                for (kind, parent, scope, source, identifier), payload in sorted(projected.items()):
                    if name != kind:
                        continue
                    if kind in PARENTLESS_KINDS:
                        self._db.execute(f"INSERT INTO {name} VALUES (?, ?, ?)", (extraction_id, identifier, payload))
                    elif kind == "ci_observations" and version >= 2:
                        self._db.execute(
                            "INSERT INTO ci_observations VALUES (?, ?, ?, ?, ?, ?)",
                            (extraction_id, parent or None, scope, source, identifier, payload),
                        )
                    else:
                        self._db.execute(
                            f"INSERT INTO {name} VALUES (?, ?, ?, ?)", (extraction_id, parent, identifier, payload)
                        )
            for (kind, parent, scope), (status, reason) in sorted(statuses.items()):
                if (
                    parent
                    and not self._db.execute(
                        "SELECT 1 FROM pull_requests WHERE extraction_id = ? AND id = ?", (extraction_id, parent)
                    ).fetchone()
                ):
                    raise StoreError("missing collection parent")
                key = (extraction_id, kind, parent, *([scope] if version >= 2 else []))
                values = (*key, status, reason)
                self._db.execute(f"INSERT INTO collection_status VALUES ({', '.join('?' * len(values))})", values)
            self._db.execute("COMMIT")
        except sqlite3.Error as error:
            raise _database_error("cannot save projected extraction", error) from None
        except StoreError:
            raise StoreError("cannot save projected extraction") from None
        finally:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")

    def export(self, extraction_id: UUID) -> dict[str, object]:
        """Read one extraction as export_extraction describes it, in a single snapshot."""
        try:
            with reading_dataset("cannot export projected extraction"):
                self._db.execute("BEGIN")
                result = export_extraction(self._db, extraction_id)
                self._db.execute("COMMIT")
            return result
        finally:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")

    def content_hash(self, extraction_id: UUID) -> str:
        return dataset_content_hash(self.export(extraction_id))

    def manifests(self) -> list[Manifest]:
        """Read extraction identities for resume without a persisted page cursor."""
        with reading_dataset("cannot read extraction manifest"):
            return [
                Manifest.model_validate_json(row[0]) for row in self._db.execute("SELECT manifest FROM extractions")
            ]

    def historical(self, extraction_id: UUID, cutoff: datetime) -> dict[str, list[dict[str, object]]]:
        """Conservative inputs, not reconstructed features or a complete history.

        PR and mutable review snapshots must be fetched by the cutoff;
        lifecycle events use source time. Undated snapshots are not evidence.
        CI and derived features have no historical reader contract yet.
        """
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise StoreError("cutoff must be timezone aware")
        data = self.export(extraction_id)
        result: dict[str, list[dict[str, object]]] = {}
        for kind in ("pull_requests", "reviews", "lifecycle_events"):
            rows = data[kind]
            assert isinstance(rows, list)
            result[kind] = [
                row
                for row in rows
                if (known := row["created_at"] if kind == "lifecycle_events" else known_from(row)) is not None
                and datetime.fromisoformat(str(known)) <= cutoff
            ]
        return result

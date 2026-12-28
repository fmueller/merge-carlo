"""Read-only aggregate quality reporting for projected cohort datasets."""

import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from merge_carlo.completeness import (
    ci_summary,
    delivery_summary,
    describe_access,
    describe_ci,
    describe_delivery,
    describe_incomplete,
    describe_queue,
    describe_stop,
    dismissal_counts,
    incomplete_collections,
    queue_summary,
    refused_access,
    stop_summary,
)
from merge_carlo.output import require_empty
from merge_carlo.quality import QualitySignals, quality_summary, render_quality
from merge_carlo.store import (
    DELIVERY_KINDS,
    PARENTLESS_KINDS,
    QUEUE_KINDS,
    SUPPORTED_VERSIONS,
    UNSTATED_KINDS,
    CIScope,
    CISource,
    CollectedScope,
    Count,
    DeploymentState,
    DismissedState,
    Identifier,
    Kind,
    Manifest,
    NodeId,
    Reason,
    RemovalReason,
    Repeat,
    Sha,
    Status,
    Timestamp,
    TrunkUpdate,
    check_parent,
    dataset_content_hash,
    export_extraction,
    reading_dataset,
    refuse_other_versions,
)


class InspectionError(ValueError):
    """Static dataset diagnostic that never includes stored content."""


class ExtractionError(InspectionError):
    """The dataset is readable, but the requested extraction is not a single one in it."""


_FAMILIES = ("pull_requests", "reviews", "lifecycle_events", "ci_observations", "derived_features")
# These follow for the extractions that asked for them.
_OPTIONAL_FAMILIES = (*QUEUE_KINDS, *DELIVERY_KINDS, *UNSTATED_KINDS)
_STATUSES = ("complete", "partial", "unavailable", "not_requested")
_MAX_DATASET_BYTES = 1_000_000_000
_MAX_RECORDS = 1_000_000
_MAX_PAYLOAD_BYTES = 8_000_000
_connect = sqlite3.connect
_DATES: dict[str, tuple[str, ...]] = {
    "pull_requests": ("created_at", "updated_at", "closed_at", "merged_at", "observed_at"),
    "reviews": ("submitted_at", "observed_at"),
    "lifecycle_events": ("created_at",),
    "ci_observations": ("started_at", "completed_at"),
    "derived_features": ("ready_at",),
    "merge_queue_events": ("created_at", "observed_at"),
    "merge_queue_configuration": ("observed_at",),
    **{kind: ("created_at", "observed_at") for kind in DELIVERY_KINDS},
    **{kind: () for kind in UNSTATED_KINDS},
}
_MISSING: dict[str, dict[str, tuple[str, ...]]] = {
    "pull_requests": {
        "author": ("user",),
        "draft_status": ("draft",),
        "merge_time": ("merged_at",),
        "size": ("additions", "deletions", "changed_files"),
    },
    "reviews": {"author": ("user",), "submission_time": ("submitted_at",), "revision": ("commit_id",)},
    "lifecycle_events": {"actor": ("actor",), "revision": ("commit_id",)},
    "ci_observations": {
        "start_time": ("started_at",),
        "completion_time": ("completed_at",),
        "revision": ("head_sha",),
    },
    "derived_features": {"ready_time": ("ready_at",)},
    **{kind: {} for kind in _OPTIONAL_FAMILIES},
}


def _iso_text(value: object) -> str:
    """Refuse a number or another notation, which Pydantic accepts but the readers of the stored text do not."""
    if not isinstance(value, str):
        raise ValueError("is not text")
    datetime.fromisoformat(value)
    # Not the result, because Pydantic refuses other notations that this accepts.
    return value


_StoredTime = Annotated[AwareDatetime, BeforeValidator(_iso_text)]
_StoredBound = Annotated[Timestamp, BeforeValidator(_iso_text)]


class _StoredManifest(Manifest):
    analysis_start: _StoredBound
    analysis_end: _StoredBound
    retrieved_at: _StoredBound


class _StoredModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class _StoredActor(_StoredModel):
    id: str = Field(pattern=r"^[0-9a-f]{64}$")
    type: Literal["User", "Bot", "Organization", "Mannequin"]


class _StoredHead(_StoredModel):
    sha: Sha


class _StoredPull(_StoredModel):
    observed_at: _StoredTime | None = None
    fetched_at: _StoredTime | None = None
    id: Identifier
    number: Identifier
    state: Literal["open", "closed"]
    created_at: _StoredTime
    updated_at: _StoredTime
    closed_at: _StoredTime | None = None
    merged_at: _StoredTime | None = None
    draft: Annotated[bool, Field(strict=True)] | None = None
    user: _StoredActor | None = None
    head: _StoredHead | None = None
    additions: Count | None = None
    deletions: Count | None = None
    changed_files: Count | None = None


class _StoredReview(_StoredModel):
    observed_at: _StoredTime | None = None
    id: Identifier
    state: Literal["APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING"]
    submitted_at: _StoredTime | None = None
    user: _StoredActor | None = None
    commit_id: Sha | None = None


class _StoredDismissedReview(_StoredModel):
    review_id: Identifier | None = None
    state: DismissedState | None = None


class _StoredEvent(_StoredModel):
    id: Identifier
    event: Literal["ready_for_review", "converted_to_draft", "closed", "reopened", "merged", "review_dismissed"]
    created_at: _StoredTime
    actor: _StoredActor | None = None
    commit_id: Sha | None = None
    dismissed_review: _StoredDismissedReview | None = None


class _StoredCheck(_StoredModel):
    code: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    suite_id: Identifier | None


class _StoredCI(_StoredModel):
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
    started_at: _StoredTime | None = None
    completed_at: _StoredTime | None = None
    head_sha: Sha | None = None
    source: CISource | None = None
    scope: CIScope | None = None
    attempt: Identifier | None = None
    first_attempt_complete: Annotated[bool, Field(strict=True)] | None = None
    job_list_reason: Reason | None = None
    created_at: _StoredTime | None = None
    observed_at: _StoredTime | None = None
    check: _StoredCheck | None = None


class _StoredFeature(_StoredModel):
    id: Identifier
    ready_at: _StoredTime | None = None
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


class _StoredQueueEvent(_StoredModel):
    id: NodeId
    event: Literal["added_to_merge_queue", "removed_from_merge_queue"]
    created_at: _StoredTime
    reason: RemovalReason | None
    before_sha: Sha | None
    observed_at: _StoredTime


class _StoredQueueConfiguration(_StoredModel):
    id: NodeId
    observed_at: _StoredTime
    check_response_timeout_minutes: Count | None
    max_entries_to_build: Count | None
    max_entries_to_merge: Count | None
    min_entries_to_merge: Count | None
    min_entries_to_merge_wait_minutes: Count | None
    merge_method: Literal["MERGE", "SQUASH", "REBASE"] | None
    merging_strategy: Literal["ALLGREEN", "HEADGREEN"] | None


Code = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _StoredEnvironment(_StoredModel):
    code: Code
    production: Annotated[bool, Field(strict=True)]


class _StoredDeployment(_StoredModel):
    id: Identifier
    sha: Sha
    environment: _StoredEnvironment
    task: Code
    created_at: _StoredTime
    repeat: Repeat | None
    statuses: Status
    observed_at: _StoredTime


class _StoredDeploymentStatus(_StoredModel):
    id: Identifier
    deployment_id: Identifier
    state: DeploymentState
    environment: _StoredEnvironment | None
    created_at: _StoredTime
    observed_at: _StoredTime


class _StoredTrunkUpdate(_StoredModel):
    id: Identifier
    update: TrunkUpdate
    before_sha: Sha
    sha: Sha
    created_at: _StoredTime
    checks: Status
    observed_at: _StoredTime


class _StoredStatus(_StoredModel):
    kind: Kind
    pr_id: Identifier | None
    scope: CollectedScope | None = Field(default=None, exclude_if=lambda value: value is None)
    status: Status
    reason: Reason | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        check_parent(self.kind, self.pr_id, self.scope)
        if self.status in ("complete", "not_requested") and self.reason is not None:
            raise ValueError("invalid collection reason")
        return self


_STORED_MODELS: dict[str, type[_StoredModel]] = {
    "pull_requests": _StoredPull,
    "reviews": _StoredReview,
    "lifecycle_events": _StoredEvent,
    "ci_observations": _StoredCI,
    "derived_features": _StoredFeature,
    "merge_queue_events": _StoredQueueEvent,
    "merge_queue_configuration": _StoredQueueConfiguration,
    "deployments": _StoredDeployment,
    "deployment_statuses": _StoredDeploymentStatus,
    "trunk_updates": _StoredTrunkUpdate,
}


def _fraction(count: int, total: int) -> float | None:
    return count / total if total else None


def read_dataset(path: Path, extraction: UUID | None = None, *, content_hash: bool = False) -> dict[str, object]:
    """Read one extraction without requiring the private pseudonymization key.

    A dataset with several extractions needs an explicit one. The content hash
    takes a second copy of the rows, so it is added only on request.
    """
    with reading_dataset("cannot read projected dataset"):
        try:
            path.stat()
        except (FileNotFoundError, NotADirectoryError):
            raise InspectionError("the dataset does not exist") from None
        total_bytes = sum(
            candidate.stat().st_size
            for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm"))
            if candidate.is_file()
        )
        if total_bytes > _MAX_DATASET_BYTES:
            raise InspectionError("dataset exceeds inspection budget")
        db = _connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("BEGIN")
            versions = db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
            refuse_other_versions(db, versions)
            if versions not in SUPPORTED_VERSIONS:
                raise InspectionError("unsupported dataset schema")
            page_count = cast(int, db.execute("PRAGMA page_count").fetchone()[0])
            page_size = cast(int, db.execute("PRAGMA page_size").fetchone()[0])
            if page_count * page_size > _MAX_DATASET_BYTES:
                raise InspectionError("dataset exceeds inspection budget")
            # Some damage only hides records, so that the dataset would seem to hold fewer or none.
            check = "PRAGMA integrity_check(1)"
            if db.execute(check).fetchall() != [("ok",)]:
                # The check reports a failed read in the same way, but Python raises an error for it.
                with path.open("rb") as stream:
                    while stream.read(1_000_000):
                        pass
                # Closing the file also dropped the lock of SQLite, so nothing more is read in either case.
                if db.execute(check).fetchall() == [("ok",)]:
                    raise OSError("a read failed only once")
                raise InspectionError("the dataset is damaged")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise InspectionError("the dataset is damaged")
            extractions = db.execute("SELECT id, manifest FROM extractions").fetchall()
            manifests = {}
            for stored_id, manifest_json in extractions:
                stored = _StoredManifest.model_validate_json(manifest_json)
                if str(stored.id) != stored_id:
                    raise InspectionError("the dataset is damaged")
                manifests[stored.id] = stored
            held = f"it holds {len(manifests)} extractions: {', '.join(sorted(map(str, manifests))) or 'none'}"
            if extraction is None:
                if len(manifests) != 1:
                    raise ExtractionError(f"dataset must contain one extraction, but {held}")
                (extraction,) = manifests
            elif extraction not in manifests:
                raise ExtractionError(f"dataset has no extraction {extraction}; {held}")
            extraction_id = str(extraction)
            manifest = manifests[extraction].model_dump(mode="json")
            result: dict[str, object] = {"manifest": manifest}
            record_count = 0
            upgraded = (2,) in versions
            delivery = DELIVERY_KINDS if (3,) in versions else ()
            for family in (*_FAMILIES, *(QUEUE_KINDS if upgraded else ()), *delivery):
                parentless = family in PARENTLESS_KINDS
                count, largest = db.execute(
                    f"SELECT COUNT(*), COALESCE(MAX(LENGTH(payload)), 0) FROM {family} WHERE extraction_id = ?",
                    (extraction_id,),
                ).fetchone()
                record_count += cast(int, count)
                if record_count > _MAX_RECORDS or cast(int, largest) > _MAX_PAYLOAD_BYTES:
                    raise InspectionError("dataset exceeds inspection budget")
                columns = "id, payload" if parentless else "pr_id, id, payload"
                records = db.execute(
                    f"SELECT {columns} FROM {family} WHERE extraction_id = ?", (extraction_id,)
                ).fetchall()
                validated = []
                for row in records:
                    payload = _STORED_MODELS[family].model_validate_json(row[-1]).model_dump(mode="json")
                    orphan = row[0] is None and payload.get("scope") in ("merge_group", "trunk")
                    if payload["id"] != row[-2] or not (parentless or orphan or type(row[0]) is int):
                        raise InspectionError("the dataset is damaged")
                    validated.append({**({} if parentless else {"pr_id": row[0]}), **payload})
                result[family] = validated
            status_count = cast(
                int,
                db.execute(
                    "SELECT COUNT(*) FROM collection_status WHERE extraction_id = ?", (extraction_id,)
                ).fetchone()[0],
            )
            if record_count + status_count > _MAX_RECORDS:
                raise InspectionError("dataset exceeds inspection budget")
            status_rows = db.execute(
                f"SELECT kind, pr_id, {'scope' if upgraded else 'NULL'}, status, reason FROM collection_status "
                "WHERE extraction_id = ?",
                (extraction_id,),
            ).fetchall()
            result["collection_status"] = [
                _StoredStatus.model_validate(
                    {"kind": kind, "pr_id": parent or None, "scope": scope or None, "status": status, "reason": reason}
                ).model_dump(mode="json")
                for kind, parent, scope, status, reason in status_rows
            ]
            if content_hash:
                # From the stored rows: validation adds the optional fields that the hash leaves out.
                result["dataset_content_hash"] = dataset_content_hash(export_extraction(db, extraction))
            db.execute("COMMIT")
            return result
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")
            db.close()


def _records(data: dict[str, object], family: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], data[family])


def _distribution(rows: list[dict[str, object]], field: str) -> dict[str, object]:
    counts = Counter(cast(str, row.get(field, "unknown")) for row in rows)
    total = len(rows)
    return {
        "total": total,
        "counts": dict(sorted(counts.items())),
        "fractions": {name: count / total for name, count in sorted(counts.items())} if total else {},
        "unknown_fraction": _fraction(counts["unknown"], total),
    }


def inspect_dataset(
    path: Path, extraction: UUID | None = None, signals: QualitySignals | None = None
) -> dict[str, object]:
    """Build a deterministic, de-identified summary from one projected extraction."""
    data = read_dataset(path, extraction, content_hash=True)
    manifest = cast(dict[str, object], data["manifest"])
    if signals and signals.repository_id != manifest["repository_id"]:
        raise InspectionError("repository_id of the quality signals is not that of the dataset")
    pulls = _records(data, "pull_requests")
    features = _records(data, "derived_features")
    statuses = _records(data, "collection_status")

    collected = {row["kind"] for row in statuses}
    families = (*_FAMILIES, *(kind for kind in _OPTIONAL_FAMILIES if kind in collected))
    # Checks of each scope are a collection of their own, because one can be complete without the other.
    scopes = sorted({str(row["scope"]) for row in statuses if row.get("scope")})
    records = {family: [] if family in UNSTATED_KINDS else _records(data, family) for family in families}
    checks = records["ci_observations"]
    records["ci_observations"] = [row for row in checks if row.get("scope") not in scopes]
    for scope in scopes:
        records[f"ci_observations:{scope}"] = [row for row in checks if row.get("scope") == scope]

    endpoint_coverage: dict[str, object] = {}
    date_coverage: dict[str, object] = {}
    missingness: dict[str, object] = {}
    for part, rows in records.items():
        family, _, scope = part.partition(":")
        family_rows = [row for row in statuses if row["kind"] == family and (row.get("scope") or "") == scope]
        status_counts = Counter(cast(str, row["status"]) for row in family_rows)
        reason_counts = Counter(cast(str, row["reason"]) for row in family_rows if row["reason"] is not None)
        endpoint_coverage[part] = {
            "collection_units": len(family_rows),
            "statuses": {status: status_counts[status] for status in _STATUSES},
            "incomplete_reasons": dict(sorted(reason_counts.items())),
        }
        family_dates: dict[str, object] = {}
        for field in _DATES[family]:
            values = sorted(cast(str, row[field]) for row in rows if row.get(field) is not None)
            family_dates[field] = {
                "observed": len(values),
                "earliest": values[0] if values else None,
                "latest": values[-1] if values else None,
            }
        date_coverage[part] = family_dates
        family_missingness: dict[str, object] = {}
        for label, fields in _MISSING[family].items():
            count = sum(any(row.get(field) is None for field in fields) for row in rows)
            family_missingness[label] = {"count": count, "fraction": _fraction(count, len(rows))}
        missingness[part] = family_missingness

    open_count = sum(row["state"] == "open" for row in pulls)
    unmerged_count = sum(row.get("merged_at") is None for row in pulls)
    exclusions = Counter(
        cast(str, row["fit_exclusion_reason"])
        for row in features
        if not row["fit_eligible"] and row.get("fit_exclusion_reason") is not None
    )
    eligible = sum(bool(row["fit_eligible"]) for row in features)
    excluded = len(features) - eligible
    incomplete = incomplete_collections(data)
    ci = ci_summary(data)
    limitations = [
        "Snapshot reconciliation is not a point-in-time GitHub transaction.",
        "GitHub activity Events are not used as an archive; only allowlisted issue lifecycle events are retained.",
        "Unknown readiness is excluded from ready-based calibration rather than replaced with zero draft time.",
    ]
    if any(row["status"] in ("partial", "unavailable") for row in statuses):
        limitations.append(
            "Partial and unavailable endpoint collections are incomplete evidence and must not be interpreted as "
            "empty, complete history."
        )
    if any(row["status"] == "not_requested" for row in statuses):
        limitations.append("Not-requested endpoint collections provide no evidence for that collection family.")

    if ci["requested"]:
        limitations.append(
            "CI checks do not show which result came from a first attempt: the list of checks numbers no attempt, and "
            "GitHub may have deleted earlier ones. A commit status has no start or completion time, so it counts as "
            "missing both."
        )

    if set(QUEUE_KINDS) & collected:
        limitations.append(
            "Merge-group verification time runs from the start of the first GitHub Actions check to the end of the "
            "last. It leaves out the wait for a runner, other CI services, groups rebuilt before the entry left the "
            "queue, and groups whose first attempt is not fully known or had a cancelled check. It never includes a "
            "rerun or the pause before it. The time between entering the queue and merging includes waiting and is no "
            "verification time. No simulation assumption is derived from either."
        )

    if "deployments" in collected:
        limitations.append(
            "Only a declared environment counts as production. A failed deployment is an observation of the pipeline, "
            "not a defect. A retry repeats a commit and task whose last attempt failed. A redeployment repeats them "
            "after a success, and a rollback is a return to an earlier commit; neither is modeled. A dataset collected "
            "before retries were told apart lists them as redeployments. Trunk checks are those of GitHub Actions "
            "runs that a push to the default branch started. The only simulation input that calibration "
            "derives from this history is how long a deployment attempt takes."
        )

    return {
        "schema_version": 1,
        "dataset_content_hash": data["dataset_content_hash"],
        "dataset": {
            name: manifest[name]
            for name in ("repository_id", "api_version", "analysis_start", "analysis_end", "retrieved_at")
        },
        "counts": {part: len(rows) for part, rows in records.items()},
        "date_coverage": date_coverage,
        "missingness": missingness,
        "censoring": {
            "open_pull_requests": {"count": open_count, "fraction": _fraction(open_count, len(pulls))},
            "unmerged_pull_requests": {"count": unmerged_count, "fraction": _fraction(unmerged_count, len(pulls))},
        },
        "endpoint_coverage": endpoint_coverage,
        "incomplete_collections": incomplete,
        "rate_limit_stop": stop_summary(data),
        "ci_checks": ci,
        "merge_queue": queue_summary(data),
        "delivery": delivery_summary(data),
        "dismissals": dismissal_counts(data),
        "readiness_basis": _distribution(features, "readiness_basis"),
        "origin_attribution": _distribution(features, "origin"),
        "lifecycle_exclusions": {
            "eligible": eligible,
            "excluded": excluded,
            "excluded_fraction": _fraction(excluded, len(features)),
            "reasons": dict(sorted(exclusions.items())),
        },
        "limitations": limitations,
        **({"quality_signals": quality_summary(data, signals)} if signals else {}),
    }


def _percent(value: object) -> str:
    return "n/a" if value is None else f"{cast(float, value):.1%}"


def render_inspection(report: dict[str, object]) -> str:
    """Render the machine report without carrying source records into prose."""
    dataset = cast(dict[str, object], report["dataset"])
    lines = [
        "# Dataset inspection",
        "",
        "## Dataset coverage",
        "",
        f"- Analysis interval: `{dataset['analysis_start']}` (inclusive) to `{dataset['analysis_end']}` (exclusive)",
        f"- Retrieved at: `{dataset['retrieved_at']}`",
        f"- API version: `{dataset['api_version']}`",
        f"- Dataset content hash: `{report['dataset_content_hash']}`",
        "",
        "## Counts",
        "",
        "| Collection family | Records |",
        "|---|---:|",
    ]
    counts = cast(dict[str, int], report["counts"])
    lines.extend(f"| `{family}` | {count} |" for family, count in counts.items())
    lines.extend(
        [
            "",
            "## Endpoint coverage",
            "",
            "| Collection family | Complete | Partial | Unavailable | Not requested | Incomplete reasons |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    coverage = cast(dict[str, dict[str, object]], report["endpoint_coverage"])
    for family in coverage:
        statuses = cast(dict[str, int], coverage[family]["statuses"])
        reasons = cast(dict[str, int], coverage[family]["incomplete_reasons"])
        reason_text = ", ".join(f"{name}: {count}" for name, count in reasons.items()) or "none"
        lines.append(
            f"| `{family}` | {statuses['complete']} | {statuses['partial']} | {statuses['unavailable']} | "
            f"{statuses['not_requested']} | {reason_text} |"
        )
    incomplete = describe_incomplete(cast(dict[str, object], report["incomplete_collections"]))
    if incomplete:
        lines.extend(["", "## Incomplete collections", ""])
        lines.extend(line if line.startswith("- ") else f"- {line}" for line in incomplete)
    stop = describe_stop(cast(dict[str, int], report["rate_limit_stop"]))
    if stop:
        lines.extend(["", "## Collection stopped early", "", *(f"- {line}" for line in stop)])
    ci = describe_ci(cast(dict[str, object], report["ci_checks"]))
    if ci:
        lines.extend(["", "## Optional CI checks", "", *(f"- {line}" for line in ci)])
    queue = cast(dict[str, dict[str, object]], report["merge_queue"])
    queue_lines = describe_queue(queue)
    if queue_lines:
        times = queue["group_verification"]
        if times["measured"]:
            queue_lines.append(
                f"Merge-group verification time in seconds: minimum {times['minimum_seconds']}, median "
                f"{times['median_seconds']}, maximum {times['maximum_seconds']}."
            )
        lines.extend(["", "## Merge queue", "", *(f"- {line}" for line in queue_lines)])
    delivery_lines = describe_delivery(cast(dict[str, object], report["delivery"]))
    if delivery_lines:
        lines.extend(["", "## Delivery history", "", *(f"- {line}" for line in delivery_lines)])
    access_lines = describe_access(
        refused_access(*(cast(dict[str, object], report[name]) for name in ("ci_checks", "merge_queue", "delivery")))
    )
    if access_lines:
        lines.extend(["", "## Access to optional data", "", *(f"- {line}" for line in access_lines)])
    dismissals = cast(dict[str, int], report["dismissals"])
    if dismissals["stored"]:
        lines.extend(
            [
                "",
                "## Dismissed reviews",
                "",
                f"- Stored dismissals: {dismissals['stored']}",
                f"- Unknown original state or review ID: {dismissals['unknown_state_or_review_id']}",
                f"- Collected before these values were stored: {dismissals['collected_without_these_fields']}",
            ]
        )
    lines.extend(
        [
            "",
            "## Date coverage",
            "",
            "| Collection family | Timestamp | Observed | Earliest | Latest |",
            "|---|---|---:|---|---|",
        ]
    )
    date_coverage = cast(dict[str, dict[str, dict[str, object]]], report["date_coverage"])
    for family in date_coverage:
        lines.extend(
            f"| `{family}` | `{field}` | {value['observed']} | {value['earliest'] or 'n/a'} | "
            f"{value['latest'] or 'n/a'} |"
            for field, value in date_coverage[family].items()
        )
    lines.extend(["", "## Attribution and readiness", ""])
    for label, key in (("Work origin", "origin_attribution"), ("Readiness basis", "readiness_basis")):
        distribution = cast(dict[str, object], report[key])
        values = cast(dict[str, int], distribution["counts"])
        fractions = cast(dict[str, float], distribution["fractions"])
        lines.append(
            f"- **{label}:** "
            + ", ".join(f"{name} {count} ({_percent(fractions[name])})" for name, count in values.items())
        )
        lines.append(f"- **{label} unknown fraction:** {_percent(distribution['unknown_fraction'])}")
    exclusions = cast(dict[str, object], report["lifecycle_exclusions"])
    reasons = cast(dict[str, int], exclusions["reasons"])
    censoring = cast(dict[str, dict[str, object]], report["censoring"])
    open_pulls = censoring["open_pull_requests"]
    unmerged_pulls = censoring["unmerged_pull_requests"]
    lines.extend(
        [
            "",
            "## Censoring and exclusions",
            "",
            f"- Open pull requests: {open_pulls['count']} ({_percent(open_pulls['fraction'])})",
            f"- Unmerged pull requests: {unmerged_pulls['count']} ({_percent(unmerged_pulls['fraction'])})",
            (
                f"- Excluded from lifecycle fitting: {exclusions['excluded']} "
                f"({_percent(exclusions['excluded_fraction'])})"
            ),
            "- Exclusion reasons: " + (", ".join(f"{name}: {count}" for name, count in reasons.items()) or "none"),
            "",
            "## Missingness",
            "",
            "| Collection family | Field | Missing | Fraction |",
            "|---|---|---:|---:|",
        ]
    )
    missingness = cast(dict[str, dict[str, dict[str, object]]], report["missingness"])
    for family in missingness:
        lines.extend(
            f"| `{family}` | {field} | {value['count']} | {_percent(value['fraction'])} |"
            for field, value in missingness[family].items()
        )
    if "quality_signals" in report:
        lines.extend(["", *render_quality(cast(dict[str, object], report["quality_signals"]))])
    lines.extend(["", "## Extraction limitations", ""])
    lines.extend(f"- {item}" for item in cast(list[str], report["limitations"]))
    return "\n".join(lines) + "\n"


def write_inspection(
    dataset: Path, out: Path, extraction: UUID | None = None, signals: QualitySignals | None = None
) -> dict[str, object]:
    """Stage both report forms, publish them together into an empty destination and return the machine report."""
    require_empty(out)
    report = inspect_dataset(dataset, extraction, signals)
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        (stage / "inspection.json").write_text(
            json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8"
        )
        (stage / "report.md").write_text(render_inspection(report), encoding="utf-8")
        if out.exists():
            out.rmdir()
        stage.rename(out)
        return report
    finally:
        if stage.exists():
            shutil.rmtree(stage)

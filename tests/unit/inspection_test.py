"""Dataset inspection reports from deliberately incomplete synthetic data."""

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from typer.testing import CliRunner

from merge_carlo import inspection as inspection_module
from merge_carlo.cli import app
from merge_carlo.inspection import inspect_dataset
from merge_carlo.store import Batch, Manifest, ProjectedStore, WorkspaceKey

pytestmark = pytest.mark.unit
STAMP = "2026-03-01T00:00:00Z"
FIXTURES = Path(__file__).parent / "fixtures"
LATEST = "9999-12-31T23:59:59-14:00"
DAMAGED = "the file is damaged or is not a merge-carlo dataset"


def _dataset(tmp_path: Path) -> Path:
    dataset = tmp_path / "dataset.sqlite"
    manifest = Manifest(
        id=UUID(int=21),
        repository_id=91,
        api_version="2022-11-28",
        analysis_start=datetime.fromisoformat("2026-01-01T00:00:00Z"),
        analysis_end=datetime.fromisoformat("2026-02-01T00:00:00Z"),
        retrieved_at=datetime.fromisoformat(STAMP),
    )
    pulls = [
        {
            "id": 1,
            "number": 11,
            "state": "open",
            "created_at": "2026-01-02T00:00:00Z",
            "updated_at": "2026-01-03T00:00:00Z",
            "observed_at": STAMP,
            "user": {"id": 101, "type": "User", "login": "PRIVATE_LOGIN"},
            "body": "PRIVATE_BODY",
            "deletions": 2,
            "changed_files": 1,
        },
        {
            "id": 2,
            "number": 12,
            "state": "closed",
            "created_at": "2026-01-04T00:00:00Z",
            "updated_at": "2026-01-16T00:00:00Z",
            "closed_at": "2026-01-15T00:00:00Z",
            "merged_at": "2026-01-15T00:00:00Z",
            "observed_at": STAMP,
            "draft": False,
            "head": {"sha": "a" * 40},
            "additions": 10,
            "changed_files": 2,
        },
        {
            "id": 3,
            "number": 13,
            "state": "closed",
            "created_at": "2026-01-05T00:00:00Z",
            "updated_at": "2026-01-06T00:00:00Z",
            "closed_at": "2026-01-06T00:00:00Z",
            "observed_at": STAMP,
            "draft": True,
            "user": {"id": 103, "type": "Bot"},
            "additions": 0,
            "deletions": 0,
        },
    ]
    features = [
        {
            "id": 1,
            "readiness_basis": "unknown",
            "readiness_policy": "strict",
            "origin": "unknown",
            "origin_basis": "unmapped",
            "fit_eligible": False,
            "fit_exclusion_reason": "unknown_readiness",
            "basis": "derived",
        },
        {
            "id": 2,
            "ready_at": "2026-01-05T00:00:00Z",
            "readiness_basis": "observed_event",
            "readiness_policy": "strict",
            "origin": "ai",
            "origin_basis": "assumed",
            "fit_eligible": True,
            "basis": "derived",
        },
        {
            "id": 3,
            "ready_at": "2026-01-05T00:00:00Z",
            "readiness_basis": "created_at_proxy",
            "readiness_policy": "created_at_proxy",
            "origin": "human",
            "origin_basis": "observed",
            "fit_eligible": False,
            "fit_exclusion_reason": "reopened",
            "basis": "proxy",
        },
    ]
    batches = [Batch("pull_requests", pulls, status="partial", reason="page_limit")]
    for pr_id in range(1, 4):
        batches.extend(
            [
                Batch(
                    "reviews",
                    [{"id": 20, "state": "COMMENTED", "observed_at": STAMP}] if pr_id == 1 else [],
                    pr_id=pr_id,
                    status=("partial" if pr_id == 1 else "complete" if pr_id == 2 else "unavailable"),
                    reason=("permission" if pr_id == 1 else "unavailable" if pr_id == 3 else None),
                ),
                Batch(
                    "lifecycle_events",
                    [{"id": 30 + pr_id, "event": "ready_for_review", "created_at": f"2026-01-0{pr_id + 2}T00:00:00Z"}]
                    if pr_id < 3
                    else [],
                    pr_id=pr_id,
                    status=("partial" if pr_id == 1 else "complete" if pr_id == 2 else "unavailable"),
                    reason=("page_limit" if pr_id == 1 else "unavailable" if pr_id == 3 else None),
                ),
                Batch("ci_observations", [], pr_id=pr_id, status="not_requested"),
                Batch("derived_features", [features[pr_id - 1]], pr_id=pr_id),
            ]
        )
    with ProjectedStore(dataset, WorkspaceKey.create(tmp_path / "private")) as store:
        store.save(manifest, batches)
    return dataset


def _content_hash(tmp_path: Path, extraction: UUID) -> str:
    """Return the hash that calibrate compares with the coverage record."""
    with ProjectedStore(tmp_path / "dataset.sqlite", WorkspaceKey(tmp_path / "private"), existing_only=True) as store:
        return store.content_hash(extraction)


def test_inspect_writes_quality_report_without_identifying_text(runner: CliRunner, tmp_path: Path) -> None:
    out = tmp_path / "inspection"

    result = runner.invoke(app, ["inspect", "--dataset", str(_dataset(tmp_path)), "--out", str(out)])

    assert result.exit_code == 0, result.output
    report = json.loads((out / "inspection.json").read_text(encoding="utf-8"))
    markdown = (out / "report.md").read_text(encoding="utf-8")
    content_hash = _content_hash(tmp_path, UUID(int=21))
    assert report["dataset_content_hash"] == content_hash
    assert f"Dataset content hash: {content_hash}" in result.output.splitlines()
    # The random workspace key changes the pseudonyms, and with them the hash.
    expected = (FIXTURES / "inspection-report.md").read_text(encoding="utf-8")
    assert markdown.replace(content_hash, "CONTENT_HASH") == expected
    assert report["counts"] == {
        "ci_observations": 0,
        "derived_features": 3,
        "lifecycle_events": 2,
        "pull_requests": 3,
        "reviews": 1,
    }
    assert report["endpoint_coverage"]["reviews"] == {
        "collection_units": 3,
        "statuses": {"complete": 1, "not_requested": 0, "partial": 1, "unavailable": 1},
        "incomplete_reasons": {"permission": 1, "unavailable": 1},
    }
    assert report["origin_attribution"]["unknown_fraction"] == pytest.approx(1 / 3)
    assert report["readiness_basis"]["unknown_fraction"] == pytest.approx(1 / 3)
    assert report["lifecycle_exclusions"] == {
        "eligible": 1,
        "excluded": 2,
        "excluded_fraction": pytest.approx(2 / 3),
        "reasons": {"reopened": 1, "unknown_readiness": 1},
    }
    assert report["censoring"]["open_pull_requests"] == {"count": 1, "fraction": pytest.approx(1 / 3)}
    assert report["missingness"]["pull_requests"]["author"] == {"count": 1, "fraction": pytest.approx(1 / 3)}
    assert "partial" in markdown.lower()
    assert "permission" in markdown
    assert "## Date coverage" in markdown
    assert "PRIVATE_BODY" not in json.dumps(report)
    assert "PRIVATE_LOGIN" not in json.dumps(report)
    assert "PRIVATE_BODY" not in markdown
    assert "PRIVATE_LOGIN" not in markdown


def test_inspect_selects_one_of_several_extractions(runner: CliRunner, tmp_path: Path) -> None:
    dataset, other = _dataset(tmp_path), UUID(int=22)
    with ProjectedStore(dataset, WorkspaceKey(tmp_path / "private"), existing_only=True) as store:
        (manifest,) = store.manifests()
        store.save(manifest.model_copy(update={"id": other}), [Batch("pull_requests", [])])
    args = ["inspect", "--dataset", str(dataset), "--out"]

    ambiguous = runner.invoke(app, [*args, str(tmp_path / "ambiguous")])

    assert ambiguous.exit_code == 2
    assert f"holds 2 extractions: {manifest.id}, {other}" in ambiguous.output
    assert not (tmp_path / "ambiguous").exists()
    for extraction, pulls in ((manifest.id, 3), (other, 0)):
        out = tmp_path / str(extraction)
        result = runner.invoke(app, [*args, str(out), "--extraction", str(extraction)])
        assert result.exit_code == 0, result.output
        report = json.loads((out / "inspection.json").read_text(encoding="utf-8"))
        assert report["counts"]["pull_requests"] == pulls
        assert report["dataset_content_hash"] == _content_hash(tmp_path, extraction)


@pytest.mark.parametrize("corruption", ["manifest", "date", "number", "payload", "status"])
def test_inspect_rejects_unvalidated_content_without_publishing(
    runner: CliRunner, tmp_path: Path, corruption: str
) -> None:
    dataset = _dataset(tmp_path)
    with sqlite3.connect(dataset) as db:
        if corruption == "date":
            # UTC cannot hold this time.
            db.execute("UPDATE extractions SET manifest = json_set(manifest, '$.analysis_end', ?)", (LATEST,))
        elif corruption == "number":
            # Python reads this as a date, and Pydantic as seconds since 1970.
            db.execute("UPDATE reviews SET payload = json_set(payload, '$.submitted_at', '20260511')")
        elif corruption == "manifest":
            manifest = json.loads(db.execute("SELECT manifest FROM extractions").fetchone()[0])
            manifest["api_version"] = "PRIVATE_EMAIL@example.invalid"
            db.execute("UPDATE extractions SET manifest = ?", (json.dumps(manifest),))
        elif corruption == "status":
            db.execute("UPDATE collection_status SET reason = ? WHERE reason IS NOT NULL", ("PRIVATE_BODY",))
        else:
            rowid, feature_json = db.execute("SELECT rowid, payload FROM derived_features LIMIT 1").fetchone()
            feature = json.loads(feature_json)
            feature["origin"] = "PRIVATE_BODY"
            db.execute("UPDATE derived_features SET payload = ? WHERE rowid = ?", (json.dumps(feature), rowid))

    out = tmp_path / "inspection"
    result = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(out)])

    assert result.exit_code == 2
    assert result.output == f"Cannot inspect: cannot read projected dataset: {DAMAGED}.\n"
    assert "PRIVATE" not in result.output
    assert not out.exists()


def _leave_an_unfinished_write(dataset: Path) -> None:
    with sqlite3.connect(dataset, isolation_level=None) as db:
        db.execute("PRAGMA cache_size = 1")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE unfinished AS SELECT randomblob(100000)")
        files = [dataset, dataset.with_name("dataset.sqlite-journal")]
        # What a killed process leaves behind.
        kept = [path.read_bytes() for path in files]
    db.close()
    for path, content in zip(files, kept, strict=True):
        path.write_bytes(content)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (Path.unlink, "the dataset does not exist"),
        (lambda path: path.write_bytes(b""), f"cannot read projected dataset: {DAMAGED}"),
        (
            lambda path: (path.unlink(), path.symlink_to(path.name)),
            "cannot read projected dataset: a local file or directory could not be read or written",
        ),
    ],
    ids=["missing", "empty", "symlink loop"],
)
def test_inspect_says_why_it_cannot_read_a_dataset(
    runner: CliRunner, tmp_path: Path, change: Callable[[Path], object], message: str
) -> None:
    dataset = _dataset(tmp_path)
    change(dataset)
    result = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / "out")])
    assert (result.exit_code, result.output) == (2, f"Cannot inspect: {message}.\n")


def test_a_read_that_fails_once_is_not_called_damage(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = [[("Tree 3 page 9: unable to get the page. error code=522",)], [("ok",)]]

    class FailingConnection(sqlite3.Connection):
        def execute(self, sql: str, *args: Any) -> Any:
            if "integrity_check" in sql:
                return SimpleNamespace(fetchall=lambda: answers.pop(0))
            return super().execute(sql, *args)

    monkeypatch.setattr(inspection_module, "_connect", partial(sqlite3.connect, factory=FailingConnection))
    result = runner.invoke(app, ["inspect", "--dataset", str(_dataset(tmp_path)), "--out", str(tmp_path / "out")])
    message = "cannot read projected dataset: a local file or directory could not be read or written"
    assert (result.exit_code, result.output) == (2, f"Cannot inspect: {message}.\n")


def test_inspect_refuses_the_current_directory_as_a_dataset(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["inspect", "--dataset", ".", "--out", str(tmp_path / "out")])
    message = "cannot read projected dataset: a local file or directory could not be read or written"
    assert (result.exit_code, result.output) == (2, f"Cannot inspect: {message}.\n")


def test_resume_undoes_the_unfinished_write_that_inspect_names(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "data").mkdir()
    dataset = _dataset(tmp_path).rename(tmp_path / "data/dataset.sqlite")
    before = dataset.read_bytes()
    _leave_an_unfinished_write(dataset)
    inspected = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / "out")])
    assert (inspected.exit_code, inspected.output) == (
        2,
        "Cannot inspect: cannot read projected dataset: a write was not finished, and only `collect --resume` with "
        "write access can undo it.\n",
    )
    assert dataset.read_bytes() != before

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(lambda _: httpx.Response(403)))
    args = ["collect", "--repo", "example/repo", "--start", "2026-01-01T00:00:00Z", "--end", "2026-02-01T00:00:00Z"]
    args += ["--out", str(dataset.parent), "--workspace", str(tmp_path / "private"), "--resume"]
    resumed = runner.invoke(app, args)
    assert resumed.exit_code == 3
    assert "GitHub" in resumed.output
    assert dataset.read_bytes() == before


@pytest.mark.parametrize(
    ("out", "message"),
    [
        (".", "the --out output directory must be empty or absent, not a file or symlink"),
        ("dataset.sqlite/out", "--out could not be written (File exists)"),
    ],
)
def test_inspect_names_an_output_it_cannot_use(runner: CliRunner, tmp_path: Path, out: str, message: str) -> None:
    dataset = _dataset(tmp_path)
    before = dataset.read_bytes()
    result = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / out)])
    assert (result.exit_code, result.output) == (2, f"Cannot inspect: {message}.\n")
    assert dataset.read_bytes() == before


def test_inspect_reads_one_snapshot_during_replacement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dataset = _dataset(tmp_path)
    with sqlite3.connect(dataset) as db:
        assert db.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    real_connect = sqlite3.connect
    replaced = False

    class InterleavingConnection:
        def __init__(self) -> None:
            self.connection: sqlite3.Connection = real_connect(dataset.resolve().as_uri() + "?mode=ro", uri=True)

        @property
        def in_transaction(self) -> bool:
            return self.connection.in_transaction

        def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
            nonlocal replaced
            if not replaced and sql.startswith("SELECT id, payload FROM pull_requests"):
                replaced = True
                replacement = {
                    "id": 99,
                    "number": 99,
                    "state": "open",
                    "created_at": "2026-01-20T00:00:00Z",
                    "updated_at": "2026-01-20T00:00:00Z",
                    "closed_at": None,
                    "merged_at": None,
                    "draft": None,
                    "user": None,
                    "head": None,
                    "additions": None,
                    "deletions": None,
                    "changed_files": None,
                }
                with real_connect(dataset) as writer:
                    extraction_id = writer.execute("SELECT id FROM extractions").fetchone()[0]
                    for family in ("reviews", "lifecycle_events", "ci_observations", "derived_features"):
                        writer.execute(f"DELETE FROM {family}")
                    writer.execute("DELETE FROM collection_status")
                    writer.execute("DELETE FROM pull_requests")
                    writer.execute(
                        "INSERT INTO pull_requests VALUES (?, ?, ?)",
                        (extraction_id, 99, json.dumps(replacement)),
                    )
                    writer.execute(
                        "INSERT INTO collection_status VALUES (?, ?, ?, ?, ?)",
                        (extraction_id, "pull_requests", 0, "complete", None),
                    )
            return self.connection.execute(sql, parameters)

        def close(self) -> None:
            self.connection.close()

    monkeypatch.setattr(inspection_module, "_connect", lambda *args, **kwargs: InterleavingConnection())

    report = inspect_dataset(dataset)

    assert replaced
    assert report["counts"] == {
        "ci_observations": 0,
        "derived_features": 3,
        "lifecycle_events": 2,
        "pull_requests": 3,
        "reviews": 1,
    }


def test_inspection_uses_an_explicit_read_only_uri_independent_of_sqlite_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset(tmp_path)
    real_connect = sqlite3.connect
    expected_database = dataset.resolve().as_uri() + "?mode=ro"

    def connect(database: Any, **kwargs: Any) -> sqlite3.Connection:
        assert database == expected_database
        assert kwargs.get("uri") is True
        connection = cast(sqlite3.Connection, real_connect(database, **kwargs))
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("CREATE TABLE forbidden (value INTEGER)")
        return connection

    monkeypatch.setattr(inspection_module, "_connect", connect)

    report = inspect_dataset(dataset)

    counts = cast(dict[str, object], report["counts"])
    assert counts["pull_requests"] == 3


@pytest.mark.parametrize(
    ("budget", "limit"),
    [("_MAX_DATASET_BYTES", 1), ("_MAX_RECORDS", 1), ("_MAX_PAYLOAD_BYTES", 1)],
)
def test_inspect_rejects_dataset_over_resource_budget(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    budget: str,
    limit: int,
) -> None:
    dataset = _dataset(tmp_path)
    monkeypatch.setattr(inspection_module, budget, limit)

    result = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / "inspection")])

    assert result.exit_code == 2
    assert not (tmp_path / "inspection").exists()


def test_inspect_rechecks_size_after_opening_snapshot(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset(tmp_path)
    real_connect = sqlite3.connect
    monkeypatch.setattr(inspection_module, "_MAX_DATASET_BYTES", dataset.stat().st_size + 4096)
    grown = False

    class GrowingConnection:
        def __init__(self) -> None:
            self.connection: sqlite3.Connection = real_connect(dataset.resolve().as_uri() + "?mode=ro", uri=True)

        @property
        def in_transaction(self) -> bool:
            return self.connection.in_transaction

        def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
            nonlocal grown
            if not grown and sql == "BEGIN":
                grown = True
                with real_connect(dataset) as writer:
                    writer.execute("CREATE TABLE padding (value BLOB)")
                    writer.execute("INSERT INTO padding VALUES (zeroblob(1000000))")
            return self.connection.execute(sql, parameters)

        def close(self) -> None:
            self.connection.close()

    monkeypatch.setattr(inspection_module, "_connect", lambda *args, **kwargs: GrowingConnection())

    result = runner.invoke(app, ["inspect", "--dataset", str(dataset), "--out", str(tmp_path / "inspection")])

    assert grown
    assert result.exit_code == 2
    assert not (tmp_path / "inspection").exists()

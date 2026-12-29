"""A collected fixture repository through evidence preparation and strict validation."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from merge_carlo.cli import app
from merge_carlo.store import ProjectedStore, WorkspaceKey

pytestmark = pytest.mark.integration

START = datetime(2026, 1, 5, tzinfo=UTC)
CUTOFF = START + timedelta(weeks=8)
END = CUTOFF + timedelta(weeks=8)
# Their fitted reviews are dismissed only after the validation interval. The second event names no usable review ID.
DISMISSED, UNMATCHED = 5, 6
# Reviews only the last pull request, long after the cutoff.
LATE_REVIEWER = 9


def _respond(request: httpx.Request) -> httpx.Response:
    """One ready PR a day, reviewed after a day and merged after two, forever."""
    path = request.url.path
    if path == "/repos/example/repo":
        return httpx.Response(200, json={"id": 91, "default_branch": "main"})
    if path.endswith("/pulls"):
        if request.url.params["state"] == "open":
            return httpx.Response(200, json=[])
        rows = []
        for day in range((END - START).days):
            created = START + timedelta(days=day, hours=9)
            merged = (created + timedelta(days=2)).isoformat()
            rows.append(
                {
                    "id": day + 1,
                    "number": day + 1,
                    "state": "closed",
                    "created_at": created.isoformat(),
                    "updated_at": merged,
                    "closed_at": merged,
                    "merged_at": merged,
                    "draft": False,
                    "title": "PRIVATE_TITLE",
                    "user": {"id": 1000 + day, "type": "User", "login": "PRIVATE_LOGIN"},
                }
            )
        return httpx.Response(200, json=rows)
    if path.endswith(("/deployments", "/activity")):
        return httpx.Response(403)
    number = int(path.split("/")[-2])
    created = START + timedelta(days=number - 1, hours=9)
    if path.endswith("/reviews"):
        submitted = (created + timedelta(days=1)).isoformat()
        state = "DISMISSED" if number in (DISMISSED, UNMATCHED) else "APPROVED"
        reviewer = {"id": LATE_REVIEWER if number == (END - START).days else 7, "type": "User"}
        review = {"id": number, "state": state, "submitted_at": submitted, "user": reviewer}
        return httpx.Response(200, json=[review])
    merged_at = (created + timedelta(days=2)).isoformat()
    events: list[dict[str, object]] = [{"id": number, "event": "merged", "created_at": merged_at}]
    if number in (DISMISSED, UNMATCHED):
        review_id = number if number == DISMISSED else "PRIVATE_ID"
        dismissed = {"review_id": review_id, "state": "approved", "dismissal_message": "PRIVATE_MESSAGE"}
        events.append(
            {"id": 900, "event": "review_dismissed", "created_at": END.isoformat(), "dismissed_review": dismissed}
        )
    return httpx.Response(200, json=events)


def test_collected_dataset_reaches_strict_held_out_validation_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(_respond))
    monkeypatch.setenv("GITHUB_TOKEN", "PRIVATE_TOKEN")
    key, effort = tmp_path / "key", {"kind": "constant", "seconds": 600}
    inputs = {
        "attribution.yaml": yaml.safe_dump({"readiness_policy": "created_at_proxy"}),
        "assumptions.json": json.dumps(
            {"review_effort": dict.fromkeys(("human", "ai", "non_ai_automation", "unknown"), effort)}
        ),
        "scenarios.yaml": yaml.safe_dump(
            {
                "schema_version": 1,
                "execution": {
                    "observation_start": CUTOFF.replace(tzinfo=None).isoformat(),
                    "replications": 20,
                    "calendars": [
                        {
                            "name": "daily",
                            "timezone": "UTC",
                            "windows": [
                                {"name": str(day), "weekday": day, "start": "09:00", "end": "17:00"} for day in range(7)
                            ],
                        }
                    ],
                    "reviewers": [{"name": "reviewer", "calendar": "daily"}],
                },
                "scenarios": [],
            }
        ),
    }
    for name, text in inputs.items():
        (tmp_path / name).write_text(text, encoding="utf-8")

    def run(command: str, *args: object) -> tuple[int, str]:
        result = CliRunner().invoke(app, [command, *map(str, args)])
        return result.exit_code, result.output

    code, output = run(
        "collect", "--repo", "example/repo", "--start", START.isoformat(), "--end", END.isoformat(),
        "--out", tmp_path / "data", "--workspace", key, "--attribution-config", tmp_path / "attribution.yaml",
        "--delivery-history",
    )  # fmt: skip
    assert code == 0, output
    with sqlite3.connect(tmp_path / "data/dataset.sqlite") as database:
        database.execute("UPDATE collection_status SET reason = 'rate_limit_stop' WHERE kind = 'trunk_updates'")
    (tmp_path / "reviewers.json").write_text(
        json.dumps([WorkspaceKey(key).actor(account) for account in (7, LATE_REVIEWER)]), encoding="utf-8"
    )
    prepared = tmp_path / "prepared"
    prepare = (
        "--dataset", tmp_path / "data/dataset.sqlite", "--workspace", key, "--cutoff", CUTOFF.isoformat(),
        "--human-reviewers", tmp_path / "reviewers.json", "--assumptions", tmp_path / "assumptions.json",
        "--scenarios", tmp_path / "scenarios.yaml",
    )  # fmt: skip
    code, output = run("prepare-validation", *prepare, "--timezone", "UTC", "--out", prepared)
    assert code == 0, output
    assert "56 held-out arrivals; 0 excluded for unknown readiness" in output
    assert "Dismissals with an unknown original state or review ID: 1." in output
    assert "Declared human reviewers" not in output
    # The prepared model can be simulated too, so its missing pipeline values are explained.
    assert "permission: GitHub denied access." in output and "deployments (Deployments)" in output
    assert "Parts left out: 1, all of them optional." in output
    # 49 of the 56 fitted pull requests have seven-day follow-up, and the decision of one is unknown.
    assert json.loads((prepared / "model/calibration.json").read_text())["substantive_decisions"] == 48
    assert b"PRIVATE" not in (tmp_path / "data/dataset.sqlite").read_bytes()
    with ProjectedStore(tmp_path / "data/dataset.sqlite", WorkspaceKey(key), existing_only=True) as store:
        dataset_hash = store.content_hash(store.manifests()[0].id)
    assert json.loads((prepared / "replay-evidence.json").read_text())["dataset_content_hash"] == dataset_hash

    # An author who never reviewed is counted, not named, and changes no estimate.
    pseudonyms = [WorkspaceKey(key).actor(account) for account in (7, LATE_REVIEWER, 1000)]
    (tmp_path / "reviewers.json").write_text(json.dumps(pseudonyms), encoding="utf-8")
    code, output = run("--json", "prepare-validation", *prepare, "--timezone", "UTC", "--out", tmp_path / "mixed")
    assert code == 0, output
    message = json.loads(output.splitlines()[-1])["message"]
    assert message.startswith("Declared human reviewers who submitted no review in this dataset: 1 of 3. ")
    assert not any(pseudonym in output for pseudonym in pseudonyms)
    for name in ("replay-evidence.json", "model/model.json", "model/calibration.json", "model/model-card.md"):
        assert (tmp_path / "mixed" / name).read_bytes() == (prepared / name).read_bytes()

    # Real elapsed review takes a day, assumed active effort ten minutes: the gate must fail, held out.
    evidence = prepared / "replay-evidence.json"
    code, output = run("validate", "--input", evidence, "--out", tmp_path / "validation", "--strict")
    assert code == 4, output
    validation = json.loads((tmp_path / "validation/validation.json").read_text())
    assert (validation["protocol"], validation["status"]) == ("held_out", "fail")
    assert validation["observed_mature_pull_requests"] == 49

    model = prepared / "model/model.json"
    # Only the validation gate needs 20 replications.
    once = tmp_path / "scenarios-once.yaml"
    once.write_text(inputs["scenarios.yaml"].replace("replications: 20", "replications: 1"), encoding="utf-8")
    code, output = run("simulate", "--model", model, "--scenarios", once, "--out", tmp_path / "x")
    assert code == 0, output
    code, output = run(
        "report", "--results", tmp_path / "x", "--validation", tmp_path / "validation/validation.json",
        "--out", tmp_path / "report.md",
    )  # fmt: skip
    assert code == 0, output
    published = b"".join(path.read_bytes() for path in prepared.rglob("*") if path.is_file())
    assert b"PRIVATE" not in published
    assert str(tmp_path).encode() not in published

    code, output = run("prepare-validation", *prepare, "--timezone", "Nowhere/Land", "--out", tmp_path / "bad")
    assert code == 2 and "unknown timezone: 'Nowhere/Land'" in output, output

    with sqlite3.connect(tmp_path / "data/dataset.sqlite") as database:
        # In New York, this start would be in the year 0.
        database.execute(
            "UPDATE extractions SET manifest = json_set(manifest, '$.analysis_start', '0001-01-01T00:00Z')"
        )
    code, output = run("prepare-validation", *prepare, "--timezone", "America/New_York", "--out", tmp_path / "bad")
    assert code == 2 and "choose another --cutoff or --timezone" in output, output

    with sqlite3.connect(tmp_path / "data/dataset.sqlite") as database:
        database.execute("UPDATE pull_requests SET payload = '{}' WHERE id = 1")
    code, output = run("prepare-validation", *prepare, "--timezone", "UTC", "--out", tmp_path / "bad")
    assert code == 2, output

    code, output = run(
        "collect", "--repo", "example/repo", "--start", START.isoformat(), "--end", END.isoformat(),
        "--out", tmp_path / "partial", "--workspace", key, "--attribution-config", tmp_path / "attribution.yaml",
        "--max-records", 10,
    )  # fmt: skip
    assert code == 3, output
    partial = ("--dataset", tmp_path / "partial/dataset.sqlite", *prepare[2:])
    code, output = run("prepare-validation", *partial, "--timezone", "UTC", "--out", tmp_path / "bad")
    assert code == 3, output
    assert "`merge-carlo inspect` names what is missing and what to do" in output
    assert not (tmp_path / "bad").exists()

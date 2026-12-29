"""Fixed artifact fixture: rendering is independent of simulation."""

import html
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from merge_carlo.reporting import (
    COMPARED_MEASURES,
    Comparison,
    Evidence,
    MergeQueueSettings,
    Probability,
    ReplicationCount,
    Summary,
    SummaryRow,
    markdown,
    render_report,
    wilson,
)
from merge_carlo.simulation.metrics import Metric, MetricSummary

pytestmark = pytest.mark.unit


def fixture() -> Summary:
    stats = MetricSummary(10, 8, 2, Metric(3), Metric(1), Metric(9))
    undefined = MetricSummary(10, 0, 10, *(Metric(None, "no_defined_replications") for _ in range(3)))
    return Summary(
        evidence=Evidence(synthetic=True, training_cutoff=None),
        requested_replications=10,
        comparison_incomplete=True,
        limitations=["engine_truncated", "exploratory_only"],
        replication_counts=[
            ReplicationCount(assumption="low", scenario="baseline", requested=10, usable=10, engine_truncated=0),
            ReplicationCount(assumption="low", scenario="load", requested=10, usable=8, engine_truncated=2),
        ],
        rows=[
            SummaryRow(assumption="low", scenario="load", metric="all_work.merges", summary=stats),
            SummaryRow(
                assumption="low",
                scenario="load",
                metric="all_work.backlog_exceeded",
                summary=MetricSummary(10, 8, 2, Metric(0), Metric(0), Metric(1)),
                event_probability=Probability(successes=3, trials=8, estimate=Metric(0.375), low=0.14, high=0.69),
            ),
        ],
        comparisons=[
            Comparison(
                assumption="low",
                scenario="load",
                absolute=undefined,
                relative=undefined,
                more_merges=Probability(
                    successes=0, trials=0, estimate=Metric(None, "no_defined_replications"), low=None, high=None
                ),
            )
        ],
    )


def test_golden_report(tmp_path: Path) -> None:
    (tmp_path / "summary.json").write_text(fixture().model_dump_json())
    actual = render_report(tmp_path)
    assert actual == (Path(__file__).parent / "fixtures" / "experiment-report.md").read_text()
    assert "3 [1, 9]; 8/10 defined" in actual
    assert "3/8; 0.375 [95% Wilson: 0.14, 0.69]" in actual
    assert "0/0; null [95% Wilson: null, null]" in actual
    assert actual.count("— SYNTHETIC") == 7


def test_non_synthetic_report_and_contract_rejection(tmp_path: Path) -> None:
    summary = fixture().model_copy(update={"evidence": Evidence(synthetic=False, training_cutoff="2026-01-02")})
    path = tmp_path / "summary.json"
    path.write_text(summary.model_dump_json())
    report = render_report(tmp_path)
    assert "SYNTHETIC" not in report
    assert report.count("CONDITIONAL MODEL OUTPUT") == 7
    assert "Training cutoff: 2026&#45;01&#45;02" in report
    path.write_text('{"schema_version":2}')
    with pytest.raises(ValueError, match=r"^unsupported summary\.json schema version$"):
        render_report(tmp_path)
    path.write_bytes(b" " * (96 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="exceeds 96 MiB"):
        render_report(tmp_path)


def test_limit_the_values_of_a_large_summary_but_not_of_one_a_released_version_wrote(tmp_path: Path) -> None:
    path, dense = tmp_path / "summary.json", b",[{" * 2_000_000
    path.write_bytes(dense.ljust(16 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="exceeds 6000000 values"):
        render_report(tmp_path)
    path.write_bytes(dense.ljust(16 * 1024 * 1024))
    with pytest.raises(ValueError, match="Invalid JSON"):
        render_report(tmp_path)


@pytest.mark.parametrize("successes,trials", [(-1, 3), (4, 3), (0, -1)])
def test_invalid_binomial_counts(successes: int, trials: int) -> None:
    with pytest.raises(ValueError):
        wilson(successes, trials)


def test_escape_all_markdown_syntax() -> None:
    controls = "\\`*_{}[]<>()#+-.!|&\"'\n\r\t\x00\x1f\x7f"
    assert markdown(controls) == "".join(f"&#{ord(c)};" for c in controls)
    assert markdown("word 012 @é") == "word 012 @é"


def test_report_says_when_a_bundle_with_assumption_sets_did_not_save_overrides(tmp_path: Path) -> None:
    data = fixture().model_dump(mode="json") | {"limitations": ["model_review_effort_replaced"]}
    for overrides, shown in ((None, True), ([], False)):
        (tmp_path / "summary.json").write_text(json.dumps(data | {"origin_assumptions": overrides}))
        assert ("Overrides by origin: not&#95;recorded." in render_report(tmp_path)) is shown


@pytest.mark.parametrize(
    "entries,message",
    [
        ([{"effort_factor": -2}], "greater than 0"),
        ([{"effort_factor": float("nan")}], "finite number"),
        ([{"first_change_probability": 7}], "less than or equal to 1"),
        ([{}], "must change a value"),
        ([{"effort_factor": 2}, {"effort_factor": 3}], "one entry per simulated set and origin"),
        ([{"effort_factor": 2, "assumption": "gone"}], "one entry per simulated set and origin"),
    ],
)
def test_reject_inconsistent_saved_overrides(entries: list[dict[str, object]], message: str) -> None:
    saved = [{"assumption": "low", "origin": "ai", **entry} for entry in entries]
    data = fixture().model_dump(mode="json")
    with pytest.raises(ValidationError, match=message):
        Summary.model_validate(data | {"origin_assumptions": saved})


def test_reproduction_requires_manual_reconstruction(tmp_path: Path) -> None:
    (tmp_path / "summary.json").write_text(fixture().model_dump_json())
    assert "Reconstruct an Experiment manually" in render_report(tmp_path)


@pytest.mark.parametrize("field,value", [("requested_replications", -5), ("requested_replications", 0)])
def test_reject_invalid_requested_count(tmp_path: Path, field: str, value: int) -> None:
    data = fixture().model_dump(mode="json")
    data[field] = value
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=r"^invalid summary\.json"):
        render_report(tmp_path)


@pytest.mark.parametrize(
    "field,value",
    [
        ("successes", 9),
        ("trials", -2),
        ("low", -0.1),
        ("high", 1.1),
        ("low", 0.7),
        ("estimate", {"value": 0.9, "reason": None}),
    ],
)
def test_reject_invalid_saved_probability(field: str, value: object) -> None:
    data = {"successes": 3, "trials": 8, "estimate": {"value": 0.375}, "low": 0.14, "high": 0.69}
    data[field] = value
    with pytest.raises(ValidationError):
        Probability.model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("low", 0.0),
        ("high", 1.0),
        ("estimate", {"value": 0.0, "reason": None}),
        ("estimate", {"value": None, "reason": "engine_truncated"}),
    ],
)
def test_reject_defined_zero_trial_probability(field: str, value: object) -> None:
    data = {
        "successes": 0,
        "trials": 0,
        "estimate": {"value": None, "reason": "no_defined_replications"},
        "low": None,
        "high": None,
    }
    Probability.model_validate(data)
    data[field] = value
    with pytest.raises(ValidationError, match="zero trials require undefined probability and bounds"):
        Probability.model_validate(data)


@pytest.mark.parametrize(
    "defined,field,value,message",
    [
        (False, "median", {"value": 3}, "undefined summary requires null values and reasons"),
        (False, "low", {"value": None, "reason": "engine_truncated"}, "undefined summary requires null values"),
        (True, "high", {"value": 9, "reason": "no_defined_replications"}, "invalid summary quantiles"),
    ],
)
def test_reject_inconsistent_summary_null_reasons(
    tmp_path: Path, defined: bool, field: str, value: object, message: str
) -> None:
    data = fixture().model_dump(mode="json")
    Summary.model_validate(data)
    summary = data["rows"][0]["summary"] if defined else data["comparisons"][0]["absolute"]
    summary[field] = value
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=message):
        render_report(tmp_path)


@pytest.mark.parametrize(
    "field,value",
    [
        ("defined", -1),
        ("excluded", 9),
        ("total", 11),
        ("median", {"value": None}),
        ("low", {"value": 12}),
        ("high", {"value": float("inf")}),
    ],
)
def test_reject_invalid_saved_summary(tmp_path: Path, field: str, value: object) -> None:
    data = fixture().model_dump(mode="json")
    data["rows"][0]["summary"][field] = value
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=r"^invalid summary\.json"):
        render_report(tmp_path)


def test_report_exposes_truncation_counts_and_disables_ranking(tmp_path: Path) -> None:
    (tmp_path / "summary.json").write_text(fixture().model_dump_json())
    report = render_report(tmp_path)
    assert "| Assumption | Scenario | Requested | Usable | Engine-truncated |" in report
    assert "| low | load | 10 | 8 | 2 |" in report
    assert "Policy ranking disabled: 2 of 20 runs engine-truncated" in report
    assert report.index("| low | load | 10 | 8 | 2 |") < report.index("## Scenario comparison")


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda d: d["replication_counts"][1].update(usable=9), "usable and engine-truncated counts must sum"),
        (lambda d: d["replication_counts"][1].update(requested=12, usable=10), "requested replications"),
        (lambda d: d["replication_counts"][1].update(usable=7, engine_truncated=3), "exceed usable replications"),
        (lambda d: d["replication_counts"].pop(0), "missing replication counts"),
        (lambda d: d["replication_counts"].pop(1), "missing replication counts"),
        (lambda d: d["replication_counts"].append(d["replication_counts"][0]), "duplicate replication counts"),
        (lambda d: d.update(comparison_incomplete=False), "engine truncation requires an incomplete comparison"),
        (lambda d: d["replication_counts"][1].update(usable=-1, engine_truncated=11), r"^invalid summary\.json$"),
    ],
)
def test_reject_inconsistent_saved_replication_counts(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], object], message: str
) -> None:
    data = fixture().model_dump(mode="json")
    mutate(data)
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=message):
        render_report(tmp_path)


def test_reject_paired_defined_beyond_usable_baseline(tmp_path: Path) -> None:
    data = fixture().model_dump(mode="json")
    defined = MetricSummary(10, 10, 0, Metric(0), Metric(0), Metric(0))
    data["comparisons"][0].update(
        absolute=TypeAdapter(MetricSummary).dump_python(defined),
        more_merges=wilson(0, 10).model_dump(mode="json"),
    )
    data["replication_counts"][1].update(usable=10, engine_truncated=0)
    data["replication_counts"][0].update(usable=9, engine_truncated=1)
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="exceed usable replications"):
        render_report(tmp_path)


@pytest.mark.parametrize("paired", [False, True])
def test_reject_probability_denominator_mismatch(tmp_path: Path, paired: bool) -> None:
    data = fixture().model_dump(mode="json")
    if paired:
        data["comparisons"][0]["more_merges"] = wilson(3, 8).model_dump(mode="json")
    else:
        data["rows"][1]["event_probability"] = wilson(30, 80).model_dump(mode="json")
    (tmp_path / "summary.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="probability trials"):
        render_report(tmp_path)


def test_report_shows_review_clocks_with_samples_counts_and_missing_measures(tmp_path: Path) -> None:
    counts = {"first_decisions": 7, "reviewed_merges": 4, "unreviewed_merges": 2, "abandonments": 1, "wip_end": 6}
    clocks = {
        "first review start to merge": ("first_review_to_merge", 11),
        "initial verification": ("initial_verification", 12),
        "repeat queue waits": ("repeat_queue_wait", 13),
        "active review": ("active_review", 14),
        "author response": ("author_response", 15),
    }
    medians = {f"{name}_median": value for name, value in clocks.values()}
    split = MetricSummary(10, 5, 5, Metric(30), Metric(20), Metric(50))
    summary = fixture()
    rows = [
        SummaryRow(
            assumption="low",
            scenario="load",
            metric=f"all_work.{name}",
            summary=MetricSummary(10, 8, 2, Metric(value), Metric(value), Metric(value)),
            undefined_reasons={"engine_truncated": 2},
        )
        for name, value in {**counts, **medians}.items()
    ] + [
        SummaryRow(
            assumption="low",
            scenario="load",
            metric=f"all_work.ready_to_first_review_{name}",
            summary=split,
            undefined_reasons={"engine_truncated": 2, "no_reviewed_merges": 3},
        )
        for name in ("median", "p95")
    ]
    (tmp_path / "summary.json").write_text(
        summary.model_copy(update={"rows": [*summary.rows, *rows]}).model_dump_json()
    )
    report = render_report(tmp_path).replace("&#95;", "_")
    assert (
        "| low | load | all_work | Reviewed merges: ready to first review start | 30 [20, 50] | 30 [20, 50] "
        "| 4 [4, 4] | 5 of 10 (engine_truncated: 2, no_reviewed_merges: 3) |"
    ) in report
    # Every measure the saved file lacks says so, and is neither zero nor left out.
    missing = "null (not_recorded)"
    assert (
        f"| low | load | all_work | First reviews: ready to decision | {missing} | {missing} | 7 [7, 7] "
        "| 10 of 10 (not_recorded: 10) |"
    ) in report
    assert f"| low | load | all_work | 4 [4, 4] | 2 [2, 2] | 1 [1, 1] | 6 [6, 6] | {missing} |" in report
    assert f"| low | load | new_ready | Reviewed merges: author response | {missing} |" in report
    for label, (_, value) in clocks.items():
        assert f"| low | load | all_work | Reviewed merges: {label} | {value} [{value}, {value}] |" in report
    assert "all_work&#46;ready_to_first_review" not in report  # not repeated in the table of other metrics


@pytest.mark.parametrize(
    "defined,reasons,cell",
    [
        # Two of the ten runs are truncated, which the first section of the report counts.
        (8, {"engine_truncated": 2}, "5 [5, 5]"),
        (8, {}, "5 [5, 5]"),
        (
            7,
            {"engine_truncated": 2, "exceeds_number_range": 1},
            "5 [5, 5]; undefined in 3 of 10 (engine_truncated: 2, exceeds_number_range: 1)",
        ),
        # Older files give no reasons.
        (7, {}, "5 [5, 5]; undefined in 3 of 10 (not_recorded: 3)"),
        (
            0,
            {"no_declared_review_capacity": 10},
            "null [null, null]; undefined in 10 of 10 (no_declared_review_capacity: 10)",
        ),
    ],
)
def test_reviewer_service_says_when_a_usable_run_has_no_value(
    tmp_path: Path, defined: int, reasons: dict[str, int], cell: str
) -> None:
    value = Metric(5) if defined else Metric(None, "no_defined_replications")
    row = SummaryRow(
        assumption="low",
        scenario="load",
        metric="review_service.demanded_seconds",
        summary=MetricSummary(10, defined, 10 - defined, value, value, value),
        undefined_reasons=reasons,
    )
    summary = fixture()
    (tmp_path / "summary.json").write_text(summary.model_copy(update={"rows": [*summary.rows, row]}).model_dump_json())
    missing = "null (not_recorded)"
    before, after = f"{missing} | {missing} | {missing}", f"{missing} | {missing}"
    assert f"| low | load | {before} | {cell} | {after} |" in html.unescape(render_report(tmp_path))


def compared(medians: dict[str, dict[str, float | None]]) -> Summary:
    """Return a saved summary with these median paired deltas per scenario and assumption set."""

    def stats(value: float | None) -> MetricSummary:
        if value is None:
            return MetricSummary(10, 0, 10, *(Metric(None, "no_defined_replications") for _ in range(3)))
        return MetricSummary(10, 10, 0, Metric(value), Metric(value - 1), Metric(value + 1))

    sets = sorted({name for values in medians.values() for name in values})
    return Summary(
        evidence=Evidence(synthetic=True, training_cutoff=None),
        requested_replications=10,
        comparison_incomplete=False,
        limitations=[],
        replication_counts=[
            ReplicationCount(assumption=name, scenario=scenario, requested=10, usable=10, engine_truncated=0)
            for name in sets
            for scenario in sorted({"baseline", *medians})
        ],
        rows=[],
        comparisons=[
            Comparison(
                assumption=name,
                scenario=scenario,
                absolute=stats(value),
                relative=stats(None),
                more_merges=wilson(0, 0 if value is None else 10),
            )
            for scenario, values in medians.items()
            for name, value in values.items()
        ],
    )


def test_report_names_reversals_between_assumption_sets(tmp_path: Path) -> None:
    path = tmp_path / "summary.json"
    path.write_text(
        compared(
            {
                "flips": {"high": -1, "low": 1, "mid": 0, "worst": None},
                "ties": {"high": 0, "low": 3},
                "steady": {"high": 1, "low": 3},
            }
        ).model_dump_json()
    )
    report = render_report(tmp_path)
    merges = "all&#95;work&#46;merges (count)"
    assert (
        f"| flips vs. baseline | {merges} | more merges: low | fewer merges: high | mid | worst (0 of 10 pairs) |"
    ) in report
    assert f"| ties vs. baseline | {merges} | more merges: low | - | high | - |" in report
    assert f"Reversal: flips vs. baseline, {merges}: more merges under low and fewer merges under high." in report
    assert report.count("Reversal: ") == 1
    assert "Truncated runs are missing" not in report

    steady = compared({"steady": {"high": 1, "low": 3}})
    settings = MergeQueueSettings(
        scenario="steady", isolation="bisect", max_group_size=2, max_concurrent_builds=1, build_durations_vary=False
    )
    path.write_text(steady.model_copy(update={"merge_queues": [settings]}).model_dump_json())
    directions = render_report(tmp_path).split("### Direction across assumption sets")[1].split("\n## ")[0]
    assert "Trunk breakage is not modeled" in directions

    path.write_text(steady.model_dump_json())
    assert "No measure in this table is higher under one set and lower under another." in render_report(tmp_path)

    # A comparison can also be incomplete because of deployments, which leaves no merge out.
    path.write_text(steady.model_copy(update={"comparison_incomplete": True}).model_dump_json())
    assert "Truncated runs are missing" not in render_report(tmp_path)
    truncated = compared({"steady": {"high": None, "low": 3}}).model_dump(mode="json")
    truncated["comparison_incomplete"] = True
    truncated["replication_counts"][1].update(usable=0, engine_truncated=10)
    path.write_text(json.dumps(truncated))
    assert "Truncated runs are missing, so a direction can rest on few pairs" in render_report(tmp_path)

    path.write_text(compared({"baseline": {"high": 0, "low": 0}}).model_dump_json())
    assert "Direction across assumption sets" not in render_report(tmp_path)


def test_directions_group_declared_comparisons_by_both_scenarios(tmp_path: Path) -> None:
    data = compared({"load": {"high": -1, "low": 1}, "queue": {"high": 2, "low": 2}}).model_dump(mode="json")
    data["limitations"] = ["only_declared_comparisons"]
    for pair in data["comparisons"]:
        if pair["scenario"] == "load":
            pair["compared_with"] = {"assumption": pair["assumption"], "scenario": "queue"}
    # A comparison across sets has no direction within one set.
    data["comparisons"][3]["compared_with"] = {"assumption": "high", "scenario": "baseline"}
    (tmp_path / "summary.json").write_text(json.dumps(data))
    report = render_report(tmp_path)
    assert (
        "| load vs. queue | all&#95;work&#46;merges (count) | more merges: low | fewer merges: high | - | - |" in report
    )
    assert "Reversal: load vs. queue, " in report
    directions = report.split("### Direction across assumption sets")[1].split("\n## ")[0]
    assert "| queue" not in directions


def test_directions_match_comparisons_declared_in_opposite_order(tmp_path: Path) -> None:
    def report(medians: dict[str, dict[str, float | None]]) -> str:
        data = compared(medians).model_dump(mode="json")
        data["limitations"] = ["only_declared_comparisons"]
        for pair in data["comparisons"]:
            other = "queue" if pair["scenario"] == "load" else "load"
            pair["compared_with"] = {"assumption": pair["assumption"], "scenario": other}
        (tmp_path / "summary.json").write_text(json.dumps(data))
        return render_report(tmp_path)

    # The low set declares both orders, which is still one direction.
    mirrored = report({"load": {"low": 1}, "queue": {"high": 1, "low": -1}})
    assert (
        "| load vs. queue | all&#95;work&#46;merges (count) | more merges: low | fewer merges: high | - | - |"
        in mirrored
    )
    assert "Reversal: load vs. queue, " in mirrored
    assert "the other way round counts with its sign reversed" in mirrored
    assert "Direction across assumption sets" not in report({"load": {"low": 1}, "queue": {"low": -1}})
    # One set alone declares load vs. queue, both ways; the table shows only the pair that two sets share.
    unshared = report({"load": {"low": 1}, "queue": {"low": -1}, "steady": {"high": 1, "low": 1}})
    assert "| steady vs. load | all&#95;work&#46;merges (count) | more merges: high, low | - | - | - |" in unshared
    assert "sign reversed" not in unshared and "load vs. queue | " not in unshared.split("### Direction across")[1]
    assert "No measure in this table is higher under one set and lower under another." in unshared


def test_each_measure_of_pull_requests_has_its_own_direction(tmp_path: Path) -> None:
    def saved(value: float | None, lost: int = 0) -> dict[str, Any]:
        defined = 0 if value is None else 10 - lost
        shown = Metric(value) if defined else Metric(None, "no_defined_replications")
        stats = MetricSummary(10, defined, 10 - defined, *[shown] * 3)
        return dict(TypeAdapter(MetricSummary).dump_python(stats, mode="json"))

    wip, length, first = "all_work.wip_end", "all_work.queue_time_average", "all_work.first_review_median"
    merge, checks = "all_work.ready_to_merge_median", "all_work.verification_attempts_per_merge"
    queued, builds = "merge_queue.enqueue_to_merge_median", "merge_queue.builds_per_merge"
    data = compared({"load": {"high": 1, "low": 2}}).model_dump(mode="json")
    high, low = data["comparisons"]
    everything = dict.fromkeys(COMPARED_MEASURES, saved(1))
    high["other_measures"] = everything | {wip: saved(-3), first: saved(None), length: saved(0), merge: saved(-9)}
    high["other_measures"][checks] = saved(-1, lost=4)
    high["undefined_reasons"] = {checks: {"engine_truncated": 3, "no_merges": 1}}
    low["other_measures"] = everything | {length: saved(-1), "all_work.arrivals": saved(-1)}

    def directions() -> str:
        (tmp_path / "summary.json").write_text(json.dumps(data))
        report = html.unescape(render_report(tmp_path))
        return report.split("### Direction across assumption sets\n")[1].split("\n## ")[0]

    text = directions()
    assert "\n\n| Scenarios | Measure | Higher | Lower | Median unchanged | Undefined |\n| --- |" in text
    # Merges keep their direction while other measures reverse.
    assert "| load vs. baseline | all_work.merges (count) | more merges: high, low | - | - | - |" in text
    assert f"| {wip} (count) | more open work: low | less open work: high | - | - |" in text
    assert (
        f"Reversal: load vs. baseline, {wip} (count): more open work under low and less open work under high." in text
    )
    assert f"| {merge} (seconds) | longer time to merge: low | shorter time to merge: high | - | - |" in text
    some = "high (6 of 10 pairs, 3 lost to a limit)"
    assert f"| {checks} (count) | more checks: low | fewer checks: {some} | - | - |" in text
    # Neither an undefined nor an unchanged median is a reversal.
    assert f"| {first} (seconds) | longer wait: low | - | - | high (0 of 10 pairs) |" in text
    assert f"| {length} (count) | - | shorter review queue: low | high | - |" in text
    assert text.count("Reversal: ") == 3
    # No row for an input, for the use of declared duty, for a copy of another row or for a queue that no run has.
    assert text.count("| load vs. baseline |") == 6
    assert "not_recorded" not in text and "summary.json has the paired deltas and the reasons" in text
    assert "**Higher does not mean better**, and nothing here adds the measures up." in text
    assert "group builds" not in text
    # A report of declared comparisons shows these deltas itself.
    data["limitations"] = ["only_declared_comparisons"]
    assert "The comparisons above have the paired deltas and the reasons" in directions()
    data["limitations"] = []

    # Both runs need a merge queue to have its measures.
    queue = {"isolation": "bisect", "max_group_size": 2, "max_concurrent_builds": 1, "build_durations_vary": False}
    data["merge_queues"] = [queue | {"scenario": "load"}]
    assert not any(f"| {name} " in directions() for name in (queued, builds))
    data["merge_queues"].append(queue | {"scenario": "baseline"})
    text = directions()
    assert f"| {queued} (seconds) | longer time in the merge queue: high, low | - | - | - |" in text
    assert f"| {builds} (count) | more builds: high, low | - | - | - |" in text
    assert "Checks leave out the group builds of a merge queue." in text
    data["merge_queues"] = []

    # A bundle without some or all of these deltas says so, and shows no direction for them.
    for pair in (high, low):
        del pair["other_measures"][wip]
    text = directions()
    assert f"| {wip} " not in text and f"no paired deltas of {wip} (not_recorded)" in text
    for pair in (high, low):
        pair |= {"other_measures": {}, "undefined_reasons": {}}
    text = directions()
    assert text.count("| load vs. baseline |") == 1 and "summary.json has" not in text
    assert f"no paired deltas of {', '.join((wip, length, first, merge, checks))} (not_recorded)" in text


def test_a_reversal_of_pull_requests_names_the_inputs_that_differ(tmp_path: Path) -> None:
    (tmp_path / "summary.json").write_text(compared({"load": {"high": -1, "low": 1}}).model_dump_json())
    repeat = {"origin": "ai", "effort_factor": 1, "repeat_change_probability": 0}

    def named(high: dict[str, Any], low: dict[str, Any]) -> str:
        """Name the inputs for two sets, given as delay, shared and AI change probability, and AI effort factor."""
        sets = [
            {
                "name": name,
                "coordination_seconds": item.get("delay", 0),
                "loops": {"first_change_probability": item.get("shared", 0.2), "repeat_change_probability": 0},
                "origin_overrides": [
                    repeat
                    | {"first_change_probability": item.get("ai", item.get("shared", 0.2))}
                    | {"effort_factor": item.get("factor", 1)}
                ]
                if item
                else [],  # the Python API saves only the origins that a set declares
            }
            for name, item in (("high", high), ("low", low))
        ]
        resolved = {"schema_version": 1, "experiment": {"scenarios": [], "assumptions": sets}}
        (tmp_path / "resolved-scenarios.json").write_text(json.dumps(resolved))
        report = html.unescape(render_report(tmp_path))
        return report.split("under high. ")[1].split(", before relying")[0]

    shared, own = "loops.first_change_probability", "origin_overrides.ai.first_change_probability"
    assert named({"delay": 60}, {}) == "Measure coordination_seconds, which differs between these sets"
    # An override counts whichever of the two sets declares it.
    factor = "Measure origin_overrides.ai.effort_factor, which differs between these sets"
    assert named({"factor": 2}, {}) == named({}, {"factor": 2}) == factor
    assert named({"ai": 0.5}, {}) == f"Measure {own}, which differs between these sets"
    # An origin that takes over the shared value, or has the same value in both sets, is not what differs.
    assert named({"shared": 0.4}, {}) == f"Measure {shared}, which differs between these sets"
    assert named({"ai": 0.5}, {"shared": 0.5}) == f"Measure {shared}, which differs between these sets"
    assert named({"ai": 0.5}, {"shared": 0.4}) == f"Measure {shared}, {own}, which differ between these sets"


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda pair: pair.update(compared_with={"assumption": "low", "scenario": "gone"}), "missing replication"),
        (lambda pair: pair["other_measures"].update({"all_work.typo": pair["absolute"]}), "unknown compared measure"),
        (lambda pair: pair.update(undefined_reasons={"all_work.merges": {"engine_truncated": 3}}), "undefined reasons"),
        (
            lambda pair: pair.update(merges_per_added_arrival=fixture().model_dump(mode="json")["rows"][0]["summary"]),
            "need a defined merge difference",
        ),
        (
            lambda pair: pair.update(
                merges_per_added_arrival=fixture().model_dump(mode="json")["rows"][0]["summary"],
                absolute=fixture().model_dump(mode="json")["rows"][0]["summary"],
            ),
            "need a defined arrival difference",
        ),
    ],
)
def test_reject_inconsistent_saved_comparison(mutate: Callable[[dict[str, Any]], object], message: str) -> None:
    data = fixture().model_dump(mode="json")
    mutate(data["comparisons"][0])
    with pytest.raises(ValidationError, match=message):
        Summary.model_validate(data)


@pytest.mark.parametrize("reasons", [{"engine_truncated": 3}, {"engine_truncated": 3, "no_merges": -1}])
def test_reject_row_reasons_that_do_not_account_for_undefined_runs(reasons: dict[str, int]) -> None:
    data = fixture().model_dump(mode="json")
    data["rows"][0]["undefined_reasons"] = {"engine_truncated": 2}
    Summary.model_validate(data)
    data["rows"][0]["undefined_reasons"] = reasons
    with pytest.raises(ValidationError, match="undefined reasons must account"):
        Summary.model_validate(data)


QUEUE = {
    "merge_queues": [
        {
            **{"scenario": "load", "isolation": "bisect", "max_group_size": 2, "max_concurrent_builds": 1},
            "build_durations_vary": False,
        }
    ]
}
LIMITS = {
    **{"smallest_batch_size": 2, "largest_batch_size": 3, "max_batch_size": 4, "cadence_seconds": 1234567},
    **{"smallest_batch_age_seconds": 0.5, "largest_batch_age_seconds": 7654321, "max_batch_age_seconds": 7654321},
}
POLICY = {
    **{"scenario": "load", "policy": "long_lived_pull_request", "gate": "direct_verification"},
    **{"review": "blocking_review", "packaging": LIMITS},
}


PIPELINE = {
    **{"trigger": "scheduled", "cadence_seconds": 1234567, "weekly_times": None, "timezone": None},
    **{"shortest_attempt_seconds": 0.5, "longest_attempt_seconds": 7654321, "fix_forward_seconds": 7654322},
    **{"increment_failure_probability": 0.1234567, "flake_probability": 0.7654321, "max_run_attempts": 3},
}


AGE_CURVE = {"curve_input": "branch_age_seconds", "curve_start": 0.5, "curve_end": 7654321}
FRICTION = {
    **{"flake_probability": {"smallest": 0.1234567, "largest": 0.1234567}, "max_attempts": 3},
    "conflict_probability": {"smallest": 0, "largest": 0.7654321, **AGE_CURVE, "fitted": True},
    "conflict_delay_seconds": {"smallest": 60, "largest": 7654322},
}
CURVE_USE = {"assumption": "low", "scenario": "load", "values": 9, "extrapolated": 4, "extrapolated_replications": 2}


INTEGRATION_COLUMNS = {
    "Open at the start": "integration.open_increments_start",
    "Ready in the window": "integration.ready_increments",
    "Integrated": "integration.integrated_increments",
    "Abandoned": "integration.abandoned_increments",
    "Open at the end": "integration.open_increments_end",
    "Ready to integration, median": "integration.ready_to_integration_median",
    "Ready to integration, p95": "integration.ready_to_integration_p95",
    "Integrated batches": "integration.integrated_batches",
    "Batch size, median": "integration.batch_size_median",
    "Batch size, p95": "integration.batch_size_p95",
    "Batch age, median": "integration.batch_age_median",
    "Batch age, p95": "integration.batch_age_p95",
    "Branch lifetime, median": "integration.branch_lifetime_median",
    "Branch lifetime, p95": "integration.branch_lifetime_p95",
    "Batches open at the end": "integration.open_batches_end",
    "Batches waiting, time average": "integration.blocking_review_queue_time_average",
    "Batches waiting, peak": "integration.blocking_review_queue_peak",
    "Blocking reviews completed": "integration.completed_blocking_reviews",
    "Reviews requesting changes": "integration.blocking_reviews_requesting_changes",
    "Duty": "review_service.duty_seconds",
    "Utilization": "all_work.review_utilization",
    "Demanded service": "review_service.demanded_seconds",
    "Consumed service": "review_service.consumed_seconds",
    "Service on repeat visits": "review_service.repeat_visit_seconds",
}


def batched(*policies: Mapping[str, object]) -> dict[str, Any]:
    """Return the fixture with a scenario that integrates batches, saved with these settings."""
    data = fixture().model_dump(mode="json")
    data["replication_counts"][1]["unit"] = "batch"
    return data | {"integration_policies": list(policies)}


@pytest.mark.parametrize(
    "heading,saved,columns",
    [
        pytest.param(
            "Merge queue",
            fixture().model_dump(mode="json") | QUEUE,
            {
                "Enqueue to merge, median": "merge_queue.enqueue_to_merge_median",
                "Enqueue to merge, p95": "merge_queue.enqueue_to_merge_p95",
                "Merged entries": "all_work.merges",
                "Enqueue to group start, median": "merge_queue.enqueue_to_start_median",
                "Enqueue to group start, p95": "merge_queue.enqueue_to_start_p95",
                "Entries whose group started": "merge_queue.started_entries",
                "Queue length, time average": "merge_queue.length_time_average",
                "Queue length, peak": "merge_queue.length_peak",
                "Build-concurrency utilization": "merge_queue.build_concurrency_utilization",
                "Entries left at the end": "merge_queue.censored_entries",
                "Builds": "merge_queue.builds",
                "New group": "merge_queue.new_group_builds",
                "Bisect": "merge_queue.bisect_builds",
                "Flaky retry": "merge_queue.flaky_retry_builds",
                "Member left": "merge_queue.member_left_builds",
                "Earlier ejection": "merge_queue.earlier_ejection_builds",
                "Builds per merge": "merge_queue.builds_per_merge",
                "Checks per merge": "all_work.verification_attempts_per_merge",
                "Groups started": "merge_queue.new_group_builds",
                "Group size, 5%": "merge_queue.group_size_p05",
                "Group size, median": "merge_queue.group_size_median",
                "Group size, 95%": "merge_queue.group_size_p95",
                "Merged": "all_work.merges",
                "Member failure": "merge_queue.member_failure_ejections",
                "Merge conflict": "merge_queue.merge_conflict_ejections",
                "Retries exhausted": "merge_queue.retry_exhausted_ejections",
                "Abandoned": "merge_queue.abandoned_ejections",
                "Superseded": "merge_queue.superseded_ejections",
            },
            id="merge queue",
        ),
        pytest.param(
            "Integration policies",
            batched(POLICY),
            INTEGRATION_COLUMNS,
            id="integration policies",
        ),
        pytest.param(
            "Integration policies",
            batched(POLICY | {"bypass": {"eligible_fraction": 0.5, "audit_fraction": 0}}),
            INTEGRATION_COLUMNS | {"Increments that bypassed review": "integration.bypassed_increments"},
            id="review bypass",
        ),
        pytest.param(
            "Review after integration",
            batched(POLICY | {"review": "continuous_post_integration_review"}),
            {
                "Review debt at the start": "post_integration_review.review_debt_start",
                "Items created": "post_integration_review.created_items",
                "Reviews completed": "post_integration_review.completed_items",
                "Review debt at the end": "post_integration_review.review_debt_end",
                "Unreviewed increments at the end": "post_integration_review.unreviewed_increments_end",
                "Debt age, median": "post_integration_review.review_debt_age_median",
                "Debt age, p95": "post_integration_review.review_debt_age_p95",
                "Reviews started": "post_integration_review.started_reviews",
                "Integration to review start, median": "post_integration_review.integration_to_review_start_median",
                "Integration to review start, p95": "post_integration_review.integration_to_review_start_p95",
                "Integration to completion, median": "post_integration_review.integration_to_review_completion_median",
                "Integration to completion, p95": "post_integration_review.integration_to_review_completion_p95",
                "Reviews with findings": "post_integration_review.reviews_with_findings",
                "Items waiting, time average": "post_integration_review.waiting_items_time_average",
                "Items waiting, peak": "post_integration_review.waiting_items_peak",
                "Duty": "review_service.duty_seconds",
                "Utilization": "all_work.review_utilization",
            },
            id="review after integration",
        ),
        pytest.param(
            "Deployment pipeline",
            batched(POLICY | {"pipeline": PIPELINE}),
            {
                "Replications at the deployment limit": "deployment_limit_reached",
                "Undeployed at the start": "pipeline.undeployed_increments_start",
                "Integrated": "integration.integrated_increments",
                "Deployed": "pipeline.deployed_increments",
                "Undeployed at the end": "pipeline.undeployed_increments_end",
                "Ready to deployment, median": "pipeline.ready_to_deployment_median",
                "Ready to deployment, p95": "pipeline.ready_to_deployment_p95",
                "Integration to deployment, median": "pipeline.integration_to_deployment_median",
                "Integration to deployment, p95": "pipeline.integration_to_deployment_p95",
                "Runs finished": "pipeline.finished_runs",
                "Failed for an increment": "pipeline.increment_failure_runs",
                "Failed with retries exhausted": "pipeline.retry_exhausted_runs",
                "Run failure rate": "pipeline.run_failure_rate",
                "Increments per successful run": "pipeline.increments_per_successful_run",
                "Attempts per deployed increment": "pipeline.attempts_per_deployed_increment",
                "Blocked time": "pipeline.blocked_seconds",
            },
            id="deployment pipeline",
        ),
        pytest.param(
            "Verification retries and conflicts",
            batched(POLICY | {"friction": FRICTION | {"conflict_probability": {"smallest": 0, "largest": 0}}}),
            {
                "Attempts finished": "friction.finished_attempts",
                "With a failing increment": "friction.failed_attempts",
                "Flaked and retried": "friction.flaky_retries",
                "Flaked with retries exhausted": "friction.exhausted_verifications",
                "Attempts in progress at the end": "friction.unfinished_attempts_end",
                "Attempts per integrated increment, mean": "friction.attempts_per_integrated_increment",
                "Conflicts": "friction.conflicts",
                "Integrated batches": "integration.integrated_batches",
                "Conflict delay, all batches": "friction.conflict_delay_seconds",
                "Conflict delay per integrated increment, mean": "friction.conflict_delay_per_integrated_increment",
                "Batches in a conflict delay at the end": "friction.conflict_delays_unfinished_end",
            },
            id="friction",
        ),
    ],
)
def test_report_shows_each_measure_under_its_label(
    tmp_path: Path, heading: str, saved: dict[str, Any], columns: dict[str, str]
) -> None:
    values = {metric: 100 + index for index, metric in enumerate(dict.fromkeys(columns.values()))}
    rows = [
        SummaryRow(
            assumption="low",
            scenario="load",
            metric=metric,
            summary=MetricSummary(10, 8, 2, *[Metric(value)] * 3),
            # One reason for some of the runs, which must not hide the value of the others.
            undefined_reasons={"engine_truncated": 2},
        ).model_dump(mode="json")
        for metric, value in values.items()
        if metric != "deployment_limit_reached"
    ]
    (tmp_path / "summary.json").write_text(json.dumps(saved | {"rows": rows}))
    section = render_report(tmp_path).split(f"### {heading}\n")[1].split("\n## ")[0].splitlines()
    shown: dict[str, str] = {}
    for header, row in zip(section, section[2:], strict=False):
        if header.startswith("| Assumption |"):
            shown |= dict(zip(header.split(" | ")[2:], row.split(" | ")[2:], strict=True))
    assert {label.removesuffix(" |"): cell.split(" [")[0] for label, cell in shown.items()} == {
        # This one is not a row, and the fixture lacks it, as an older file does.
        label: "null (not&#95;recorded)" if metric == "deployment_limit_reached" else str(values[metric])
        for label, metric in columns.items()
    }


def mixed(
    policy: Mapping[str, object],
    *,
    unreviewed: float = 0,
    limitations: tuple[str, ...] = ("only_declared_comparisons",),
) -> dict[str, Any]:
    """Return a bundle in which `load` integrates batches and `more` merges pull requests, each against the baseline."""
    data = batched(policy)
    data["replication_counts"].append(data["replication_counts"][0] | {"scenario": "more"})
    pair = data["comparisons"][0] | {
        "compared_with": {"assumption": "low", "scenario": "baseline"},
        "other_measures": dict.fromkeys(COMPARED_MEASURES, data["comparisons"][0]["absolute"]),
    }
    merges = MetricSummary(10, 10, 0, Metric(0), Metric(0), Metric(unreviewed))
    row = SummaryRow(assumption="low", scenario="baseline", metric="all_work.unreviewed_merges", summary=merges)
    saved = row.model_dump(mode="json")
    return data | {
        "comparisons": [pair, pair | {"scenario": "more"}],
        "limitations": list(limitations),
        "rows": [*data["rows"], saved, saved | {"scenario": "more"}],
    }


BATCHES_ELSEWHERE = "Comparisons with a run that has an integration policy are left out"


@pytest.mark.parametrize(
    "saved,explained",
    [
        pytest.param(fixture().model_dump(mode="json"), 0, id="neither"),
        pytest.param(fixture().model_dump(mode="json") | QUEUE, 1, id="queue"),
        pytest.param(mixed(POLICY), 1, id="policy"),
        pytest.param(mixed(POLICY | {"gate": "merge_queue"}) | QUEUE, 1, id="both"),
    ],
)
def test_the_first_mention_of_trunk_breakage_explains_it(tmp_path: Path, saved: dict[str, Any], explained: int) -> None:
    (tmp_path / "summary.json").write_text(json.dumps(saved))
    before, *later = render_report(tmp_path).split("Trunk breakage means that ")
    assert len(later) == explained and "Trunk breakage" not in before
    assert all(text.count("Trunk breakage is not modeled") > 1 for text in later)


@pytest.mark.parametrize("limitations", [(), ("only_declared_comparisons",)])
def test_tables_of_pull_requests_leave_out_batches_and_say_where_they_are(
    tmp_path: Path, limitations: tuple[str, ...]
) -> None:
    settings = POLICY | {"friction": FRICTION | {"conflict_probability": {"smallest": 0, "largest": 0}}}
    # The only queue holds batches, and the first scenario has a pipeline.
    data = mixed(settings | {"gate": "merge_queue", "pipeline": PIPELINE}, limitations=limitations) | QUEUE
    (tmp_path / "summary.json").write_text(json.dumps(data))
    report = html.unescape(render_report(tmp_path))
    assert "The first tables cover pull requests" in report
    robustness = report.split("\n## Uncertainty and robustness")[1].split("\n## ")[0]
    merges, rest = robustness.split("\n### Comparisons with an integration policy\n")
    batches, backlog = rest.split("Backlog threshold exceedance")
    ratio = backlog.split("\n### Merge difference per added arrival\n")[1]
    for table in (merges, ratio):
        assert BATCHES_ELSEWHERE in table
        assert "| low | more |" in table and "| low | load |" not in table
    assert "Only the declared comparisons are shown" not in report
    assert "| low | load |" in batches and "| low | more |" not in batches
    assert "- low / load" not in backlog and "The next list leaves out runs with an integration policy" in batches
    for group in ("integration.", "friction.", "pipeline.", "merge_queue."):
        assert group not in merges
    # What only a queue of pull requests makes true.
    assert "before a pull request enters that queue" not in report
    assert "attempts are the checks outside the queue" not in report
    # What a batch does only without a queue.
    assert "With the gate direct_verification, an attempt without a failing increment can flake." in report
    assert "through the same checks" not in report


@pytest.mark.parametrize(
    "reasons,cell,delta",
    [
        ({"no_merges": 2}, "5 [5, 5]; 8/10 defined", "5 [5, 5]; 8/10 defined"),
        ({"no_merges": 10}, "no value (no_merges); 0/10 defined", "no value; 0/10 defined"),
        ({"no_merges": 7, "engine_truncated": 3}, *["null [null, null]; 0/10 defined"] * 2),
    ],
)
def test_only_a_value_that_every_run_lacks_for_one_reason_is_put_in_words(
    tmp_path: Path, reasons: dict[str, int], cell: str, delta: str
) -> None:
    data, missing = mixed(POLICY), sum(reasons.values())
    value = Metric(5) if missing < 10 else Metric(None, "no_defined_replications")
    stats, metric = MetricSummary(10, 10 - missing, missing, value, value, value), "all_work.merge_latency_median"
    row = SummaryRow(assumption="low", scenario="more", metric=metric, summary=stats, undefined_reasons=reasons)
    service = row.model_copy(update={"metric": "review_service.demanded_seconds"})
    data["rows"] += [service.model_dump(mode="json"), row.model_dump(mode="json")]
    pair, arrivals = data["comparisons"][1], "all_work.arrivals"
    measures = pair["other_measures"] | {arrivals: data["rows"][-1]["summary"]}
    data["comparisons"][1] = pair | {"other_measures": measures, "undefined_reasons": {arrivals: reasons}}
    (tmp_path / "summary.json").write_text(json.dumps(data))
    report = html.unescape(render_report(tmp_path))
    assert f"| low | more | {metric} | {cell} |" in report
    assert f"| low | more | {'null (not_recorded) | ' * 3}{cell.split(';')[0]}" in report
    assert f"| low | more | low / baseline | all_work.arrivals (count) | {delta} | " in report
    assert f"| low | more | low / baseline | no value; 0/10 defined | {delta} | null (not_recorded) | " in report


@pytest.mark.parametrize("limitations", [(), ("only_declared_comparisons",)])
@pytest.mark.parametrize(
    "truncated,relative,reasons",
    [
        (0, "no value; 0/10 defined", "relative delta: zero_baseline: 10"),
        # The relative delta then lacks its value for two reasons.
        (2, "null [null, null]; 0/10 defined", "engine_truncated: 2, relative delta: zero_baseline: 8"),
    ],
)
def test_a_baseline_without_merges_gives_the_reason_beside_each_missing_value(
    tmp_path: Path, limitations: tuple[str, ...], truncated: int, relative: str, reasons: str
) -> None:
    data, defined = mixed(POLICY, limitations=limitations), 10 - truncated
    lacking = MetricSummary(10, 0, 10, *[Metric(None, "no_defined_replications")] * 3)
    clock = SummaryRow(
        assumption="low",
        scenario="more",
        metric="all_work.ready_to_merge_median",
        summary=lacking,
        undefined_reasons={"no_merges": 10},
    ).model_dump(mode="json")
    data["rows"].append(clock)
    pair = Comparison(
        assumption="low",
        scenario="more",
        absolute=MetricSummary(10, defined, truncated, *[Metric(0)] * 3),
        relative=lacking,
        more_merges=Probability(successes=0, trials=defined, estimate=Metric(0), low=0, high=0.3),
        undefined_reasons={"all_work.merges": {"engine_truncated": truncated}} if truncated else {},
    )
    data["comparisons"][1] = pair.model_dump(mode="json")
    (tmp_path / "summary.json").write_text(json.dumps(data))
    report = html.unescape(render_report(tmp_path))
    assert "the cell says no value, which is not a zero" in report
    lines = report.splitlines()
    at = next(index for index, line in enumerate(lines) if f"| 0/{defined}; 0 [95% Wilson" in line)
    header, rule, merges = lines[at - 2 : at + 1]
    assert header.endswith("| Undefined pairs |") and header.count("|") == rule.count("|") == merges.count("|")
    assert f"| 0 [0, 0]; {defined}/10 defined | {relative} |" in merges and merges.endswith(f"| {reasons} |")
    assert "| low | more | all_work | All merges: ready to merge | no value (no_merges) |" in report


def test_a_report_without_batch_comparisons_leaves_none_out(tmp_path: Path) -> None:
    data = mixed(POLICY)
    (tmp_path / "summary.json").write_text(json.dumps(data | {"comparisons": data["comparisons"][1:]}))
    report = render_report(tmp_path)
    assert BATCHES_ELSEWHERE not in report and "Only the declared comparisons are shown" in report
    # No reason stands beside a value that is defined, or for a relative delta that lacks nothing more.
    assert "baseline: 0" not in html.unescape(report)


def test_comparisons_say_which_rules_favor_batches_and_queues(tmp_path: Path) -> None:
    def compared_with(policy: dict[str, Any], other: dict[str, Any] | None = None, unreviewed: float = 0) -> str:
        data = mixed(policy, unreviewed=unreviewed)
        data["comparisons"].pop()
        policies = [policy]
        if other is not None:
            data["replication_counts"][2]["unit"] = "batch"
            data["comparisons"][0]["compared_with"]["scenario"] = "more"
            policies.append(other | {"scenario": "more"})
        queues = [
            QUEUE["merge_queues"][0] | {"scenario": p["scenario"]} for p in policies if p["gate"] == "merge_queue"
        ]
        data |= {"integration_policies": policies, "merge_queues": queues}
        (tmp_path / "summary.json").write_text(json.dumps(data))
        report = html.unescape(render_report(tmp_path))
        return report.split("### Comparisons with an integration policy\n")[1].split("Backlog threshold")[0]

    kept, verified = "A batch keeps a passed verification", "do not mean fewer failures"
    unreviewed = "In low / baseline, pull requests also merge without a review"
    direct: dict[str, Any] = POLICY | {"friction": FRICTION | {"conflict_probability": {"smallest": 0, "largest": 0}}}
    queued = direct | {"gate": "merge_queue"}
    after = {"review": "continuous_post_integration_review"}
    # A pull request draws its verification again; another batch does not.
    assert kept in compared_with(POLICY) and kept not in compared_with(POLICY, POLICY)
    # Without friction, a queue or a second assumption set, nothing explains them.
    plain = compared_with(POLICY, POLICY)
    for absent in ("Attempts per integrated", "Queue times", "A comparison between assumption sets", "friction."):
        assert absent not in plain
    # A blocking review can request changes, which only a run without a queue verifies again at once.
    assert verified in compared_with(queued, direct) and verified in compared_with(direct, queued)
    assert verified in compared_with(queued)
    assert verified not in compared_with(queued, direct | after)
    # A conflict also verifies a batch again, whenever its review comes.
    conflicts = {"friction": FRICTION | {"conflict_probability": {"smallest": 0, "largest": 0.5}}}
    assert verified in compared_with(queued, direct | after | conflicts)
    assert verified not in compared_with(direct, direct) and verified not in compared_with(queued, queued)
    assert verified not in compared_with(POLICY | {"gate": "merge_queue"}, POLICY)  # no attempts are shown
    # The pull requests of the other run can lack a review, although every batch has one.
    assert unreviewed in compared_with(POLICY, unreviewed=2) and unreviewed not in compared_with(POLICY)


def test_report_names_the_extrapolated_run_on_either_side(tmp_path: Path) -> None:
    data = mixed(POLICY | {"friction": FRICTION}) | {"curve_uses": [CURVE_USE]}
    pair = data["comparisons"][0]
    pair |= {"scenario": "baseline", "compared_with": {"assumption": "low", "scenario": "load"}}
    (tmp_path / "summary.json").write_text(json.dumps(data | {"comparisons": [pair]}))
    compared = render_report(tmp_path).split("### Comparisons with an integration policy\n")[1]
    assert "friction curve: low / load (4 of 9 values)." in compared


def at_deployment_limit(reached: int | None) -> dict[str, Any]:
    """Return a bundle in which this many of the 8 usable runs of `load` reached the deployment limit."""
    data = mixed(POLICY | {"pipeline": PIPELINE})
    data["replication_counts"][0]["deployment_limit_reached"] = None if reached is None else 0
    data["replication_counts"][1]["deployment_limit_reached"] = reached
    defined, reasons = (
        8 - (reached or 0),
        {"engine_truncated": 2} | ({"deployment_limit_reached": reached} if reached else {}),
    )
    value = Metric(5) if defined else Metric(None, "no_defined_replications")
    row = SummaryRow(
        assumption="low",
        scenario="load",
        metric="pipeline.deployed_increments",
        summary=MetricSummary(10, defined, 10 - defined, value, value, value),
        undefined_reasons=reasons,
    )
    data["rows"].append(row.model_dump(mode="json"))
    return data


def test_report_says_how_many_runs_the_deployment_values_leave_out(tmp_path: Path) -> None:
    def sections(reached: int | None) -> tuple[str, str, str]:
        (tmp_path / "summary.json").write_text(json.dumps(at_deployment_limit(reached)))
        report = html.unescape(render_report(tmp_path))
        pipeline = report.split("### Deployment pipeline\n")[1].split("\n## ")[0]
        compared = report.split("### Comparisons with an integration policy\n")[1].split("Backlog threshold")[0]
        return report.split("\n## Scenario comparison")[0], pipeline, compared

    better, nothing = (
        "Some deployment values below can look better than they are.**",
        "Some runs have no deployment values",
    )
    favor, balance = "these deltas can favor either run", "In every run that has these values, undeployed at the start"
    left_out, whole = "Deployment deltas leave out every pair", "It has no result at all, not even for its integration."
    counts, pipeline, compared = sections(3)
    ranking = "2 of 30 runs engine-truncated and 3 of 30 runs at the deployment limit, which marks the whole"
    assert ranking in counts and "A run at the deployment limit is usable, but has no deployment measures" in counts
    header, rule, *_, load, _ = counts.split("zero.")[1].split("\n\n")[1].splitlines()
    assert header == "| Assumption | Scenario | Requested | Usable | Engine-truncated | At the deployment limit |"
    assert rule == "| --- " * 6 + "|" and load == "| low | load | 10 | 8 | 2 | 3 of 8 |"
    # The note comes before the first value, and each table repeats the count.
    before, *tables = pipeline.split("| Assumption | Scenario | Replications at the deployment limit |")
    assert better in before and "for one increment: low / load (3 of 8)." in before and nothing not in before
    assert len(tables) == 2 and all("| low | load | 3 of 8 |" in table for table in tables)
    # Replications with more work reach the limit more often, so some values can err the other way.
    assert "counts of deployed increments can look lower" in before and balance in before
    # The fixture has no defined deployment delta, so there is nothing that could favor a run.
    assert left_out in compared and "low / load (3 of 8)" in compared and favor not in compared
    assert whole not in pipeline
    data = at_deployment_limit(3)
    stats = MetricSummary(10, 5, 5, *[Metric(1)] * 3)
    data["comparisons"][0]["other_measures"] |= {
        "pipeline.blocked_seconds": TypeAdapter(MetricSummary).dump_python(stats, mode="json")
    }
    (tmp_path / "summary.json").write_text(json.dumps(data))
    assert favor in render_report(tmp_path)

    counts, pipeline, compared = sections(8)
    assert nothing in pipeline and "low / load (8 of 8)" in pipeline and better not in pipeline
    assert left_out in compared

    for reached, cell in ((0, "0 of 8"), (None, "null (not_recorded)")):
        counts, pipeline, compared = sections(reached)
        assert "disabled: 2 of 30 runs engine-truncated, which" in counts and "deployment limit" not in counts
        assert better not in pipeline and nothing not in pipeline and left_out not in compared
        assert balance not in pipeline and "In every run, undeployed at the start" in pipeline
        assert pipeline.count(f"| low | load | {cell} |") == 2
        # Older files count such a run as engine-truncated, and that is still what they mean.
        assert (whole in pipeline) is (reached is None)
        assert ("The column Replications at the deployment limit counts" in pipeline) is (reached is not None)


def test_the_whole_trade_off_of_a_scenario_is_in_one_column(tmp_path: Path) -> None:
    measures = {
        "Ready to integration, median (s)": "integration.ready_to_integration_median",
        "Increments open at the end": "integration.open_increments_end",
        "Ready to deployment, median (s)": "pipeline.ready_to_deployment_median",
        "Integrated increments not in production at the end": "pipeline.undeployed_increments_end",
        "Run failure rate": "pipeline.run_failure_rate",
        "Time blocked by fix-forward (s)": "pipeline.blocked_seconds",
        "Unfinished reviews at the end": "post_integration_review.review_debt_end",
        "Unreviewed increments at the end": "post_integration_review.unreviewed_increments_end",
        "Debt age, median (s)": "post_integration_review.review_debt_age_median",
        "Increments that bypassed review": "integration.bypassed_increments",
        "Attempts per integrated increment, mean": "friction.attempts_per_integrated_increment",
        "Builds started": "merge_queue.builds",
        "Conflict delay per integrated increment, mean (s)": "friction.conflict_delay_per_integrated_increment",
    }
    limited, unrecorded = {"engine_truncated": 2, "deployment_limit_reached": 3}, "null (not_recorded)"

    def shown(*measured: str, bypass: dict[str, float] | None = None, unreviewed: int = 0) -> str:
        data = at_deployment_limit(3)
        data["integration_policies"][0] |= {"bypass": bypass}
        merges = MetricSummary(10, 10, 0, Metric(2 if unreviewed else 0), Metric(0), Metric(unreviewed))
        data["rows"][-2]["summary"] = TypeAdapter(MetricSummary).dump_python(merges, mode="json")
        # The pipeline row of the fixture is not one of these measures.
        for value, metric in enumerate(measures.values(), 100):
            if metric not in measured:
                continue
            reasons = limited if metric.startswith("pipeline.") else {"engine_truncated": 2}
            lost = sum(reasons.values())
            stats = MetricSummary(10, 10 - lost, lost, *[Metric(value)] * 3)
            row = SummaryRow(assumption="low", scenario="load", metric=metric, summary=stats, undefined_reasons=reasons)
            data["rows"].append(row.model_dump(mode="json"))
        (tmp_path / "summary.json").write_text(json.dumps(data))
        report = html.unescape(render_report(tmp_path))
        return report.split("### Trade-offs of each scenario\n")[1].split("\n## ")[0]

    table = shown(*measures.values(), bypass={"eligible_fraction": 0.5, "audit_fraction": 0}, unreviewed=3)
    assert "| Trade-off | Measure | baseline | load | more |\n| --- | --- | --- | --- | --- |\n" in table
    # A run that one limit leaves out is counted beside the value, and a measure that a run lacks is not a zero.
    for value, (label, metric) in enumerate(measures.items(), 100):
        lost = ("5 of 10 (deployment_limit_reached: 3, " if metric.startswith("pipeline.") else "2 of 10 (") + (
            "engine_truncated: 2)"
        )
        cell = f"{value} [{value}, {value}]; undefined in {lost}"
        # A merge without a review is what a pull-request run has in place of a bypassed increment.
        bypass = label == "Increments that bypassed review"
        baseline, more = ("0 [0, 0]", "2 [0, 3]") if bypass else (unrecorded, unrecorded)
        assert f"| {label} | {baseline} | {cell} | {more} |" in table
    assert "do not mean that it is absent" in table
    assert "No scenario has a value" not in table
    # What no scenario has is listed with its reason. Without a bypass, a queue or review after integration, nothing
    # explains them.
    plain = shown("merge_queue.builds")
    assert f"| Queue builds | Builds started | {unrecorded} | 111 [111, 111]" in plain and plain.count("\n| ") == 3
    assert "No scenario has a value for these measures:\n\n- Ready to integration, median (s): not_recorded\n" in plain
    for absent in ("bypassed review", "Builds started count every", "Rework after a post-integration finding"):
        assert absent not in plain
    # Pull requests can also merge without a review when no batch does.
    assert "| Increments that bypassed review | 0 [0, 0] | null (not_recorded) | 2 [0, 3] |" in shown(unreviewed=3)
    # A declared bypass that no run used is a zero worth showing.
    declared = shown(bypass={"eligible_fraction": 0.5, "audit_fraction": 0})
    assert "| Increments that bypassed review | 0 [0, 0] | null (not_recorded) | 0 [0, 0] |" in declared


def test_directions_of_batch_comparisons_say_what_they_rest_on_and_what_to_measure(tmp_path: Path) -> None:
    ready, attempts = "integration.ready_to_integration_median", "friction.attempts_per_integrated_increment"
    deployed, blocked = "pipeline.ready_to_deployment_median", "pipeline.blocked_seconds"
    delay = "friction.conflict_delay_per_integrated_increment"

    def stats(value: float, defined: int = 10) -> dict[str, Any]:
        shown = Metric(value) if defined else Metric(None, "no_defined_replications")
        saved = MetricSummary(10, defined, 10 - defined, *[shown] * 3)
        return dict(TypeAdapter(MetricSummary).dump_python(saved, mode="json"))

    data = compared({"load": {"high": None, "low": None}}).model_dump(mode="json")
    for count in data["replication_counts"]:
        count |= {"unit": "batch", "deployment_limit_reached": 0}
        if (count["assumption"], count["scenario"]) == ("high", "load"):
            count |= {"usable": 9, "engine_truncated": 1, "deployment_limit_reached": 6}
        elif count["scenario"] == "baseline":
            count["scenario"] = "more"
    # Seven pairs of the high set reached a limit, but only one of them before its integration was measured.
    high = {
        ready: stats(-5, 9),
        deployed: stats(-5, 3),
        attempts: stats(0, 9),
        blocked: stats(0, 0),
        delay: stats(-1, 9),
    }
    low = {ready: stats(4), deployed: stats(3), attempts: stats(2), blocked: stats(0, 0), delay: stats(1)}
    early = {"engine_truncated": 1}
    reasons = dict.fromkeys((ready, attempts, delay), early) | {deployed: early | {"deployment_limit_reached": 6}}
    reasons[blocked] = early | {"deployment_limit_reached": 6, "not_recorded": 3}
    for pair in data["comparisons"]:
        pair |= (
            {"other_measures": high, "undefined_reasons": reasons}
            if pair["assumption"] == "high"
            else {"other_measures": low, "undefined_reasons": {blocked: {"not_recorded": 10}}}
        ) | {"compared_with": {"assumption": pair["assumption"], "scenario": "more"}}
    # A comparison between two sets has no direction, and must not end the search for the others.
    across = data["comparisons"][0] | {"compared_with": {"assumption": "low", "scenario": "load"}}
    data["comparisons"].insert(0, across)
    load = POLICY | {
        "pipeline": PIPELINE,
        "friction": FRICTION | {"conflict_probability": {"smallest": 0.5, "largest": 0.5}},
    }
    data |= {"comparison_incomplete": True, "integration_policies": [load, load | {"scenario": "more"}]}

    def directions(loops: dict[str, float] | None) -> str:
        (tmp_path / "summary.json").write_text(json.dumps(data))
        resolved = tmp_path / "resolved-scenarios.json"
        resolved.unlink(missing_ok=True)
        if loops is not None:
            sets = [{"name": "low", "loops": dict.fromkeys(loops, 0)}, {"name": "high", "loops": loops}]
            resolved.write_text(json.dumps({"schema_version": 1, "experiment": {"scenarios": [], "assumptions": sets}}))
        report = html.unescape(render_report(tmp_path))
        return report.split("### Direction of comparisons with an integration policy\n")[1].split("\n## ")[0]

    text = directions({"verification_seconds": 9, "first_change_probability": 1, "max_review_visits": 5})
    full, some = "low (10 of 10 pairs)", "high (9 of 10 pairs, 1 lost to a limit)"
    few = "high (3 of 10 pairs, 7 lost to a limit)"
    assert f"| load vs. more | {ready} (seconds) | {full} | {some} | - | - |" in text
    assert f"| load vs. more | {deployed} (seconds) | {full} | {few} | - | - |" in text
    assert f"| load vs. more | {delay} (seconds) | {full} | {some} | - | - |" in text
    # An unchanged median is no reversal.
    assert f"| load vs. more | {attempts} (attempts) | {full} | - | {some} | - |" in text
    assert text.count("Reversal: ") == 3
    # A measure without a value does not disappear.
    lost = "high (0 of 10 pairs, 7 lost to a limit), low (0 of 10 pairs)"
    assert f"| load vs. more | {blocked} (seconds) | - | - | - | {lost} |" in text
    # A safety limit is not something to measure.
    named = "Measure loops.first_change_probability, loops.verification_seconds, which differ between these sets"
    assert f"{deployed} (seconds): higher under {full} and lower under {few}. {named}" in text
    assert "can point another way" in text and "**Higher does not mean better.**" in text
    assert "Trunk breakage is not modeled: a batch" in text
    assert "a reason to measure, not a ranking of policies" in text and "sign reversed" not in text
    # Without the file that has the inputs, the advice stays general.
    assert "Measure the inputs that differ between these sets, such as active review effort" in directions(None)
    limits = directions({"max_review_visits": 5})
    assert "These sets differ only in safety limits. Raise them" in limits and "Measure " not in limits.split("|")[-1]

    # The low set declares the pair the other way round, so its signs count reversed.
    data["comparisons"] = [
        pair
        if pair["assumption"] == "high"
        else pair | {"scenario": "more", "compared_with": {"assumption": "low", "scenario": "load"}}
        for pair in data["comparisons"]
    ]
    text = directions(None)
    assert f"| load vs. more | {ready} (seconds) | - | {some}, {full} | - | - |" in text
    assert "sign reversed" in text and "Reversal: " not in text
    assert "No measure in this table is higher under one set and lower under another." in text

    # If only one run has a pipeline or conflicts, a limit is not what keeps their measures from a value.
    smooth = FRICTION | {"conflict_probability": None, "conflict_delay_seconds": None}
    data["integration_policies"][1] = POLICY | {"scenario": "more", "friction": smooth}
    text = directions(None)
    assert attempts in text and not any(name in text for name in (deployed, blocked, delay))
    assert "sign reversed" in text


@pytest.mark.parametrize(
    "reached,mutate,message",
    [
        (3, lambda d: d["replication_counts"][1].update(deployment_limit_reached=9), "limit must be usable"),
        (3, lambda d: d["replication_counts"][1].update(deployment_limit_reached=2), "leave out exactly the runs"),
        (3, lambda d: d["replication_counts"][1].update(deployment_limit_reached=None), "leave out exactly the runs"),
        (3, lambda d: d["rows"][0].update(undefined_reasons={"deployment_limit_reached": 2}), "exactly the runs"),
        (0, lambda d: d["replication_counts"][1].update(deployment_limit_reached=1), "exceed usable replications"),
        (8, lambda d: d.update(integration_policies=[POLICY]), "deployment limit needs the settings of a pipeline"),
        (
            3,
            lambda d: d.update(
                comparison_incomplete=False,
                replication_counts=[item | {"usable": 10, "engine_truncated": 0} for item in d["replication_counts"]],
            ),
            "the deployment limit requires an incomplete comparison",
        ),
        (
            3,
            lambda d: d["comparisons"][0].update(
                undefined_reasons={"pipeline.blocked_seconds": {"deployment_limit_reached": 4, "no_pipeline": 6}}
            ),
            "need a run that reached it",
        ),
        (
            3,
            lambda d: d["comparisons"][0].update(
                undefined_reasons={"integration.integrated_increments": {"deployment_limit_reached": 1, "x": 9}}
            ),
            "need a run that reached it",
        ),
    ],
)
def test_reject_deployment_limits_that_do_not_add_up(
    reached: int, mutate: Callable[[dict[str, Any]], object], message: str
) -> None:
    data = at_deployment_limit(reached)
    Summary.model_validate(data)
    mutate(data)
    with pytest.raises(ValidationError, match=message):
        Summary.model_validate(data)


@pytest.mark.parametrize("scenarios", [["gone"], ["load", "load"]])
def test_reject_queue_settings_without_one_simulated_scenario(scenarios: list[str]) -> None:
    settings = {"isolation": "bisect", "max_group_size": 2, "max_concurrent_builds": 1, "build_durations_vary": False}
    data = fixture().model_dump(mode="json")
    Summary.model_validate(data | {"merge_queues": [{"scenario": "load", **settings}]})
    with pytest.raises(ValidationError, match="queue settings need one entry per simulated scenario"):
        Summary.model_validate(data | {"merge_queues": [{"scenario": name, **settings} for name in scenarios]})


def test_report_shows_declared_limits_in_full(tmp_path: Path) -> None:
    (tmp_path / "summary.json").write_text(json.dumps(batched(POLICY)))
    report = render_report(tmp_path)
    assert "| bounded | 2 to 3 (maximum 4) | 0.5 to 7654321 (maximum 7654321) | 1234567 |" in report
    # The fixture lacks these measures, as an older file does.
    unrecorded = "| low | load |" + " null (not&#95;recorded) |" * 4
    assert f"| Blocking reviews completed | Reviews requesting changes |\n{'| --- ' * 6}|\n{unrecorded}\n" in report
    after = POLICY | {"review": "continuous_post_integration_review"}
    (tmp_path / "summary.json").write_text(json.dumps(batched(after)))
    assert "Blocking reviews completed" not in render_report(tmp_path)
    for eligible, shown in ((None, "as labeled"), (0.7654321, "0.7654321")):
        bypass = {"eligible_fraction": eligible, "audit_fraction": 0.1234567}
        (tmp_path / "summary.json").write_text(json.dumps(batched(POLICY | {"bypass": bypass})))
        assert f"bypass: eligible {shown}, audited 0.1234567 |" in render_report(tmp_path)
    weekly = {"cadence_seconds": None, "weekly_times": 5, "timezone": "Europe/Berlin", "longest_attempt_seconds": 0.5}
    for changes, shown in (
        ({}, "scheduled | every 1234567 s | 0.5 to 7654321 "),
        (weekly, "scheduled | weekly times: 5, Europe/Berlin | 0.5 "),
        ({"trigger": "per_integration", "cadence_seconds": None}, "per&#95;integration | none | 0.5 to 7654321 "),
    ):
        (tmp_path / "summary.json").write_text(json.dumps(batched(POLICY | {"pipeline": PIPELINE | changes})))
        # Without the file that has the last limit, the report names it.
        unread = "see resolved-scenarios&#46;json"
        assert f"| load | {shown}| 0.1234567 | 0.7654321 | 3 | 7654322 | {unread} |" in render_report(tmp_path)
    data = batched(POLICY | {"friction": FRICTION}) | {"curve_uses": [CURVE_USE]}
    (tmp_path / "summary.json").write_text(json.dumps(data))
    report = render_report(tmp_path)
    fitted = "0 to 0.7654321, curve over branch&#95;age&#95;seconds from 0.5 to 7654321; fitted, as declared"
    assert f"| load | 0.1234567 | 3 | {fitted} | 60 to 7654322 |" in report
    assert "merge-carlo did not check either" in report
    unless = "always integrates cleanly, unless a declared conflict stops it before it integrates. These"
    assert unless in report
    assert "| low | load | 9 | **4** | 2 |" in report
    only_conflicts = {
        **{"flake_probability": None, "max_attempts": None, "conflict_delay_seconds": None},
        "conflict_probability": {"smallest": 0.5, "largest": 0.5},
    }
    (tmp_path / "summary.json").write_text(json.dumps(batched(POLICY | {"friction": only_conflicts})))
    report = render_report(tmp_path)
    assert "| load | not modeled | not modeled | 0.5 | the rework delay |" in report
    assert "did not check either" not in report and "extrapolated" not in report
    only_retries = FRICTION | {"conflict_probability": None, "conflict_delay_seconds": None}
    (tmp_path / "summary.json").write_text(json.dumps(batched(POLICY | {"friction": only_retries})))
    report = render_report(tmp_path)
    assert "| load | 0.1234567 | 3 | not modeled | not modeled |" in report
    assert "always integrates cleanly. These" in report and unless not in report


@pytest.mark.parametrize(
    "values,shown",
    [
        ((0, 0.5, 0.7654321), "0 to 0.7654321, rising curve over"),
        ((0.7654321, 0.7654321, 0), "0.7654321 to 0, falling curve over"),
        ((0.5, 0.7654321, 0), "0 to 0.7654321, rising and falling curve over"),
    ],
)
def test_friction_table_shows_the_direction_of_a_curve(tmp_path: Path, values: tuple[float, ...], shown: str) -> None:
    settings = FRICTION | {"flake_probability": FRICTION["conflict_probability"]}
    data = batched(POLICY | {"friction": settings}) | {"curve_uses": [CURVE_USE]}
    (tmp_path / "summary.json").write_text(json.dumps(data))
    curve = {"input": "branch_age_seconds", "points": [{"at": at, "value": value} for at, value in enumerate(values)]}
    friction = {
        "retries": {"flake_probability": curve},
        "conflicts": {"probability": curve, "delay_seconds": [60, 7654322]},
    }
    scenarios = [{"name": "load", "integration": {"friction": friction}}, {"name": "pulls", "demand": None}]
    resolved = tmp_path / "resolved-scenarios.json"
    resolved.write_text(json.dumps({"schema_version": 1, "experiment": {"scenarios": scenarios}}))
    assert render_report(tmp_path).count(f"| {shown} branch&#95;age&#95;seconds from 0.5 to 7654321") == 2
    resolved.write_bytes(b" " * (16 * 1024 * 1024 + 1))
    assert "| 0 to 0.7654321, curve over" in render_report(tmp_path)
    resolved.write_text(json.dumps({"schema_version": 2, "experiment": {"scenarios": scenarios}}))
    with pytest.raises(ValueError, match=r"^invalid resolved-scenarios\.json$"):
        render_report(tmp_path)


def test_reject_pipeline_values_without_pipeline_settings() -> None:
    data = batched(POLICY)
    row = data["rows"][0] | {"metric": "pipeline.finished_runs"}
    data["rows"].append(row | {"summary": data["comparisons"][0]["absolute"]})
    Summary.model_validate(data)
    data["rows"][-1] = row
    with pytest.raises(ValidationError, match="pipeline values need the settings of a pipeline"):
        Summary.model_validate(data)
    Summary.model_validate(data | {"integration_policies": [POLICY | {"pipeline": PIPELINE}]})


@pytest.mark.parametrize(
    "policies,message",
    [
        ([], "one entry per scenario that counts batches"),
        ([POLICY | {"bypass": {"eligible_fraction": 1.1, "audit_fraction": 0}}], "less than or equal to 1"),
        ([POLICY | {"bypass": {"eligible_fraction": 1, "audit_fraction": 1.1}}], "less than or equal to 1"),
        ([POLICY, POLICY], "one entry per scenario that counts batches"),
        ([POLICY, POLICY | {"scenario": "baseline"}], "one entry per scenario that counts batches"),
        ([POLICY, POLICY | {"scenario": "gone"}], "one entry per scenario that counts batches"),
        ([POLICY | {"packaging": LIMITS | {"max_batch_size": 2}}], "limits must be ordered"),
        ([POLICY | {"packaging": LIMITS | {"smallest_batch_age_seconds": 8e6}}], "limits must be ordered"),
        ([POLICY | {"pipeline": PIPELINE | {"trigger": "per_integration"}}], "needs one schedule"),
        ([POLICY | {"pipeline": PIPELINE | {"cadence_seconds": None}}], "needs one schedule"),
        ([POLICY | {"pipeline": PIPELINE | {"timezone": "UTC"}}], "needs one schedule"),
        ([POLICY | {"pipeline": PIPELINE | {"longest_attempt_seconds": 0}}], "durations must be ordered"),
        ([POLICY | {"friction": FRICTION | {"max_attempts": None}}], "needs a probability and a limit"),
        ([POLICY | {"friction": FRICTION | {"conflict_probability": None}}], "a conflict delay needs conflicts"),
        (
            [POLICY | {"friction": FRICTION | {"flake_probability": AGE_CURVE | {"smallest": 1, "largest": 0}}}],
            "ordered",
        ),
        (
            [POLICY | {"friction": FRICTION | {"flake_probability": {"smallest": 0, "largest": 1, "fitted": True}}}],
            "only a curve has a range or a fit",
        ),
        ([POLICY | {"gate": "merge_queue"}], "the gate merge_queue and the settings of its queue need each other"),
        # The fixture has no counts of what this curve read.
        ([POLICY | {"friction": FRICTION}], "one entry per run with a response curve"),
    ],
)
def test_reject_integration_settings_that_do_not_match_the_runs(
    policies: list[Mapping[str, object]], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Summary.model_validate(batched(*policies))


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"extrapolated": 10}, "must be part of all values"),
        ({"extrapolated_replications": 0}, "need a replication"),
        ({"extrapolated": 9, "extrapolated_replications": 9}, "exceed usable replications"),
        ({"scenario": "baseline"}, "one entry per run with a response curve"),
    ],
)
def test_reject_curve_uses_that_do_not_match_the_runs(changes: dict[str, object], message: str) -> None:
    data = batched(POLICY | {"friction": FRICTION})
    Summary.model_validate(data | {"curve_uses": [CURVE_USE]})
    with pytest.raises(ValidationError, match=message):
        Summary.model_validate(data | {"curve_uses": [CURVE_USE | changes]})

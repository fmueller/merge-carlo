"""Stream experiment artifacts into a staged, versioned local directory."""

import csv
import hashlib
import json
import platform
import shutil
import tempfile
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from importlib.metadata import version
from itertools import groupby
from pathlib import Path
from typing import Literal, TextIO

from pydantic import TypeAdapter

from merge_carlo import __version__
from merge_carlo.reporting import (
    COMPARED_MEASURES,
    MAX_SUMMARY_BYTES,
    MERGES_PER_ADDED_ARRIVAL,
    MODEL_EFFORT_REPLACED,
    ONLY_DECLARED_COMPARISONS,
    TRUNK_BREAKAGE_NOT_MODELED,
    Comparison,
    MergeQueueSettings,
    OriginAssumptions,
    Probability,
    ReplicationCount,
    RunIdentity,
    Summary,
    SummaryRow,
    render_report,
    wilson,
    write_report,
)
from merge_carlo.reporting import Evidence as Evidence
from merge_carlo.simulation.arrivals import AdditiveAI, ReplacementAI
from merge_carlo.simulation.metrics import (
    HorizonShare,
    MergeQueueMetrics,
    Metric,
    MetricDictionary,
    MetricSummary,
    ReviewService,
    RunMetrics,
    summarize_metrics,
)
from merge_carlo.simulation.runner import Experiment, PairedRuns, RunName, Scenario, run_experiment

# "When the model version changes" in docs/artifacts.md says when to raise this.
MODEL_VERSION = "fifo-v0.1"
DEPENDENCY_NAMES = ("numpy", "simpy", "pydantic", "httpx", "pyyaml", "typer")


@dataclass(frozen=True, slots=True)
class ArtifactLineage:
    """Upstream model and dataset identity carried into experiment artifacts."""

    dataset_content_hash: str
    model_content_hash: str
    model_version: str
    parameter_provenance: dict[str, str]
    readiness_policy: str
    evidence_status: str

    def __post_init__(self) -> None:
        for name, value in (("dataset", self.dataset_content_hash), ("model", self.model_content_hash)):
            if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
                raise ValueError(f"invalid {name} content hash")
        if not self.model_version or not self.readiness_policy or not self.evidence_status:
            raise ValueError("artifact lineage metadata must not be empty")

    def as_dict(self) -> dict[str, object]:
        return {
            "dataset_content_hash": self.dataset_content_hash,
            "model_content_hash": self.model_content_hash,
            "model_version": self.model_version,
            "parameter_provenance": dict(sorted(self.parameter_provenance.items())),
            "readiness_policy": self.readiness_policy,
            "evidence_status": self.evidence_status,
        }


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n"


def _write(path: Path, value: object) -> None:
    path.write_text(_json(value), encoding="utf-8")


def _line(stream: TextIO, value: object) -> None:
    stream.write(_json(value))


def spreadsheet(value: str) -> str:
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value


def _metrics(dictionary: MetricDictionary | None) -> dict[str, Metric]:
    values: dict[str, Metric] = {}
    for field in fields(MetricDictionary):
        value = getattr(dictionary, field.name) if dictionary is not None else None
        if isinstance(value, HorizonShare):
            values[field.name] = value.share
            for count in ("total", "eligible", "excluded"):
                values[f"{field.name}.{count}"] = Metric(getattr(value, count))
        elif isinstance(value, Metric):
            values[field.name] = value
        else:
            values[field.name] = Metric(value, "engine_truncated" if dictionary is None else None)
            if dictionary is None and field.name in ("reviewed", "merged"):
                for count in ("total", "eligible", "excluded"):
                    values[f"{field.name}.{count}"] = Metric(None, "engine_truncated")
    return values


def _run_metrics(metrics: RunMetrics | None) -> dict[str, Metric]:
    """Name every saved measure of one run; a truncated run has none of them."""
    values = {
        f"{level}.{name}": sample
        for level in ("all_work", "new_ready")
        for name, sample in _metrics(None if metrics is None else getattr(metrics, level)).items()
    }
    truncated = "engine_truncated" if metrics is None else None
    for group, contract, missing in (
        ("review_service", ReviewService, truncated),
        ("merge_queue", MergeQueueMetrics, truncated or "no_merge_queue"),
    ):
        measured = None if metrics is None else getattr(metrics, group)
        for field in fields(contract):
            value = Metric(None, missing) if measured is None else getattr(measured, field.name)
            values[f"{group}.{field.name}"] = value if isinstance(value, Metric) else Metric(value)
    return values


def _paired_runs(experiment: Experiment) -> list[PairedRuns]:
    if experiment.comparisons:
        return sorted(experiment.comparisons)
    # Without scenarios, the baseline is paired with itself, as in the runner.
    scenarios = sorted(scenario.name for scenario in experiment.scenarios) or ["baseline"]
    return [
        PairedRuns(RunName(assumption, scenario), RunName(assumption, "baseline"))
        for assumption in sorted(item.name for item in experiment.assumptions)
        for scenario in scenarios
    ]


def _differences(run: list[Metric], other: list[Metric], *, comparable: bool) -> list[Metric]:
    """Subtract matching replications, keeping the reason when either side has no value."""
    if not comparable:
        return [Metric(None, "different_units") for _ in run]
    deltas = []
    for first, second in zip(run, other, strict=True):
        if first.value is None or second.value is None:
            # Truncation and a missing queue rule out the pair, whatever the other run lacks.
            reasons = (first.reason, second.reason)
            common = next((reason for reason in ("engine_truncated", "no_merge_queue") if reason in reasons), None)
            deltas.append(Metric(None, common or first.reason or second.reason))
        else:
            deltas.append(Metric(first.value - second.value))
    return deltas


def _reasons(samples: list[Metric]) -> dict[str, int]:
    return dict(Counter(sample.reason for sample in samples if sample.reason is not None))


def _relative(absolute: Metric, other: Metric) -> Metric:
    if absolute.value is None or other.value is None:
        return absolute
    return Metric(absolute.value / other.value) if other.value else Metric(None, "zero_baseline")


def _only_demand_added(experiment: Experiment, pair: PairedRuns) -> bool:
    """Whether the sides share every assumption and input except additive demand."""
    scenarios = {scenario.name: scenario for scenario in (Scenario("baseline"), *experiment.scenarios)}
    run, other = (scenarios[side.scenario] for side in (pair.run, pair.compared_with))

    def capacity(scenario: Scenario) -> tuple[object, ...]:
        # A scenario may repeat the calendar it would use anyway.
        return {**dict(experiment.calendars), **dict(scenario.calendars)}, dict(scenario.absences), scenario.bypass

    return (
        pair.run.assumption == pair.compared_with.assumption
        and not any(isinstance(scenario.demand, ReplacementAI) for scenario in (run, other))
        and capacity(run) == capacity(other)
        and run.merge_queue == other.merge_queue
    )


def _per_added_arrival(merges: Metric, arrivals: Metric, *, matched: bool) -> Metric:
    if merges.value is None or arrivals.value is None:
        return merges
    if arrivals.value <= 0:
        return Metric(None, "no_added_arrivals")
    return Metric(merges.value / arrivals.value) if matched else Metric(None, "unmatched_runs")


def _origin_assumptions(experiment: Experiment) -> list[OriginAssumptions]:
    """List the values that differ from the shared ones; a neutral override changes nothing."""
    found = []
    for item in sorted(experiment.assumptions, key=lambda item: item.name):
        shared = {
            "effort_factor": 1,
            "first_change_probability": item.loops.first_change_probability,
            "repeat_change_probability": item.loops.repeat_change_probability,
        }
        for override in item.origin_overrides or ():
            changed = {name: getattr(override, name) for name in shared if getattr(override, name) != shared[name]}
            if changed:
                found.append(OriginAssumptions(assumption=item.name, origin=override.origin, **changed))
    return found


def _merge_queues(experiment: Experiment) -> list[MergeQueueSettings]:
    return [
        MergeQueueSettings(
            scenario=scenario.name,
            isolation=policy.isolation,
            max_group_size=policy.max_group_size,
            max_concurrent_builds=policy.max_concurrent_builds,
            build_durations_vary=len(set(policy.build_seconds)) > 1,
        )
        for scenario in sorted(experiment.scenarios, key=lambda scenario: scenario.name)
        if (policy := scenario.merge_queue) is not None
    ]


def _summary_size_bound(experiment: Experiment, evidence: Evidence) -> int:
    """Return a size that summary.json cannot exceed, whatever the runs measure."""

    def size(value: object) -> int:
        return len(_json(value))

    def names(values: list[str]) -> int:
        return sum(size(value) - size("") for value in values)

    count = experiment.replications
    # No finite number prints longer, and no metric has both a value and a reason.
    number = -2.2250738585072014e-308
    metric = Metric(None, "no_defined_replications")
    stats = MetricSummary(count, count, count, metric, metric, metric)
    probability = Probability.model_construct(
        successes=count, trials=count, estimate=Metric(number), low=number, high=number
    )
    # A measure is undefined for truncation and at most one reason of its own.
    reasons = {"engine_truncated": count, "no_declared_review_capacity": count}
    per_run = [
        SummaryRow.model_construct(
            assumption="",
            scenario="",
            metric=metric_name,
            summary=stats,
            event_probability=probability if metric_name.endswith(".backlog_exceeded") else None,
            undefined_reasons=reasons,
        )
        for metric_name in _run_metrics(None)
    ] + [
        ReplicationCount.model_construct(
            assumption="", scenario="", requested=count, usable=count, engine_truncated=count
        )
    ]
    comparison = Comparison.model_construct(
        assumption="",
        scenario="",
        compared_with=RunIdentity(assumption="", scenario=""),
        absolute=stats,
        relative=stats,
        more_merges=probability,
        other_measures=dict.fromkeys(COMPARED_MEASURES, stats),
        merges_per_added_arrival=stats,
        undefined_reasons={
            **dict.fromkeys(("all_work.merges", *COMPARED_MEASURES), reasons),
            MERGES_PER_ADDED_ARRIVAL: {"engine_truncated": count, "no_added_arrivals": count, "unmatched_runs": count},
        },
    )
    sets = [assumption.name for assumption in experiment.assumptions]
    scenarios = ["baseline", *(scenario.name for scenario in experiment.scenarios)]
    pairs = _paired_runs(experiment)
    sides = [side for pair in pairs for side in (pair.run, pair.compared_with)]
    return (
        len(sets) * len(scenarios) * sum(size(item.model_dump(mode="json")) for item in per_run)
        + len(per_run) * (len(scenarios) * names(sets) + len(sets) * names(scenarios))
        + len(pairs) * size(comparison.model_dump(mode="json"))
        + names([name for side in sides for name in (side.assumption, side.scenario)])
        + sum(
            size(item.model_dump(mode="json"))
            for item in (*_origin_assumptions(experiment), *_merge_queues(experiment))
        )
        + size(evidence.model_dump(mode="json"))
        + 10_000  # the remaining keys and the limitation codes
    )


def _bundle(
    experiment: Experiment,
    evidence: Evidence,
    stage: Path,
    lineage: ArtifactLineage | None = None,
    assumption_provenance: dict[str, object] | None = None,
    merge_queue_provenance: Mapping[str, object] | None = None,
) -> None:
    resolved = TypeAdapter(Experiment).dump_python(experiment, mode="json")
    for assumption in resolved["assumptions"]:
        # None means no declared input, so it is omitted; see "Reading older artifacts" in docs/artifacts.md.
        for name in ("service_distribution", "effort_multiplier", "origin_overrides"):
            if assumption[name] is None:
                del assumption[name]
    for scenario in resolved["scenarios"]:
        if scenario["merge_queue"] is None:
            del scenario["merge_queue"]
    if not experiment.comparisons:
        del resolved["comparisons"]
    configuration = {
        "schema_version": 1,
        "synthetic": evidence.synthetic,
        "experiment": resolved,
        "elapsed_seconds": {
            "warmup": experiment.bounds.warmup_seconds,
            "measurement": experiment.bounds.observation.seconds,
        },
        # Both intervention dataclasses have a fraction; preserve their distinct semantics.
        "demand_kinds": {
            scenario.name: "additive" if isinstance(scenario.demand, AdditiveAI) else "replacement"
            for scenario in experiment.scenarios
            if scenario.demand is not None
        },
    }
    if lineage is not None:
        configuration["source_lineage"] = lineage.as_dict()
    _write(stage / "resolved-scenarios.json", configuration)
    card = {
        "schema_version": 1,
        "model_version": MODEL_VERSION,
        "evidence": evidence.model_dump(mode="json"),
        "parameter_basis": {
            "templates": "synthetic" if evidence.synthetic else evidence.template_basis,
            "assumptions": "assumed",
            "scenarios": "assumed",
            "calendars": "assumed",
            "reviewer_calendars": "assumed",
            "bounds": "assumed",
            "fixed_horizon_seconds": "assumed",
            "backlog_threshold": "assumed",
            "root_seed": "assumed",
            "replications": "assumed",
        },
        "coverage": {"training_weeks": len({week.week_start for week in experiment.templates})},
        "unsupported": {
            name: {"value": None, "reason": "unsupported_in_v0_1"}
            for name in ("defect_escape_rate", "security_risk_change", "policy_safety")
        },
    }
    if lineage is not None:
        card["parameter_provenance"] = dict(sorted(lineage.parameter_provenance.items()))
        card["source_lineage"] = lineage.as_dict()
    if assumption_provenance is not None:
        card["assumption_provenance"] = assumption_provenance
    if merge_queue_provenance:
        card["merge_queue_provenance"] = merge_queue_provenance
    _write(stage / "model-card.json", card)
    values: dict[tuple[str, str, str], list[Metric]] = defaultdict(list)
    limitations: set[str] = set() if assumption_provenance is None else {MODEL_EFFORT_REPLACED}
    if experiment.comparisons:
        limitations.add(ONLY_DECLARED_COMPARISONS)
    merge_queues = _merge_queues(experiment)
    if merge_queues:
        limitations.add(TRUNK_BREAKAGE_NOT_MODELED)
    run = run_experiment(experiment)
    previous_baseline: tuple[str, int] | None = None
    with (
        (stage / "replications.jsonl").open("w", encoding="utf-8") as replications,
        (stage / "traces.jsonl").open("w", encoding="utf-8") as traces,
    ):
        for row in run:
            identity = {
                "schema_version": 1,
                "synthetic": evidence.synthetic,
                "assumption": row.assumption_id,
                "scenario": row.scenario_id,
                "replication": row.replication,
            }
            # Serialize each pair directly, without copying or retaining sampled PR states.
            _line(
                replications,
                {
                    **identity,
                    "baseline": TypeAdapter(type(row.baseline)).dump_python(row.baseline),
                    "result": TypeAdapter(type(row.scenario)).dump_python(row.scenario),
                    "limitations": row.limitations,
                },
            )
            sides = [(row.scenario_id, row.scenario)] if row.scenario_id != "baseline" else []
            baseline_key = (row.assumption_id, row.replication)
            if baseline_key != previous_baseline:
                sides.append(("baseline", row.baseline))
                previous_baseline = baseline_key
            for scenario, counts in sides:
                if counts.engine_truncated:
                    limitations.add("engine_truncated")
                for name, sample in _run_metrics(counts.metrics).items():
                    values[(row.assumption_id, scenario, name)].append(sample)
            limitations.update(limit.split(":", 1)[0] for limit in row.limitations)
            if row.trace is not None:
                _line(
                    traces,
                    {
                        **identity,
                        "diagnostics": TypeAdapter(type(row.trace)).dump_python(
                            row.trace,
                            mode="json",
                            # The v1 trace contract lacks the completion evidence for held-out replay. A run
                            # without a merge queue leaves out the queue's log.
                            exclude={
                                side: {
                                    "pull_requests": {"__all__": {"first_review_completed_at"}},
                                    **({"merge_queue": True} if result.merge_queue is None else {}),
                                }
                                for side, result in enumerate(row.trace)
                            },
                        ),
                    },
                )
    rows = []
    for (assumption, scenario, metric), samples in sorted(values.items()):
        defined = [sample.value for sample in samples if sample.value is not None]
        rows.append(
            SummaryRow(
                assumption=assumption,
                scenario=scenario,
                metric=metric,
                summary=summarize_metrics(samples),
                event_probability=wilson(int(sum(defined)), len(defined))
                if metric.endswith(".backlog_exceeded")
                else None,
                undefined_reasons=_reasons(samples),
            )
        )
    comparisons = []
    with (stage / "paired-deltas.jsonl").open("w", encoding="utf-8") as output:
        for _, group in groupby(_paired_runs(experiment), key=lambda pair: pair.run.assumption):
            paired = []
            for pair in group:
                run_key = (pair.run.assumption, pair.run.scenario)
                other_key = (pair.compared_with.assumption, pair.compared_with.scenario)
                same_unit = run.summaries[run_key].unit == run.summaries[other_key].unit
                deltas = {
                    measure: _differences(
                        values[*run_key, measure], values[*other_key, measure], comparable=same_unit or kind != "count"
                    )
                    for measure, kind in (("all_work.merges", "count"), *COMPARED_MEASURES.items())
                }
                absolute = deltas["all_work.merges"]
                relative = [
                    _relative(delta, other)
                    for delta, other in zip(absolute, values[*other_key, "all_work.merges"], strict=True)
                ]
                matched = _only_demand_added(experiment, pair)
                per_arrival = [
                    _per_added_arrival(merges, arrivals, matched=matched)
                    for merges, arrivals in zip(absolute, deltas["all_work.arrivals"], strict=True)
                ]
                paired.append((pair, deltas, relative, per_arrival))
                defined = [delta.value for delta in absolute if delta.value is not None]
                undefined = {
                    measure: _reasons(samples)
                    for measure, samples in {**deltas, MERGES_PER_ADDED_ARRIVAL: per_arrival}.items()
                }
                comparisons.append(
                    Comparison(
                        assumption=pair.run.assumption,
                        scenario=pair.run.scenario,
                        compared_with=RunIdentity(**asdict(pair.compared_with)),
                        absolute=summarize_metrics(absolute),
                        relative=summarize_metrics(relative),
                        more_merges=wilson(sum(value > 0 for value in defined), len(defined)),
                        other_measures={measure: summarize_metrics(deltas[measure]) for measure in COMPARED_MEASURES},
                        merges_per_added_arrival=summarize_metrics(per_arrival),
                        undefined_reasons={measure: reasons for measure, reasons in undefined.items() if reasons},
                    )
                )
            for replication in range(experiment.replications):
                for pair, deltas, relative, per_arrival in paired:
                    _line(
                        output,
                        {
                            "schema_version": 1,
                            "synthetic": evidence.synthetic,
                            **asdict(pair.run),
                            "compared_with": asdict(pair.compared_with),
                            "replication": replication,
                            "measure": "all_work.merges",
                            "absolute": asdict(deltas["all_work.merges"][replication]),
                            "relative": asdict(relative[replication]),
                            "other_measures": {
                                measure: asdict(deltas[measure][replication]) for measure in COMPARED_MEASURES
                            },
                            MERGES_PER_ADDED_ARRIVAL: asdict(per_arrival[replication]),
                        },
                    )
    summary = Summary(
        evidence=evidence,
        requested_replications=experiment.replications,
        comparison_incomplete=run.comparison_incomplete,
        limitations=sorted(limitations),
        replication_counts=[
            ReplicationCount(
                assumption=assumption,
                scenario=scenario,
                requested=experiment.replications,
                usable=counts.valid_replications,
                engine_truncated=counts.engine_truncated_count,
                unit=counts.unit,
            )
            for (assumption, scenario), counts in sorted(run.summaries.items())
        ],
        rows=rows,
        comparisons=comparisons,
        origin_assumptions=_origin_assumptions(experiment),
        merge_queues=merge_queues,
    )
    _write(stage / "summary.json", summary.model_dump(mode="json"))
    with (stage / "summary.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(
            (
                "synthetic",
                "assumption",
                "scenario",
                "metric",
                "total",
                "defined",
                "excluded",
                "median",
                "low",
                "high",
                "reason",
            )
        )
        for item in rows:
            stats = item.summary
            writer.writerow(
                (
                    evidence.synthetic,
                    spreadsheet(item.assumption),
                    spreadsheet(item.scenario),
                    item.metric,
                    stats.total,
                    stats.defined,
                    stats.excluded,
                    stats.median.value,
                    stats.low.value,
                    stats.high.value,
                    stats.median.reason,
                )
            )
    (stage / "report.md").write_text(render_report(stage), encoding="utf-8")
    content_hashes = {}
    for path in sorted(stage.iterdir()):
        with path.open("rb") as source:
            content_hashes[path.name] = hashlib.file_digest(source, "sha256").hexdigest()
    manifest: dict[str, object] = {
        **evidence.model_dump(mode="json"),
        "application_version": __version__,
        "model_version": MODEL_VERSION,
        "timezone": experiment.timezone,
        "root_seed": experiment.root_seed,
        "rng_scheme": (
            "SHA-256 canonical ASCII JSON string keys / SeedSequence / PCG64; scenario-independent latent keys"
        ),
        "dependency_versions": {name: version(name) for name in DEPENDENCY_NAMES},
        "python_version": platform.python_version(),
        "content_hashes": content_hashes,
        "dataset_content_hash": hashlib.sha256(_json(resolved["templates"]).encode("utf-8")).hexdigest(),
    }
    if lineage is not None:
        manifest.update(
            {
                "source_model_content_hash": lineage.model_content_hash,
                "source_model_version": lineage.model_version,
                "source_readiness_policy": lineage.readiness_policy,
                "source_evidence_status": lineage.evidence_status,
                "source_dataset_content_hash": lineage.dataset_content_hash,
                "template_content_hash": manifest["dataset_content_hash"],
                "dataset_content_hash": lineage.dataset_content_hash,
            }
        )
    _write(stage / "manifest.json", manifest)


def publish_directory(stage: Path, out: Path) -> None:
    """Give a complete stage its published name.

    Replacing a directory leaves a brief gap in its name but never exposes partial
    files. A failed replacement restores the previous directory.
    """
    # Backup must be outside the published directory.
    backup = stage.with_name(stage.name + "-previous")
    if out.exists():
        out.rename(backup)
    try:
        stage.rename(out)
    except OSError:
        if backup.exists():
            backup.rename(out)
        raise
    if backup.exists():
        shutil.rmtree(backup)


def write_experiment(
    experiment: Experiment,
    evidence: Evidence,
    out: Path,
    *,
    overwrite: bool = False,
    lineage: ArtifactLineage | None = None,
    assumption_provenance: dict[str, object] | None = None,
    merge_queue_provenance: Mapping[str, object] | None = None,
) -> None:
    """Publish only a complete bundle; explicit overwrite stages before moving old data.

    Single-writer local API.
    """
    if out.is_symlink() or (out.exists() and not out.is_dir()):
        raise ValueError("output must be a directory, not a file or symlink")
    if out.exists() and any(out.iterdir()) and not overwrite:
        raise FileExistsError("nonempty output directory; explicitly request overwrite")
    if _summary_size_bound(experiment, evidence) > MAX_SUMMARY_BYTES:
        runs = len(experiment.assumptions) * (len(experiment.scenarios) + 1)
        raise ValueError(
            f"the summary of {runs} runs and {len(_paired_runs(experiment))} comparisons could need more than the "
            f"{MAX_SUMMARY_BYTES} bytes a saved summary can hold; use fewer or shorter-named assumption sets, "
            "scenarios or comparisons"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        _bundle(experiment, evidence, stage, lineage, assumption_provenance, merge_queue_provenance)
        publish_directory(stage, out)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def rewrite_report_in_bundle(
    results: Path,
    text: str,
    *,
    overwrite: bool = False,
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] | None = None,
) -> None:
    """Replace an in-bundle report while keeping its manifest hash current."""
    if results.is_symlink() or not results.is_dir():
        raise ValueError("results must be a directory, not a symlink or file")
    report = results / "report.md"
    if report.exists() and not overwrite:
        raise FileExistsError("nonempty report output; explicitly request overwrite")
    results.parent.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix=f".{results.name}-report-", dir=results.parent))
    stage = staging_root / "bundle"
    backup = staging_root / "previous"
    try:
        shutil.copytree(results, stage)
        write_report(text, stage / "report.md", overwrite=True)
        manifest_path = stage / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1
            or not isinstance(manifest.get("content_hashes"), dict)
        ):
            raise ValueError("invalid results manifest contract")
        hashes = manifest["content_hashes"]
        hashes["report.md"] = hashlib.sha256((stage / "report.md").read_bytes()).hexdigest()
        if validation_status is not None:
            manifest["validation_status"] = validation_status
        _write(manifest_path, manifest)
        results.rename(backup)
        try:
            stage.rename(results)
        except OSError:
            backup.rename(results)
            raise
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root)

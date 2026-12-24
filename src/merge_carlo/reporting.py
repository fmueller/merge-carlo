"""Versioned aggregate contracts and deterministic, artifact-only reporting."""

import math
import os
import tempfile
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from merge_carlo.simulation.metrics import Metric, MetricSummary, WorkUnit

MAX_SUMMARY_BYTES = 16 * 1024 * 1024
MODEL_EFFORT_REPLACED = "model_review_effort_replaced"
ONLY_DECLARED_COMPARISONS = "only_declared_comparisons"
# Measures compared besides merges, and what a difference is in. Counts need the same work unit on both sides.
COMPARED_MEASURES: dict[str, Literal["count", "seconds", "share"]] = {
    "all_work.arrivals": "count",
    "all_work.wip_end": "count",
    "all_work.queue_time_average": "count",
    "all_work.first_review_median": "seconds",
    "all_work.ready_to_merge_median": "seconds",
    "all_work.review_utilization": "share",
}


class Contract(BaseModel):
    """Saved contract; "Reading older artifacts" in docs/artifacts.md says how it may change."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1


class Evidence(Contract):
    """Caller-declared evidence, never a claim of fitted or validated behavior."""

    synthetic: bool
    training_cutoff: str | None
    template_basis: Literal["observed", "derived", "proxy", "assumed"] = "assumed"
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] = "not_performed"


class Probability(Contract):
    successes: int = Field(ge=0, strict=True)
    trials: int = Field(ge=0, strict=True)
    estimate: Metric
    low: float | None
    high: float | None

    @model_validator(mode="after")
    def check_probability(self) -> Self:
        if self.successes > self.trials:
            raise ValueError("successes exceed trials")
        if not self.trials:
            if (
                self.estimate != Metric(None, "no_defined_replications")
                or self.low is not None
                or self.high is not None
            ):
                raise ValueError("zero trials require undefined probability and bounds")
        elif (
            self.estimate.value is None
            or not math.isclose(self.estimate.value, self.successes / self.trials)
            or self.estimate.reason is not None
            or self.low is None
            or self.high is None
            or not 0 <= self.low <= self.estimate.value <= self.high <= 1
        ):
            raise ValueError("invalid probability estimate or bounds")
        return self


def wilson(successes: int, trials: int) -> Probability:
    """Two-sided 95% Wilson interval, including zero-event finite samples."""
    if not 0 <= successes <= trials:
        raise ValueError("successes must be between zero and trials")
    if not trials:
        return Probability(successes=0, trials=0, estimate=Metric(None, "no_defined_replications"), low=None, high=None)
    z = 1.959963984540054
    p = successes / trials
    denominator = 1 + z * z / trials
    center = (p + z * z / (2 * trials)) / denominator
    radius = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return Probability(
        successes=successes,
        trials=trials,
        estimate=Metric(p),
        low=0.0 if successes == 0 else center - radius,
        high=1.0 if successes == trials else center + radius,
    )


class SummaryRow(Contract):
    assumption: str
    scenario: str
    metric: str
    summary: MetricSummary
    event_probability: Probability | None = None


class RunIdentity(Contract):
    assumption: str
    scenario: str


class Comparison(Contract):
    """`assumption` and `scenario` name the first run; every delta is that run minus `compared_with`."""

    assumption: str
    scenario: str
    # Older files name neither; they compared merges with the baseline of the same set.
    compared_with: RunIdentity | None = None
    measure: Literal["all_work.merges"] = "all_work.merges"
    absolute: MetricSummary
    relative: MetricSummary
    more_merges: Probability
    other_measures: dict[str, MetricSummary] = {}
    undefined_reasons: dict[str, dict[str, int]] = {}

    @property
    def sides(self) -> tuple[tuple[str, str], tuple[str, str]]:
        other = self.compared_with
        return (
            (self.assumption, self.scenario),
            (self.assumption, "baseline") if other is None else (other.assumption, other.scenario),
        )

    @model_validator(mode="after")
    def check_measures(self) -> Self:
        if self.other_measures.keys() - COMPARED_MEASURES.keys():
            raise ValueError("unknown compared measure")
        measures = {self.measure: self.absolute, **self.other_measures}
        for measure, reasons in self.undefined_reasons.items():
            if (
                measure not in measures
                or min(reasons.values(), default=0) < 1
                or sum(reasons.values()) != measures[measure].excluded
            ):
                raise ValueError("undefined reasons must account for every excluded pair")
        return self


class ReplicationCount(Contract):
    """Runs per assumption/scenario; an engine-truncated run contributes no outcome values."""

    assumption: str
    scenario: str
    requested: int = Field(gt=0, strict=True)
    usable: int = Field(ge=0, strict=True)
    engine_truncated: int = Field(ge=0, strict=True)
    unit: WorkUnit = "pull_request"

    @model_validator(mode="after")
    def check_total(self) -> Self:
        if self.usable + self.engine_truncated != self.requested:
            raise ValueError("usable and engine-truncated counts must sum to requested")
        return self


class Summary(Contract):
    evidence: Evidence
    requested_replications: int = Field(gt=0, strict=True)
    comparison_incomplete: bool
    limitations: list[str]
    replication_counts: list[ReplicationCount]
    rows: list[SummaryRow]
    comparisons: list[Comparison]

    @model_validator(mode="after")
    def check_replication_counts(self) -> Self:
        usable: dict[tuple[str, str], int] = {}
        for count in self.replication_counts:
            key = (count.assumption, count.scenario)
            if key in usable:
                raise ValueError("duplicate replication counts")
            if count.requested != self.requested_replications:
                raise ValueError("replication counts must match requested replications")
            usable[key] = count.usable
        if any(count.engine_truncated for count in self.replication_counts) and not self.comparison_incomplete:
            raise ValueError("engine truncation requires an incomplete comparison")
        defined = [((row.assumption, row.scenario), row.summary.defined) for row in self.rows]
        defined.extend(
            (side, stats.defined)
            for pair in self.comparisons
            for side in pair.sides
            for stats in (pair.absolute, pair.relative, *pair.other_measures.values())
        )
        for key, outcomes in defined:
            if key not in usable:
                raise ValueError("missing replication counts")
            if outcomes > usable[key]:
                raise ValueError("defined outcomes exceed usable replications")
        units = {(count.assumption, count.scenario): count.unit for count in self.replication_counts}
        for pair in self.comparisons:
            first, second = pair.sides
            counted = [stats for name, stats in pair.other_measures.items() if COMPARED_MEASURES[name] == "count"]
            if units[first] != units[second] and any(
                stats.defined for stats in (pair.absolute, pair.relative, *counted)
            ):
                raise ValueError("runs that count different units cannot be compared by count")
        return self

    @model_validator(mode="after")
    def check_summaries(self) -> Self:
        for row in self.rows:
            if row.event_probability is not None and row.event_probability.trials != row.summary.defined:
                raise ValueError("event probability trials must equal defined replications")
        for pair in self.comparisons:
            if pair.more_merges.trials != pair.absolute.defined:
                raise ValueError("paired probability trials must equal defined pairs")
        summaries = [row.summary for row in self.rows]
        summaries.extend(
            stats
            for pair in self.comparisons
            for stats in (pair.absolute, pair.relative, *pair.other_measures.values())
        )
        for stats in summaries:
            if (
                stats.total != self.requested_replications
                or min(stats.defined, stats.excluded) < 0
                or stats.defined + stats.excluded != stats.total
            ):
                raise ValueError("inconsistent replication counts")
            metrics = (stats.low, stats.median, stats.high)
            if not stats.defined:
                if any(metric != Metric(None, "no_defined_replications") for metric in metrics):
                    raise ValueError("undefined summary requires null values and reasons")
            else:
                values = [metric.value for metric in metrics if metric.value is not None]
                if (
                    len(values) != 3
                    or not all(math.isfinite(value) for value in values)
                    or values != sorted(values)
                    or any(metric.reason is not None for metric in metrics)
                ):
                    raise ValueError("invalid summary quantiles")
        return self


def markdown(value: str) -> str:
    """Escape metadata as literal text, including HTML, pipes and newlines."""
    return "".join(
        f"&#{ord(c)};" if c in "\\`*_{}[]<>()#+-.!|&\"'" or ord(c) < 32 or ord(c) == 127 else c for c in value
    )


def _number(value: float | None) -> str:
    return "null" if value is None else f"{value:.6g}"


def _range(summary: MetricSummary) -> str:
    return (
        f"{_number(summary.median.value)} [{_number(summary.low.value)}, {_number(summary.high.value)}]"
        f"; {summary.defined}/{summary.total} defined"
    )


def _probability(probability: Probability) -> str:
    return (
        f"{probability.successes}/{probability.trials}; {_number(probability.estimate.value)} "
        f"[95% Wilson: {_number(probability.low)}, {_number(probability.high)}]"
    )


def _replication_counts(summary: Summary) -> str:
    truncated = sum(count.engine_truncated for count in summary.replication_counts)
    runs = sum(count.requested for count in summary.replication_counts)
    ranking = (
        f"Policy ranking disabled: {truncated} of {runs} runs engine-truncated, "
        "which marks the whole comparison incomplete."
        if truncated
        else "No policy ranking is produced."
    )
    return (
        f"{ranking}\n\n"
        "Replication counts per assumption/scenario. An engine-truncated run contributes no outcome values, "
        "including merges before truncation; zero usable runs leave outcomes undefined, never zero.\n\n"
        "| Assumption | Scenario | Requested | Usable | Engine-truncated |\n"
        "| --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(count.assumption)} | {markdown(count.scenario)} | "
            f"{count.requested} | {count.usable} | {count.engine_truncated} |"
            for count in summary.replication_counts
        )
    )


def _undefined(pair: Comparison, measure: str, excluded: int) -> str:
    reasons = pair.undefined_reasons.get(measure, {"not_recorded": excluded} if excluded else {})
    causes = [f"{markdown(reason)}: {count}" for reason, count in sorted(reasons.items())]
    # A relative delta fails with its merge delta, or because the other run merged nothing.
    if measure == pair.measure and pair.relative.excluded > excluded:
        causes.append(f"relative delta: {markdown('zero_baseline')}: {pair.relative.excluded - excluded}")
    return ", ".join(causes) or "-"


def _comparisons(summary: Summary) -> str:
    if ONLY_DECLARED_COMPARISONS not in summary.limitations:
        return (
            "| Assumption | Scenario | Paired merge delta | Relative delta | Runs with more merges |\n"
            "| --- | --- | --- | --- | --- |\n"
            + "\n".join(
                f"| {markdown(row.assumption)} | {markdown(row.scenario)} | {_range(row.absolute)} | "
                f"{_range(row.relative)} | {_probability(row.more_merges)} |"
                for row in summary.comparisons
            )
        )

    def runs(pair: Comparison) -> str:
        (assumption, scenario), (other_assumption, other) = pair.sides
        return f"| {markdown(assumption)} | {markdown(scenario)} | {markdown(other_assumption)} / {markdown(other)} |"

    return (
        "Only the declared comparisons are shown. Each delta is the named run minus the run it is compared with, "
        "in the same replication and with shared random draws. A comparison between assumption sets shows how much "
        "the result depends on the assumptions, not the effect of a change. If the scenarios differ too, it mixes "
        "both.\n\n"
        "| Assumption | Scenario | Compared with | Paired merge delta | Relative delta | Runs with more merges | "
        "Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"{runs(pair)} {_range(pair.absolute)} | {_range(pair.relative)} | {_probability(pair.more_merges)} | "
            f"{_undefined(pair, pair.measure, pair.absolute.excluded)} |"
            for pair in summary.comparisons
        )
        + "\n\nPaired deltas of other measures. A difference between two medians is not the change for any one "
        "pull request, because each run completes its own set of them.\n\n"
        "| Assumption | Scenario | Compared with | Measure | Paired delta | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"{runs(pair)} {markdown(measure)} ({COMPARED_MEASURES[measure]}) | {_range(stats)} | "
            f"{_undefined(pair, measure, stats.excluded)} |"
            for pair in summary.comparisons
            for measure, stats in pair.other_measures.items()
        )
    )


def _directions(summary: Summary) -> str:
    """Compare each pair of scenarios between sets; empty unless several sets ran one."""
    found: dict[tuple[str, str], dict[str, list[str]]] = {}
    mirrored: set[tuple[str, str]] = set()
    for pair in summary.comparisons:
        (assumption, scenario), (other_assumption, other) = pair.sides
        if assumption != other_assumption or scenario == other:
            continue
        key, median = (scenario, other), pair.absolute.median.value
        if (other, scenario) in found:
            key, median = (other, scenario), None if median is None else -median
            mirrored.add(key)
        if median is None:
            direction = "undefined"
        elif median > 0:
            direction = "more"
        elif median < 0:
            direction = "fewer"
        else:
            direction = "unchanged"
        names_found = found.setdefault(key, {}).setdefault(direction, [])
        if markdown(assumption) not in names_found:
            names_found.append(markdown(assumption))
    directions = {key: sets for key, sets in found.items() if sum(map(len, sets.values())) > 1}
    if not directions:
        return ""

    def names(key: tuple[str, str], direction: str) -> str:
        return ", ".join(directions[key].get(direction, ["-"]))

    def label(key: tuple[str, str]) -> str:
        scenario, other = key
        return markdown(scenario) if other == "baseline" else f"{markdown(scenario)} vs. {markdown(other)}"

    reversals = [
        f"- Reversal: {markdown(scenario)} merges more than "
        f"{'the baseline' if other == 'baseline' else markdown(other)} under {', '.join(sets['more'])} "
        f"and less under {', '.join(sets['fewer'])}. Measure the inputs that differ between these sets, "
        "such as active review effort or requested-change rates, before relying on either direction."
        for (scenario, other), sets in directions.items()
        if "more" in sets and "fewer" in sets
    ]
    return (
        "\n\n### Direction across assumption sets\n\n"
        "Direction is the sign of the median paired merge delta above. It covers merge counts only, "
        "and a small median can change sign by chance."
        + (
            " A comparison declared the other way round counts with its sign reversed."
            if mirrored & directions.keys()
            else ""
        )
        + (
            " Truncated runs are missing, so a direction can rest on few pairs; read the defined counts above."
            if summary.comparison_incomplete
            else ""
        )
        + "\n\n"
        "| Scenario | More merges | Fewer merges | Median unchanged | Undefined |\n"
        "| --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {label(key)} | "
            + " | ".join(names(key, direction) for direction in ("more", "fewer", "unchanged", "undefined"))
            + " |"
            for key in directions
        )
        + "\n\n"
        + (
            "\n".join(reversals)
            or (
                "No comparison in this table changes sign between assumption sets where its median is defined."
                if ONLY_DECLARED_COMPARISONS in summary.limitations
                else "No scenario's median merge delta changes sign between assumption sets where it is defined."
            )
        )
    )


def render_report(
    results: Path,
    *,
    validation_status: Literal["not_performed", "pass", "fail", "insufficient_evidence"] | None = None,
    validation_diagnostics: str | None = None,
) -> str:
    """Read only saved artifacts. Never import a runner, fetch data or simulate."""
    with (results / "summary.json").open("rb") as source:
        payload = source.read(MAX_SUMMARY_BYTES + 1)
    if len(payload) > MAX_SUMMARY_BYTES:
        raise ValueError("summary exceeds 16 MiB")
    summary = Summary.model_validate_json(payload)
    if validation_status is not None:
        summary = summary.model_copy(
            update={"evidence": summary.evidence.model_copy(update={"validation_status": validation_status})}
        )
    label = "SYNTHETIC" if summary.evidence.synthetic else "CONDITIONAL MODEL OUTPUT"
    sections = [
        f"# Experiment report — {label}",
        f"## Question and evidence status — {label}\n\n"
        "How do declared workload and review-capacity scenarios change conditional review-system outcomes?\n\n"
        f"Validation: {summary.evidence.validation_status}. "
        f"Requested replications per assumption/scenario: {summary.requested_replications}. "
        f"Comparison incomplete: {str(summary.comparison_incomplete).lower()}. {_replication_counts(summary)}"
        + (
            "\n\nThe assumption sets replace the review effort of the calibrated model. "
            "The validation status describes that model with its own effort, not these sets."
            if MODEL_EFFORT_REPLACED in summary.limitations
            else ""
        ),
        f"## Scenario comparison — {label}\n\n"
        "Load-response metrics: run-level median [central 90% range], not pooled PR observations. "
        "Undefined runs are excluded explicitly; null is not zero.\n\n"
        "| Assumption | Scenario | Population.metric | Median [5%, 95%]; defined/requested |\n"
        "| --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(row.assumption)} | {markdown(row.scenario)} | "
            f"{markdown(row.metric)} | {_range(row.summary)} |"
            for row in summary.rows
        ),
        f"## Uncertainty and robustness — {label}\n\n"
        "Monte Carlo estimation error is separate from run-to-run variation and assumption uncertainty. "
        "Named assumption sets are not a probability distribution. All probabilities below are conditional "
        "on the model and the named assumption set. More merges is a direction, not a policy recommendation.\n\n"
        + _comparisons(summary)
        + "\n\nBacklog threshold exceedance (strictly above the declared threshold):\n\n"
        + "\n".join(
            f"- {markdown(row.assumption)} / {markdown(row.scenario)} / {markdown(row.metric)}: "
            f"{_probability(row.event_probability)}"
            for row in summary.rows
            if row.event_probability is not None
        )
        + _directions(summary),
        f"## Assumptions and data coverage — {label}\n\n"
        f"Training cutoff: {markdown(summary.evidence.training_cutoff or 'not supplied')}. "
        "See model-card.json for provenance and resolved-scenarios.json for exact parameters, calendars, "
        "local timezone and UTC bounds. Effort is assumed active service, never observed elapsed delay.\n\n"
        + "\n".join(f"- {markdown(limit)}" for limit in summary.limitations),
        f"## Interpretation — {label}\n\n"
        "The model covers CI-before-review, one-required-review, a central FIFO queue and declared duty. "
        "It does not emulate branch protection. Latencies are completion-conditioned; read them alongside "
        "unresolved work and fixed-horizon shares. Warm-up from empty does not guarantee steady state. "
        "Truncated runs are excluded, never converted to favorable zero outcomes. "
        "Assumption-sensitive differences call for measuring active effort and availability, not selecting a winner. "
        "Historical fit is not causal validation. Removing review also removes modeled requested changes; "
        "flow differences are not net engineering benefit. No real GitHub action is taken.\n\n"
        "defect_escape_rate: null; security_risk_change: null; policy_safety: null "
        "(reason for each: unsupported_in_v0_1).",
        f"## Reproduction — {label}\n\n"
        "manifest.json records versions, SHA-256 content hashes, seed, RNG scheme and evidence status. "
        "replications.jsonl and paired-deltas.jsonl preserve run-level values and undefined reasons. "
        "traces.jsonl contains only requested sampled engine diagnostics, not a full transition log. "
        "Re-render with merge_carlo.reporting.render_report(Path(results_directory)); this only reads artifacts. "
        "Reconstruct an Experiment manually from resolved-scenarios.json, including demand_kinds, "
        "then call merge_carlo.artifacts.write_experiment; there is no automatic replay loader. "
        "Reproducibility is limited to the locked reference environment, not arbitrary library versions or hardware. "
        "Metadata may remain identifiable; share only authorized data.",
    ]
    if validation_diagnostics is not None:
        sections.insert(2, validation_diagnostics)
    ran = {row.assumption for row in summary.rows}
    if ran == {"base"} or (len(ran) == 1 and MODEL_EFFORT_REPLACED in summary.limitations):
        notice = f"Only the {markdown(*ran)} assumption set was run. Full sensitivity has not been run."
        sections = [f"{section}\n\n{notice}" for section in sections]
    return "\n\n".join(sections) + "\n"


def write_report(text: str, out: Path, *, overwrite: bool = False) -> None:
    """Atomically write one rendered report with explicit file overwrite."""
    if out.is_symlink() or (out.exists() and out.is_dir()):
        raise ValueError("report output must be a file, not a directory or symlink")
    if out.exists() and not overwrite:
        raise FileExistsError("nonempty report output; explicitly request overwrite")
    out.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{out.name}-", dir=out.parent)
    stage = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
        if overwrite:
            stage.replace(out)
        else:
            os.link(stage, out)
            stage.unlink()
    finally:
        if stage.exists():
            stage.unlink()

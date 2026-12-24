"""Versioned aggregate contracts and deterministic, artifact-only reporting."""

import math
import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from merge_carlo.simulation.domain import WorkOrigin
from merge_carlo.simulation.metrics import Metric, MetricSummary, WorkUnit

MAX_SUMMARY_BYTES = 16 * 1024 * 1024
MODEL_EFFORT_REPLACED = "model_review_effort_replaced"
ONLY_DECLARED_COMPARISONS = "only_declared_comparisons"
TRUNK_BREAKAGE_NOT_MODELED = "trunk_breakage_not_modeled"
MERGES_PER_ADDED_ARRIVAL = "merges_per_added_arrival"
# Measures compared besides merges, and what a difference is in. Counts need the same work unit on both sides.
COMPARED_MEASURES: dict[str, Literal["count", "seconds", "share"]] = {
    "all_work.arrivals": "count",
    "all_work.wip_end": "count",
    "all_work.queue_time_average": "count",
    "all_work.first_review_median": "seconds",
    "all_work.ready_to_merge_median": "seconds",
    "all_work.review_utilization": "share",
    "review_service.demanded_seconds": "seconds",
    "review_service.consumed_seconds": "seconds",
    "all_work.verification_attempts_per_merge": "count",
    "merge_queue.enqueue_to_merge_median": "seconds",
    "merge_queue.builds_per_merge": "count",
}

# Label, saved name without its `_median` or `_p95` ending, and the saved count of its sample.
CLOCKS = (
    ("Ready to first review start", "first_review", "first_decisions"),
    ("Ready to first human decision", "first_decision", "first_decisions"),
    ("Ready to merge, with bypassed merges", "ready_to_merge", "merges"),
    ("Reviewed merges: ready to merge", "reviewed_merge", "reviewed_merges"),
    ("Reviewed merges: ready to first review start", "ready_to_first_review", "reviewed_merges"),
    ("Reviewed merges: first review start to merge", "first_review_to_merge", "reviewed_merges"),
    ("Reviewed merges: initial verification", "initial_verification", "reviewed_merges"),
    ("Reviewed merges: first queue wait", "first_queue_wait", "reviewed_merges"),
    ("Reviewed merges: repeat queue waits", "repeat_queue_wait", "reviewed_merges"),
    ("Reviewed merges: active review", "active_review", "reviewed_merges"),
    ("Reviewed merges: completed visits (count)", "review_visits", "reviewed_merges"),
    ("Reviewed merges: author response", "author_response", "reviewed_merges"),
    ("Open work seen by arrivals (count)", "arrival_wip", "arrivals"),
)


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


def _accounts(reasons: dict[str, int], stats: MetricSummary) -> bool:
    return min(reasons.values(), default=0) >= 1 and sum(reasons.values()) == stats.excluded


class SummaryRow(Contract):
    assumption: str
    scenario: str
    metric: str
    summary: MetricSummary
    event_probability: Probability | None = None
    # Older files give no reasons; the report then says `not_recorded`.
    undefined_reasons: dict[str, int] = {}

    @model_validator(mode="after")
    def check_reasons(self) -> Self:
        if self.undefined_reasons and not _accounts(self.undefined_reasons, self.summary):
            raise ValueError("undefined reasons must account for every undefined run")
        return self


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
    # Merge difference over arrival difference. Older files lack it; the report then says `not_recorded`.
    merges_per_added_arrival: MetricSummary | None = None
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
        if self.merges_per_added_arrival is not None:
            if self.merges_per_added_arrival.defined > self.absolute.defined:
                raise ValueError("merges per added arrival need a defined merge difference")
            arrivals = self.other_measures.get("all_work.arrivals")
            if self.merges_per_added_arrival.defined > (arrivals.defined if arrivals else 0):
                raise ValueError("merges per added arrival need a defined arrival difference")
            measures[MERGES_PER_ADDED_ARRIVAL] = self.merges_per_added_arrival
        for measure, reasons in self.undefined_reasons.items():
            if measure not in measures or not _accounts(reasons, measures[measure]):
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


class OriginAssumptions(Contract):
    """Values one set gives pull requests of one origin; None keeps the value all origins share."""

    assumption: str
    origin: WorkOrigin
    effort_factor: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    first_change_probability: float | None = Field(default=None, ge=0, le=1)
    repeat_change_probability: float | None = Field(default=None, ge=0, le=1)

    @property
    def overridden(self) -> list[str]:
        values = (
            ("active effort per visit x", self.effort_factor),
            ("first requested-change probability", self.first_change_probability),
            ("repeat requested-change probability", self.repeat_change_probability),
        )
        return [f"{label} {_number(value)}" for label, value in values if value is not None]

    @model_validator(mode="after")
    def check_overridden(self) -> Self:
        if not self.overridden:
            raise ValueError("an override must change a value")
        return self


class MergeQueueSettings(Contract):
    """What the report says about one scenario's queue; resolved-scenarios.json holds the whole policy."""

    scenario: str
    isolation: Literal["oracle_isolation", "bisect"]
    max_group_size: int = Field(ge=1, strict=True)
    max_concurrent_builds: int = Field(ge=1, strict=True)
    build_durations_vary: bool


class Summary(Contract):
    evidence: Evidence
    requested_replications: int = Field(gt=0, strict=True)
    comparison_incomplete: bool
    limitations: list[str]
    replication_counts: list[ReplicationCount]
    rows: list[SummaryRow]
    comparisons: list[Comparison]
    # None in older files, which did not save whether a set overrides anything.
    origin_assumptions: list[OriginAssumptions] | None = None
    # Empty in older files, whose runs had no queue.
    merge_queues: list[MergeQueueSettings] = []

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
        overridden = [(item.assumption, item.origin) for item in self.origin_assumptions or ()]
        if len(set(overridden)) != len(overridden) or {name for name, _ in overridden} - {name for name, _ in usable}:
            raise ValueError("overrides need one entry per simulated set and origin")
        queued = [item.scenario for item in self.merge_queues]
        if len(set(queued)) != len(queued) or set(queued) - {scenario for _, scenario in usable}:
            raise ValueError("queue settings need one entry per simulated scenario")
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
            for stats in (pair.absolute, pair.relative, pair.merges_per_added_arrival, *pair.other_measures.values())
            if stats is not None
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


def _interval(summary: MetricSummary) -> str:
    return f"{_number(summary.median.value)} [{_number(summary.low.value)}, {_number(summary.high.value)}]"


def _range(summary: MetricSummary) -> str:
    return f"{_interval(summary)}; {summary.defined}/{summary.total} defined"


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


def _causes(reasons: dict[str, int], excluded: int) -> list[str]:
    if excluded and not reasons:
        reasons = {"not_recorded": excluded}
    return [f"{markdown(reason)}: {count}" for reason, count in sorted(reasons.items())]


def _cell(stats: MetricSummary | None) -> str:
    return f"null ({markdown('not_recorded')})" if stats is None else _interval(stats)


def _trunk_breakage(summary: Summary) -> str:
    """Return the limitation that belongs beside every comparison of runs with and without a queue."""
    if not summary.merge_queues:
        return ""
    return (
        "Trunk breakage is not modeled, with or without a merge queue. Preventing it is the main reason to use a "
        "queue, so these numbers leave out its main benefit and are not a net result.\n\n"
    )


def _review_queue(summary: Summary, measures: str) -> str:
    """Tell the older queue measures apart from the merge queue, in reports that have both."""
    return f"{measures} cover the review queue, not the merge queue. " if summary.merge_queues else ""


def _clocks(summary: Summary) -> str:
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    populations = [
        (run, level)
        for run in dict.fromkeys((row.assumption, row.scenario) for row in summary.rows)
        for level in ("all_work", "new_ready")
    ]
    if not populations:
        return ""

    def cells(run: tuple[str, str], level: str, names: tuple[str, ...]) -> str:
        found = [rows.get((*run, f"{level}.{name}")) for name in names]
        return " | ".join(_cell(None if row is None else row.summary) for row in found)

    def undefined(run: tuple[str, str], metric: str) -> str:
        total = summary.requested_replications
        row = rows.get((*run, metric))
        excluded, reasons = (total, {}) if row is None else (row.summary.excluded, row.undefined_reasons)
        return f"{excluded} of {total} ({', '.join(_causes(reasons, excluded))})" if excluded else "-"

    def label(run: tuple[str, str], level: str) -> str:
        return " | ".join(markdown(value) for value in (*run, level))

    return (
        "\n\n### Review clocks and open work\n\n"
        + _trunk_breakage(summary)
        + "Each run has its own median and p95 over pull requests. The cells give the median [5%, 95%] of these run "
        "values. Clocks marked (count) are counts; all others are in seconds. Active review is simulated reviewer "
        "service, based on assumed effort; the other times are elapsed time. The first two clocks "
        "cover first reviews decided in the window; a decision approves or requests changes. Reviewed merges are "
        "pull requests merged in the window after human review. For each of them, ready to first review start plus "
        "first review start to merge gives ready to merge, but medians and p95s need not add up. The time after "
        "the first review start also includes repeat queue waits, author response, off-duty time, rechecks and the "
        "coordination delay before merge, so it is not review effort. "
        "Initial verification covers all checks before the first review; author response covers fixes after failed "
        "checks and after requested changes. Fixes for checks that fail before the first review come before the "
        "first review start. Open work is every ready pull request until merge or closure. An arrival sees the open "
        "work just before any event at its time. all&#95;work includes pull requests already open when the window "
        "starts; new&#95;ready covers only those that became ready in it, so its arrivals do not see older ones."
        + (
            " With a merge queue, the time after the first review start also includes the time in that queue, and "
            "author response also covers fixes after an ejection for a failure or conflict. The queue waits in this "
            "table are waits for a reviewer."
            if summary.merge_queues
            else ""
        )
        + "\n\n| Assumption | Scenario | Population | Clock | Median | p95 | Sample size per run | Undefined runs |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {label(run, level)} | {clock} | {cells(run, level, (f'{name}_median', f'{name}_p95', sample))} | "
            f"{undefined(run, f'{level}.{name}_median')} |"
            for run, level in populations
            for clock, name, sample in CLOCKS
        )
        + "\n\nBypassed merges have no review start, so the clocks of reviewed merges leave them out. Closed and "
        "unfinished pull requests have no merge.\n\n"
        "| Assumption | Scenario | Population | Reviewed merges | Bypassed merges | Closed without merge | "
        "Open at the end | Open work, time average |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {label(run, level)} | "
            + cells(run, level, ("reviewed_merges", "unreviewed_merges", "abandonments", "wip_end", "wip_time_average"))
            + " |"
            for run, level in populations
        )
    )


def _run_table(
    runs: Iterable[tuple[str, str]], columns: tuple[tuple[str, str], ...], cell: Callable[[tuple[str, str, str]], str]
) -> str:
    return (
        f"| Assumption | Scenario | {' | '.join(label for label, _ in columns)} |\n"
        f"| --- | --- |{' --- |' * len(columns)}\n"
        + "\n".join(
            f"| {markdown(assumption)} | {markdown(scenario)} | "
            + " | ".join(cell((assumption, scenario, metric)) for _, metric in columns)
            + " |"
            for assumption, scenario in runs
        )
    )


def _workload(summary: Summary) -> str:
    rows = {(row.assumption, row.scenario, row.metric): row.summary for row in summary.rows}
    runs = dict.fromkeys((row.assumption, row.scenario) for row in summary.rows)
    if not runs:
        return ""

    def table(columns: tuple[tuple[str, str], ...]) -> str:
        return _run_table(runs, columns, lambda key: _cell(rows.get(key)))

    return (
        "\n\n### Work balance and reviewer service\n\n"
        + _trunk_breakage(summary)
        + "Both tables cover all work in the measurement window, including pull requests already open when it starts. "
        "In every run, open at the start plus arrivals, less merges and closures without merge, gives open at the "
        "end. The cells give the median [5%, 95%] over usable runs, which need not add up; the first section counts "
        "these runs. Work left open describes this window only; it does not show what happens later or what limits "
        "the flow.\n\n"
        + table(
            (
                ("Open at the start", "all_work.wip_start"),
                ("Arrivals", "all_work.arrivals"),
                ("Merges", "all_work.merges"),
                ("Closed without merge", "all_work.abandonments"),
                ("Open at the end", "all_work.wip_end"),
            )
        )
        + "\n\nAll columns except utilization are in seconds. Queue wait adds up the time pull requests spend in the "
        "review queue during the window. Demanded service is the full assumed effort of every visit that enters the "
        "queue in the window, even if it does not finish there. Consumed service is the review done in the window, "
        "also for visits that entered earlier, so either can be larger. Service on repeat visits is the part of "
        "consumed service after a pull request's first visit. Utilization is consumed service divided by duty. "
        "Without duty it is undefined, but work still waits.\n\n"
        + table(
            (
                ("Queue wait", "all_work.queue_wait_seconds"),
                ("Duty", "review_service.duty_seconds"),
                ("Utilization", "all_work.review_utilization"),
                ("Demanded service", "review_service.demanded_seconds"),
                ("Consumed service", "review_service.consumed_seconds"),
                ("Service on repeat visits", "review_service.repeat_visit_seconds"),
            )
        )
    )


def _merge_queue(summary: Summary) -> str:
    """Show the queue measures of the runs that have a queue; empty when none has one."""
    if not summary.merge_queues:
        return ""
    rows = {(row.assumption, row.scenario, row.metric): row for row in summary.rows}
    queued = {item.scenario for item in summary.merge_queues}
    runs = dict.fromkeys((row.assumption, row.scenario) for row in summary.rows if row.scenario in queued)

    def cell(key: tuple[str, str, str]) -> str:
        row = rows.get(key)
        if row is None:
            return _cell(None)
        if not row.summary.excluded:
            return _interval(row.summary)
        causes = ", ".join(_causes(row.undefined_reasons, row.summary.excluded))
        return f"{_interval(row.summary)}; undefined in {row.summary.excluded} of {row.summary.total} ({causes})"

    def table(*columns: tuple[str, str]) -> str:
        return _run_table(runs, columns, cell)

    return (
        "\n\n### Merge queue\n\n" + _trunk_breakage(summary) + "Only runs with a merge queue have these measures. "
        "An entry is one stay in the queue, so a pull request that returns after an ejection counts again. The cells "
        "give the median [5%, 95%] over the runs where a value is defined, and say how many runs have none.\n\n"
        "| Scenario | Isolation | Maximum group size | Maximum concurrent builds | Build durations |\n"
        "| --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(item.scenario)} | {_isolation(item.isolation)} | {item.max_group_size} | "
            f"{item.max_concurrent_builds} | {'vary' if item.build_durations_vary else 'constant'} |"
            for item in summary.merge_queues
        )
        + "\n\nTimes are in seconds. Enqueue to merge covers entries that merge in the window; ready-to-merge time "
        "above also includes everything before the last enqueue. Enqueue to group start covers entries whose group "
        "starts in the window, whatever happens to them later. An entry ejected for a conflict counts, because it "
        "leaves when its group starts. Entries left at the end have no time to merge, and "
        "those still waiting no time to start, so a growing queue can show short times.\n\n"
        + table(
            ("Enqueue to merge, median", "merge_queue.enqueue_to_merge_median"),
            ("Enqueue to merge, p95", "merge_queue.enqueue_to_merge_p95"),
            ("Merged entries", "all_work.merges"),
            ("Enqueue to group start, median", "merge_queue.enqueue_to_start_median"),
            ("Enqueue to group start, p95", "merge_queue.enqueue_to_start_p95"),
            ("Entries whose group started", "merge_queue.started_entries"),
        )
        + "\n\nQueue length counts all entries: waiting, building, or passed behind an earlier group. "
        "Build-concurrency utilization is the share of the declared build slots in use. It is not runner utilization, "
        "because runner capacity is not modeled.\n\n"
        + table(
            ("Queue length, time average", "merge_queue.length_time_average"),
            ("Queue length, peak", "merge_queue.length_peak"),
            ("Build-concurrency utilization", "merge_queue.build_concurrency_utilization"),
            ("Entries left at the end", "merge_queue.censored_entries"),
        )
        + "\n\nBuilds count if they start in the window. In every run, the five causes add up to all builds. An "
        "earlier ejection is any departure without a merge from an earlier group; if the restarted group then "
        "bisects, its halves count under bisect. Builds per merge divides all builds, also those for entries that "
        "never merge, by the merges in the window; builds for entries left at the end raise it too. Checks per merge "
        "is the mean number of verification attempts of the pull requests merged in the window; group builds are not "
        "included.\n\n"
        + table(
            ("Builds", "merge_queue.builds"),
            ("New group", "merge_queue.new_group_builds"),
            ("Bisect", "merge_queue.bisect_builds"),
            ("Flaky retry", "merge_queue.flaky_retry_builds"),
            ("Member left", "merge_queue.member_left_builds"),
            ("Earlier ejection", "merge_queue.earlier_ejection_builds"),
            ("Builds per merge", "merge_queue.builds_per_merge"),
            ("Checks per merge", "all_work.verification_attempts_per_merge"),
        )
        + "\n\nGroup size counts the members of a group's first build, without those that left for a conflict. "
        "A group whose entries all left for a conflict has no build and does not count. "
        "Each run has its own 5%, median and 95% over the groups that start in the window.\n\n"
        + table(
            ("Groups started", "merge_queue.new_group_builds"),
            ("Group size, 5%", "merge_queue.group_size_p05"),
            ("Group size, median", "merge_queue.group_size_median"),
            ("Group size, 95%", "merge_queue.group_size_p95"),
        )
        + "\n\nEvery entry that leaves in the window either merges or is ejected for one of these reasons. "
        "Superseded is always zero, because no queued pull request gets a new revision in this model. Failures, "
        "conflicts and exhausted retries are also always zero in a scenario that leaves their probability at zero, "
        "the default; resolved-scenarios.json has the values.\n\n"
        + table(
            ("Merged", "all_work.merges"),
            ("Member failure", "merge_queue.member_failure_ejections"),
            ("Merge conflict", "merge_queue.merge_conflict_ejections"),
            ("Retries exhausted", "merge_queue.retry_exhausted_ejections"),
            ("Abandoned", "merge_queue.abandoned_ejections"),
            ("Superseded", "merge_queue.superseded_ejections"),
        )
    )


def _isolation(rule: str) -> str:
    return markdown(rule) + (" (optimistic bound)" if rule == "oracle_isolation" else "")


def _queue_comparisons(summary: Summary) -> str:
    """Say what a reader of the paired deltas must know about the queues."""
    if not summary.merge_queues:
        return ""

    def named(items: list[MergeQueueSettings]) -> str:
        return ", ".join(markdown(item.scenario) for item in items)

    rules = {
        rule: [item for item in summary.merge_queues if item.isolation == rule]
        for rule in ("oracle_isolation", "bisect")
    }
    varying = [item for item in summary.merge_queues if item.build_durations_vary]
    return (
        _trunk_breakage(summary)
        + "Isolation of failing members: "
        + "; ".join(f"{_isolation(rule)} in {named(items)}" for rule, items in rules.items() if items)
        + ". Both rules know whether a red build flaked or has a failing member. A real queue cannot tell, so both can "
        "understate time and builds. With flaky builds, runs that group entries differently can also see different "
        "failures.\n\n"
        + (
            f"Build durations vary in {named(varying)}. Runs with different group sizes mostly draw different "
            "durations, so one paired run can favor either size by chance. Compare them over many replications.\n\n"
            if varying
            else ""
        )
    )


def _undefined(pair: Comparison, measure: str, excluded: int) -> str:
    causes = _causes(pair.undefined_reasons.get(measure, {}), excluded)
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
        + "\n\nPaired deltas of other measures. "
        + _review_queue(summary, "The all&#95;work queue measures")
        + "A difference between two medians is not the change for any one "
        "pull request, because each run completes its own set of them.\n\n"
        "| Assumption | Scenario | Compared with | Measure | Paired delta | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(
            f"{runs(pair)} {markdown(measure)} ({COMPARED_MEASURES[measure]}) | {_range(stats)} | "
            f"{_undefined(pair, measure, stats.excluded)} |"
            for pair in summary.comparisons
            for measure, stats in pair.other_measures.items()
            if summary.merge_queues or not measure.startswith("merge_queue.")
        )
    )


def _added_arrivals(summary: Summary) -> str:
    if not summary.comparisons:
        return ""

    def row(pair: Comparison) -> str:
        (assumption, scenario), (other_assumption, other) = pair.sides
        arrivals = pair.other_measures.get("all_work.arrivals")
        ratio = pair.merges_per_added_arrival
        excluded = pair.absolute.total if ratio is None else ratio.excluded
        return (
            f"| {markdown(assumption)} | {markdown(scenario)} | {markdown(other_assumption)} / {markdown(other)} | "
            + " | ".join(_cell(None) if stats is None else _range(stats) for stats in (pair.absolute, arrivals, ratio))
            + f" | {_undefined(pair, MERGES_PER_ADDED_ARRIVAL, excluded)} |"
        )

    return (
        "\n\n### Merge difference per added arrival\n\n"
        + _trunk_breakage(summary)
        + "Each difference is the named run minus the run it is compared with. In each replication, the difference in "
        "all-work merges is divided by the difference in arrivals. This needs more arrivals in the window of the named "
        "run, and two runs that differ only in additive demand: same assumption set, duty, review bypass and "
        "merge queue. Otherwise the pair is undefined. The value can be negative or above one, for example when work "
        "moves across the edges of the window. It is not a probability and does not count resolved issues. The cells "
        "give the median [5%, 95%] over the pairs defined for that column, so dividing the two differences need not "
        "give the last value.\n\n"
        "| Assumption | Scenario | Compared with | Merge difference | Arrival difference | "
        "Merge difference per added arrival | Undefined pairs |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n" + "\n".join(row(pair) for pair in summary.comparisons)
    )


def _overrides(summary: Summary) -> str:
    if summary.origin_assumptions is None and MODEL_EFFORT_REPLACED in summary.limitations:
        return f"\n\nOverrides by origin: {markdown('not_recorded')}. See resolved-scenarios.json."
    if not summary.origin_assumptions:
        return ""
    return (
        "\n\nThese assumption sets change review effort or requested changes for pull requests of a declared origin. "
        "The values are assumed, and have no effect in a run without pull requests of that origin:\n\n"
        + "\n".join(
            f"- {markdown(item.assumption)}, {markdown(item.origin)}: {', '.join(item.overridden)}"
            for item in summary.origin_assumptions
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
        + _trunk_breakage(summary)
        + "Direction is the sign of the median paired merge delta above. It covers merge counts only, "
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
    clocked = {f"{name}_{quantile}" for _, name, _ in CLOCKS for quantile in ("median", "p95")}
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
        + _trunk_breakage(summary)
        + "Load-response metrics: run-level median [central 90% range], not pooled PR observations. "
        "Undefined runs are excluded explicitly; null is not zero. "
        + _review_queue(summary, "Here, queue and backlog measures")
        + "Review clocks, open work and reviewer service follow in their own tables.\n\n"
        "| Assumption | Scenario | Population.metric | Median [5%, 95%]; defined/requested |\n"
        "| --- | --- | --- | --- |\n"
        + "\n".join(
            f"| {markdown(row.assumption)} | {markdown(row.scenario)} | "
            f"{markdown(row.metric)} | {_range(row.summary)} |"
            for row in summary.rows
            if row.metric.split(".", 1)[-1] not in clocked
            and not row.metric.startswith(("review_service.", "merge_queue."))
        )
        + _clocks(summary)
        + _workload(summary)
        + _merge_queue(summary),
        f"## Uncertainty and robustness — {label}\n\n"
        "Monte Carlo estimation error is separate from run-to-run variation and assumption uncertainty. "
        "Named assumption sets are not a probability distribution. All probabilities below are conditional "
        "on the model and the named assumption set. More merges is a direction, not a policy recommendation.\n\n"
        + _queue_comparisons(summary)
        + _comparisons(summary)
        + "\n\n"
        + _review_queue(summary, "The backlog thresholds below")
        + "Backlog threshold exceedance (strictly above the declared threshold):\n\n"
        + "\n".join(
            f"- {markdown(row.assumption)} / {markdown(row.scenario)} / {markdown(row.metric)}: "
            f"{_probability(row.event_probability)}"
            for row in summary.rows
            if row.event_probability is not None
        )
        + _added_arrivals(summary)
        + _directions(summary),
        f"## Assumptions and data coverage — {label}\n\n"
        f"Training cutoff: {markdown(summary.evidence.training_cutoff or 'not supplied')}. "
        "See model-card.json for provenance and resolved-scenarios.json for exact parameters, calendars, "
        "local timezone and UTC bounds. Effort is assumed active service, never observed elapsed delay.\n\n"
        + "\n".join(f"- {markdown(limit)}" for limit in summary.limitations)
        + _overrides(summary),
        f"## Interpretation — {label}\n\n"
        "The model covers CI-before-review, one-required-review, a central FIFO queue and declared duty. "
        "It does not emulate branch protection. "
        + (
            "The FIFO queue is the review queue; some scenarios add a merge queue. Validation replays never use one. "
            if summary.merge_queues
            else ""
        )
        + "Latencies are completion-conditioned; read them alongside "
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

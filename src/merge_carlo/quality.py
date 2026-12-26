"""Quality signals by evidence tier: the contract of the operator's file and a descriptive summary.

No signal is ever counted in another tier, and nothing here estimates how often defects occur.
"""

import hashlib
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from statistics import median
from typing import Annotated, Literal, Self, cast

from pydantic import AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from merge_carlo.attribution import Origin, ProvenanceBasis
from merge_carlo.completeness import ci_summary
from merge_carlo.store import Identifier

_MAX_SIGNALS = 10_000
_MAX_EXAMINED = 100_000
_LISTED_SIGNALS = 20
_ORIGINS: tuple[Origin, ...] = ("human", "ai", "non_ai_automation", "unknown")
# What says that a check did not pass; `error` is a state of commit statuses. Anything else but a success is
# inconclusive: a cancelled, skipped, stale or waiting check gave no result, and a neutral one no verdict.
_FAILED = ("failure", "timed_out", "startup_failure", "error")
_CONCLUSIVE = ("success", *_FAILED)

type _Row = dict[str, object]


def dated(value: object) -> object:
    """Reject numbers, also quoted ones, which would be read as seconds since 1970."""
    if isinstance(value, (int, float)) or (isinstance(value, str) and ":" not in value):
        raise ValueError("must be a date and time with an offset, such as 2026-01-31T00:00:00Z")
    return value


def _utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("is out of range") from None


_Time = Annotated[AwareDatetime, BeforeValidator(dated), AfterValidator(_utc)]
_Severity = Literal["critical", "high", "medium", "low", "unknown"]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Window(_Contract):
    start: _Time = Field(description="Inclusive.")
    end: _Time = Field(description="Exclusive.")

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class PullRequestLink(_Contract):
    """The pull request whose change the signal is about, as somebody established it. It is never guessed."""

    number: Identifier
    basis: ProvenanceBasis = Field(description="How the link was established.")


class Signal(_Contract):
    id: Identifier = Field(description="Your own number for the signal, unique in the file.")
    at: _Time = Field(description="When it was found. For a revert or remediation change, when it was integrated.")
    pull_request: PullRequestLink | None = Field(
        default=None, description="Leave out if unknown. The signal is then counted as unlinked."
    )


class ConfirmedDefect(Signal):
    severity: _Severity = "unknown"
    detected_by: Literal["test", "review", "static_analysis", "monitoring", "user_report", "other", "unknown"] = (
        "unknown"
    )


class ProductionIncident(Signal):
    severity: _Severity = "unknown"


class ActiveWork(_Contract):
    seconds: int = Field(strict=True, ge=0, le=2**53, description="Active work, never elapsed time.")
    basis: ProvenanceBasis


class RemediationChange(Signal):
    remediates: Identifier | None = Field(default=None, description="The ID of a signal of another tier in this file.")
    active_work: ActiveWork | None = None


class SignalTier(_Contract):
    """What was looked for and when. A tier that is left out is unavailable, not zero."""

    window: Window = Field(description="When signals of this tier were looked for.")
    completeness: Literal["complete", "partial"] = Field(
        description="complete: every signal of this tier in the window that you know of is listed."
    )
    basis: ProvenanceBasis = Field(description="Where the signals of this tier come from.")
    signals: tuple[Signal, ...] = Field(fail_fast=True, max_length=_MAX_SIGNALS)

    @model_validator(mode="after")
    def inside_window(self) -> Self:
        if any(not self.window.start <= signal.at < self.window.end for signal in self.signals):
            raise ValueError("every signal must be inside the window")
        return self


class StaticAnalysisTier(SignalTier):
    examined_pull_requests: tuple[Identifier, ...] | None = Field(
        default=None,
        fail_fast=True,
        max_length=_MAX_EXAMINED,
        description="Numbers of all pull requests that were analyzed, also those without a finding.",
    )

    @model_validator(mode="after")
    def examined_are_distinct_and_cover_findings(self) -> Self:
        if self.examined_pull_requests is not None:
            examined = set(self.examined_pull_requests)
            if len(examined) != len(self.examined_pull_requests):
                raise ValueError("examined_pull_requests must be unique")
            if any(signal.pull_request and signal.pull_request.number not in examined for signal in self.signals):
                raise ValueError("examined_pull_requests must include every pull request with a finding")
        return self


class ConfirmedDefectTier(SignalTier):
    signals: tuple[ConfirmedDefect, ...] = Field(fail_fast=True, max_length=_MAX_SIGNALS)


class ProductionIncidentTier(SignalTier):
    signals: tuple[ProductionIncident, ...] = Field(fail_fast=True, max_length=_MAX_SIGNALS)


class RemediationTier(SignalTier):
    signals: tuple[RemediationChange, ...] = Field(fail_fast=True, max_length=_MAX_SIGNALS)


class QualitySignals(_Contract):
    """Quality signals an operator declares. Failed checks come from the dataset, so they have no place here."""

    schema_version: Literal[1]
    repository_id: Identifier = Field(description="GitHub's numeric ID of the repository in the dataset.")
    static_analysis_finding: StaticAnalysisTier | None = None
    confirmed_defect: ConfirmedDefectTier | None = None
    production_incident: ProductionIncidentTier | None = None
    revert: SignalTier | None = None
    remediation_change: RemediationTier | None = None

    def tiers(self) -> dict[str, SignalTier | None]:
        return {name: getattr(self, name) for name in _DECLARED_TIERS}

    def tier_of(self) -> dict[int, str]:
        """Map each signal ID to its tier."""
        return {signal.id: name for name, tier in self.tiers().items() if tier for signal in tier.signals}

    @model_validator(mode="after")
    def distinct_ids_and_known_references(self) -> Self:
        tier_of = self.tier_of()
        if len(tier_of) != sum(len(tier.signals) for tier in self.tiers().values() if tier):
            raise ValueError("signal IDs must be unique in the file")
        for signal in self.remediation_change.signals if self.remediation_change else ():
            if signal.remediates and tier_of.get(signal.remediates) in (None, "remediation_change"):
                raise ValueError("remediates must be the ID of a signal of another tier in this file")
        return self


_DECLARED_TIERS = ("static_analysis_finding", "confirmed_defect", "production_incident", "revert", "remediation_change")
_TITLES = {
    "pre_merge_failure": "Pre-merge CI or test failure",
    "static_analysis_finding": "Static-analysis finding",
    "confirmed_defect": "Confirmed functional defect",
    "production_incident": "Production incident or regression",
    "revert": "Revert",
    "remediation_change": "Remediation change",
}
_UNAVAILABLE = {"source": "signals_file", "status": "unavailable", "signals": None, "denominator": None}
_NOT_RECORDED = (
    "assisted or agent-authored work",
    "tool or agent family and version",
    "autonomy level",
    "human intervention and revision effort",
    "agent iterations",
    "test and tool use",
    "reviewer engagement",
    "repository instructions",
)
_NOTES = (
    "A signal counts only in its own tier. A failed check, static-analysis finding or revert is not a defect, and an "
    "incident is not counted as a confirmed defect, even if a remediation change names it.",
    "Pull requests with a signal are counts beside the number that could have had one, not defect rates. Unlinked "
    "signals, late detection and incomplete data make them too low.",
    "Work origins are shown side by side without a ranking. A difference between them does not show that the origin "
    "caused it, and unknown origin is a valid result.",
)


def _rows(data: Mapping[str, object], name: str) -> list[_Row]:
    return cast(list[_Row], data[name])


def _time(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value else None


def _text(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _counts(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def _spread(seconds: list[float]) -> dict[str, object]:
    return {
        "measured": len(seconds),
        "minimum_seconds": min(seconds, default=None),
        "median_seconds": median(seconds) if seconds else None,
        "maximum_seconds": max(seconds, default=None),
    }


def _denominator(
    definition: str, covered: Collection[object] | None, linked: set[object], origins: Mapping[object, str]
) -> _Row:
    """Count pull requests with a signal beside those that the tier covers. None is an unknown denominator."""
    inside = linked if covered is None else linked & set(covered)
    totals = None if covered is None else Counter(origins.get(pr_id, "unknown") for pr_id in covered)
    found = Counter(origins.get(pr_id, "unknown") for pr_id in inside)
    return {
        "definition": definition,
        "pull_requests": None if covered is None else len(covered),
        "with_signal": len(inside),
        "with_signal_outside": len(linked - inside),
        "by_origin": {
            origin: {"pull_requests": None if totals is None else totals[origin], "with_signal": found[origin]}
            for origin in _ORIGINS
        },
    }


def _reported_at(row: _Row) -> datetime | None:
    """Return when a check ended or, if it has not, started. A commit status has only the time of its report."""
    return _time(row["completed_at"] or row["created_at"] or (None if row["conclusion"] else row["started_at"]))


def _is_after(at: datetime | None, merged_at: datetime | None) -> bool:
    return at is not None and merged_at is not None and at > merged_at


def _superseded(rows: list[_Row]) -> set[object]:
    """Find the commit statuses that a later one of the same check replaced. GitHub keeps every report."""
    seen: set[object] = set()
    replaced: set[object] = set()
    for row in sorted(rows, key=lambda row: (str(row["created_at"]), cast(int, row["id"])), reverse=True):
        code = cast(_Row, row["check"] or {}).get("code")
        if row["source"] == "commit_status" and code:
            key = (row["pr_id"], code)
            if key in seen:
                replaced.add((row["pr_id"], row["id"]))
            seen.add(key)
    return replaced


def _pre_merge(data: Mapping[str, object], origins: Mapping[object, str]) -> _Row:
    """Describe the stored checks of head commits. A pull request without a conclusive check is unknown, not passed."""
    merged = {row["id"]: _time(row["merged_at"]) for row in _rows(data, "pull_requests")}
    complete = {
        row["pr_id"]
        for row in _rows(data, "collection_status")
        if row["kind"] == "ci_observations" and row.get("scope") is None and row["status"] == "complete"
    }
    conclusions: Counter[str] = Counter()
    conclusive, failed = set(), set()
    results: list[datetime] = []
    unfinished = undated = 0
    # The head commit can also be on trunk, whose later checks GitHub lists for the same commit.
    checks = [row for row in _rows(data, "ci_observations") if row["scope"] in (None, "pull_request_head")]
    before = [row for row in checks if not _is_after(_reported_at(row), merged[row["pr_id"]])]
    superseded = _superseded(before)
    for row in before:
        if row["conclusion"] is None:
            unfinished += row["source"] != "commit_status" or (row["pr_id"], row["id"]) not in superseded
            continue
        at = _reported_at(row)
        if at is None and merged[row["pr_id"]]:
            undated += 1
            continue
        conclusions[cast(str, row["conclusion"])] += 1
        if at:
            results.append(at)
        if row["conclusion"] in _CONCLUSIVE:
            conclusive.add(row["pr_id"])
        if row["conclusion"] in _FAILED:
            failed.add(row["pr_id"])
    ci = ci_summary(data)
    requested = cast(int, ci["requested"])
    return {
        "source": "dataset",
        # Never complete: earlier head commits are not read, and GitHub deletes old checks.
        "status": "partial" if conclusive else "unavailable",
        "reason": None if conclusive else "no_conclusive_check" if requested else "not_requested",
        "window": {"start": _text(min(results)), "end": _text(max(results))} if results else None,
        "basis": "observed",
        "signals": sum(conclusions[name] for name in _FAILED) if conclusive else None,
        "denominator": _denominator(
            "pull requests whose checks were read completely and include a success or failure before the merge",
            conclusive & complete,
            failed,
            origins,
        )
        if conclusive
        else None,
        "linkage": "GitHub's checks of the pull request's last known head commit",
        "conclusions": dict(sorted(conclusions.items())),
        "missing": {
            "pull_requests_not_requested": len(merged) - requested,
            "pull_requests_incomplete": ci["incomplete"],
            "pull_requests_without_conclusive_check": len(complete - conclusive),
            "checks_unfinished": unfinished,
            "checks_after_merge": len(checks) - len(before),
            "checks_undated": undated,
        },
    }


def _declared(
    tier: SignalTier | None,
    tier_of: Mapping[int, str],
    pulls: Mapping[object, _Row],
    origins: Mapping[object, str],
    retrieved_at: datetime,
) -> _Row:
    if tier is None:
        return {**_UNAVAILABLE, "reason": "not_declared", "window": None, "basis": None}
    window = tier.window
    declared: _Row = {"window": {"start": _text(window.start), "end": _text(window.end)}, "basis": tier.basis}
    if not tier.signals and tier.completeness == "partial":
        return {**_UNAVAILABLE, "reason": "partial_without_signals", **declared}
    merged = {pr_id: _time(row["merged_at"]) for pr_id, row in pulls.items()}
    ids = {row["number"]: pr_id for pr_id, row in pulls.items()}
    outside, linked = [], set()
    timing = {"after_merge": 0, "before_merge": 0, "unknown": 0}
    delays: list[float] = []
    for signal in tier.signals:
        link = signal.pull_request
        pr_id = ids.get(link.number) if link else None
        if pr_id is None:
            timing["unknown"] += 1
            if link:
                outside.append({"signal": signal.id, "pull_request": link.number})
            continue
        linked.add(pr_id)
        merged_at, observed_at = merged[pr_id], _time(pulls[pr_id]["observed_at"])
        if merged_at and signal.at >= merged_at:
            timing["after_merge"] += 1
            delays.append((signal.at - merged_at).total_seconds())
        elif merged_at or (observed_at and signal.at <= observed_at):
            timing["before_merge"] += 1
        else:
            timing["unknown"] += 1

    if isinstance(tier, StaticAnalysisTier):
        definition = "pull requests in the dataset that the file lists as examined"
        covered, missing, follow_up = None, {}, None
        if tier.examined_pull_requests is not None:
            covered = {ids[number] for number in tier.examined_pull_requests if number in ids}
            missing = {"examined_outside_dataset": len(tier.examined_pull_requests) - len(covered)}
    else:
        definition = "pull requests in the dataset that were merged inside the window"
        inside = {pr_id: at for pr_id, at in merged.items() if at and window.start <= at < window.end}
        covered = set(inside)
        missing = {
            "merged_outside_window": sum(at is not None for at in merged.values()) - len(inside),
            "not_merged": sum(at is None for at in merged.values()),
        }
        follow_up = _spread([(window.end - at).total_seconds() for at in inside.values()])
    result: _Row = {
        "source": "signals_file",
        "status": tier.completeness,
        "reason": None,
        **declared,
        "signals": len(tier.signals),
        "denominator": _denominator(definition, covered, linked, origins),
        "linkage": {
            "basis": _counts(signal.pull_request.basis for signal in tier.signals if signal.pull_request),
            "unlinked": sum(signal.pull_request is None for signal in tier.signals),
            "outside_dataset": {"count": len(outside), "listed": outside[:_LISTED_SIGNALS]},
        },
        "timing": timing,
        "missing": missing,
        "follow_up": follow_up,
        "window_ends_after_retrieval": window.end > retrieved_at,
    }
    if isinstance(tier, ConfirmedDefectTier | ProductionIncidentTier):
        result["severity"] = _counts(signal.severity for signal in tier.signals)
        result["detection_delay"] = _spread(delays)
    if isinstance(tier, ConfirmedDefectTier):
        result["detected_by"] = _counts(signal.detected_by for signal in tier.signals)
    if isinstance(tier, RemediationTier):
        work = [change.active_work for change in tier.signals if change.active_work]
        result["remediates"] = _counts(
            tier_of[change.remediates] if change.remediates else "not_stated" for change in tier.signals
        )
        result["active_work"] = {
            "stated": len(work),
            "seconds": sum(item.seconds for item in work) if work else None,
            "basis": _counts(item.basis for item in work),
        }
    return result


def quality_summary(data: Mapping[str, object], signals: QualitySignals) -> dict[str, object]:
    """Describe every tier of one extraction, separately and without a rate."""
    pulls: dict[object, _Row] = {row["id"]: row for row in _rows(data, "pull_requests")}
    origins = {row["pr_id"]: cast(str, row["origin"]) for row in _rows(data, "derived_features")}
    retrieved_at = datetime.fromisoformat(cast(dict[str, str], data["manifest"])["retrieved_at"])
    tier_of = signals.tier_of()
    declared = {name: _declared(tier, tier_of, pulls, origins, retrieved_at) for name, tier in signals.tiers().items()}
    return {
        "signals_schema_version": signals.schema_version,
        "signals_content_hash": hashlib.sha256(signals.model_dump_json().encode()).hexdigest(),
        "tiers": {"pre_merge_failure": _pre_merge(data, origins), **declared},
        "not_recorded": list(_NOT_RECORDED),
        "unsupported": {
            name: {"value": None, "reason": "unsupported_in_v0_1"}
            for name in ("defect_escape_rate", "security_risk_change", "policy_safety")
        },
        "notes": list(_NOTES),
    }


def _named(counts: object) -> str:
    return ", ".join(f"{name.replace('_', ' ')} {count}" for name, count in cast(dict[str, int], counts).items())


def _days(value: object) -> str:
    spread = cast(dict[str, float], value)
    if not spread["measured"]:
        return "not measured"
    parts = (f"{name} {spread[f'{name}_seconds'] / 86_400:.1f}" for name in ("minimum", "median", "maximum"))
    return f"{', '.join(parts)} days ({spread['measured']} measured)"


def _details(tier: _Row) -> list[str]:
    """Render what the two tables leave out."""
    lines = []
    denominator = cast(_Row | None, tier["denominator"])
    if denominator:
        lines.append(
            f"Denominator: {denominator['definition']}. Other pull requests with a signal: "
            f"{denominator['with_signal_outside']}."
        )
    if "conclusions" in tier:
        lines += [
            f"Link: {tier['linkage']}.",
            f"Conclusions of checks before the merge: {_named(tier['conclusions']) or 'none'}. Counted as failures: "
            f"{', '.join(_FAILED).replace('_', ' ')}. Every conclusion except these and success gives no verdict.",
            "The window runs from the first to the last stored result. Every stored attempt counts, so a later success "
            "does not remove a failure. A success may follow failures that nobody recorded. Only the last known head "
            "commit was read, and GitHub deletes old checks.",
        ]
    elif "linkage" in tier:
        linkage = cast(_Row, tier["linkage"])
        outside = cast(_Row, linkage["outside_dataset"])
        listed = cast(list[_Row], outside["listed"])
        named = ", ".join(f"signal {row['signal']} names number {row['pull_request']}" for row in listed)
        more = ", and more" if cast(int, outside["count"]) > len(listed) else ""
        lines += [
            f"Basis of the links: {_named(linkage['basis']) or 'none'}. Signals without a link: {linkage['unlinked']}. "
            f"Signals that name a pull request outside the dataset: {outside['count']}"
            f"{f' ({named}{more})' if named else ''}.",
            f"Signals by time relative to the merge of the linked pull request: {_named(tier['timing'])}.",
        ]
    if tier.get("follow_up"):
        lines.append(
            f"Time from merge to the end of the window: {_days(tier['follow_up'])}. Later signals are missing."
        )
    if "severity" in tier:
        lines += [
            f"Severity: {_named(tier['severity']) or 'none'}.",
            f"Time from merge to detection: {_days(tier['detection_delay'])}. Undetected cases are missing.",
        ]
    if "detected_by" in tier:
        lines.append(f"Detected by: {_named(tier['detected_by']) or 'none'}.")
    if "remediates" in tier:
        work = cast(_Row, tier["active_work"])
        stated = f"{work['seconds']} seconds ({_named(work['basis'])})" if work["stated"] else "unknown"
        lines += [
            f"Remediated signals by tier: {_named(tier['remediates']) or 'none'}. This does not count them again.",
            f"Active work: {stated}. Changes that state it: {work['stated']} of {tier['signals']}.",
        ]
    if tier.get("window_ends_after_retrieval"):
        lines.append("The window ends after the dataset was read. Later pull requests and merges are missing.")
    if tier.get("missing"):
        lines.append(f"Not covered: {_named(tier['missing'])}.")
    return lines


def _without_pull_request(tier: _Row) -> int:
    if tier["source"] == "dataset":
        return 0
    linkage = cast(_Row, tier["linkage"])
    return cast(int, linkage["unlinked"]) + cast(dict[str, int], linkage["outside_dataset"])["count"]


def render_quality(summary: Mapping[str, object]) -> list[str]:
    """Render `quality_summary` as Markdown lines."""
    tiers = {title: cast(dict[str, _Row], summary["tiers"])[name] for name, title in _TITLES.items()}
    lines = [
        "## Quality signals",
        "",
        *(f"- {note}" for note in cast(list[str], summary["notes"])),
        "",
        "| Evidence tier | Status | Observation window | Signals | Basis |",
        "|---|---|---|---:|---|",
    ]
    for title, tier in tiers.items():
        window = cast(dict[str, str] | None, tier["window"])
        status = f"{tier['status']} ({tier['reason']})" if tier["reason"] else tier["status"]
        signals = "n/a" if tier["signals"] is None else tier["signals"]
        interval = f"{window['start']} to {window['end']}" if window else "n/a"
        lines.append(f"| {title} | {status} | {interval} | {signals} | {tier['basis'] or 'n/a'} |")
    lines += [
        "",
        "Pull requests with at least one signal, of those that the tier covers, by declared work origin. The last "
        "column counts signals that belong to none of them, because they name no pull request or one outside the "
        "dataset:",
        "",
        f"| Evidence tier | All | {' | '.join(_ORIGINS)} | Signals without a known pull request |",
        f"|---|{'---:|' * (len(_ORIGINS) + 2)}",
    ]
    for title, tier in tiers.items():
        denominator = cast(_Row | None, tier["denominator"])
        if denominator is None:
            cells = ["unavailable"] * (len(_ORIGINS) + 2)
        else:
            groups = [denominator, *cast(dict[str, _Row], denominator["by_origin"]).values()]
            cells = [
                f"{group['with_signal']} of {'unknown' if group['pull_requests'] is None else group['pull_requests']}"
                for group in groups
            ]
            cells.append(str(_without_pull_request(tier)))
        lines.append(f"| {title} | {' | '.join(cells)} |")
    for title, tier in tiers.items():
        details = _details(tier)
        if details:
            lines += ["", f"### {title}", "", *(f"- {line}" for line in details)]
    unsupported = ", ".join(f"`{name}`" for name in cast(_Row, summary["unsupported"]))
    lines += [
        "",
        "### Not recorded or unsupported",
        "",
        f"- Not recorded about agent work: {', '.join(cast(list[str], summary['not_recorded']))}.",
        f"- Unsupported and `null`: {unsupported}.",
    ]
    return lines


def describe_quality(summary: Mapping[str, object]) -> list[str]:
    """Render `quality_summary` as message lines."""
    tiers = cast(dict[str, _Row], summary["tiers"])
    lines = ["Quality signals by tier: " + ", ".join(f"{name} {tier['status']}" for name, tier in tiers.items()) + "."]
    linkages = [cast(_Row, tier["linkage"]) for tier in tiers.values() if "timing" in tier]
    outside = sum(cast(dict[str, int], linkage["outside_dataset"])["count"] for linkage in linkages)
    if outside:
        lines.append(f"Quality signals that name a pull request outside the dataset: {outside}.")
    return lines

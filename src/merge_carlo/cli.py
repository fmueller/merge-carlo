"""Command-line entry point for the offline collection and experiment workflow."""

import json
import os
import re
import stat
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, cast
from uuid import UUID

import typer
from typer._click.exceptions import ClickException

from merge_carlo import __version__
from merge_carlo.artifacts import Evidence, write_experiment
from merge_carlo.attribution import AttributionConfig
from merge_carlo.calibration import calibrate_model, describe_pipeline, describe_pipeline_access, write_calibration
from merge_carlo.cohort import SourceError, collect_cohort
from merge_carlo.completeness import (
    ci_summary,
    delivery_summary,
    describe_access,
    describe_ci,
    describe_delivery,
    describe_incomplete,
    describe_missing_reviewers,
    describe_queue,
    describe_stop,
    describe_unknown_dismissals,
    dismissal_counts,
    incomplete_collections,
    queue_summary,
    refused_access,
    stop_summary,
    stopped_by,
)
from merge_carlo.configuration import export_schemas, load_quality_signals, load_scenario_config
from merge_carlo.demo import demo_experiment
from merge_carlo.experiment import load_model
from merge_carlo.experiment import report as render_saved_report
from merge_carlo.experiment import simulate as run_simulation
from merge_carlo.features import INCOMPLETE_HINT, IncompleteCollectionError, build_features
from merge_carlo.github import CredentialError, GitHubTransport, TransportLimits
from merge_carlo.holdout import prepare_holdout, read_assumptions, read_coverage, read_human_reviewers
from merge_carlo.inspection import ExtractionError, InspectionError, read_dataset, write_inspection
from merge_carlo.output import OutputError
from merge_carlo.quality import describe_quality
from merge_carlo.simulation.messages import quoted
from merge_carlo.store import (
    ProjectedStore,
    StorageError,
    StoreError,
    WorkspaceKey,
    dataset_content_hash,
    new_dataset,
)
from merge_carlo.validation import EvidenceError, load_validation_evidence, run_validation, write_validation


class JsonTyperGroup(typer.core.TyperGroup):
    """Keep Typer's normal errors unless global JSON output was requested."""

    def main(self, *args: Any, **kwargs: Any) -> Any:
        supplied_args = kwargs.get("args", args[0] if args else None)
        arguments = list(sys.argv[1:] if supplied_args is None else supplied_args)
        if "--json" not in arguments:
            return super().main(*args, **kwargs)
        arguments = ["--json", *(argument for argument in arguments if argument != "--json")]
        if args:
            args = (arguments, *args[1:])
        else:
            kwargs["args"] = arguments
        standalone_mode = bool(kwargs.get("standalone_mode", True))
        kwargs["standalone_mode"] = False
        try:
            result = super().main(*args, **kwargs)
        except ClickException as exc:
            typer.echo(json.dumps({"exit_code": exc.exit_code, "message": exc.format_message(), "status": "error"}))
            if standalone_mode:
                raise SystemExit(exc.exit_code) from None
            return exc.exit_code
        if standalone_mode and isinstance(result, int):
            raise SystemExit(result)
        return result


app = typer.Typer(
    name="merge-carlo",
    cls=JsonTyperGroup,
    help="Simulate how human and AI changes get from review to production.",
    no_args_is_help=True,
)


def _emit(ctx: typer.Context, message: str, exit_code: int = 0, *, err: bool | None = None) -> None:
    json_output = bool(ctx.find_root().params.get("json_output"))
    if json_output:
        typer.echo(
            json.dumps({"exit_code": exit_code, "message": message, "status": "ok" if exit_code == 0 else "error"})
        )
    else:
        typer.echo(message, err=exit_code != 0 if err is None else err)


def _print_version(ctx: typer.Context, parameter: object, value: bool) -> None:
    if value:
        _emit(ctx, __version__)
        raise typer.Exit(code=0)


class OptionError(ValueError):
    """The message names the option, so every command can print it."""


def _date(option: str, value: str) -> datetime:
    """Read an ISO 8601 date and refuse one that UTC cannot hold."""
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise OptionError(f"{option} is not an ISO 8601 date and time, such as 2026-01-31T09:00:00Z") from None
    if result.tzinfo is not None:
        try:
            result.astimezone(UTC)
        except OverflowError:
            raise OptionError(f"{option} is outside the years 1 to 9999 in UTC; choose another date") from None
    return result


def _reason(error: OSError) -> str:
    """Return what the operating system says, without the path that the error also holds."""
    return f" ({error.strerror})" if error.strerror else ""


def _mode(path: Path) -> int:
    """Return the file mode, or 0 if nothing is there. From Python 3.14 on, `Path.is_file` also hides other errors."""
    try:
        return path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return 0


@app.callback()
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_print_version, is_eager=True, help="Print the version and exit."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", is_eager=True, help="Write one JSON object per console message."),
    ] = False,
) -> None:
    """merge-carlo simulates how human and AI changes get from review to production, offline."""


@app.command()
def schema(
    ctx: typer.Context,
    out: Annotated[Path, typer.Option(help="Empty or absent directory for versioned JSON Schemas.")],
) -> None:
    """Export the JSON Schemas of assumption, scenario and quality-signal files."""
    try:
        export_schemas(out)
    except (OSError, ValueError):
        _emit(ctx, "Cannot export schemas: invalid or inaccessible output.", 2)
        raise typer.Exit(code=2) from None
    _emit(ctx, f"Configuration schemas: {out}")


@app.command()
def demo(
    ctx: typer.Context,
    out: Annotated[Path, typer.Option(help="Directory for synthetic artifacts; must be empty or absent.")],
    seed: Annotated[int, typer.Option(min=0, help="Root random seed.")] = 42,
    replications: Annotated[int, typer.Option(min=1, help="Paired replications per scenario.")] = 200,
) -> None:
    """Run the SYNTHETIC offline demo without credentials or network access."""
    try:
        write_experiment(demo_experiment(seed, replications), Evidence(synthetic=True, training_cutoff=None), out)
    except (ValueError, OSError) as exc:
        _emit(ctx, f"Cannot write demo: {exc}", 2)
        raise typer.Exit(code=2) from exc
    _emit(ctx, f"SYNTHETIC demo: {out / 'report.md'}")
    _emit(ctx, "Only the base assumption set was run. Full sensitivity has not been run.")


@app.command()
def simulate(
    ctx: typer.Context,
    model: Annotated[Path, typer.Option(help="Versioned calibrated model.json artifact.")],
    scenarios: Annotated[Path, typer.Option(help="Versioned scenario and execution YAML.")],
    out: Annotated[
        Path, typer.Option(help="Directory for the experiment bundle; empty or absent without --overwrite.")
    ],
    assumptions: Annotated[
        Path | None,
        typer.Option(help="Versioned YAML of named assumption sets; replaces the model's review effort."),
    ] = None,
    overwrite: Annotated[
        bool, typer.Option(help="Replace an existing experiment bundle; any other directory is refused.")
    ] = False,
) -> None:
    """Run a persisted, offline experiment from model and scenario artifacts."""
    try:
        notices = run_simulation(model, scenarios, out, assumptions_path=assumptions, overwrite=overwrite)
    except OverflowError as exc:
        # Errors about the dates of a scenario file already name it. What is left starts at the cutoff of the model.
        advice = "set execution.observation_start in the scenario file, or calibrate with another cutoff"
        _emit(ctx, f"Cannot simulate: {exc}; {advice}.", 2)
        raise typer.Exit(code=2) from exc
    except (OSError, ValueError) as exc:
        _emit(ctx, f"Cannot simulate: {exc}", 2)
        raise typer.Exit(code=2) from exc
    _emit(ctx, f"Experiment: {out / 'report.md'}")
    for notice in notices:
        _emit(ctx, notice)


@app.command()
def report(
    ctx: typer.Context,
    results: Annotated[Path, typer.Option(help="Saved experiment artifact directory.")],
    validation: Annotated[Path, typer.Option(help="Saved validation.json artifact.")],
    out: Annotated[Path, typer.Option(help="Report Markdown file to write atomically.")],
    overwrite: Annotated[bool, typer.Option(help="Replace an existing report file explicitly.")] = False,
) -> None:
    """Render saved experiment and validation artifacts without simulation."""
    try:
        render_saved_report(results, validation, out, overwrite=overwrite)
    except (OSError, ValueError) as exc:
        _emit(ctx, f"Cannot report: {exc}", 2)
        raise typer.Exit(code=2) from exc
    _emit(ctx, f"Report: {out}")


@app.command()
def collect(
    ctx: typer.Context,
    repo: Annotated[str, typer.Option(help="One authorized GitHub owner/repository.")],
    start: Annotated[str, typer.Option(help="Inclusive timezone-aware analysis start (ISO 8601).")],
    end: Annotated[str, typer.Option(help="Exclusive timezone-aware analysis end (ISO 8601).")],
    out: Annotated[Path, typer.Option(help="Dataset directory; empty or absent unless resuming.")],
    workspace: Annotated[Path, typer.Option(help="Private key directory outside the dataset.")],
    attribution_config: Annotated[
        Path | None,
        typer.Option(help="Local YAML with readiness policy and explicit actor-origin declarations."),
    ] = None,
    resume: Annotated[bool, typer.Option(help="Reconcile the existing extraction from page one.")] = False,
    ci_checks: Annotated[
        bool, typer.Option("--ci-checks", help="Also request check runs and commit statuses of pull-request heads.")
    ] = False,
    merge_queue: Annotated[
        bool,
        typer.Option(
            "--merge-queue",
            help="Also request merge queue events, current queue settings and GitHub Actions checks of merge groups.",
        ),
    ] = False,
    delivery_history: Annotated[
        bool,
        typer.Option(
            "--delivery-history",
            help="Also request deployments, updates of the default branch and GitHub Actions checks of its pushes.",
        ),
    ] = False,
    production_environment: Annotated[
        list[str] | None,
        typer.Option(help="Deployment environment that counts as production; repeatable. No name is assumed."),
    ] = None,
    api_version: Annotated[str, typer.Option(help="GitHub REST API version.")] = "2022-11-28",
    max_pages: Annotated[int, typer.Option(min=1, help="Page budget per collection.")] = 100,
    max_requests: Annotated[int, typer.Option(min=1, help="Request budget per collection.")] = 1000,
    max_records: Annotated[int, typer.Option(min=1, help="Record budget per collection.")] = 100_000,
    max_payload_bytes: Annotated[int, typer.Option(min=1, help="Payload byte budget per page.")] = 8_000_000,
) -> None:
    """Collect read-only metadata using GITHUB_TOKEN; never infer work origin."""
    if production_environment and not delivery_history:
        _emit(ctx, "Cannot collect: --production-environment needs --delivery-history.", 2)
        raise typer.Exit(code=2)
    try:
        # Unlike `Path.resolve` of Python 3.12, `realpath` accepts a symlink loop. The first access refuses it.
        if Path(os.path.realpath(workspace)).is_relative_to(os.path.realpath(out)):
            raise OptionError("--workspace must be outside --out, so that the private key is not kept with the dataset")
        if resume:
            if not stat.S_ISREG(_mode(out / "dataset.sqlite")):
                raise OptionError("--resume needs the dataset.sqlite of an earlier collection in --out")
            others = {path.name for path in out.iterdir()} - {"dataset.sqlite", "dataset.sqlite-journal"}
            if others:
                # No advice to move it: an unclosed `dataset.sqlite-wal` holds data of the dataset.
                raise OptionError(
                    f"--resume needs an --out that holds only the dataset, but it also holds {quoted(min(others))}"
                )
        elif out.exists() and not out.is_dir():
            raise OptionError("--out must be a directory, not a file")
        elif out.exists() and any(out.iterdir()):
            raise OptionError("the --out output directory must be empty or absent unless you use --resume")
        analysis_start, analysis_end = _date("--start", start), _date("--end", end)
        for option, date in (("--start", analysis_start), ("--end", analysis_end)):
            if date.tzinfo is None:
                raise OptionError(f"{option} must be timezone aware, such as 2026-01-31T09:00:00Z")
        if analysis_start >= analysis_end:
            raise OptionError("--start must be before --end")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", api_version):
            raise OptionError("--api-version must be a date, such as 2022-11-28")
        try:
            attribution = AttributionConfig.from_yaml(attribution_config) if attribution_config else AttributionConfig()
        except ValueError as exc:
            _emit(ctx, f"Cannot collect: {exc}.", 2)
            raise typer.Exit(code=2) from None
        if not stat.S_ISDIR(_mode(workspace.parent)):
            raise OptionError("the parent of --workspace must be an existing directory")
        key = WorkspaceKey(workspace) if workspace.exists() else WorkspaceKey.create(workspace)
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"the --out directory could not be created{_reason(exc)}") from None
        dataset = out / "dataset.sqlite"
        with (
            GitHubTransport(
                api_version=api_version,
                limits=TransportLimits(
                    max_pages=max_pages,
                    max_requests=max_requests,
                    max_records=max_records,
                    max_payload_bytes=max_payload_bytes,
                ),
            ) as transport,
            nullcontext() if resume else new_dataset(dataset),
            ProjectedStore(dataset, key, existing_only=resume) as store,
        ):
            if resume:
                # Refuse damage before any request or change. The store has already undone an unfinished write.
                try:
                    read_dataset(dataset)
                except ExtractionError:
                    raise StoreError("resume requires one existing extraction") from None
            manifest = collect_cohort(
                transport,
                store,
                repo,
                analysis_start,
                analysis_end,
                resume=resume,
                attribution=attribution,
                ci=ci_checks,
                merge_queue=merge_queue,
                delivery=delivery_history,
                production=production_environment or (),
            )
            data = store.export(manifest.id)
    except (SourceError, StorageError) as exc:
        _emit(ctx, f"Cannot collect: {exc}.", 3)
        raise typer.Exit(code=3) from None
    except (CredentialError, InspectionError, OptionError, StoreError) as exc:
        _emit(ctx, f"Cannot collect: {exc}.", 2)
        raise typer.Exit(code=2) from None
    except OSError as exc:
        _emit(ctx, f"Cannot collect: a local file or directory could not be read or written{_reason(exc)}.", 3)
        raise typer.Exit(code=3) from None
    except ValueError:
        _emit(ctx, "Cannot collect: a value in the input or in the stored dataset cannot be used.", 2)
        raise typer.Exit(code=2) from None
    incomplete = describe_incomplete(incomplete_collections(data))
    exit_code = 3 if incomplete else 0
    ci, queue, delivery = ci_summary(data), queue_summary(data), delivery_summary(data)
    for line in [
        *(incomplete or ["Collection complete."]),
        *describe_stop(stop_summary(data)),
        *describe_ci(ci),
        *describe_queue(queue),
        *describe_delivery(delivery),
        *describe_access(refused_access(ci, queue, delivery)),
        *describe_unknown_dismissals(dismissal_counts(data)),
    ]:
        _emit(ctx, line, exit_code, err=False)
    if exit_code:
        raise typer.Exit(code=exit_code)


@app.command()
def inspect(
    ctx: typer.Context,
    dataset: Annotated[Path, typer.Option(help="Projected SQLite dataset from collect.")],
    out: Annotated[Path, typer.Option(help="Empty or absent directory for inspection reports.")],
    extraction: Annotated[
        UUID | None, typer.Option(help="Extraction ID; required when the dataset holds several.")
    ] = None,
    quality_signals: Annotated[
        Path | None,
        typer.Option(help="Versioned YAML of quality signals to describe by evidence tier, beside stored CI checks."),
    ] = None,
) -> None:
    """Report dataset coverage, quality and content hash without the private workspace key."""
    try:
        signals = load_quality_signals(quality_signals) if quality_signals else None
    except ValueError as exc:
        _emit(ctx, f"Cannot inspect: {exc}.", 2)
        raise typer.Exit(code=2) from None
    try:
        inspected = write_inspection(dataset, out, extraction, signals)
    except (InspectionError, StoreError) as exc:
        _emit(ctx, f"Cannot inspect: {exc}.", 2)
        raise typer.Exit(code=2) from None
    except OutputError as exc:
        _emit(ctx, f"Cannot inspect: the --out {exc}.", 2)
        raise typer.Exit(code=2) from None
    # A dataset that cannot be read is an InspectionError or a StoreError.
    except OSError as exc:
        _emit(ctx, f"Cannot inspect: --out could not be written{_reason(exc)}.", 2)
        raise typer.Exit(code=2) from None
    _emit(ctx, f"Dataset inspection: {out / 'report.md'}")
    _emit(ctx, f"Dataset content hash: {inspected['dataset_content_hash']}")
    incomplete = describe_incomplete(cast(dict[str, object], inspected["incomplete_collections"]))
    ci, queue, delivery = (
        cast(dict[str, object], inspected[name]) for name in ("ci_checks", "merge_queue", "delivery")
    )
    for line in [
        *incomplete,
        *describe_stop(cast(dict[str, int], inspected["rate_limit_stop"])),
        *describe_ci(ci),
        *describe_queue(queue),
        *describe_delivery(delivery),
        *describe_access(refused_access(ci, queue, delivery)),
        *describe_unknown_dismissals(cast(dict[str, int], inspected["dismissals"])),
        *(describe_quality(cast(dict[str, object], inspected["quality_signals"])) if signals else []),
    ]:
        _emit(ctx, line)


@app.command()
def calibrate(
    ctx: typer.Context,
    # Typer would report a missing permission as invalid input, not as an unreadable source.
    dataset: Annotated[Path, typer.Option(readable=False, help="Projected SQLite dataset from collect.")],
    workspace: Annotated[Path, typer.Option(readable=False, help="Private key directory used for that collection.")],
    coverage: Annotated[Path, typer.Option(help="JSON coverage record of the exported extraction.")],
    calibration_assumptions: Annotated[
        Path, typer.Option(help="JSON active review effort for every work origin; not a scenario assumptions file.")
    ],
    human_reviewers: Annotated[Path, typer.Option(help="JSON array of declared-human reviewer pseudonyms.")],
    cutoff: Annotated[str, typer.Option(help="Timezone-aware training cutoff (ISO 8601).")],
    timezone: Annotated[str, typer.Option(help="Model timezone for training weeks.")],
    outcome_horizon_days: Annotated[int, typer.Option(min=1, help="Fixed review and merge outcome horizon.")],
    out: Annotated[Path, typer.Option(help="Directory for the model bundle; empty or absent without --overwrite.")],
    extraction: Annotated[
        UUID | None, typer.Option(help="Extraction ID; required when the dataset holds several.")
    ] = None,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing model bundle explicitly.")] = False,
) -> None:
    """Calibrate a model offline from a collected dataset; this does not validate it."""
    try:
        record = read_coverage(coverage)
        assumptions = read_assumptions(calibration_assumptions)
        reviewers = read_human_reviewers(human_reviewers)
        # Bounds the dataset and revalidates its stored rows.
        manifest = cast(dict[str, str], read_dataset(dataset, extraction)["manifest"])
        with ProjectedStore(dataset, WorkspaceKey(workspace), existing_only=True) as store:
            data = store.export(UUID(manifest["id"]))
        content_hash = dataset_content_hash(data)
        if record.dataset_content_hash != content_hash:
            raise ValueError(f"coverage does not match the exported dataset, whose content hash is {content_hash}")
        features = build_features(
            data,
            dataset_content_hash=content_hash,
            readiness_policy=record.readiness_policy,
            cutoff=_date("--cutoff", cutoff),
            timezone=timezone,
            outcome_horizon=timedelta(days=outcome_horizon_days),
            declared_human_reviewers=reviewers,
        )
        try:
            result = calibrate_model(features, assumptions, record)
        except ValueError as exc:
            rebuilt = features.rebuilt_history
            # A whole week exists, but no pull request is usable, and some lack their lifecycle events.
            if (
                rebuilt
                and rebuilt.lifecycle_exclusion["incomplete_lifecycle"]
                and features.week_templates
                and not features.pull_requests
                and (cause := stopped_by(data, "lifecycle_events"))
            ):
                raise ValueError(f"{exc}; {cause}{INCOMPLETE_HINT}") from None
            raise
        write_calibration(result, out, overwrite=overwrite)
    except OverflowError as exc:
        advice = "choose another --cutoff or --timezone, or fewer --outcome-horizon-days"
        _emit(ctx, f"Cannot calibrate: {exc}; {advice}.", 2)
        raise typer.Exit(code=2) from None
    except (OSError, ValueError) as exc:
        source_failure = isinstance(exc, InspectionError | StoreError | IncompleteCollectionError)
        exit_code = 3 if source_failure and not isinstance(exc, ExtractionError) else 2
        _emit(ctx, f"Cannot calibrate: {exc}.", exit_code)
        raise typer.Exit(code=exit_code) from None
    _emit(ctx, f"Model: {out / 'model.json'}")
    _emit(ctx, f"Evidence status: {result.model.evidence_status}")
    for flag in result.model.evidence_flags:
        _emit(ctx, f"Evidence flag: {flag}")
    if refused := stopped_by(data, "reviews", "lifecycle_events"):
        _emit(ctx, f"Reviews or lifecycle events are incomplete: {refused}{INCOMPLETE_HINT}.")
    stop = stop_summary(data)
    for line in [
        *describe_pipeline(result.model),
        # The deployments may be among the parts left out. The line above covers reviews and lifecycle events.
        *(describe_stop(stop) if stop["optional"] else []),
        *describe_unknown_dismissals(dismissal_counts(data)),
        *describe_missing_reviewers(data, reviewers),
    ]:
        _emit(ctx, line)


@app.command("prepare-validation")
def prepare_validation(
    ctx: typer.Context,
    dataset: Annotated[Path, typer.Option(help="Projected SQLite dataset from collect.")],
    workspace: Annotated[Path, typer.Option(help="Private key directory used for that collection.")],
    cutoff: Annotated[str, typer.Option(help="Timezone-aware training cutoff (ISO 8601); validation starts here.")],
    timezone: Annotated[str, typer.Option(help="Model timezone for training weeks and weekly merge counts.")],
    human_reviewers: Annotated[Path, typer.Option(help="JSON array of declared-human reviewer pseudonyms.")],
    assumptions: Annotated[Path, typer.Option(help="JSON active review-effort assumptions.")],
    scenarios: Annotated[Path, typer.Option(help="Scenario YAML supplying duty, seed and replications.")],
    out: Annotated[Path, typer.Option(help="Empty or absent directory for the model and replay evidence.")],
) -> None:
    """Split a collected dataset at a cutoff and prepare held-out replay evidence."""
    try:
        # Bounds the dataset and revalidates its stored rows, including the single extraction.
        read_dataset(dataset)
        with ProjectedStore(dataset, WorkspaceKey(workspace), existing_only=True) as store:
            manifests = store.manifests()
            data = store.export(manifests[0].id)
        reviewers = read_human_reviewers(human_reviewers)
        record = prepare_holdout(
            data,
            dataset_content_hash=dataset_content_hash(data),
            retrieved_at=manifests[0].retrieved_at,
            cutoff=_date("--cutoff", cutoff),
            timezone=timezone,
            human_reviewers=reviewers,
            assumptions=read_assumptions(assumptions),
            scenarios=load_scenario_config(scenarios),
            out=out,
        )
    except IncompleteCollectionError as exc:
        _emit(ctx, f"Cannot prepare validation: {exc}.", 3)
        raise typer.Exit(code=3) from None
    except OverflowError as exc:
        _emit(ctx, f"Cannot prepare validation: {exc}; choose another --cutoff or --timezone.", 2)
        raise typer.Exit(code=2) from None
    except (OSError, ValueError) as exc:
        _emit(ctx, f"Cannot prepare validation: {exc}.", 2)
        raise typer.Exit(code=2) from None
    _emit(ctx, f"Held-out evidence: {out / 'replay-evidence.json'}")
    _emit(
        ctx,
        f"{record.validation.included} held-out arrivals; {record.validation.unknown_readiness} excluded for unknown "
        f"readiness. Calibration evidence: {record.evidence_status}.",
    )
    for line in [
        *describe_pipeline_access(load_model(out / "model" / "model.json").model.pipeline),
        *describe_stop(stop_summary(data)),
        *describe_unknown_dismissals(dismissal_counts(data)),
        *describe_missing_reviewers(data, reviewers),
    ]:
        _emit(ctx, line)


@app.command()
def validate(
    ctx: typer.Context,
    input: Annotated[Path, typer.Option(help="Versioned held-out replay evidence JSON.")],
    out: Annotated[Path, typer.Option(help="Empty or absent directory for validation artifacts.")],
    strict: Annotated[bool, typer.Option(help="Exit 4 when any declared evidence gate fails.")] = False,
) -> None:
    """Apply historical descriptive gates to an offline held-out replay."""
    try:
        result = run_validation(load_validation_evidence(input))
        write_validation(result, out)
    except OverflowError as exc:
        advice = (
            "in the evidence, check validation_interval_end first, then the other interval times, the timezone of "
            "the model, and the times in arrivals, benchmark_observations and reviewer_duty"
        )
        _emit(ctx, f"Cannot validate: {exc}; {advice}.", 2)
        raise typer.Exit(code=2) from None
    except EvidenceError as exc:
        _emit(ctx, f"Cannot validate: --input: {exc}.", 2)
        raise typer.Exit(code=2) from None
    except OutputError as exc:
        _emit(ctx, f"Cannot validate: the --out {exc}.", 2)
        raise typer.Exit(code=2) from None
    except OSError as exc:
        _emit(ctx, f"Cannot validate: --out could not be written{_reason(exc)}.", 2)
        raise typer.Exit(code=2) from None
    except ValueError:
        # The replay can repeat values of the evidence in its messages.
        _emit(ctx, "Cannot validate: the evidence in --input holds values that cannot be used.", 2)
        raise typer.Exit(code=2) from None
    exit_code = 4 if result.status == "fail" and strict else 0
    _emit(ctx, f"Validation {result.status}: {out / 'report.md'}", exit_code, err=False)
    if exit_code:
        raise typer.Exit(code=exit_code)
    if result.status == "fail":
        _emit(ctx, "Validation failed with warnings; exploratory report was written.")

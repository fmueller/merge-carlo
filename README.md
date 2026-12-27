<h1>
  <img src="https://raw.githubusercontent.com/fmueller/merge-carlo/60eaf6e5482991f30cfc3b7ffcce922389d258b9/assets/logo.svg" alt="" width="44">
  merge-carlo
</h1>

[![Build](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml/badge.svg)](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://github.com/fmueller/merge-carlo/blob/v0.1.1/pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/fmueller/merge-carlo/blob/v0.1.1/LICENSE)

An offline-first scenario explorer for pull-request review workflows.

> How does additional AI-generated pull-request demand interact with constrained
> human review capacity, and which workflow interventions remain useful across
> plausible assumptions?

merge-carlo combines read-only GitHub metadata with explicit assumptions and
runs repeated discrete-event simulations under alternative scenarios. It
compares **conditional simulated outcomes**, not causal AI productivity gains.
Its agents are ordinary software objects with stochastic rules, not language
models. No part of merge-carlo calls an LLM or writes to GitHub.

## Install

Requires Python 3.12–3.14. Install the CLI in an isolated environment with
[uv](https://docs.astral.sh/uv/):

```bash
uv tool install merge-carlo==0.1.1
```

Alternatively, run `python -m pip install merge-carlo==0.1.1` in a virtual
environment. Installation downloads dependencies; the demo itself is offline.

## First offline run

No credentials, repository checkout, or network access are needed after installation:

```bash
merge-carlo demo --out out/demo --seed 42 --replications 200
```

Open `out/demo/report.md`. It compares a baseline with additive AI demand, AI
replacement, extended review duty, a reviewer absence, and hypothetical review
bypass. The output includes review latency, throughput, queueing, uncertainty,
and paired scenario deltas, alongside a model card and JSON/CSV artifacts.

Every major report section is labeled **SYNTHETIC**. The demo runs only the base
assumption set, not full sensitivity analysis. Its two synthetic weeks are
illustrative inputs, not measured team behavior or a policy recommendation.
Active review effort is assumed; replacement changes origin only, not effort.

The output directory must be empty or absent; choose another directory to
rerun. A fixed seed reproduces artifacts within the same dependency environment.
For a locked development environment, see the
[contributor guide](https://github.com/fmueller/merge-carlo/blob/v0.1.1/CONTRIBUTING.md).

## Status and limits

**Pre-alpha.** The offline demo, read-only collection, dataset inspection,
Python API calibration, held-out descriptive validation, and persisted
simulation/reporting are implemented. In 0.1.1, calibration is a Python API;
unreleased versions add the `merge-carlo calibrate` command, and
`prepare-validation` calibrates the fitting interval of a held-out split. See [implementation status](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/implementation-status.md)
for evidence and remaining gaps.

**Authorized live GitHub integration has not been completed.** No authorized
dataset was collected for release evidence. Live collection, real-team
calibration, and real-data validation remain unverified; synthetic fixtures and
anonymous failure-path probes do not establish them.

- No developer productivity scores, rankings, or inferred work hours.
- No AI-authorship classifier; unknown work origin stays unknown.
- No GitHub approvals, merges, labels, or reviewer assignment.
- No source-code ingestion, LLM personas, automatic parameter tuning, or web dashboard.
- No claim about defect escape, security risk, or the safety of review bypass.

Missing evidence, incomplete extraction, censoring, and unsupported quantities
stay visible. Unsupported metrics are `null` with a reason, never favorable
defaults. Read the [model limitations](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/limitations.md)
before interpreting a scenario comparison.

## Work with repository data

The supported path is `collect` → `inspect` → calibration →
`simulate` → `report`. For held-out evidence, `prepare-validation` splits a
collected dataset at a cutoff and `validate` checks the result.
Collection needs authorized GitHub access; subsequent analysis uses local
artifacts. Reviewer, effort and scenario inputs must be declared explicitly;
no command infers them.

### Collect and inspect

Read-only [cohort collection](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/cohort-collection.md)
reads one explicitly selected, authorized repository. Supply `GITHUB_TOKEN`
through the environment, never a command argument or configuration file. Keep
the private workspace key outside the dataset:

```bash
merge-carlo collect --repo OWNER/REPOSITORY \
  --start 2026-04-01T00:00:00Z --end 2026-09-01T00:00:00Z \
  --out data/cohort --workspace /private/path/merge-carlo-key
```

The cohort includes PRs created in `[start, end)` and older PRs whose open or
closing evidence overlaps that interval. `--end 2026-09-01T00:00:00Z` excludes
PR creations at or after September 1; it does not truncate retained PRs' review
or lifecycle history. Repeat with `--resume` to reconcile from page one.
Incomplete core collections exit 3 and retain explicit statuses. Unreleased versions
after 0.1.1 also name what is missing and say when `--resume` can help. Readiness defaults
to strict evidence handling; work origin stays unknown unless locally declared.

Inspect the dataset without the private key. This writes `inspection.json`
and `report.md` with coverage, missingness, censoring, and extraction limitations.
Unreleased versions after 0.1.1 also show the dataset content hash that calibration
asks for:

```bash
merge-carlo inspect --dataset data/cohort/dataset.sqlite --out out/inspection
```

Unreleased versions after 0.1.1 can also describe static-analysis findings, confirmed defects, incidents,
reverts and remediation that you list in a file, beside failed CI checks. Each kind of evidence stays separate,
and none becomes a defect rate; see
[quality signals](https://github.com/fmueller/merge-carlo/blob/main/docs/quality-signals.md).

### Calibrate, validate, and compare

Follow the [Python calibration guide](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/calibration.md)
to prepare coverage, reviewer, and effort-assumption inputs and write
`models/repository/model.json`, `calibration.json`, and `model-card.md`.
Active review effort is an explicit assumption, **never inferred from elapsed
review delay**. Version 0.1.1 finds no usable pull requests in a dataset collected after
the training cutoff, which is the usual case; unreleased versions do.

Unreleased versions after 0.1.1 can write these files with `merge-carlo calibrate`. The
[step-by-step guide](https://github.com/fmueller/merge-carlo/blob/main/docs/calibration.md#from-a-collected-dataset-to-a-report)
has an example of every input file and says where each value comes from.

Then simulate the model. Start `configs/scenarios.yaml` from the
[example](https://github.com/fmueller/merge-carlo/blob/v0.1.1/examples/scenarios.yaml),
whose `extended-duty` scenario shortens duty despite its name. The command already
writes `out/experiment/report.md`, marked as not validated:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/scenarios.yaml --out out/experiment
```

Version 0.1.1 can validate only a replay-evidence file that you prepare by hand; see
[validation](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/validation.md)
for the evidence contract and the `validate` command. Then pass its `validation.json` to
`merge-carlo report --validation`.

Unreleased versions after 0.1.1 prepare the evidence from the collected dataset. Run them
from a [checkout](https://github.com/fmueller/merge-carlo#development), with `uv run`
before each command. For one report with the scenarios and the validation, simulate the
model that `prepare-validation` writes.
These versions reject that validation for results of a separately calibrated model:

```bash
merge-carlo prepare-validation \
  --dataset data/cohort/dataset.sqlite --workspace /private/path/merge-carlo-key \
  --cutoff 2026-07-01T00:00:00Z --timezone Europe/Berlin \
  --human-reviewers configs/human-reviewers.json \
  --assumptions configs/calibration-assumptions.json \
  --scenarios configs/scenarios.yaml --out out/prepared
merge-carlo validate --input out/prepared/replay-evidence.json --out out/validation
merge-carlo simulate --model out/prepared/model/model.json \
  --scenarios configs/scenarios.yaml --out out/validated-experiment
merge-carlo report --results out/validated-experiment \
  --validation out/validation/validation.json \
  --out out/validated-experiment/report.md --overwrite
```

`report` never reruns the simulation. By default, failed validation gates are warnings;
`validate --strict` exits 4 when a declared criterion fails. See the
[workflow and split semantics](https://github.com/fmueller/merge-carlo/blob/main/docs/validation.md#prepare-evidence-from-a-collected-dataset).

Unreleased versions after 0.1.1 can add `--assumptions` with a file of named
assumption sets. The report then shows each set and names the measures, such as merges,
waiting time or open work, whose direction reverses between them; see
[named assumption sets](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#simulate-named-assumption-sets).
They also let a scenario file
[choose which runs are compared](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#compare-chosen-runs),
for example to [separate added demand from changed review effort](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#cross-added-demand-with-changed-effort),
simulate a [merge queue](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#add-a-merge-queue)
between approval and merge, and compare
[short-lived with long-lived pull requests](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#compare-integration-policies)
or [review before integration with review after it](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#choose-when-work-is-reviewed)
over the same work. A scenario that integrates work this way can also follow it through a
[deployment pipeline](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#add-a-deployment-pipeline)
to production, add [flaky verification and merge conflicts](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#add-verification-retries-and-conflicts),
or send its batches through a [merge queue](https://github.com/fmueller/merge-carlo/blob/main/docs/configuration.md#put-batches-through-a-merge-queue).

Export the assumption, scenario and quality-signal schemas before authoring configuration:

```bash
merge-carlo schema --out out/schemas
```

Use the [configuration guide](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/configuration.md)
and [data-only examples](https://github.com/fmueller/merge-carlo/tree/v0.1.1/examples).
For collection through reporting across selected repositories, see the
[authorized local workflow](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/live-workflow.md).
It reports blocked results when evidence is incomplete; it does not establish
that live integration has already succeeded.

### Automation

Exit codes: `0` success, `2` invalid input, `3` source or access failure,
`4` a requested validation gate failed.

Add global `--json` before a command for machine-readable console output:

```bash
merge-carlo --json schema --out out/schemas
```

Each operational result or error is one JSON object containing `status`,
`exit_code`, and `message`. Errors move from stderr to stdout in this mode;
help remains human-readable. Exit codes and artifact contents are unchanged.

## Development

Clone the repository for the pinned toolchain, locked dependencies, and tests:

```bash
git clone https://github.com/fmueller/merge-carlo.git
cd merge-carlo
mise run setup
mise run check
```

Inside the checkout, use `uv run merge-carlo` instead of the installed CLI.
After setup, `uv run --offline --no-sync merge-carlo` also prevents package
manager network access. See [contributing](https://github.com/fmueller/merge-carlo/blob/v0.1.1/CONTRIBUTING.md);
coding agents read [AGENTS.md](https://github.com/fmueller/merge-carlo/blob/v0.1.1/AGENTS.md) first.

## Documentation

- [Configuration and scenarios](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/configuration.md)
- [Calibration](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/calibration.md)
- [Collection and data handling](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/cohort-collection.md)
- [Validation](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/validation.md)
- [Model limitations](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/limitations.md)
- [Performance measurements](https://github.com/fmueller/merge-carlo/blob/v0.1.1/docs/performance.md)
- [Normative v0.1 scope](https://github.com/fmueller/merge-carlo/blob/v0.1.1/specs/v0.1.0.md)
- [Research and references](https://github.com/fmueller/merge-carlo/tree/v0.1.1/docs/research)

## License

Apache-2.0. See [LICENSE](https://github.com/fmueller/merge-carlo/blob/v0.1.1/LICENSE).

<h1>
  <img src="https://raw.githubusercontent.com/fmueller/merge-carlo/60eaf6e5482991f30cfc3b7ffcce922389d258b9/assets/logo.svg" alt="" width="44">
  merge-carlo
</h1>

[![Build](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml/badge.svg)](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://github.com/fmueller/merge-carlo/blob/v0.2.0/pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/fmueller/merge-carlo/blob/v0.2.0/LICENSE)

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

> [!NOTE]
> **Version 0.2.0 is not on PyPI yet.** Until it is, the install commands below fail, and links to `v0.2.0` do not
> open. The published version is 0.1.1; see [its page on PyPI](https://pypi.org/project/merge-carlo/0.1.1/).

Requires Python 3.12–3.14. Install the CLI in an isolated environment with
[uv](https://docs.astral.sh/uv/):

```bash
uv tool install merge-carlo==0.2.0
```

Alternatively, run `python -m pip install merge-carlo==0.2.0` in a virtual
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
[contributor guide](https://github.com/fmueller/merge-carlo/blob/v0.2.0/CONTRIBUTING.md).

## Status and limits

**Pre-alpha.** Version 0.2.0 has the offline demo, read-only collection, dataset inspection,
calibration, held-out validation, and saved simulations and reports. See the
[implementation status](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/implementation-status.md) for evidence and gaps.

**The model is not validated for any team.** A development version of 0.2.0 collected the public
repository `helm/helm` once and ran a held-out validation, which **failed four of five gates**; see the
[case study](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/research/merge-carlo-helm-findings.md#second-exercise-with-prepare-validation).
Later changes to collection, and all collection of CI checks, merge queue history and delivery
history, were tested only with synthetic GitHub answers.

- No developer productivity scores, rankings, or inferred work hours.
- No AI-authorship classifier; unknown work origin stays unknown.
- No GitHub approvals, merges, labels, or reviewer assignment.
- No source-code ingestion, LLM personas, automatic parameter tuning, or web dashboard.
- No claim about defect escape, security risk, or the safety of review bypass.

Missing evidence, incomplete extraction, censoring, and unsupported quantities
stay visible. Unsupported metrics are `null` with a reason, never favorable
defaults. Read the [model limitations](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/limitations.md)
before interpreting a scenario comparison.

## Work with repository data

The path is `collect` → `inspect` → calibration → `simulate` → `report`.
Collection needs authorized GitHub access; subsequent analysis uses local
artifacts. Reviewer, effort and scenario inputs must be declared explicitly;
no command infers them.

### Collect and inspect

Read-only [cohort collection](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md)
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
Incomplete core collections exit 3 and retain explicit statuses. Readiness defaults
to strict evidence handling; work origin stays unknown unless locally declared.

Inspect the dataset without the private key. This writes `inspection.json`
and `report.md` with coverage, missingness, censoring, and extraction limitations:

```bash
merge-carlo inspect --dataset data/cohort/dataset.sqlite --out out/inspection
```

More history is optional. `collect --ci-checks`, `--merge-queue` and `--delivery-history` read
[CI checks](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md#ci-checks),
[merge queue events](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md#merge-queue-history) and
[deployments](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md#delivery-history).
`inspect --quality-signals` describes [findings, defects, incidents and
reverts](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/quality-signals.md) that you list. None becomes a defect rate.

### Calibrate and simulate

First write the coverage, reviewer and effort files. The [step-by-step
guide](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/calibration.md#from-a-collected-dataset-to-a-report)
has an example of each. Active review effort is an explicit assumption, **never inferred from
elapsed review delay**. Start `configs/scenarios.yaml` from the
[example](https://github.com/fmueller/merge-carlo/blob/v0.2.0/examples/scenarios.yaml), whose numbers are invented.

`calibrate` works offline and writes `model.json`, `calibration.json` and `model-card.md`. `simulate`
then writes `out/experiment/report.md`, marked as not validated:

```bash
merge-carlo calibrate \
  --dataset data/cohort/dataset.sqlite --workspace /private/path/merge-carlo-key \
  --coverage configs/calibration-coverage.json \
  --calibration-assumptions configs/calibration-assumptions.json \
  --human-reviewers configs/human-reviewers.json \
  --cutoff 2026-07-01T00:00:00Z --timezone Europe/Berlin \
  --outcome-horizon-days 7 --out models/repository
merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/scenarios.yaml --out out/experiment
```

### Validate against held-out history

`prepare-validation` splits a dataset at the cutoff, calibrates its own model on the earlier part, and
writes the evidence with which `validate` compares a simulation with the later part. See
[validation](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/validation.md#prepare-evidence-from-a-collected-dataset).

For one report with the scenarios and a held-out validation, simulate the model that
`prepare-validation` writes. `report` rejects this validation for results of any other model:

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

By default, failed validation gates are warnings; `validate --strict` exits 4 when a declared
criterion fails. `report` never reruns the simulation.

### Explore scenarios

- `simulate --assumptions` runs [named assumption
  sets](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#simulate-named-assumption-sets) and names the measures whose
  direction reverses between them.
- A scenario file can [choose which runs are compared](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#compare-chosen-runs)
  and add a [merge queue](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#add-a-merge-queue).
- It can also take the same work to trunk in [batches of different
  sizes](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#compare-integration-policies), with [review before or after
  integration](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#choose-when-work-is-reviewed), and on through a
  [deployment pipeline](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#add-a-deployment-pipeline).
  Batches can go through a [merge
  queue](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#put-batches-through-a-merge-queue) and meet [flaky checks and
  conflicts](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md#add-verification-retries-and-conflicts).

Use the [configuration guide](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md)
and [data-only examples](https://github.com/fmueller/merge-carlo/tree/v0.2.0/examples).
Export the configuration schemas before authoring files:

```bash
merge-carlo schema --out out/schemas
```

For collection through reporting across selected repositories, see the
[authorized local workflow](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/live-workflow.md).
It reports blocked results when evidence is incomplete.

### Automation

Exit codes: `0` success, `2` invalid input, `3` source or access failure, or
a full disk or another local storage failure during `collect`,
`4` a requested validation gate failed.

Add global `--json` before a command for machine-readable console output:

```bash
merge-carlo --json schema --out out/schemas-json
```

Each line is one JSON object containing `status`, `exit_code`, and `message`. A command can print
several. Errors move from stderr to stdout in this mode;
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
manager network access. See [contributing](https://github.com/fmueller/merge-carlo/blob/v0.2.0/CONTRIBUTING.md);
coding agents read [AGENTS.md](https://github.com/fmueller/merge-carlo/blob/v0.2.0/AGENTS.md) first.

## Documentation

- [Configuration and scenarios](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md)
- [Calibration](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/calibration.md)
- [Collection and data handling](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md)
- [Validation](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/validation.md)
- [Model limitations](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/limitations.md)
- [Performance measurements](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/performance.md)
- [Scope of version 0.2.0](https://github.com/fmueller/merge-carlo/blob/v0.2.0/specs/v0.2.0.md), which builds on the
  [v0.1 scope](https://github.com/fmueller/merge-carlo/blob/v0.2.0/specs/v0.1.0.md)
- [Research and references](https://github.com/fmueller/merge-carlo/tree/v0.2.0/docs/research)

## License

Apache-2.0. See [LICENSE](https://github.com/fmueller/merge-carlo/blob/v0.2.0/LICENSE).

<h1>
  <img src="https://raw.githubusercontent.com/fmueller/merge-carlo/60eaf6e5482991f30cfc3b7ffcce922389d258b9/assets/logo.svg" alt="" width="44">
  merge-carlo
</h1>

[![Build](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml/badge.svg)](https://github.com/fmueller/merge-carlo/actions/workflows/build.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://github.com/fmueller/merge-carlo/blob/v0.2.0/pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/fmueller/merge-carlo/blob/v0.2.0/LICENSE)

**What happens to your software delivery when AI writes more of the code?**

merge-carlo simulates the way from a finished change to production: checks, code review, merging and
deployment. See where work piles up, and compare options before you change anything: more review time, a
merge queue, smaller batches, or review after merging.

It runs on your machine, only reads from GitHub, and calls no LLM.

## Try it

You need Python 3.12 to 3.14 and [uv](https://docs.astral.sh/uv/):

```bash
uv tool install merge-carlo==0.2.0
merge-carlo demo --out out/demo --seed 42 --replications 200
```

Then open `out/demo/report.md`. It compares six versions of an invented team: how long reviews wait, how
much gets merged, and how far the results vary between runs. The demo needs no GitHub access.

Without uv, run `python -m pip install merge-carlo==0.2.0` in a virtual environment.

## What it can and cannot tell you

A result says what follows **if your assumptions hold**. It is not a forecast. Planning and coding are not
simulated, so it cannot say whether AI makes writing code faster.

- **The model is not validated for any team.** The latest test against real history, on `helm/helm`,
  [failed four of five checks](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/research/merge-carlo-helm-findings.md#second-exercise-with-prepare-validation).
- **You state how long a review takes.** merge-carlo never guesses it from waiting times.
- **It does not rate people**, detect AI-written code, or claim that skipping a review is safe.
- Collecting CI checks, merge queues and deployments, and later changes to the rest of `collect`, were
  tested only with synthetic GitHub answers.

This is pre-alpha software. Read the [limitations](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/limitations.md) before
you act on a result.

## Use your own repository

| Command | What it does |
| --- | --- |
| `collect` | Reads the pull-request history of one repository from GitHub |
| `inspect` | Shows what the data covers and what is missing |
| `calibrate` | Builds a model from the data and your assumptions |
| `simulate` | Runs your scenarios and writes a report |
| `prepare-validation`, `validate`, `report` | Compare the model with history it has not seen |

Start with `collect` and `inspect`. Set `GITHUB_TOKEN` in your environment, use only repositories you are
authorized to read, and keep the key directory private:

```bash
merge-carlo collect --repo OWNER/REPOSITORY \
  --start 2026-04-01T00:00:00Z --end 2026-09-01T00:00:00Z \
  --out data/cohort --workspace /private/path/merge-carlo-key
merge-carlo inspect --dataset data/cohort/dataset.sqlite --out out/inspection
```

The [step-by-step guide](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/calibration.md#from-a-collected-dataset-to-a-report)
goes on from there to your first report.

## Learn more

- [Write scenarios](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/configuration.md), or start from the
  [examples](https://github.com/fmueller/merge-carlo/tree/v0.2.0/examples)
- [Collect data](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/cohort-collection.md), including CI checks, merge queues and deployments
- [Validate a model](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/validation.md)
- [Exit codes and `--json` output](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/implementation-status.md#implemented-command-surface) for scripts
- [What is implemented and tested](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/implementation-status.md)
- [What changed](https://github.com/fmueller/merge-carlo/blob/v0.2.0/CHANGELOG.md)
- [Contribute](https://github.com/fmueller/merge-carlo/blob/v0.2.0/CONTRIBUTING.md)

## License

[Apache-2.0](https://github.com/fmueller/merge-carlo/blob/v0.2.0/LICENSE)

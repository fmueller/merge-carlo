---
id: T-071-calibrate-a-collected-dataset-from-the-command
title: Calibrate a collected dataset from the command line
status: completed
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-024-held-out-validation
    - T-048-prepare-end-to-end-held-out-validation
    - T-085-calibrate-history-collected-after-the-cutoff
updated_at: "2026-12-23T22:33:27Z"
---

# T-071-calibrate-a-collected-dataset-from-the-command Calibrate a collected dataset from the command line

## Description

Expose the existing calibration path as an offline `merge-carlo calibrate` command, as a thin layer over `build_features`, `calibrate_model` and `write_calibration`.

## Acceptance

- For the same inputs, `model.json`, `calibration.json` and `model-card.md` are byte-identical to the Python API, and `simulate` accepts the model unchanged.
- Dataset, workspace key, coverage, assumptions, reviewers, cutoff, timezone and outcome horizon are explicit. Several extractions require a selection.
- A mismatched coverage hash, unknown or ambiguous extraction, missing cohort assumption, naive cutoff, unknown timezone or non-positive horizon exits 2 with a specific message and writes no partial bundle. An unreadable dataset or key exits 3.
- A dataset whose pull requests were all created at or after the cutoff fails with exit 2 and a message naming the cause, instead of writing a model with no usable pull requests. The Python API and the live workflow script behave the same way.
- An existing bundle is replaced only with `--overwrite`.
- Exploratory and synthetic results exit 0 and report their flags, as structured messages under `--json`.
- No token or network access is needed, and no key, token, body, patch or email address appears in output or errors.

## Verification Notes

- CLI tests compare artifacts with the Python API and cover each failure and exit code.
- Run `calibrate` followed by `simulate` on synthetic projected data.

## Main code

`src/merge_carlo/cli.py`, `calibration.py`, `features.py`, `store.py`; tests in `tests/unit/cli_test.py`. Reuse the dataset, key and reviewer loading from T-048. Update `docs/calibration.md`, the statements that calibration has no CLI command, and the test in `tests/unit/documentation_test.py` that forbids documenting `merge-carlo calibrate`. Name the option so it cannot be confused with the assumptions file of `simulate`.

## Settled readings

- Report an unknown extraction (exit 2) separately from an unreadable dataset or key (exit 3); today both raise `StoreError`.
- `--overwrite` is new here, because `write_calibration` only accepts an empty or absent directory.

## Implementation Notes

### What changed

- `merge-carlo calibrate` runs `build_features`, `calibrate_model` and
  `write_calibration` on one extraction. `--calibration-assumptions` keeps its file
  apart from the scenario assumptions of `simulate`.
- `FeatureSet.observed_after_cutoff` lets `calibrate_model` reject a late dataset
  without a usable pull request when no rebuild applies. Undated pull requests
  created at or after the cutoff count too.
- `write_calibration(overwrite=True)` replaces only a directory holding exactly the
  three bundle files. It shares `publish_directory` with `write_experiment`.
- A coverage record may not carry an email address or control character as its
  repository, or an unknown lifecycle exclusion, because the artifacts repeat them.
  This applies to the Python API too.
- An incomplete pull-request collection exits 3, as in `prepare-validation`. The
  spec does not list this case.

### Evidence (2026-12-23)

- 450 random synthetic datasets, compared with fd5b67d: all 150 with early snapshots
  gave identical results. Of 150 collected late, 135 were identical and 15 went from
  a model with no usable pull request to the new error. All 150 created at or after
  the cutoff now fail. The command matched the Python API on all 450.
- `calibrate` ran without network or `GITHUB_TOKEN`, and `simulate` accepted its model.
- `mise run check` passed with 899 tests in 37 s while mutation tests ran (876 before).
- Differential mutation against fd5b67d passed the 70% floor: artifacts 81.5%,
  calibration 89.4%, cli 81.6%, features 88.8%, holdout 90.9%, inspection 83.2%. It
  started before the last small fixes to features, inspection and calibration.
- Not run: a dataset really produced by `collect` from GitHub.

### Review

High-tier review: a coordinator, four specialists and a fresh verifier. Three blocking
findings were fixed: a run without `--overwrite` could delete files that appeared
meanwhile, a dataset or key without read permission exited 2, and a research note
denied the command exists. Kept: if only deleting the replaced bundle fails, the
command exits 2 with the new bundle in place; an `--out` name that the console cannot
encode still gives a traceback after writing, as in other commands. `comment-hygiene`
was skipped because `uncomment` is not installed. T-095 covers quadratic runtime.
- 2026-12-23T22:33:27Z: verification pass

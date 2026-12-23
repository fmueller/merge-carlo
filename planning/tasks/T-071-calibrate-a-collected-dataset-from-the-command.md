---
id: T-071-calibrate-a-collected-dataset-from-the-command
title: Calibrate a collected dataset from the command line
status: todo
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-024-held-out-validation
    - T-048-prepare-end-to-end-held-out-validation
    - T-085-calibrate-history-collected-after-the-cutoff
updated_at: "2026-12-23T19:07:53Z"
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

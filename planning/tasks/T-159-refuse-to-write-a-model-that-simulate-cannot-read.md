---
id: T-159-refuse-to-write-a-model-that-simulate-cannot-read
title: Refuse to write a model that simulate cannot read
status: todo
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-29T10:27:16Z"
---

# T-159-refuse-to-write-a-model-that-simulate-cannot-read Refuse to write a model that simulate cannot read

## Description

The spec says that a written `model.json` is accepted by `simulate` unchanged. With more than 100,000 reviewed pull requests in training, `calibrate` exits 0, and `simulate` then refuses the model with "model parameter values exceed the resource limit". `_MAX_PARAMETER_VALUES` in `src/merge_carlo/experiment.py` holds this limit, and `calibration.py` does not know it. The message names neither the limit nor a remedy.

The reader has further limits that calibration may not know either, such as the size of the file, the number of arrivals and the number of training weeks.

## Acceptance

- `calibrate` never writes a model that `simulate` of the same version refuses because of a resource limit. It exits with a documented code, writes nothing, and says which limit is exceeded and what to change, such as an earlier cutoff or a shorter interval.
- `prepare-validation` and the live workflow script name the same cause.
- A model at each limit is still written and read, and the results of every smaller model stay byte-identical.
- The documentation states the limits that a user can reach.

## Verification Notes

- Test one below, at and one above each limit. A test can lower a limit instead of building a large dataset.
- The QA report has a script that builds 100,000 and 100,001 pull requests; the outer loop did not run it.

## Main code

`write_calibration` in `src/merge_carlo/calibration.py`, and the model reader in `src/merge_carlo/experiment.py`, which imports `calibration.py`.

## Implementation Notes

- Found by round 2 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `2f5ec19`. The outer loop confirmed in the source that only the reader checks the limit.

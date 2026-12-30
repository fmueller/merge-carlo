---
id: T-159-refuse-to-write-a-model-that-simulate-cannot-read
title: Refuse to write a model that simulate cannot read
status: completed
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-29T11:50:49Z"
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

- Found by round 2 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `4adc8d0`. The outer loop confirmed in the source that only the reader checks the limit.
- `write_calibration` serializes the model and compares it with the limits before it creates a directory. `prepare_holdout` creates missing parent directories of `--out` earlier, as before, so empty ones can stay after a refusal.
- `MAX_TEMPLATES`, `MAX_ARRIVALS` and `MAX_PARAMETER_VALUES` are defined once in `src/merge_carlo/simulation/runner.py`, and `MAX_JSON_BYTES` in `src/merge_carlo/calibration.py`. The reader imports them.
- Not checked by the writer, because calibration cannot reach them: 1,000 parameters (it writes at most 10), and 1,000,000 arrivals, which take at least 47 MB.
- Reproduced with the real commands on synthetic datasets before the change: with 1,001 weeks, 100,001 reviewed pull requests, and a model of 17,346,659 bytes, `calibrate` exited 0 and `simulate` 2. Now `calibrate` and `prepare-validation` exit 2 and write no model. With 1,000 weeks and with 100,000 values, all output files are identical to those of the unchanged code. A model of exactly 16,777,216 bytes is written and read.
- Measured: 124 to 142 bytes of `model.json` for each fitted pull request of unknown origin. If at least about 83% were reviewed or merged, 100,000 values come first, otherwise 16 MiB.
- `first_substantive_review_elapsed` and `ready_to_merge_elapsed` are only descriptive: `simulate` validates them and uses them nowhere. They stay in the model unchanged.
- `prepare-validation` never published evidence that `validate` cannot read. Its message is the subject of T-161.
- The messages of the reader stay as they were. They now concern only edited files and models of earlier versions.
- Mutation tests of `_check_readable` and `write_calibration`, limited to these two functions: 97 of 123 mutants killed, all 15 of `_check_readable`. One survivor is on a changed line and is equivalent; the others concern code that this task did not touch.
- 2026-12-29T11:50:49Z: verification pass

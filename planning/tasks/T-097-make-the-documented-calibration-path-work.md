---
id: T-097-make-the-documented-calibration-path-work
title: Make the documented calibration path work from start to report
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-096-keep-reviews-observed-after-the-cutoff
updated_at: "2026-12-23T22:44:29Z"
---

# T-097-make-the-documented-calibration-path-work Make the documented calibration path work from start to report

## Description

A user cannot follow the calibration documentation from a collected dataset to a report. The end-to-end check of T-071 found these obstacles:

- `docs/calibration.md` and the README simulate a separately calibrated model and then run `report --validation`. That exits 2 with `validation and results lineage do not match`, as `docs/validation.md` says it must.
- Neither `collect` nor `inspect` shows the dataset content hash that the coverage file needs.
- The end-to-end check of T-086 hit the same `report` failure with `simulate --assumptions`. It also found that `docs/artifacts.md` overstates the size of a bundle: 1,001 pairs of assumption set and scenario already fail when all names have 30 characters, while 952 such pairs pass.
- `extended-duty` in `examples/scenarios.yaml` shortens duty from 09:00-17:00 to 09:00-12:00.
- The fields of the coverage file, the structure of the assumptions file and the way to find reviewer pseudonyms are not documented.

## Acceptance

- Every command sequence in the README and `docs/calibration.md` that leads from a collected dataset to a report exits 0 as written. The docs say when to use the model from `prepare-validation`, and that `simulate` already writes a report marked as not validated.
- `inspect` shows the dataset content hash, in its files and on the console. The hash equals the one `calibrate` expects.
- The docs give a complete, valid example of the coverage, assumptions and reviewer files, and say where each value comes from. Coverage stays an explicit input; no command derives it.
- The docs explain how to find a reviewer's pseudonym without writing a login or email address into an artifact, or say plainly that this is not possible.
- The docs state that `calibrate` also fits pull requests that became ready before the analysis start, while `prepare-validation` fits only its fitting interval, and that late collections under `strict` readiness need a dated ready event or `created_at_proxy`.
- The documented bundle limit holds for the name lengths it mentions.
- The name of each example scenario matches what it does.
- The sections of `docs/configuration.md` that cross demand with effort and override assumptions by origin link to the steps that produce the model they need, and give the `simulate` command.
- Those sections say that few repeat visits happen in the shipped example, which has one duty day a week, so extra review rounds can show a median change of zero there.

## Verification Notes

- Run the documented commands literally on synthetic data collected through the real `collect` code path.
- Load the documented example files in a test, so that they cannot drift from the contracts.

## Main code

`docs/calibration.md`, `README.md`, `src/merge_carlo/inspection.py`, `tests/unit/documentation_test.py`.

## Implementation Notes

- T-088 made the bundle limit depend on name lengths and restated it in `docs/artifacts.md` for 10 and 30 characters.
  Its end-to-end check found that replications matter too: with 10 and 30 characters, 790 and 719 pairs fit at 200
  replications, but only 783 and 713 at 1,000. State the limits so that they hold, or name the replications.
- T-072 roughly doubled the saved rows: 354 and 326 pairs now fit at 200 replications. The docs say about 350 and 325.
- T-074 lowered this to 334 and 308 pairs at 200 replications, and 331 and 305 at 1,000. The docs say about 330 and 300.
  T-106 sets the final cap.
- The end-to-end check of T-074 found the two gaps in `docs/configuration.md`. It also saw `extended-duty` report 3 hours
  of duty beside 8 for the baseline.

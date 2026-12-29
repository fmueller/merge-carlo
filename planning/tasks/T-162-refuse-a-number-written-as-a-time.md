---
id: T-162-refuse-a-number-written-as-a-time
title: Refuse a number written as a time
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-29T17:25:02Z"
---

# T-162-refuse-a-number-written-as-a-time Refuse a number written as a time

## Description

Two readers take a number for a time, because Pydantic reads it as seconds since 1970:

- `collect` stores a review with `submitted_at: 1778500000` as 2026-05-11T11:46:40Z and exits 0 with "Collection complete". `created_at: "0000"` becomes 1970. `docs/cohort-collection.md` says that any other malformed record makes the collection incomplete.
- `validate` accepts evidence with a quoted number such as `"1782864000"` as `training_cutoff`. `docs/validation.md` says that scalar type coercions are rejected. The unquoted number is already refused.

Quality-signal files refuse both forms since they exist, through `dated` in `src/merge_carlo/quality.py`.

## Acceptance

- A number in a time field of a GitHub answer, quoted or not, is an `invalid_record`: the collection is incomplete and `collect` exits 3.
- `validate` exits 2 for a quoted number in every time field of the evidence.
- Every ISO time with an offset that GitHub sends, and every dataset and evidence file that merge-carlo wrote, including version 0.1.1 datasets, is read as before with the same results.
- The other JSON inputs that users pass, such as the calibration coverage, are checked for the same fault and either refuse it or are named as not affected.

## Verification Notes

- Test a quoted number, an unquoted number and an ISO time as a control, through `collect` with a mocked transport and through `validate`.

## Main code

`Timestamp` in `src/merge_carlo/store.py`, the time fields in `src/merge_carlo/validation.py`, and `dated` in `src/merge_carlo/quality.py`.

## Implementation Notes

- Found by round 3 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `bc2608d`, and reproduced by the outer loop. Same in `2f5ec19`. For `collect`, 0.1.1 behaves the same.

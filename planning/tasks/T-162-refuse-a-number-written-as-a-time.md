---
id: T-162-refuse-a-number-written-as-a-time
title: Refuse a number written as a time
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-29T18:37:12Z"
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
- `Timestamp` now checks the value before Pydantic converts it, so every part of `collect` and the quality-signal files share one check. Pull requests, reviews and lifecycle events with such a record make `collect` exit 3. In CI checks, merge queue history and delivery history the record is an `invalid_record` too and the part is incomplete, but the exit code stays 0, as `docs/cohort-collection.md` says for optional data.
- Before, a number in `created_at` could also leave out a pull request, a deployment or an update of trunk without a word, because the time was then outside the interval.
- A plain check before the conversion would have refused every time in the evidence: `validate` reads it in the strict JSON mode of Pydantic, which refuses text that a function returns. The evidence fields therefore convert the text themselves.
- Other JSON inputs with the same fault, now refused with exit code 2: `calibrate --coverage` (three times), `simulate --model` (`training_cutoff` and `week_start`) and `report --validation` (three times).
- Not affected: the arrival `offset` in `model.json`, the calibration assumptions, the human reviewers, `observation_start`, absences, windows and curve fits in scenario files, `--start`, `--end` and `--cutoff`. In a results bundle, `training_cutoff` in `summary.json` is text that `report` only prints, and it ignores the times in `manifest.json` and `resolved-scenarios.json`. `collect` compares the job times of a repeated merge-group run without storing them; a number there makes the first attempt unknown.
- A dataset with a number in a time field is damaged. It was already refused, except for a number of eight digits such as `"20260511"`, which was read as 1970-08-23. This is refused now too.
- On 200,000 generated texts, the old and the new fields differ only for numbers. A dataset, evidence, a model and a validation written by the 0.1.1 source give the same results before and after.
- Mutation tests, limited to `dated`, `_evidence_time` and `load_model`: 69 of 81 mutants killed. Two survivors are on changed lines and change nothing: one alters a `cast`, the other parses a value that is already a `datetime`. The other ten are in older version checks and messages of `load_model`.
- 2026-12-29T18:37:12Z: verification pass

---
id: T-115-ignore-pipeline-times-in-held-out-validation
title: Let prepare-validation ignore pipeline times outside its interval
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-098-reject-duplicate-keys-and-oversized-configuration
updated_at: "2026-12-25T22:33:16Z"
---

# T-115-ignore-pipeline-times-in-held-out-validation Let prepare-validation ignore pipeline times outside its interval

## Description

`prepare-validation` reads duty, seed and replications from the scenario file and ignores its interventions, as `docs/validation.md` says. It still refuses a file whose `pipeline` calendar has a local time that a clock change skips or repeats in the run that only `simulate` starts. The held-out interval can be months away from that time. The same happens with a dated absence in a scenario's own calendar. This follows `specs/v0.2.0.md`, "End-to-End Holdout Validation Preparation".

## Acceptance

- `prepare-validation` accepts a scenario file whose only problem is a skipped or repeated pipeline time in the simulation window, and writes the same evidence as without that pipeline.
- The same holds for a skipped or repeated boundary of a dated absence in a scenario's own calendar. One in the execution calendars, which held-out validation uses, is still refused.
- `simulate` still refuses the same files with exit code 2 before anything runs or is written. Its messages still name the scenario with its pipeline calendar, or the duty calendar.
- Results, draws and saved values do not change.

## Verification Notes

- Reproduced on `75528b4` and with T-098: with `observation_start: 2026-03-30`, a warm-up over 2026-03-29, held-out weeks in February and a pipeline time of 02:30 on Sundays in Europe/Berlin, `prepare_holdout` fails with `nonexistent local boundary 2026-03-29T02:30:00`.

## Implementation Notes

- `Experiment._check_integration` in `src/merge_carlo/simulation/runner.py` checks the pipeline calendar while the experiment is built. `prepare_holdout` builds one without running it.
- T-098 put the same check for duty calendars in `Experiment.check_duty`, which only `simulate` calls. The pipeline check can move there. `test_duty_outside_the_validation_interval_is_not_checked` in `tests/unit/holdout_test.py` is the matching test.
- `DutyCalendar` checks dated absences when it is built, so moving the pipeline check does not solve that case. The review of T-098 reproduced it with an absence from 2026-10-25T02:30:00 in Europe/Berlin.

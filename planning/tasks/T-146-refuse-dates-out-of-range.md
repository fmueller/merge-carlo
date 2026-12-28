---
id: T-146-refuse-dates-out-of-range
title: Refuse dates that leave the supported range
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-28T09:19:21Z"
---

# T-146-refuse-dates-out-of-range Refuse dates that leave the supported range

## Description

Three places end in an `OverflowError` traceback and exit code 1 when a date calculation leaves the years 1 to 9999:

- `collect` with `--start 0001-01-01T00:00:00+14:00` or `--end 9999-12-31T23:59:59-14:00`, after it read the repository.
- `validate` when `validation_interval_end` in otherwise valid evidence is `9999-12-31T23:59:59Z`.
- `scripts/run_live_workflow.py` with `--horizon-days 3000000`, after collecting the first repository. The second repository is never read and no summary is written.

`calibrate` already refuses the same horizon with exit code 2.

## Acceptance

- Each case exits 2 with a message that names the option or field, and without a traceback.
- `collect` and the live script refuse such options before they send a request or create output.
- An unexpected date error in one repository of the live script does not keep the others from running or the summary from being written.
- Dates and horizons that work today still work.

## Verification Notes

- Run each case with a mocked GitHub, beside a control with a normal value.

## Main code

`collect` and `validate` in `src/merge_carlo/cli.py`, `_options` and `_run_repository` in `scripts/run_live_workflow.py`.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
- 2026-12-28T09:19:21Z: verification pass

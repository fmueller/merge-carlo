---
id: T-132-refuse-stale-default-scenarios
title: Refuse a default scenario file made for other dates
status: todo
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-118-resume-finished-live-workflow
updated_at: "2026-12-27T13:40:52Z"
---

# T-132-refuse-stale-default-scenarios Refuse a default scenario file made for other dates

## Description

`scripts/run_live_workflow.py` writes `default-scenarios.yaml` into the output directory when no `--scenarios` is given, and never changes it again. A run with `--resume` and another `--cutoff`, `--timezone` or `--horizon-days` therefore calibrates with the new values but simulates the period, time zone and warm-up of the first run, without saying so. On 2026-12-27 the maintainer decided that the script stops and explains the mismatch.

## Acceptance

- If the script would use an existing `default-scenarios.yaml` whose start, time zone, horizon or warm-up differ from what the options of this run give, it stops with exit code 2 before any request and before it changes anything.
- The message names the file and the options that differ, and says what to do: repeat the earlier options, move the file away, or pass it with `--scenarios`.
- The script never overwrites or deletes the file. Users may have edited it, and edits to other values, such as scenarios or replications, do not stop a run whose dates match.
- A file passed with `--scenarios` is used as it is. If that is the default file itself, passing it is a deliberate choice.
- `docs/live-workflow.md` describes the rule.

## Verification Notes

- Reproduced on `4cfbdc8` with `_default_scenarios`: a first call for a cutoff of 2026-06-16, UTC and 7 days, then one for 2026-08-01, Europe/Berlin and 14 days. The file still starts on 2026-06-17, in UTC, with 7 days.

## Main code

`_default_scenarios` and `main` in `scripts/run_live_workflow.py`. `main` treats a `--scenarios` path equal to the default path like no option.

## Implementation Notes

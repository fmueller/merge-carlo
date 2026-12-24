---
id: T-100-exclude-weeks-after-collection
title: Do not count weeks after collection as empty training weeks
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-24T02:46:20Z"
---

# T-100-exclude-weeks-after-collection Do not count weeks after collection as empty training weeks

## Description

Training weeks are bounded by the analysis end and the cutoff, not by the time the pull-request list was fetched. With a cutoff later than that fetch, weeks nobody could observe count as complete weeks without arrivals. They lower the calibrated arrival rate and can clear `insufficient_complete_weeks`. A probe with one pull request observed on 13 January and a cutoff on 2 February returned four complete weeks, three of them empty and not yet over at collection. The review of T-096 found this; the behavior is older.

## Acceptance

- A week that ended after the pull-request list was observed is not a complete training week, with or without a rebuild of history.
- Weeks that ended by then keep their arrivals, including genuinely empty weeks.
- An empty pull-request list has no observation time; the outcome for it is defined and documented.
- Datasets observed at or after the end of their last training week keep byte-identical results, and so does `prepare-validation`.

## Verification Notes

- Reproduce with a cutoff three weeks after the collection, and with a list fetched one minute before a cutoff at a week boundary.
- Compare old and new results on random datasets collected after their last training week.

## Main code

`_complete_week_starts` and `build_features` in `src/merge_carlo/features.py`. Update `docs/feature-builder.md`.

## Implementation Notes

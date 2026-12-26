---
id: T-100-exclude-weeks-after-collection
title: Do not count weeks after collection as empty training weeks
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-26T00:56:05Z"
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

- The earliest observation time of any stored pull request bounds the weeks, read before the rebuild clamps it to the
  cutoff. A later time of another pull request does not show that the whole list was read again.
- An undated pull request counts as observed at its creation, its earliest possible time. An empty list certifies no
  week: the export holds no retrieval time, and that time is later than the list. Calibration then exits 2.
- `calibrate_model` names one of three causes when no week is left, and what to do. The outputs do not mention dropped weeks.
- Reproduced at be87aa5: one pull request, collected on 13 January, cutoff 2 February: four weeks before, one now. List
  fetched one minute before the same cutoff: four before, three now.
- 3,000 random datasets against be87aa5: all 1,824 models of datasets collected after their last week are byte-identical.
  Of 1,072 others, 756 models changed, 312 became errors and 4 already failed. All 521 successful `prepare-validation`
  runs, including 305 of 600 more datasets, are byte-identical. Only the text of the error without a week changed.
- Differential mutation against be87aa5: calibration 89.6%, features 91.0%. In the new code only message text and one
  equivalent mutant survived.
- Review (medium tier, one reviewer without nested agents): no runtime defect. A missing check of the reported time, the
  changelog and two error texts were fixed. `comment-hygiene` was skipped because `uncomment` is not installed.
- Open for the maintainer: the spec still says that a dataset whose snapshots all predate the cutoff "keeps its existing
  results", and that only the later-collection rule changes calibration. Both sentences need this rule.
- T-101: earlier stamps need no change here, because the earliest one already decides. Until then, a week that ended while
  the list was being read still counts.
- 2026-12-26T00:56:05Z: verification pass

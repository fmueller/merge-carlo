---
id: T-096-keep-reviews-observed-after-the-cutoff
title: Keep reviews observed after the cutoff in calibration
status: completed
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-071-calibrate-a-collected-dataset-from-the-command
updated_at: "2026-12-24T02:46:36Z"
---

# T-096-keep-reviews-observed-after-the-cutoff Keep reviews observed after the cutoff in calibration

## Description

`collect` fetches the pull-request list first and the reviews afterwards. When the training cutoff falls between the two, every pull request was observed in time but its reviews were not. Calibration then does no rebuild, drops the reviews and still exits 0. In the end-to-end check of T-071, 10 first reviews became 0, and only `too_few_substantive_decisions` hinted at it. Choosing the collection time as the cutoff can trigger this.

## Acceptance

- When any review of a pull request created before the cutoff was observed after it, calibration uses the dated history from before the cutoff, as it already does for late pull-request snapshots.
- Reviews submitted before the cutoff are kept, and reviews submitted at or after it are not.
- The command, the Python API and the live workflow script behave the same way, and the outputs state the rebuild.
- Datasets whose pull requests and reviews were all observed by the cutoff keep byte-identical results, and so does `prepare-validation`.

## Verification Notes

- Reproduce with a dataset whose pull requests are observed one minute before the cutoff and whose reviews one minute after. Controls observe everything before the cutoff, and everything after it.
- Compare old and new results on random datasets collected entirely before the cutoff.

## Main code

The rebuild condition in `build_features` in `src/merge_carlo/features.py`. Update `docs/feature-builder.md`.

## Implementation Notes

- 2026-12-24T02:46:20Z: verification pass
- Rebuild and kept reviews: `test_one_late_review_rebuilds_history_and_keeps_reviews_from_before_the_cutoff`. No rebuild
  at the exact cutoff or for later work: `test_a_pull_request_created_at_the_cutoff_needs_no_rebuild`.
- A synthetic collection with the list one minute before the cutoff and the reviews one minute after kept 10 of 10 first
  reviews, against 0 at 76c6d91. The live workflow script, the command and the Python API wrote identical bundles.
- 400 random datasets observed by the cutoff and 400 `prepare-validation` runs match 76c6d91 byte for byte.
- `as_of` gives reviews the earlier observation time of their pull request. A review submitted in between is kept, and an
  outcome is certified only up to that earlier time.
- The error and the model card now say "collected at least partly after" the cutoff.
- Open maintainer decision: any late review triggers the rebuild, even one submitted after the cutoff. Under `strict`, a
  pull request opened ready has no dated readiness in that view, so one such review can turn a calibration that
  succeeded into exit 2. The spec names this failure only for late pull requests.
- Follow-ups: T-100 and T-101.

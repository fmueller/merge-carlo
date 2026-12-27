---
id: T-095-build-features-in-linear-time
title: Build calibration features in linear time
status: completed
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-27T01:03:10Z"
---

# T-095-build-features-in-linear-time Build calibration features in linear time

## Description

`build_features` calls `_status` for every pull request, and each call scans all collection-status rows. Time therefore grows quadratically: a review of T-071 measured 0.1 s, 0.4 s and 1.7 s for 500, 1,000 and 2,000 pull requests. Extrapolated, 10,000 would take about 40 s. The behavior predates T-071 and now also sets the runtime of `merge-carlo calibrate`.

## Acceptance

- Doubling the pull requests roughly doubles the time of `build_features`.
- Features, calibration bundles and `prepare-validation` output stay byte-identical, including when a status row is missing or duplicated.

## Verification Notes

- Record timings before and after for 500, 1,000, 2,000 and 10,000 synthetic pull requests. Do not add a wall-clock test.
- Compare outputs with the previous version on random datasets.

## Main code

`_status` and `build_features` in `src/merge_carlo/features.py`.

## Implementation Notes

- 2026-12-27T01:03:10Z: verification pass

---
id: T-072-report-review-clocks-and-open-work-separately
title: Report review clocks and open work separately
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#review-clocks-and-open-work
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-24T09:22:07Z"
---

# T-072-report-review-clocks-and-open-work-separately Report review clocks and open work separately

## Description

Add the first-decision clock, the ready-to-merge split and open work in progress to the existing pull-request workflow metrics and reports.

## Acceptance

- The v0.1.0 first-start metric is unchanged. Readiness to first completed human decision is reported beside it.
- Ready-to-merge time is split at first review start on the same merged pull requests, and the two intervals add up per pull request. Bypassed merges have no review start, so they are excluded and counted.
- The all-work and new-ready populations and half-open windows are kept.
- Initial verification, queue wait, active service, visits, repeat waits and author response are reported separately.
- Open work reports its time average and the distribution seen by arrivals. Simultaneous arrivals sample the same pre-event value.
- Distributions carry median, p95, sample size and undefined reasons, with bypassed, closed and unfinished counts alongside.

## Verification Notes

- Hand-calculated fixtures include two arrivals to three open pull requests, both seeing three when one merges at that timestamp.

## Main code

`src/merge_carlo/simulation/metrics.py`, `simulation/engine.py`, `artifacts.py`, `reporting.py`. Follow the artifact compatibility rule set by the assumption-set task.

## Implementation Notes

- T-086 set the artifact and model version rule: `docs/artifacts.md#reading-older-artifacts` and
  `docs/artifacts.md#when-the-model-version-changes`.
- `_summary_size_bound` in `artifacts.py` derives the bundle limit from the saved metrics, so new metrics lower it by
  themselves. Update the limits that `docs/artifacts.md` and `CHANGELOG.md` state.
- Saved comparisons: `Comparison` in `reporting.py`. Add a compared measure to `COMPARED_MEASURES` there; mark counts
  as `count`, so that runs with different units are never subtracted.
- 2026-12-24T09:22:07Z: verification pass
- Clocks: `test_review_clocks_split_the_same_reviewed_merges` works out every clock by hand for reviewed, bypassed and
  unfinished work. Definitions: `docs/limitations.md#review-clocks-and-open-work`.
- Open work: `test_simultaneous_arrivals_see_the_open_work_before_any_event_at_that_time` has two arrivals that both
  see three open pull requests while one merges. `test_conservation` checks open work against the engine's ledger.
- Older bundles: `test_artifacts_written_by_v0_1_1_still_load` keeps every v0.1.1 value and shows `not_recorded` for
  the rest. The model version did not change.
- Readings the spec leaves open: stage times are totals per reviewed merge; author response includes fixes after failed
  checks; arrivals in the new-ready population see only that population.
- Open maintainer decision: the size check now refuses runs above about 350 pairs of assumption set and scenario, down
  from about 790. See `docs/artifacts.md#summary-size-limit`.

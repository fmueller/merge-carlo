---
id: T-072-report-review-clocks-and-open-work-separately
title: Report review clocks and open work separately
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#review-clocks-and-open-work
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-23T19:07:53Z"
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
- `_MAX_SUMMARY_GROUPS` in `artifacts.py` assumes about 15 KB of `summary.json` per pair of assumption set and
  scenario. Each new metric row adds about 290 bytes, so recompute the limit when you add metrics.

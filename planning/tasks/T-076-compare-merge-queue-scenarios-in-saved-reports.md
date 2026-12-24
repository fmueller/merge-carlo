---
id: T-076-compare-merge-queue-scenarios-in-saved-reports
title: Compare merge queue scenarios in saved reports
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-093-handle-bisect-flaky-builds-and-abandonment-in-the
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-23T19:07:53Z"
---

# T-076-compare-merge-queue-scenarios-in-saved-reports Compare merge queue scenarios in saved reports

## Description

Make queue policies configurable in scenario files and report the queue metrics from saved artifacts.

## Acceptance

- Scenarios cover no queue, group size one, batching, build concurrency, both isolation rules and combinations with demand, calendar, absence and bypass overrides.
- An override changes only queue policy, so latent work and failure draws stay shared.
- Every listed queue metric has a denominator, eligibility, censoring and undefined reason.
- Every queue versus no-queue comparison states that trunk breakage is not modeled, and never presents queue cost as a net loss.
- `oracle_isolation` is labeled an optimistic bound, and build-concurrency utilization is not called runner utilization.

## Verification Notes

- Run the persisted simulate and report commands on synthetic queue scenarios and inspect the rendered report.

## Main code

`src/merge_carlo/configuration.py`, `experiment.py`, `simulation/runner.py`, `artifacts.py`, `reporting.py`. Existing scenario files without a queue stay valid and give unchanged results.

## Settled readings

- Use the saved comparator contract; do not define a second one here. A queue with added demand compares with the same added demand without a queue.

## Implementation Notes

- T-088 set the rule for scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`.
- Saved comparisons: `Comparison` in `reporting.py`. Add a compared measure to `COMPARED_MEASURES` there; mark counts
  as `count`, so that runs with different units are never subtracted.
- `run_fifo(..., merge_queue=...)` returns the visits and builds of the queue as `FIFOResult.merge_queue`. The scalar
  metrics can be computed from this log; concurrency utilization also needs `max_concurrent_builds` from the policy.
- `_bundle` in `artifacts.py` leaves `merge_queue` out of `traces.jsonl`. Decide there whether queue runs save it.
- The Python policy has no basis field, like the other Python parameters. The scenario file must record a basis for each
  queue parameter.
- `_only_demand_added` in `artifacts.py` must compare the queue policy too, or a queue would count as added demand.

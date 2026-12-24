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
- When build durations vary, the scenario documentation and the report say that group sizes mostly draw different durations, so a single paired run can favor either size by chance.
- An invalid queue value names its field and says what is allowed, and the documentation warns that a minimum group size has no effect with the default wait of zero.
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
- The end-to-end check of T-075 found no wrong queue result in 33,600 random runs. It measured the effect of varying
  durations: 40 entries, one slot, 400 seeds, mean build 600 seconds. Going from group size 4 to 5 saved 1,200 seconds
  in every run with constant builds. With builds of 300 or 900 seconds it saved 1,166 on average, but the larger size was
  slower in 8.5% of the runs; with 60 or 1,140 seconds, in 22%. Constant durations or many replications avoid a wrong
  reading.
- The same check found messages of `MergeQueuePolicy` that cover several fields at once, and a bare `TypeError` for
  `build_seconds=600`.
- T-093 added `bisect`, flaky builds and abandonment. Each build has a `cause`: `new_group`, `bisect`, `flaky_retry`,
  `member_left` or `earlier_ejection`. The counting rule below says how to use them.
- An entry ejected for a merge conflict is in no build; its group started when it left. Checks per merged pull request
  come from `PullRequest.verification_count`, not from the queue log.
- Flake draws depend on the grouping, and exhausted retries add attempts with new failure draws. With flaky builds, two
  scenarios can therefore see different failures. Both isolation rules know a flake from a failing member; say so where
  `bisect` is compared.
- Counting rule for rebuilds caused by earlier ejections: count the builds with cause `earlier_ejection`, and nothing else.
  Report `bisect`, `flaky_retry` and `member_left` builds beside it, so that the causes add up to all builds. Say that the
  halves of a restarted group count as `bisect`, that several departures can cause one restart, and that a passed group
  which restarts keeps its outcome `passed`. The end-to-end check of T-093 confirmed on 25,500 runs that the log supports
  this count, and that a breakdown by ejection reason is not always possible.

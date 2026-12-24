---
id: T-076-compare-merge-queue-scenarios-in-saved-reports
title: Compare merge queue scenarios in saved reports
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-093-handle-bisect-flaky-builds-and-abandonment-in-the
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-24T23:00:03Z"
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
- Outcome: `merge_queue` in a scenario file declares the whole policy. `docs/configuration.md#add-a-merge-queue` explains
  it, `examples/merge-queue.yaml` is the shipped example, and `docs/limitations.md#merge-queue-measures` defines every
  measure with its sample, window rule and undefined reason.
- Readings the spec leaves open:
  - Queue measures are saved once per run over all work, not again for newly ready work.
  - Enqueue-to-merge time starts at the enqueue of the entry that merged, not at the first enqueue of the pull request.
  - The wait to group start covers every entry whose group starts in the window, also those that never merge.
  - Builds and groups count where they start; merges and ejections where they happen. Builds per merge divides all builds
    by all merges in the window. Checks per merge covers only merged pull requests, over their whole life.
  - The group size is that of a group's first build, saved as its 5%, median and 95% per run.
  - Queue length includes building and passed entries, unlike the review queue, which leaves out work in review.
  - A run without a queue saves all queue rows with the reason `no_merge_queue`, following the artifact rule.
  - Only enqueue-to-merge median, builds per merge and checks per merge are compared in pairs.
  - A basis defaults to `assumed` and may be declared only for a value the scenario sets. It goes to `model-card.json`.
  - A requested trace of a queue run includes the queue's entries and builds.
- The default comparison of a queue with added demand is still the baseline. The example declares the like-for-like pairs.
- An independent count that walks through every second agreed with all measures on 4,000 random runs.
- Differential mutation testing took about 80 minutes and is incomplete. Killed: `simulation.metrics` 632 of 652,
  `experiment` 823 of 898, `configuration` 129 of 167, queue policy validation 71 of 75, and 44 of 49 mutants on the
  changed lines of `_bundle`, `write_experiment` and `_summary_size_bound`. `simulation.runner` was stopped with 391
  killed, 40 survived and 124 not run. Not run: `simulation.engine`, the rest of `simulation.merge_queue`, and
  `_comparisons`, `_added_arrivals`, `_clocks`, `_workload`, `_directions` and `render_report` in `reporting`.
- 2026-12-24T23:00:03Z: verification pass

---
id: T-127-keep-replication-values-in-less-memory
title: Keep the values of all replications in less memory
status: todo
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-106-set-summary-size-cap
updated_at: "2026-12-27T03:52:50Z"
---

# T-127-keep-replication-values-in-less-memory Keep the values of all replications in less memory

## Description

`simulate` keeps every measure of every replication as a Python object until it writes `summary.json`, because medians and intervals need all values. With the measures of v0.2.0 this took about 14 KB per replication of each pair of assumption set and scenario. T-106 raised the summary limit, so a baseline and 1,000 scenarios are accepted at 1,000 replications again. Such a run would need about 14 GB. On a smaller machine it would fail after hours of simulation and save nothing.

Few models can reach that size. `simulate` also refuses more than 10,000,000 estimated arrivals, so 1,001 pairs at 1,000 replications need fewer than five arrivals in the busiest week. With 20 arrivals a week and 28 days in total, that limit allows 99 replications, which need about 1.4 GB. The task helps quiet repositories with many scenarios most.

The estimate comes from 51 pairs, one set with a baseline and 50 equal scenarios with 10-character names, on the experiment of `tests/unit/simulation/runner_test.py`: peak memory grew from 114 to 220 MiB between 50 and 200 replications for plain scenarios, and from 112 to 208 MiB with an integration policy that has a merge queue, a review bypass, friction curves and a pipeline.

## Acceptance

- The memory per replication of a pair is at most a quarter of today's, measured with the same 51 pairs at 50 and 200 replications.
- All artifacts stay the same, byte for byte, for plain scenarios and for scenarios with an integration policy, a merge queue, a pipeline and friction, also with truncated runs and runs at the deployment limit.
- The run does not take measurably longer.
- `docs/artifacts.md` and `docs/performance.md` state the measured memory.

## Verification Notes

- Compare the content hashes in `manifest.json` before and after the change.

## Main code

`values` in `_bundle` and its readers `_curve_uses`, `_differences`, `_reasons` and `summarize_metrics`.

## Implementation Notes

- Most values are a number without a reason, and there are few different reasons. An array of floats per measure, with the reasons beside it, would need about 8 bytes per value instead of about 90.

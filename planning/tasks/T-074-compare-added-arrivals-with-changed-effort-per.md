---
id: T-074-compare-added-arrivals-with-changed-effort-per
title: Compare added arrivals with changed effort per visit
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-072-report-review-clocks-and-open-work-separately
    - T-073-override-review-effort-and-rework-by-declared
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-23T19:07:53Z"
---

# T-074-compare-added-arrivals-with-changed-effort-per Compare added arrivals with changed effort per visit

## Description

Report paired sensitivity to additive demand, active effort and their combination, with a work balance and service demanded versus consumed.

## Acceptance

- Unchanged and increased arrivals cross with unchanged and reduced effort. Replacement stays a separate fixed-volume control.
- Neutral, effort-only, extra-rounds-only and combined assumptions are compared at fixed demand.
- Queue wait, duty seconds, utilization and active seconds spent on repeat visits appear beside the work balance.
- End open work reconciles with start plus arrivals less merges and closures.
- Demanded service counts the full sampled requirement of visits entering the queue in the window, separately from consumed service.
- The merge difference per added arrival shows both counts, may be negative or above one, and is undefined with a reason for no added arrivals or unmatched runs.
- The report names each assumption set that overrides effort or rework by origin, and what it overrides. Bundles that did not save this still render.
- Reports render from saved artifacts and make no unbounded-growth or causal claim.

## Verification Notes

- Two extra merges for four extra arrivals give 0.5. Cover negative, above-one and undefined cases.
- One reviewer, window 50 to 140 seconds: A enters at 0 needing 100 seconds and B at 60 needing 120. Demanded service is 120 and consumed service is 90.

## Main code

`src/merge_carlo/simulation/metrics.py`, `artifacts.py`, `reporting.py`. Label any range borrowed from the cited paper as an external assumption with its source, population and proxy limits. Trends across consecutive windows are out of scope.

## Settled readings

- Use the saved comparator contract; do not define a second one here.

## Implementation Notes

- T-088 set the rule for scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`.
- Saved comparisons: `Comparison` in `reporting.py`. Add a compared measure to `COMPARED_MEASURES` there; mark counts
  as `count`, so that runs with different units are never subtracted.
- T-073 added `origin_overrides`. `docs/configuration.md#override-assumptions-by-declared-origin` holds the neutral,
  effort-only, extra-rounds-only and combined sets, pinned by `tests/unit/documentation_test.py`. They need declared
  `comparisons` to be compared with each other, and an `ai` override has no effect without AI-origin work.
- The end-to-end check of T-073 found that `report.md` never mentions overrides: a set with nine times the human effort
  gives a report that differs from the plain one only in its numbers.

---
id: T-074-compare-added-arrivals-with-changed-effort-per
title: Compare added arrivals with changed effort per visit
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-072-report-review-clocks-and-open-work-separately
    - T-073-override-review-effort-and-rework-by-declared
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-24T14:09:18Z"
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
- 2026-12-24T14:09:18Z: verification pass
- Readings the spec leaves open:
  - `review_service` is saved once per run, for all work. A visit demands its effort when it enters the queue, not when
    its pull request becomes ready. A repeat visit demands it again; a bypassed review demands nothing; a visit that is
    abandoned before it starts still counts.
  - The merge difference per added arrival is one ratio per replication, then summarized. It needs the same assumption
    set, duty, absences and bypass, and no replacement demand. Any other pair with added arrivals is `unmatched_runs`,
    so the combination of added demand and reduced effort has no ratio. Without more arrivals in the window, the reason
    is `no_added_arrivals`, whatever else differs.
  - The balance and service tables show medians over runs, which need not add up. The balance holds in every run.
  - The report names an override only if a value differs from the shared one, so a neutral override is not named.
- Hand-computed checks: `test_demanded_service_counts_whole_visits_and_consumed_service_only_the_window` (120 and 90),
  `test_added_arrivals_cross_with_reduced_effort` (0.5, 1, -0.5 and the undefined cases),
  `test_merges_per_added_arrival_can_exceed_one_when_older_work_moves_into_the_window` (2) and
  `test_effort_and_extra_rounds_are_separate_at_fixed_demand`.
- No range was borrowed from the cited paper. The examples say that their numbers are invented.
- Limits: about 330 pairs of assumption set and scenario with 10-character names and 300 with 30, down from 350 and 325.
  Demanded service above 1e300 seconds is undefined, so that effort v0.1.1 accepted still runs.
- Differential mutation scores: `artifacts` 971/1214, `reporting` 880/985, `metrics` 435/453, `engine` 738/773 with one
  mutant pending.

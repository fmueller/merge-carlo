---
id: T-099-name-reversals-for-measures-other-than-merges
title: Name reversals for measures other than merges
status: todo
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-24T00:17:06Z"
---

# T-099-name-reversals-for-measures-other-than-merges Name reversals for measures other than merges

## Description

The report names a scenario whose median paired merge delta changes sign between assumption sets. Do the same for the other measures that T-088 saves, such as waiting time or open work.

## Acceptance

- Each measure with saved paired deltas gets its own direction per assumption set, and the report names each reversal with its measure.
- For each measure the report states which direction is which, without calling one better, and never combines measures into one verdict.
- Undefined and unchanged medians are never reversals.
- Reports read saved artifacts only, and older bundles still render.

## Verification Notes

- A fixture where merges keep their direction and another measure reverses.

## Implementation Notes

- T-086 covers merge counts only, because no other paired delta was saved. See `_directions` in `src/merge_carlo/reporting.py`.
- T-088 saves the paired medians of the other measures in `Comparison.other_measures`, in every run. `_directions` groups
  comparisons within one set by both scenarios.

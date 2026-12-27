---
id: T-099-name-reversals-for-measures-other-than-merges
title: Name reversals for measures other than merges
status: completed
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-27T02:26:28Z"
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

### Result

- `_directions` and `_batch_directions` share `_direction_rows`, taken from the table that T-081 built for comparisons with
  an integration policy. `summary.json` and `artifacts.py` did not change.
- Rows: merges, open work at the end, average review queue length, first-review time, ready-to-merge time and checks per
  merge. If both runs have a merge queue, also time in the queue and builds per merge.
- No rows: arrivals (an input), demanded service (requested effort), consumed service and utilization (use of declared
  duty), and the `integration.*`, `friction.*` and `pipeline.*` measures, which repeat a row or have no value for pull
  requests. The report names the first four, and `docs/limitations.md` names all of them.
- Demanded and consumed service did reverse in a run with 4 sets and 12 scenarios, so the report says that they can.
- Queue length has its own row because it moved in 10 comparisons of that run in which first-review time and open work at the
  end did not.
- Readings chosen here, which the owner can change: the reversals come before the table, a set shows its number of pairs
  only if pairs are missing, and a scenario compared with the baseline reads "load vs. baseline".
- A report with several sets now reads `resolved-scenarios.json` also without an integration policy, to name the inputs that
  differ. These now include the coordination delay and overrides by origin, which only pull-request runs accept. A
  damaged file is then an error, as before for batches.
- A bundle written by v0.1.1 with two sets renders. It has a row for merges and names the other measures as `not_recorded`.
- The independent review found an override named although its value was the same in both sets, and a wrong reason for
  leaving out demanded service. Both are fixed.
- Differential mutation of 5 changed functions of `reporting` ran 382 of 414 mutants in 60 minutes: 326 killed, 56 survived,
  none crashed. The 32 others change parts of the explanatory text of `_directions`. Tests added after the run cover
  survivors that showed a gap: sets that save an override on one side only, the table header, and where the deltas are.
  Most of the other survivors change only wording or a size limit by a byte. `_batch_directions`, the validators and the
  rest of the module were not run, so there is no verdict for the whole module.
- 2026-12-27T02:26:28Z: verification pass

---
id: T-088-save-which-run-each-scenario-is-compared-with
title: Save which run each scenario is compared with
status: completed
priority: high
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-24T01:57:10Z"
---

# T-088-save-which-run-each-scenario-is-compared-with Save which run each scenario is compared with

## Description

Let a scenario file declare which runs are compared. Today every scenario is compared only with the implicit baseline of the same assumption set, and only by merge count.

## Acceptance

- Comparisons are a separate list. Each side is a pair of assumption set and scenario, and `baseline` is allowed on either side. Without a list, each scenario is compared with the baseline of its own set, as today.
- Comparisons across scenarios and across assumption sets use matching replications and shared draws. Unknown pairs and identical sides are rejected with a specific message.
- Saved comparisons name both sides and the compared measure, are not limited to merge counts, and give an undefined reason when either side is unusable.
- Runs whose units differ, such as pull requests and batches, cannot be compared by count.
- This task defines how scenario-file versions change; later tasks follow it.

## Verification Notes

- Compare added demand with and without a second change, and compare one scenario under two assumption sets, through simulate and report.

## Main code

`src/merge_carlo/configuration.py`, `simulation/runner.py`, `experiment.py`, `artifacts.py`, `reporting.py`.

## Implementation Notes

- T-086 set the artifact and model version rule: `docs/artifacts.md#reading-older-artifacts` and
  `docs/artifacts.md#when-the-model-version-changes`.
- 2026-12-24T01:57:10Z: verification pass
- Comparisons and rejections: `test_declared_comparisons_pair_replications_across_scenarios_and_sets` recomputes every
  delta from `replications.jsonl`; `test_invalid_comparisons_name_the_cause_and_write_nothing` covers unknown runs and
  identical sides.
- Undefined reasons and units: `test_unusable_sides_give_each_measure_its_reason` and
  `test_runs_that_count_different_units_are_never_subtracted`. No run counts batches yet; T-089 adds them.
- Without a list: 16 default bundles match 7d92cfc except for the new fields in `summary.json` and
  `paired-deltas.jsonl` and their hashes in `manifest.json`.
- Scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`.
- Open maintainer decision: the summary size check is a worst-case estimate. It refuses runs above about 790 pairs of
  assumption set and scenario, including some files that v0.1.1 completed. Keeping those needs a higher reader limit
  or a check after the run. See `docs/artifacts.md#summary-size-limit`.

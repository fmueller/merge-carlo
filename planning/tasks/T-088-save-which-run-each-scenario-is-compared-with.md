---
id: T-088-save-which-run-each-scenario-is-compared-with
title: Save which run each scenario is compared with
status: todo
priority: high
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-23T20:29:44Z"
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

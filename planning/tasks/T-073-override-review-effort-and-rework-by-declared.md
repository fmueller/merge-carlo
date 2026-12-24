---
id: T-073-override-review-effort-and-rework-by-declared
title: Override review effort and rework by declared origin
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#cohort-overrides
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-23T19:07:53Z"
---

# T-073-override-review-effort-and-rework-by-declared Override review effort and rework by declared origin

## Description

Let an assumption set override first and repeat requested-change probabilities and scale active effort per visit for a declared pull-request origin.

## Acceptance

- Missing fields inherit the shared probabilities and a cohort factor of one. Shared and cohort factors multiply before one rounding step.
- Invalid probabilities, nonpositive or nonfinite factors and ambiguous assignments are rejected.
- Human, AI, non-AI automation and unknown stay distinct, and no origin is inferred.
- A neutral override reproduces the original trajectory. Changing only the repeat probability preserves each first-visit draw.
- Resolved overrides and provenance are recorded in versioned artifacts.

## Verification Notes

- The spec's one-reviewer example moves B's first decision from 3.5 to 4 seconds.

## Main code

`src/merge_carlo/configuration.py`, `simulation/engine.py`, `simulation/runner.py`, `experiment.py`, `artifacts.py`. The first slice covers single pull requests only; a batch of mixed origin gets no override. Abandonment stays shared.

## Settled readings

- Multiply the unrounded sample by the shared and cohort factors together, then round up once. Test factors that would expose a second rounding step; a neutral factor cannot.
- Run the 3.5 to 4 second example with a horizon of a few seconds. With a long horizon, a repeat probability of one reaches the visit limit and the run is truncated.

## Implementation Notes

- T-086 set the artifact and model version rule: `docs/artifacts.md#reading-older-artifacts` and
  `docs/artifacts.md#when-the-model-version-changes`.
- T-088 set the rule for scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`.

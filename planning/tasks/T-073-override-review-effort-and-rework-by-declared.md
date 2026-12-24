---
id: T-073-override-review-effort-and-rework-by-declared
title: Override review effort and rework by declared origin
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#cohort-overrides
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-24T11:55:41Z"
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
- 2026-12-24T11:55:41Z: verification pass
- Spec example: `test_extra_rounds_of_one_origin_delay_the_first_decision_of_another` moves B's first decision from 3.5
  to 4 seconds within a seven-second horizon.
- Neutral and repeat-only: `test_neutral_overrides_reproduce_a_set_without_overrides` compares full traces with a set
  that has no overrides. `test_repeat_override_keeps_every_first_visit_outcome` covers the first draw.
- Saved values and provenance: `test_simulate_applies_every_assumption_and_saves_its_provenance`. `summary.json` and the
  run-size limit did not change, and neither did the model version.
- Readings the spec leaves open: factors multiply as the decimals written; the origin is the one after a demand
  scenario, so replaced work uses the `ai` override; an inherited value is saved as `default`; a blank or null
  probability is rejected, not inherited.

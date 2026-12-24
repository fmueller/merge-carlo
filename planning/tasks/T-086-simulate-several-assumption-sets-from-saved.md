---
id: T-086-simulate-several-assumption-sets-from-saved
title: Simulate several assumption sets from saved configuration
status: completed
priority: high
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-039-experiment-cli
updated_at: "2026-12-24T00:25:47Z"
---

# T-086-simulate-several-assumption-sets-from-saved Simulate several assumption sets from saved configuration

## Description

Let `merge-carlo simulate` run the named assumption sets of a versioned assumptions file. Today the file format exists, but the command always runs one set called `base`, so no saved comparison across assumptions is possible.

## Acceptance

- `simulate` accepts an optional assumptions file. Without it, output is unchanged.
- Every named set runs against the same proposals and draws, and changing the order of sets changes no result.
- Effort multiplier, revision loops, abandonment and coordination delay from the file take effect. The multiplier applies before rounding: 2.4 seconds times 1.5 gives 4, not 5.
- This task sets one rule for reading older saved artifacts and for when the model version changes. Later tasks follow it.
- Resolved assumptions and their provenance are saved, and the report shows each set separately and names any reversal between them.
- An invalid file exits 2 with a specific message and writes nothing.

## Verification Notes

- Run simulate and report with `examples/assumptions.yaml` and compare the default run with the current output.

## Main code

`src/merge_carlo/cli.py`, `experiment.py`, `configuration.py`, `artifacts.py`, `reporting.py`.

## Settled readings

- `ServiceDistribution.sample` and `active_service_seconds` each round up, so chaining them rounds twice.
- When an assumptions file is given, its `active_service` replaces the model's review effort for every origin. Origin factors from T-073 then multiply it, so an AI effect is never counted twice.

## Implementation Notes

- 2026-12-24T00:25:47Z: verification pass
- Default output: `simulate` and `demo` bundles are byte-identical to 5a79724. The same holds for every bundle of 29
  default-run variants of effort, demand, absence and bypass.
- Shared draws: `test_assumption_sets_share_draws_and_their_order_changes_nothing` compares whole bundles.
- Effect and provenance: `test_simulate_applies_every_assumption_and_saves_its_provenance` checks hand-calculated times.
- Compatibility rule: `docs/artifacts.md#reading-older-artifacts` and `docs/artifacts.md#when-the-model-version-changes`.
  `tests/unit/fixtures/bundle-v0.1.1.json` was written by v0.1.1's own calibration, `simulate` and `validate`.
- Invalid files: `test_invalid_assumptions_name_the_cause_and_write_nothing`. Some extreme values pass the check and fail
  during the run with exit 2; an empty new parent directory of `--out` can remain then.
- Scoped mutation run: 466 of 537 killed. Three gaps in the new tests were closed afterwards.
- Follow-ups: T-098 (duplicate keys, loop limits, aliases) and T-099 (reversals for other measures).

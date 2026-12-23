---
id: T-086-simulate-several-assumption-sets-from-saved
title: Simulate several assumption sets from saved configuration
status: todo
priority: high
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-039-experiment-cli
updated_at: "2026-12-23T20:29:44Z"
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

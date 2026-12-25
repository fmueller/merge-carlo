---
id: T-089-run-integration-policies-from-saved-scenario-files
title: Run integration policies from saved scenario files
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-078-simulate-integration-policies-over-shared-work
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-23T20:29:44Z"
---

# T-089-run-integration-policies-from-saved-scenario-files Run integration policies from saved scenario files

## Description

Make the T-078 model runnable through `simulate` and `report`, so later integration features are visible to users as they land.

## Acceptance

- A versioned scenario file selects integration policy, packaging, gate and review policy. Existing scenario files stay valid and give unchanged results.
- A sampled batch size or age above its declared maximum is lowered to the maximum, not rejected. `docs/configuration.md` says so, and says that a maximum below every listed value makes that limit the same for every batch.
- Added demand, calendar and absence overrides work with every integration policy.
- Paired scenarios share latent increments, and the artifacts show that every increment is accounted for.
- The report shows resolved batch-size and maximum-age values, actual branch lifetime, ready-to-integration time, batch size and age, and unfinished work, each with sample size and undefined reasons.
- The report renders from saved artifacts and calls integration neither deployment nor release.

## Verification Notes

- Compare longer-lived and short-lived synthetic scenarios through the public commands and inspect the report.

## Main code

`src/merge_carlo/configuration.py`, `experiment.py`, `simulation/runner.py`, `artifacts.py`, `reporting.py`.

## Settled readings

- On 2026-12-25 the maintainer decided to cap sampled values at the maximum, as `BoundedPackaging` from T-094 already does.

## Implementation Notes

- T-088 set the rule for scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`.
- Saved comparisons: `Comparison` in `reporting.py`. Add a compared measure to `COMPARED_MEASURES` there; mark counts
  as `count`, so that runs with different units are never subtracted.
- Set `unit` on the runner's `CountSummary` to `batch` for runs whose arrivals and merges are batches, and keep it
  in `ExperimentRun._record`, which rebuilds the summary for every replication. Count deltas then become undefined with
  the reason `different_units`.

---
id: T-089-run-integration-policies-from-saved-scenario-files
title: Run integration policies from saved scenario files
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-078-simulate-integration-policies-over-shared-work
    - T-088-save-which-run-each-scenario-is-compared-with
updated_at: "2026-12-25T06:28:37Z"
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
- A scenario declares `integration` with `policy`, `packaging`, `gate` and `review`. `ScenarioEntryConfig` in
  `configuration.py` rejects invalid and unsupported combinations; `Experiment` rejects `coordination_seconds` and origin
  overrides that change a value. `docs/configuration.md#compare-integration-policies` has the user's view.
- The runner draws increments once per assumption set, replication and demand, and gives them to every scenario.
  `RunCounts.batch_metrics` holds the measures of a batch run, and `merges` and `metrics` are then `None`.
- `docs/limitations.md#integration-measures` defines each measure with its sample, window rule and undefined reason.
- Readings the spec leaves open:
  - A pull request is one increment, and its merge is its integration. Increments, the time from ready to integration and
    reviewer time therefore compare between batch and pull-request runs. Counts of batches and pull requests never do.
  - Branch lifetime starts when the increment that opened the batch is ready and ends at integration. It compares only
    two runs with an integration policy. Batch age ends when packaging closes the batch.
  - Batch measures sample the batches that integrate in the window, with their whole history. An event exactly at the
    window start counts as inside.
  - A set with a coordination delay or an effective origin override cannot run beside an integration scenario. An
    override that repeats the shared values can.
  - A visit demands the effort of the increments the batch has when it enters the review queue.
- `summary.json` now holds about 230 pairs with 10-character names and about 210 with 30.
- The review found that a visit queued at the window start could lose its demanded service with fractional seconds.
  Compare rounded times with the window, as `run_fifo` does, in every new measure.
- T-099 covers reversals of the integration measures, and T-110 the length of the review queue.
- Differential mutation run, stopped after 90 minutes: `integration` 506/520, `metrics` 645/665, `engine` 885/931 with
  nine timeouts, `runner` 428 killed and 21 survived with 183 not checked. `configuration`, `experiment`, `benchmark`,
  `reporting` and `artifacts` did not run. Tests added afterwards cover three survivors: an increment that leaves exactly
  at the window start, the author in `no_eligible_reviewer`, and a bypass or queue declared beside `integration`.
- 2026-12-25T06:28:37Z: verification pass

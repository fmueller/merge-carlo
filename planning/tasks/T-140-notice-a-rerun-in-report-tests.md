---
id: T-140-notice-a-rerun-in-report-tests
title: Make report tests notice a rerun of the simulation
status: completed
priority: low
spec_ref: specs/v0.2.0.md#scenarios-and-verification
dependencies: []
updated_at: "2026-12-28T03:20:01Z"
---

# T-140-notice-a-rerun-in-report-tests Make report tests notice a rerun of the simulation

## Description

Reports must render from saved artifacts without rerunning a simulation. Two tests try to guard this by replacing `simulation.runner.run_experiment`, but `artifacts.py` imports that function by name and keeps the original, so a rerun through `artifacts.py` goes unnoticed. The replacement of `simulation.engine.run_fifo` has the same fault, because the runner imports it by name. One test blocks the right name, for pull requests only. No test covers a report on batches or on a deployment pipeline.

No report reruns a simulation today. This closes a gap in the tests, not a fault in the product.

## Acceptance

- The tests fail if rendering a report simulates pull requests or batches, whichever module starts the simulation.
- They cover saved results with pull requests, batches, a merge queue and a deployment pipeline.
- Nothing under `src/` changes.

## Verification Notes

- Add a rerun to `render_report` temporarily, once through `artifacts.run_experiment` and once through the runner, and check that the tests fail. Then remove it.

## Main code

`tests/unit/artifacts_test.py` and `tests/unit/experiment_test.py`. The runner looks up `run_fifo` and `run_integration` in its own module, so replacing them there blocks every route.

## Implementation Notes

- Found by the documentation review of v0.2.0 on 2026-12-28.
- The guards now replace `run_fifo`, and for batches `run_integration`, in the runner's own module. The scenario suite of
  the spec renders its report again under this guard. It has batches, a merge queue and deployment pipelines.
- A rerun added to `render_report` for the check, through `artifacts.run_experiment` or through the runner, fails all four
  tests. Before, only one of the four failed. `run_experiment` is lazy, so the added rerun must read its rows.
- 2026-12-28T03:20:00Z: verification pass

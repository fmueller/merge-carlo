---
id: T-113-keep-integration-results-at-the-deployment-limit
title: Keep integration results at the deployment limit
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#delivery-pipeline
dependencies:
    - T-080-model-the-pipeline-from-integration-to-production
updated_at: "2026-12-26T09:35:24Z"
---

# T-113-keep-integration-results-at-the-deployment-limit Keep integration results at the deployment limit

## Description

When one increment needs more attempts than `max_deployment_attempts` allows, T-080 marks the whole replication `engine_truncated` and drops its integration and review measures too. The pipeline runs after the integration has finished and cannot change it, so those results are complete. On 2026-12-25 the maintainer decided to keep them.

## Acceptance

- A replication that reaches only the deployment limit keeps its `integration.*`, `review_service.*` and `post_integration_review.*` values and their paired deltas. They equal those of the same scenario without a pipeline.
- Its `pipeline.*` measures and their paired deltas are undefined with a reason of their own, which is neither `engine_truncated` nor `no_pipeline`. They are never zero, and no partial deployment count is saved as a result.
- The replication counts as usable. The saved summary and the report also give the number of replications per assumption set and scenario that reached the deployment limit, and that number is visible beside the pipeline measures.
- Any such replication still marks the comparison incomplete, because the pipeline measures leave out the runs with the most failures. The report says so and names the deployment limit as the cause.
- A replication that reaches a limit of the integration itself is still `engine_truncated` as a whole.
- `_summary_size_bound` allows for the additional reason and count. Today it assumes one reason per measure besides truncation. The documented run-size limit is current.
- A requested trace still holds the finished integration and the unfinished pipeline log.
- Older bundles still render, following "Reading older artifacts" in `docs/artifacts.md`. `docs/limitations.md`, `docs/configuration.md`, `docs/artifacts.md` and the report no longer say that such a replication has no result at all.

## Verification Notes

- With `increment_failure_probability: 1`, zero duration and zero fix-forward delay, every replication with integrated work reaches the limit. Compare its integration values with those of the same scenario without a pipeline.
- Cover a mix of limited and complete replications, a comparison with a limited run on either side, and the limit at and one past its value.

## Main code

`result` in `src/merge_carlo/simulation/integration.py`, `RunCounts` and the paired summaries in `simulation/runner.py`, `artifacts.py` and `reporting.py`.

## Implementation Notes

- The maintainer decided only that the integration results stay. The reason of its own, the visible count and the incomplete mark are the coordinator's reading of that decision.
- `engine_truncated` of a run now means only a limit of the integration. `batch_metrics.deployment_limit_reached` marks a
  usable replication whose `pipeline` is `null`, and `deployment_limit_reached` in `replication_counts` counts them. The same
  name is the reason and the limitation code. The unfinished log in a trace keeps its own `engine_truncated: true`.
- Readings chosen here, which the owner can change:
  - Friction and merge queue values stay too, because the pipeline runs after the integration and reads nothing else.
  - No replication reaches both limits. After a limit of the integration, the pipeline never runs.
  - If the sides of a pair differ, `engine_truncated` comes first, then `deployment_limit_reached`, then `no_pipeline` and the
    reasons of single measures.
  - `usable` includes these replications, so `usable` + `engine_truncated` = `requested`. The new count is part of `usable`.
  - The report says that the remaining values "can" look better than they are. Replications with more work also reach the
    limit more often, so without them deployed counts can look lower, and times to deployment can err either way.
  - Every report with a pipeline shows the count, also a zero. The column in the first table of the report and the warnings
    appear only if a replication reached the limit.
  - A bundle without the count shows `not_recorded` and keeps the sentence that such a run has no result, because that is
    what it holds. The model version stays: no history changes, and no release had a pipeline.
- "Truncated runs are missing" in the direction table now depends on truncated runs. It read `comparison_incomplete`, which
  the deployment limit also sets, although it leaves out no merge.
- Evidence: 20,000 random batch runs give the results and the order of draws of `c0a972d`. In 5,694 of them that reach only
  the deployment limit, every other value equals the same run without a pipeline, over both gates, reviews and triggers, all
  three policies, both kinds of packaging, and with and without bypass and friction. 14 bundles of the seven example scenario
  files with 2 seeds differ only in the new fields and in the pipeline section of the two deployment reports.
- The independent review found no defect in the saved results. It found that "look better than they are" was false for
  deployed counts and some times, a note on deltas that showed without any delta, and imprecise sentences. All are fixed. The
  missing test for the size bound stays with T-106.
- Differential mutation, by function and one module at a time, because generating mutants of several modules at once ran out of
  4 GB: `run_integration` 1,019 of 1,030 killed, `ExperimentRun` in `runner` 261 of 262, `_run_metrics` and `_differences` in
  `artifacts` 174 of 177. No survivor there is in new behavior. Seven functions of `reporting`: 218 of 286. Five of the 68
  survivors showed real gaps, the header, rule and explanation of the counts table and when the new column is explained. Tests
  added after the run catch them, checked with planted faults. The others change only wording.
- Not run: `_summary_size_bound` and `_bundle` in `artifacts`, `_directions` in `reporting`, and the validators, which mutmut
  skips. `pipeline` changed only in a docstring.
- 2026-12-26T09:35:24Z: verification pass

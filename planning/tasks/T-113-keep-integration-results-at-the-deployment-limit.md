---
id: T-113-keep-integration-results-at-the-deployment-limit
title: Keep integration results at the deployment limit
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#delivery-pipeline
dependencies:
    - T-080-model-the-pipeline-from-integration-to-production
updated_at: "2026-12-25T14:59:06Z"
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

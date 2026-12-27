---
id: T-087-calibrate-pipeline-timing-from-collected
title: Calibrate pipeline timing from collected deployments
status: completed
priority: low
spec_ref: specs/v0.2.0.md#data-and-calibration
dependencies:
    - T-071-calibrate-a-collected-dataset-from-the-command
    - T-080-model-the-pipeline-from-integration-to-production
    - T-082-collect-deployment-and-integration-history-read
    - T-122-tell-ci-checks-apart
    - T-126-count-retries-after-failed-deployments
updated_at: "2026-12-27T00:18:21Z"
---

# T-087-calibrate-pipeline-timing-from-collected Calibrate pipeline timing from collected deployments

## Description

Derive pipeline duration and outcome assumptions from collected trunk checks and declared production deployments.

## Acceptance

- Derived values carry provenance, sample counts and collection status, and `calibrate` passes them to `simulate`. Older `model.json` files still load.
- Unavailable or insufficient history yields an explicit result, never a default speed or a zero failure rate.
- A failed deployment status is a pipeline observation, not a defect. A repository with rollbacks or redeployments stays `partial`.
- Observed pipeline duration is elapsed time and is never used as active effort.
- No output claims that trunk integration or non-blocking review caused better results.

## Verification Notes

- Synthetic datasets cover complete, unavailable, partial and too-small history.

## Main code

`src/merge_carlo/features.py`, `calibration.py`, `cli.py`, `experiment.py`.

## Implementation Notes

- GitHub also reports a deployment that a reviewer rejected, or whose run was cancelled, as `failure` or `error`. Such an attempt may never have run, so it is no safe sample of duration or failure.
- A stored `redeployment` can be a retry in a dataset collected before T-126.
- The model draws failure per increment, while GitHub reports it per deployment, which can carry several increments.
- 2026-12-27T00:18:21Z: verification pass

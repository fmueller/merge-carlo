---
id: T-126-count-retries-after-failed-deployments
title: Count a deployment repeated after a failure as a retry
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#data-and-calibration
dependencies:
    - T-082-collect-deployment-and-integration-history-read
updated_at: "2026-12-26T21:41:08Z"
---

# T-126-count-retries-after-failed-deployments Count a deployment repeated after a failure as a retry

## Description

`collect --delivery-history` calls a second deployment of the same commit and task a redeployment, also when the first one failed. Redeployments are not modeled, so one retry marks the whole deployment history `partial`. The simulation does model retries after a failed run. On 2026-12-26 the maintainer decided that a deployment repeated after a failure is a normal retry.

## Acceptance

- A production deployment that repeats the commit and task of the one before it is a retry if the stored statuses show that the earlier one failed and never succeeded. It alone does not make the history `partial`.
- It stays a redeployment if the earlier one succeeded.
- It is unknown if the result of the earlier one is missing, incomplete or not final, or if the order within one second matters. An unknown answer still makes the history `partial`.
- The task decides from GitHub's documentation which states are a failure, and what `inactive` shows about an earlier success.
- A return to an earlier commit stays a rollback, also after a failure.
- `inspect` counts retries on their own. A failed deployment stays an observation of the pipeline, not a defect.
- Datasets collected before open with unchanged content hashes, and their stored answers are not reinterpreted silently.
- The spec, `docs/cohort-collection.md`, `docs/projected-store.md` and `CHANGELOG.md` state the rule.

## Verification Notes

- Fixtures: failure then success, several failures in a row, success then the same commit, a missing first result, a first attempt before the interval, a rollback after a failure, and two deployments in one second.

## Main code

`_mark_repeats` and `_collect_deployments` in `src/merge_carlo/cohort.py`, `Repeat` in `store.py`, `delivery_summary` in `completeness.py`.

## Implementation Notes

- Statuses are read only for deployments inside the interval, and after the repeats are marked. The order has to change, and an attempt before the interval has no stored result.
- 2026-12-26T21:41:08Z: verification pass

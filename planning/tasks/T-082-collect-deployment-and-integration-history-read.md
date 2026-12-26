---
id: T-082-collect-deployment-and-integration-history-read
title: Collect deployment and integration history read-only
status: completed
priority: low
spec_ref: specs/v0.2.0.md#data-and-calibration
dependencies:
    - T-020-ci-enrichment
    - T-077-collect-merge-queue-history-read-only
    - T-122-tell-ci-checks-apart
updated_at: "2026-12-26T18:29:48Z"
---

# T-082-collect-deployment-and-integration-history-read Collect deployment and integration history read-only

## Description

Collect deployment and integration history read-only, with collection completeness for everything the source cannot establish.

## Acceptance

- Deployments and statuses are read through the existing REST adapter with no write method. An explicit `collect` option requests them, and the operator declares which environments are production. Exit codes follow the rule T-020 sets for optional data.
- Missing deployment history is `unavailable`, never "no pipeline" or instant deployment.
- Trunk checks stay separate from pull-request head and merge-group checks.
- Direct-mainline commits, conflict work and review-tool metadata are `unavailable` or `partial` when the source cannot establish them, and are never rebuilt from commit messages.
- Observed redeployments and rollbacks are kept but not modeled, and mark the repository `partial`.
- Datasets written by earlier versions still open.

## Verification Notes

- Use saved synthetic HTTP fixtures, including denied access, undeclared environments, failures and rollbacks.

## Main code

`src/merge_carlo/github.py`, `cohort.py`, `store.py`, `inspection.py`.

## Settled readings

- Opening an older dataset must not change its content hash.
- Trunk checks use the T-020 record, which allows a check without a parent pull request.

## Implementation Notes

- 2026-12-26T18:29:39Z: verification pass

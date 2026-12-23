---
id: T-083-describe-quality-signals-by-evidence-tier
title: Describe quality signals by evidence tier
status: todo
priority: low
spec_ref: specs/v0.2.0.md#quality-adjusted-workflow-simulation
dependencies:
    - T-020-ci-enrichment
updated_at: "2026-12-23T19:07:53Z"
---

# T-083-describe-quality-signals-by-evidence-tier Describe quality signals by evidence tier

## Description

Deliver the first quality slice only: a versioned quality-outcome data contract and a descriptive report of its signals, including optional CI and static-analysis observations.

## Acceptance

- The contract defines introduced defect, detection, escape, severity, detection delay and remediation work.
- The six evidence tiers stay separate. A static finding, revert, requested change, failed check or closed pull request is never promoted to a defect.
- Each tier records its observation window, denominator, linkage basis and censoring or missingness.
- Origin cohorts stay distinct, unknown stays valid, and nothing ranks people or agents.
- No defect-introduction model, remediation feedback or contributor effect is added, and unsupported safety fields stay null.

## Verification Notes

- Synthetic fixtures cover every tier, missing evidence and attempted promotion of a proxy to a defect.

## Main code

A new contract module, `src/merge_carlo/inspection.py` and `store.py`. Datasets written by earlier versions must still open.

## Settled readings

- Opening an older dataset must not change its content hash.

## Implementation Notes

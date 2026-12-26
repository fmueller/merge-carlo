---
id: T-083-describe-quality-signals-by-evidence-tier
title: Describe quality signals by evidence tier
status: completed
priority: low
spec_ref: specs/v0.2.0.md#quality-adjusted-workflow-simulation
dependencies:
    - T-020-ci-enrichment
updated_at: "2026-12-26T20:41:45Z"
---

# T-083-describe-quality-signals-by-evidence-tier Describe quality signals by evidence tier

## Description

Deliver the first quality slice only: a versioned quality-outcome data contract and a descriptive report of its signals. Signals come from an operator-supplied file with explicit linkage, plus CI rows from T-020. Nothing new is collected.

## Acceptance

- The contract defines introduced defect, detection, escape, severity, detection delay and remediation work.
- The six evidence tiers stay separate. A static finding, revert, requested change, failed check or closed pull request is never promoted to a defect.
- Each tier records its observation window, denominator, linkage basis and censoring or missingness.
- `inspect` takes an optional signals file. Without that option its output is unchanged. With it, the report shows all six tiers, including CI rows, and marks tiers without evidence unavailable.
- Agent process details, such as tool version or autonomy level, are out of scope and listed as not recorded.
- Origin cohorts stay distinct, unknown stays valid, and nothing ranks people or agents.
- An invalid signals file exits 2 and writes nothing.
- No defect-introduction model, remediation feedback or contributor effect is added, and unsupported safety fields stay null.

## Verification Notes

- Synthetic fixtures cover every tier, missing evidence and attempted promotion of a proxy to a defect.

## Main code

A new contract module, `src/merge_carlo/inspection.py` and `store.py`. Datasets written by earlier versions must still open.

## Settled readings

- Opening an older dataset must not change its content hash.

## Implementation Notes

- 2026-12-26T20:41:39Z: verification pass

---
id: T-128-keep-review-utilization-at-or-below-one
title: Keep review utilization at or below one
status: todo
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies: []
updated_at: "2026-12-27T05:32:29Z"
---

# T-128-keep-review-utilization-at-or-below-one Keep review utilization at or below one

## Description

Review utilization of pull requests can be one float step above one when a reviewer is busy for the whole duty time.
`Measurement` in `src/merge_carlo/simulation/metrics.py` adds float differences of the event times, and `finish` divides
that sum by the exact duty. The rounding errors can leave the sum above the duty. `AGENTS.md` names utilization never
above one as a model invariant. No run stops because of it, and the report shows 100%.

The batch engine adds review service as exact fractions, so it should not have this defect. Merge queue utilization is
exact as well.

## Acceptance

- Review utilization and consumed review service of pull requests never exceed one and the declared duty.
- The change in the last digit of saved values is measured, and the model version rule in `docs/artifacts.md` is applied.
- A property test over fractional event times checks the bound and fails before the fix.

## Verification Notes

- Found during T-107. In 3,000 random runs on `c892eb8`, 5 had a utilization of 1.0000000000000002, one of them without a
  merge queue: 39.04200000000001 seconds consumed in 39.042 seconds of duty.

## Implementation Notes

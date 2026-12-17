---
id: T-070-review-workload-specs
title: Draft review workload and handoff sensitivity specifications
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#quality-adjusted-workflow-simulation
dependencies: []
updated_at: "2026-12-17T00:46:55Z"
---

# T-070-review-workload-specs Draft review workload and handoff sensitivity specifications

## Description

Draft the review workload roadmap from the [quality and cohort assumptions](../../specs/v0.2.0.md#quality-adjusted-workflow-simulation)
through the inactive handoff experiment. Keep this a documentation task.

## Acceptance

- Separate arrivals, active effort, rework and elapsed time in v0.2.0.
- Specify one-approver routing and carry-in controls in v0.3.0, stage
  comparisons in v0.4.0 and defect versus non-defect decisions in v0.5.0.
- Extend T-069 in an inactive v0.6.0 draft with a no-effect control and
  separately accounted author and reviewer costs. Update the reading order.
- Preserve v0.2.0 activation and leave runtime behavior unchanged.

## Verification Notes

- Check the matched populations, overlapping pools, double-counting rules and
  hand-calculated timing examples against the earlier contracts.
- Run `taskrail spec list`, `taskrail validate`, Ruff, mypy and pytest.

## Implementation Notes

- 2026-12-17T00:46:55Z: verification pass

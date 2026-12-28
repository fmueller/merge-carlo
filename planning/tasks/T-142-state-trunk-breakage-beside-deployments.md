---
id: T-142-state-trunk-breakage-beside-deployments
title: State the trunk breakage limit beside deployment tables
status: completed
priority: low
spec_ref: specs/v0.2.0.md#integration-gates
dependencies: []
updated_at: "2026-12-28T03:53:14Z"
---

# T-142-state-trunk-breakage-beside-deployments State the trunk breakage limit beside deployment tables

## Description

The spec asks that every comparison across integration gates states visibly that trunk breakage is not modeled. The report section "Deployment pipeline" shows runs with and without a merge queue side by side, but does not say it. A reader of this section alone can take the longer time to deployment with a queue as a pure loss. Other sections of the same report have the statement, and `docs/artifacts.md` promises it beside every table that mixes such runs.

## Acceptance

- The section "Deployment pipeline" says that trunk breakage is not modeled, in the words the report already uses.
- No saved number changes.

## Verification Notes

- Render a report with a direct gate, a merge queue and a deployment pipeline, and read the section.

## Implementation Notes

- Found by the final acceptance check of v0.2.0 on 2026-12-28.
- The section uses the same choice of text as "Trade-offs of each scenario". A report without a merge queue gets the
  statement about batches there too.
- 2026-12-28T03:53:14Z: verification pass

---
id: T-081-compare-trunk-based-integration-scenarios-in-saved
title: Compare trunk-based integration scenarios in saved reports
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#scenarios-and-verification
dependencies:
    - T-076-compare-merge-queue-scenarios-in-saved-reports
    - T-079-model-continuous-review-after-integration
    - T-080-model-the-pipeline-from-integration-to-production
    - T-090-model-verification-retries-and-conflict-delay-for
    - T-091-integrate-batches-through-the-merge-queue-gate
    - T-110-save-review-queue-length-of-batch-runs
    - T-113-keep-integration-results-at-the-deployment-limit
updated_at: "2026-12-23T19:07:53Z"
---

# T-081-compare-trunk-based-integration-scenarios-in-saved Compare trunk-based integration scenarios in saved reports

## Description

Report the full trade-off across integration policies from saved artifacts and cover the spec's complete scenario suite.

## Acceptance

- The suite covers all seven listed scenario groups over shared latent increments.
- Every metric in the spec's Metrics section is present with its denominator, eligibility, censoring and undefined reason. Earlier tasks record them; this one checks that none is missing.
- Reports show integration and deployment speed, failure and fix-forward cost, review debt, rework, queue cost and conflict cost together, with no default winner.
- Every cross-gate comparison shows the trunk-breakage limitation. Integration is never called deployment or release, and deployment is never called user-visible.
- Reversals across assumption sets carry a measurement recommendation, not a policy ranking.
- Reports render without rerunning a simulation.
- A shipped example shows review debt that grows, with its age. With the small v0.1.1 fixture model, `examples/review-policies.yaml` shows a debt of zero in every scenario.

## Verification Notes

- Run the public simulate and report commands on synthetic scenarios and inspect the rendered report.
- Check each bullet in the spec's Scenarios and verification list against a named test.

## Main code

`src/merge_carlo/artifacts.py`, `reporting.py`, `experiment.py` and `examples/`.

## Implementation Notes

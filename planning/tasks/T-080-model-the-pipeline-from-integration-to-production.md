---
id: T-080-model-the-pipeline-from-integration-to-production
title: Model the pipeline from integration to production
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#delivery-pipeline
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-23T19:07:53Z"
---

# T-080-model-the-pipeline-from-integration-to-production Model the pipeline from integration to production

## Description

Add the typed deployment pipeline with declared triggers, speed, reliability and fix-forward delay.

## Acceptance

- `per_integration` and `scheduled` triggers work, with at most one run at a time in integration order.
- Increment failure draws are keyed by replication, increment, attempt and purpose, never by run or scenario. Flake draws have their own documented key.
- Flake retries, increment failures and exhausted retries follow the spec. A failed run deploys nothing and blocks later runs until fix-forward ends.
- No increment deploys before it integrates, and a deployment failure never changes an integration.
- Integrated increments are conserved as deployed or censored, and the engine safety limit covers deployment attempts.
- Ready-to-deployment and integration-to-deployment time, attempts, runs, increments deployed per run, failures by reason, failure rate, blocked time and undeployed work are saved with denominators, censoring and undefined reasons.

## Verification Notes

- Both hand-calculated fixtures pass: deployments at 600 and 1,200, and both batches at 2,100 after a failure with a 900-second fix-forward delay.
- A flaky run that succeeds on retry is covered.
- When a flake and an increment failure hit the same 600-second run, it counts as an increment failure: with a 900-second fix-forward delay and later draws that pass, the work deploys at 2,100.

## Main code

The integration model from T-078 plus a new pipeline module. Triggers, durations and failure assumptions are selectable in saved scenario files, and deployed, waiting and failed counts are visible in the saved report.

## Settled readings

- A `per_integration` run also starts when a run or fix-forward delay ends with work waiting. The spec's 1,200-second example requires this.
- Settle all integrations at a timestamp before starting a run.
- `scheduled` skips a tick that falls in a run or fix-forward delay, and never starts an empty run.
- Only increment failures are shared across packaging. After a failed run only the failing increments draw again; the others keep their result.
- Also test simultaneous integrations, a run with passing and failing increments, and the `scheduled` trigger with exact deployed counts.

## Implementation Notes

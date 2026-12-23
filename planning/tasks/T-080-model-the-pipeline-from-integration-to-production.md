---
id: T-080-model-the-pipeline-from-integration-to-production
title: Model the pipeline from integration to production
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#delivery-pipeline
dependencies:
    - T-078-simulate-integration-policies-over-shared-work
updated_at: "2026-12-23T19:07:53Z"
---

# T-080-model-the-pipeline-from-integration-to-production Model the pipeline from integration to production

## Description

Add the typed deployment pipeline with declared triggers, speed, reliability and fix-forward delay.

## Acceptance

- `per_integration` and `scheduled` triggers work, with at most one run at a time in integration order.
- Deployment draws are keyed by replication, increment, attempt and purpose, never by run or scenario.
- Flake retries, increment failures and exhausted retries follow the spec. A failed run deploys nothing and blocks later runs until fix-forward ends.
- No increment deploys before it integrates, and a deployment failure never changes an integration.
- Integrated increments are conserved as deployed or censored, and the engine safety limit covers deployment attempts.

## Verification Notes

- Both hand-calculated fixtures pass: deployments at 600 and 1,200, and both batches at 2,100 after a failure with a 900-second fix-forward delay.
- A flaky run that succeeds on retry is covered.

## Main code

The integration model from T-078 plus a new pipeline module. Triggers, durations and failure assumptions are selectable in saved scenario files, and deployed, waiting and failed counts are visible in the saved report.

## Implementation Notes

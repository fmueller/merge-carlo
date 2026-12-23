---
id: T-090-model-verification-retries-and-conflict-delay-for
title: Model verification retries and conflict delay for batches
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#verification-and-integration-friction
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-23T20:29:44Z"
---

# T-090-model-verification-retries-and-conflict-delay-for Model verification retries and conflict delay for batches

## Description

Add bounded verification retries and declared conflict or rebase delay to integration batches.

## Acceptance

- Retries and delays are bounded, carry provenance and are selectable in saved scenario files.
- When flaky retries run out under `direct_verification`, the batch returns after the rework delay and no increment draws its failure again.
- Friction is declared directly or through a bounded response curve over branch age, batch size or intervening integrations. No universal relationship is built in.
- A value outside a curve's supported range is labeled as extrapolated. Fitting a curve from history is rejected as unsupported unless its evidence and temporal holdout are supplied.
- Verification attempts, retries and conflict or rebase delay are saved with denominators, censoring and undefined reasons.
- Observed elapsed duration is never used as active conflict or verification effort.

## Verification Notes

- Hand-calculated fixtures cover a retry with a bounded conflict delay and both sides of a curve's range.

## Main code

The integration model from T-078, `src/merge_carlo/configuration.py` and `reporting.py`.

## Implementation Notes

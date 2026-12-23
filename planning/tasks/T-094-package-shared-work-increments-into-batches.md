---
id: T-094-package-shared-work-increments-into-batches
title: Package shared work increments into batches
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#work-and-integration-units
dependencies: []
updated_at: "2026-12-23T20:29:44Z"
---

# T-094-package-shared-work-increments-into-batches Package shared work increments into batches

## Description

Add latent work increments and the rules that group them into integration batches, usable through the Python simulation API.

## Acceptance

- Increments keep their identity and count under every packaging rule; none is dropped, duplicated or regenerated.
- Packaging supports one increment per batch and the bounded count, age or cadence rule, whichever applies first, in `(ready_at, increment_id)` order and without looking ahead.
- Batch-size and maximum-batch-age distributions, their maximums and the cadence are explicit inputs with provenance. No universal duration is built in.
- Each pull-request arrival is one increment. A batch holds one author's increments only, and each author has a separate open batch. Maximum batch age is an input, sampled once per batch and keyed by its first increment; actual branch lifetime is a result.
- An increment abandoned while its batch is open stops counting toward the size limit. The batch keeps its age unless it becomes empty; the next increment then starts a new batch.

## Verification Notes

- Hand-calculated fixtures check which rule closes a batch, including an increment ready exactly on a boundary and two authors whose work is ready at the same time.
- With a count limit of 2, a1 (author A) at 0, b1 (author B) at 10 and a2 (author A) at 20: a1 and a2 close together at 20 and b1 stays open.
- With a count limit of 2 and one author, a1 at 0 is abandoned at 50, a2 is ready at 100 and a3 at 200: a2 and a3 close together at 200.
- Property tests cover conservation and no dependence on later arrivals.

## Main code

A new module under `src/merge_carlo/simulation/`.

## Settled readings

- Batch age counts from its first increment, and cadence from the run start. An increment ready exactly on a boundary joins the closing batch.

## Implementation Notes

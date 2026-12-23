---
id: T-078-simulate-integration-policies-over-shared-work
title: Simulate integration policies over shared work increments
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-075-simulate-a-merge-queue-between-approval-and-merge
updated_at: "2026-12-23T19:07:53Z"
---

# T-078-simulate-integration-policies-over-shared-work Simulate integration policies over shared work increments

## Description

Add the separate typed workflow model for `direct_to_trunk`, `short_lived_pull_request` and `long_lived_pull_request`, with blocking review and the `direct_verification` gate, on top of the packaging task. This is the first runnable slice through the Python simulation API; later tasks add saved scenarios, friction and the queue gate.

## Acceptance

- Latent increments keep their identity and count across policies, and v0.1.0 semantics are unchanged.
- Policy, gate and review policy are separate fields. Invalid combinations are rejected, never rewritten.
- Verification failure draws are keyed by increment and attempt, so packaging does not change which work fails. A batch fails when any of its increments fails, returns for rework after a declared delay, and reaching the declared attempt limit marks the run truncated, as in v0.1.0, unless the maintainer decides otherwise.
- Four rules follow the maintainer's decisions: which increments redraw after a failure, how review effort and requested changes combine for a batch, which policy combinations are invalid, and what abandonment does to a batch.
- This task owns rework after a failure; retries of flaky verification without rework come later.
- The review-capacity rules are shared with the existing engine, and its output stays identical after they are extracted.
- Unfinished batches at the horizon are censored, and integrated, closed and censored states are terminal.

## Verification Notes

- Hand-calculated fixtures put the same increments, including one that fails, into different batches under two policies.
- Property tests cover increment conservation and shared failure draws.

## Main code

A new module under `src/merge_carlo/simulation/`, reusing `randomness.py`, `calendars.py` and the review-capacity rules in `engine.py`.

## Settled readings

- Conservation tests also assert exact integrated counts, because a model that censors everything conserves increments too.

## Implementation Notes

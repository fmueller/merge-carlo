---
id: T-078-simulate-integration-policies-over-shared-work
title: Simulate integration policies over shared work increments
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-094-package-shared-work-increments-into-batches
updated_at: "2026-12-23T19:07:53Z"
---

# T-078-simulate-integration-policies-over-shared-work Simulate integration policies over shared work increments

## Description

Add the separate typed workflow model for `direct_to_trunk`, `short_lived_pull_request` and `long_lived_pull_request`, with blocking review for the two pull-request policies and the `direct_verification` gate, on top of the packaging task. `direct_to_trunk` becomes runnable with continuous review in T-079. This is the first runnable slice through the Python simulation API; later tasks add saved scenarios, friction and the queue gate.

## Acceptance

- Latent increments keep their identity and count across policies, and v0.1.0 semantics are unchanged.
- Policy, gate and review policy are separate fields. Invalid combinations are rejected, never rewritten.
- Verification failure draws are keyed by increment and attempt, so packaging does not change which work fails. A batch fails when any of its increments fails, returns for rework after a declared delay, and reaching the declared attempt limit marks the run truncated, as in v0.1.0.
- After a failure only the failed increments draw again; the batch keeps its increments.
- Review effort is the sum over the batch's increments, and changes are requested when any increment draws them.
- `direct_to_trunk` with `blocking_review`, and bypass with continuous review, are rejected. All other combinations are valid; one that needs a later task is rejected as not yet supported.
- After requested changes the batch is verified and reviewed again. Only the increments that requested changes draw a new review result, with the repeat probability, and verification results are kept.
- An abandoned increment leaves its batch, and the batch closes when none is left. Leaving during verification restarts it, leaving during review removes that increment's effort while time spent counts, and a running rework delay finishes.
- This task owns rework after a failure; retries of flaky verification without rework come later.
- The review-capacity rules are shared with the existing engine, and its output stays identical after they are extracted.
- Unfinished batches at the horizon are censored, and integrated, closed and censored states are terminal.

## Verification Notes

- With increments X (fails first, passes second) and Y (passes first) in one batch, the second attempt passes whatever Y's second draw would be.
- With verification 600, review 300 and rework 100, X requests changes on its first review only, and Y's second draw would request them: the batch integrates at 1,900.
- With verification 600 and rework 900, X fails once. If Y leaves at 300, X passes verification at 2,400; if Y leaves at 1,000, at 2,100.
- X needs 300 seconds of review and Y 600. Review starts at 0 and Y leaves at 400: review ends at 400.
- Hand-calculated fixtures put the same increments, including one that fails, into different batches under two policies.
- Property tests cover increment conservation and shared failure draws.

## Main code

A new module under `src/merge_carlo/simulation/`, reusing `randomness.py`, `calendars.py` and the review-capacity rules in `engine.py`.

## Settled readings

- Conservation tests also assert exact integrated counts, because a model that censors everything conserves increments too.

## Implementation Notes

- T-094 added `simulation/packaging.py`; `docs/limitations.md#work-increments-and-batches` holds its rules and tie order.
- Generated arrivals have no abandonment deadline, because `run_fifo` draws it at entry. Draw the deadlines before
  packaging, with the same keys, or no increment leaves an open batch.
- `Batch.increments` are the members when packaging closed the batch; those with a later deadline can still leave.
  `closed_at` is `None` for a batch that is still open at the horizon, which is censored. A batch with
  `closed_by="abandonment"` has no increments and is never verified. "Closed" in this task is a different state.
- Two policies can use the same batch identifier for different members. Key shared draws by increment, never by batch.

---
id: T-078-simulate-integration-policies-over-shared-work
title: Simulate integration policies over shared work increments
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-094-package-shared-work-increments-into-batches
updated_at: "2026-12-25T03:06:30Z"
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
- `simulation/integration.py` holds `IntegrationWorkflow`, `draw_increments` and `run_integration`. It is a Python API
  only. `docs/limitations.md#integration-policies` holds the rules, the draw keys, the order of simultaneous events and
  the differences from `run_fifo`. `ReviewCapacity` in `engine.py` holds the review-capacity rules for both models.
- Call `draw_increments` once per replication and give the result to every scenario. Arrivals at or after the horizon
  raise `ValueError`.
- The two pull-request policies differ only in their name and in the packaging the caller declares.
- Readings the spec leaves open:
  - `direct_to_trunk` with `blocking_review` is valid only with a bypass of eligible fraction one and audit fraction
    zero. The Review policies section allows that bypass, and the bypass is an exception to blocking review.
  - An increment that leaves at the moment a verification, review or rework ends leaves first. The verification then
    restarts, and a review result that it would have drawn does not count.
  - A verification that restarts takes its full time and is not a new attempt.
  - If the remaining effort is already covered when an increment leaves a review, the review ends then, also off duty.
  - An increment that leaves a batch waiting for review changes neither its place nor its verification result.
  - After rework the batch is reviewed again even if the increment that requested changes has left.
  - A reworked batch goes to the back of the review queue, and any eligible reviewer can take the next visit.
  - Verification and rework take the same time for every batch size. T-090 can add friction by size.
  - The attempt and visit limits apply per batch. As in `run_fifo`, the run is truncated when the next attempt would
    start, so a horizon before that gives a censored batch.
  - What is due exactly at the horizon does not happen, and a batch that is still open there is censored.
- Differences from `run_fifo` for one-increment batches, beyond the one after requested changes: no coordination delay,
  no origin overrides, rounded deadlines in near-ties with fractional seconds, revisions above one, no metrics and no
  `no_eligible_reviewer`.
- A batch emptied while packaging held it open ends `closed` with no verification.
- `run_fifo` is unchanged: 40,000 random runs after the extraction and 10,000 with the finished engine gave the same
  results as `90b9291`. Two reviewers repeated this with their own scripts, including the order of random draws.
- Three second-by-second models, two of them written by reviewers, agreed with `run_integration`. They share the
  readings above, so they do not confirm those choices. For truncated runs they compare only the truncation.
- Differential mutation score: `integration` 366/377, `engine` 884/922 with two mutants stopped before they had a
  result. The surviving `integration` mutants change message texts, default seeds or nothing observable. In `engine`,
  two survivors let a non-finite or boolean effort per item past the check in `resolve_service`; tests never covered it.
- 2026-12-25T03:06:30Z: verification pass

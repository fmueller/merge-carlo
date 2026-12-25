---
id: T-090-model-verification-retries-and-conflict-delay-for
title: Model verification retries and conflict delay for batches
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#verification-and-integration-friction
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-25T14:55:46Z"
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

- `friction` stands beside `integration` in a scenario and holds `retries`, `conflicts` or both. The rules are in
  `docs/limitations.md`, "Verification retries and conflicts" and "Response curves", and the 12 `friction.*` measures in
  "Friction measures". The assumptions are in `simulation/friction.py`, which does not know the gate. A pull-request run
  cannot have friction and is rejected with a pointer to `one_increment_per_batch`.
- Readings chosen here, which the owner can change:
  - A conflict is checked when the batch would integrate: after approval with blocking review, otherwise when verification
    passes. The declared probability also applies when nothing else has integrated.
  - A declared conflict delay replaces the rework delay. Left out, the rework delay applies. A batch waits once per
    conflict, however many increments conflict.
  - A flaky retry starts at once and takes the full verification time.
  - A failing increment decides an attempt that would also flake.
  - An increment that leaves during a retry restarts it, which is no new attempt. During a conflict delay, the delay
    continues. If the last increment leaves, the batch closes.
  - Requested changes and conflicts need another blocking review; a failure and exhausted retries do not. The review after
    a conflict costs effort, but cannot request changes from an increment that was approved.
  - `max_verification_attempts` counts every attempt of a batch, flaky retries included.
  - Branch age counts from the opening of the batch and is never reset. Batch size leaves out abandoned increments.
    Intervening integrations are batches that integrated strictly after the base and strictly before the reading. The base
    is the opening or the end of the latest conflict delay.
  - A curve is linear between points and keeps the nearest value outside them, labeled as extrapolated. Both end points
    are inside. A curve over branch age is rejected with `direct_to_trunk`.
  - A curve with the basis `observed`, `derived` or `proxy` needs `fit` with a passed holdout, which is saved but not checked.
  - Only attempts and conflict delay per integrated increment compare in pairs, because their unit is one increment.
- Paired scenarios always share failure and conflict draws. They share a drawn conflict delay only for the same first
  conflicting increment and number, and a flake only for the same opening increment and attempt.
- Evidence: 12,000 random runs without friction give the digest of `0635218`. 12 saved bundles over 4 examples and 3 seeds
  differ from it only in added `friction` keys and rows, an empty `curve_uses` in `summary.json` and the file hashes in
  the manifest. No report, model card or resolved file changed. A model that steps through every second agrees on all
  2,520 of 3,000 random friction runs that were not truncated. It shares the readings above.
- The limit for `summary.json` now allows about 180 pairs with 10-character names and about 165 with 30.
- Differential mutation, stopped after 55 minutes: `integration` 1,027 of 1,042 and `friction` 325 of 340 killed. The survivors
  change message text, default seeds or nothing observable; one makes a flake probability of zero flake if a draw is
  exactly zero. The eight functions in `artifacts.py` that build the friction, integration and run measures have no survivor
  in 338, and the new code in `configuration.py` one in 138, a message. In `reporting.py`, the survivors in the new
  helpers and in `_integration_comparisons` are report text, apart from six conditions that got assertions afterwards and
  were checked by hand. `_summary_size_bound` stopped after 30 of 205 mutants with 14 survivors, the gap that T-106 owns.
  `_bundle` and `_friction` in `reporting.py` did not run.
- The run found one gap that mattered: no test noticed a batch that conflicts being reviewed as if it had integrated. The
  code was correct, and `test_a_conflict_is_checked_before_integration_and_waits_once` now covers it.
- 2026-12-25T14:55:46Z: verification pass

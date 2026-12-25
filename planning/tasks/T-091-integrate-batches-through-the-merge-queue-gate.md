---
id: T-091-integrate-batches-through-the-merge-queue-gate
title: Integrate batches through the merge queue gate
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#integration-gates
dependencies:
    - T-076-compare-merge-queue-scenarios-in-saved-reports
    - T-079-model-continuous-review-after-integration
    - T-080-model-the-pipeline-from-integration-to-production
    - T-090-model-verification-retries-and-conflict-delay-for
updated_at: "2026-12-23T20:29:44Z"
---

# T-091-integrate-batches-through-the-merge-queue-gate Integrate batches through the merge queue gate

## Description

Let integration batches use the merge queue from T-075 as their gate under all three integration policies.

## Acceptance

- A queue entry is an integration batch, including `direct_to_trunk` batches that have no pull request, ordered by `(enqueued_at, batch_id, attempt)`.
- Blocking review comes before the queue, and continuous review after integration.
- Queue group verification is the only automated gate. Friction assumptions feed its failure and flake draws instead of adding a second gate.
- A batch ejected for a member failure or merge conflict returns to its policy for rework; one ejected as `retry_exhausted` re-enters the queue tail. No ejected batch integrates in that attempt or loses increments.
- After rework, a batch under blocking review is reviewed again before it re-enters the queue. A `retry_exhausted` ejection needs no new review.
- A merge conflict advances a separate conflict attempt for the conflicting increment only.
- Failure draws for a shared increment are identical across packaging and gates.
- The queue metrics are saved per integration policy.
- A curve over `intervening_integrations` treats times that are saved as the same moment as one moment, with either gate. The
  docs say what still differs when decimal seconds leave two saved times apart in the last digit.
- Every comparison across gates states that trunk breakage is not modeled.

## Verification Notes

- With a 300-second review and 600-second queue build, a batch under blocking review integrates at 900, not 1,500.
- With review 300, queue build 600 and rework 100, a batch that fails its first build and passes its second integrates at 1,900.
- Fixtures cover an ejected batch that forces later groups to rebuild, under each policy, the queue combined with continuous review, and several batches from one group reaching the pipeline at once.

## Main code

The queue module from T-075, the integration model from T-078, `src/merge_carlo/reporting.py`.

## Implementation Notes

- A queue entry is an item, a revision and an attempt; `MergeQueue` does not know pull requests. It draws failure and
  conflict from the item itself, so a batch that must share the draws of its increments needs those outcomes passed in.
- After `retry_exhausted`, the queue draws failure and conflict again for the new attempt, as the Merge Queue section keys
  them by attempt. The spec says that no increment of a batch draws its failure again in that case, so the batch must
  pass in the same outcomes.
- `merge_queue.builds_per_merge` is a `count` in `COMPARED_MEASURES`, and only a difference in `unit` makes a count
  undefined. Two batch runs share the unit `batch`, so with this gate the saved delta would compare builds per batch
  between batches of different sizes. Leave it undefined for batch runs, or compare builds per increment.
- T-090 checks conflicts per increment when a batch would integrate, in `reach_trunk` in `simulation/integration.py`, with the
  key increment, number of its conflict draw and `integration-conflict`. The flake key holds the batch and its attempt, which
  a queue group does not have. `friction.attempts_per_integrated_increment` leaves out group builds, so say what an attempt
  is with this gate before batches of both gates are compared.
- The end-to-end check of T-090 found the wrong tie in `resolve` in `simulation/integration.py`, which compares exact sums. Batch 0
  opens at S and flakes once, and batch 1 by another author opens at S + V, where V is `verification_seconds`. The conflict
  curve is 0 at 0 integrations and 1 at 1. With V = 600 both read 0 and integrate at 87,600. With V = 600.3 both attempts are
  saved as ending at 87,600.6, but batch 1 reads 1 and conflicts. With V = 600.7 batch 0 does.

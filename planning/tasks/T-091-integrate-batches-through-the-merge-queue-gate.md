---
id: T-091-integrate-batches-through-the-merge-queue-gate
title: Integrate batches through the merge queue gate
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#integration-gates
dependencies:
    - T-076-compare-merge-queue-scenarios-in-saved-reports
    - T-079-model-continuous-review-after-integration
    - T-080-model-the-pipeline-from-integration-to-production
    - T-090-model-verification-retries-and-conflict-delay-for
updated_at: "2026-12-25T17:58:08Z"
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
- "Merge queue for batches" in `docs/limitations.md` has the exact rules, and "Queue and friction measures of batches" the
  definitions. `IntegrationWorkflow.merge_queue` holds the queue, and `MergeQueue` gets the outcomes of its items through
  `ItemOutcomes`. Without it, the queue draws from the entry, as pull-request runs need.
- Readings that the spec leaves open:
  - Each event has one source with both gates: failures from `verification_failure_probability`, flakes and their limit from
    `friction.retries`, conflicts and their delay from `friction.conflicts`. The four queue parameters for the same events are
    rejected with `integration`, even at their default. `verification_seconds` and `max_verification_attempts` have no effect,
    because one assumptions file can serve both gates.
  - A failure draw is used up when the batch is ejected, not when a build ends. A conflict is checked once per entry, when its
    group starts, and not again once every increment has passed the check.
  - A build flakes with the highest probability among its batches. Flake curves are read when a build ends without a failing
    batch, conflict curves at the check.
  - An increment that leaves restarts the running build with its batch and every later group. A batch that has passed, or whose
    half waits, keeps what it has. The entry stays until the last increment leaves.
  - `max_builds` and `max_queue_attempts` count per batch across its reworks, and truncate the whole replication.
  - Without a verification before the queue, a bypass is decided when packaging closes the batch.
  - Batches that pass in one build reach trunk in queue order. Review items and deployment runs then take them by identifier.
  - `friction.attempts_per_integrated_increment` counts builds with a result that included the batch. It compares with batches
    under `direct_verification` and with pull requests without a queue, but not with queued pull requests.
  - The five counts of attempts have the reason `verified_in_merge_queue`. No `merge_queue.*` delta exists if either of two
    queued runs has batches, also with the same packaging.
- `merge_queue.started_entries` is not the denominator of a conflict rate, because it counts batches that return after they
  passed the check. No saved measure counts the checks.
- Evidence: 20,000 random runs without the new gate give the results and draws of `20342bd`, except one with decimal seconds
  and a curve over `intervening_integrations`, which now treats one saved moment as one. 18 bundles of the six older examples
  with 3 seeds differ only in a new `merge_queue: null` in `replications.jsonl` and its hash. A separate model that steps
  through every second agrees with every visit, build and batch in 17,721 of 24,000 random runs with the gate; the other
  6,279 are truncated in both.
- The limit for `summary.json` stays at about 180 pairs with 10-character names and about 165 with 30. The new measures use
  rows that every run already saved.
- The independent review found no defect in the simulation. It found report and docs sentences that were false for batches, a
  reader that accepted a forged attempts difference, and missing tests for `bisect`, review seconds, bypass timing and the
  order of simultaneous entries. All are fixed, and 11 seeded faults are caught.
- Differential mutation, about 57 minutes: `integration` 1,288 of 1,305 and `merge_queue` 517 of 521 killed, `measure_friction`
  165 of 166, and in `artifacts` `_run_metrics`, `_same_unit` and `_merge_queues` all 189, `_differences` 29 of 32 and `_bundle`
  657 of 721. The survivors change message text, defaults or nothing observable, or are on older lines of `_bundle`. The
  changes in `reporting`, `configuration` and the other functions of `experiment` did not run.
- 2026-12-25T17:58:08Z: verification pass

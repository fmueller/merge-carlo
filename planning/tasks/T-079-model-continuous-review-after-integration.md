---
id: T-079-model-continuous-review-after-integration
title: Model continuous review after integration
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#review-policies
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-25T09:44:11Z"
---

# T-079-model-continuous-review-after-integration Model continuous review after integration

## Description

Add `continuous_post_integration_review`, where a verified batch integrates first and then enters a continuous human-review queue.

## Acceptance

- Post-integration items use the existing duty, absence, no-self-review, ordering, interruption and active-time rules.
- An unfinished item at the horizon is review debt, neither a completed review nor a failed integration.
- Created, completed and unresolved items balance.
- A finding is counted, creates no follow-up work and cannot change a terminal integration state.
- `direct_to_trunk` runs with this review policy through the public commands.
- Review bypass stays a separate policy and is rejected in combination with this one.
- This task also adds review bypass for batches. A batch bypasses review only when every increment is eligible and none is audited; otherwise it gets blocking review. `direct_to_trunk` accepts bypass only with eligible fraction one and audit fraction zero.
- Effort for a review item is the sum over the batch's increments, and its author never reviews it.
- Integration-to-review-start, integration-to-completion, debt count and age, queue length, utilization and findings are saved with denominators, censoring and undefined reasons.
- Reports state that remediation after a post-integration finding is not modeled, and the order of simultaneous events is documented.

## Verification Notes

- A batch is ready at 0 and integrates at 600, the reviewer is on duty from 1,000 and a review takes 300 seconds: review runs from 1,000 to 1,300, and integration-to-review-start is 400 seconds. With a horizon of 1,200 there is one debt item and the integration still stands at 600.
- Compare direct-to-trunk with short-lived pull requests through the public commands and inspect the report.
- Bypass fixtures cover a batch with one ineligible increment, a batch with one audited increment, and a rejected `direct_to_trunk` scenario with eligible fraction 0.5.
- Fixtures cover no available reviewer, capacity that drains debt and a finding after integration.

## Main code

The integration model from T-078 and the review-capacity code in `src/merge_carlo/simulation/engine.py` and `capacity.py`. The policy is selectable in saved scenario files and visible in the saved report.

## Implementation Notes

- `WorkIncrement.from_arrival` does not carry `bypass_eligible` or `bypass_audited`. Only operator-supplied eligibility
  labels come from the arrival, whose identifier the increment keeps. Draw fractional eligibility and every audit flag
  with the keys `run_fifo` uses (`bypass-eligibility`, `bypass-audit`); generated arrivals have both flags unset.
- `run_integration` creates a `ReviewItem` when a batch with `continuous_post_integration_review` passes verification.
  The item has its own times, reviewer and findings, so nothing that happens later touches the batch. The definitions
  of the 15 `post_integration_review.*` measures and of `integration.bypassed_increments` are in `docs/limitations.md`.
- `ReviewBypass.draw` makes the eligibility and audit draws for `run_fifo` and for batches, per increment and with the
  same keys. A batch is judged once, by the increments it holds when it first passes verification.
- Readings chosen here, which the owner can change: a finding uses the increment's first `requested-change` draw and
  never the repeat probability; an abandonment deadline has no effect after integration, and the effort stays in the
  item; `direct_to_trunk` has no branch lifetime; `max_review_visits` never applies to an item; review debt includes
  items in review, but the count of waiting items does not; the new measures have no paired deltas.
- `waiting_items_*` counts integrated batches whose review has not started. T-110 needs another name for the batches
  that wait for a blocking review.
- In a batch trace, `bypass_eligible` is the operator's label. The drawn eligibility is not saved.
- 80,000 runs of varied workloads gave the results and the order of draws of `fc85ae8`. Saved bundles over 12 seeds and
  four kinds of run differed only in added keys and rows, and in two report sentences about batches.
- Differential mutation: `integration` 686 of 696 killed. Its ten survivors are message text, default seeds and changes
  without an observable effect. `engine`, `metrics` and `packaging` have no survivor in new code that a test could see.
  `_run_metrics` and `_integration_policies` in `artifacts.py` did not run within the time limit.
- 2026-12-25T09:44:11Z: verification pass
